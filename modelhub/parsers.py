"""Parsers and auto-discovery for Claude Code, Antigravity, and Codex JSONL transcripts."""

from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path
from typing import Iterable

from modelhub.models import NormalizedMessage, ParsedTranscript

_NOISE_TAG_RE = re.compile(
    r"<(system-reminder|local-command-caveat|command-name|command-message|"
    r"command-args|local-command-stdout|task-notification|SYSTEM_MESSAGE)>.*?</\1>",
    re.DOTALL,
)
_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_LIMIT_TEXT_RE = re.compile(
    r"(usage_limit_reached|rate_limit_error|you've hit your \d+-hour limit|quota exceeded|too many requests)",
    re.IGNORECASE,
)


def _unquote_arg(value: object) -> str:
    s = str(value).strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded
        except json.JSONDecodeError:
            pass
    return s.strip('"')


def _clean_claude_user_text(raw: str) -> str:
    cleaned = _NOISE_TAG_RE.sub("", raw).strip()
    if cleaned in {"", "Something went wrong while you were working. Please continue from where you left off."}:
        return ""
    return cleaned


def _extract_claude_user_content(content: object) -> str:
    if isinstance(content, str):
        return _clean_claude_user_text(content)
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                txt = _clean_claude_user_text(str(item.get("text", "")))
                if txt:
                    parts.append(txt)
        return "\n".join(parts).strip()
    return ""


def _open_text(path: Path):
    """Open a transcript as text. Codex compresses old sessions to .jsonl.zst."""
    if path.suffix != ".zst":
        return path.open("r", encoding="utf-8", errors="replace")
    try:
        import zstandard  # optional: only needed for compressed Codex sessions
    except ImportError as exc:
        raise ValueError(f"Reading {path.name} needs: pip install zstandard") from exc
    reader = zstandard.ZstdDecompressor().stream_reader(path.open("rb"), closefd=True)
    return io.TextIOWrapper(reader, encoding="utf-8", errors="replace")


def _read_jsonl_lines(path: Path, start_line: int = 0) -> tuple[list[tuple[int, dict]], int]:
    rows: list[tuple[int, dict]] = []
    total = 0
    with _open_text(path) as fh:
        for idx, line in enumerate(fh):
            total = idx + 1
            if idx < start_line:
                continue
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                rows.append((idx, obj))
    return rows, total


def detect_provider(path: Path) -> str:
    """Detect whether a transcript JSONL belongs to Claude Code, Antigravity, or Codex."""
    with _open_text(path) as fh:
        for _ in range(25):
            line = fh.readline()
            if not line:
                break
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("type") == "session_meta" and isinstance(obj.get("payload"), dict):
                return "codex"
            if "step_index" in obj or obj.get("type") in {"USER_INPUT", "PLANNER_RESPONSE"}:
                return "antigravity"
            if (
                obj.get("type") in {"api-request-route", "queue-operation", "user", "assistant", "custom-title"}
                or "sessionId" in obj
            ):
                return "claude"
    return "unknown"


def parse_claude_transcript(path: Path, start_line: int = 0) -> ParsedTranscript:
    """Parse a Claude Code session JSONL file."""
    rows, total_lines = _read_jsonl_lines(path, start_line=0)
    result = ParsedTranscript(
        provider="claude",
        path=str(path),
        total_lines=total_lines,
        new_lines_processed=max(0, total_lines - start_line),
    )
    files_seen: set[str] = set()
    seen_assistant_msg_ids: set[str] = set()

    for idx, obj in rows:
        rtype = obj.get("type")
        if not result.session_id and obj.get("sessionId"):
            result.session_id = str(obj["sessionId"])
        if not result.cwd and obj.get("cwd"):
            result.cwd = str(obj["cwd"])
        if rtype == "custom-title" and obj.get("customTitle"):
            result.title = str(obj["customTitle"])
        elif rtype == "agent-name" and not result.title and obj.get("agentName"):
            result.title = str(obj["agentName"])

        if rtype == "file-history-snapshot":
            snap = obj.get("snapshot") or {}
            backups = snap.get("trackedFileBackups") or {}
            for fname in backups:
                files_seen.add(str(fname))

        if idx < start_line:
            continue

        if rtype == "user":
            if obj.get("origin", {}).get("kind") == "task-notification":
                continue
            msg = obj.get("message") or {}
            text = _extract_claude_user_content(msg.get("content"))
            if text:
                result.messages.append(
                    NormalizedMessage(
                        role="user",
                        text=text,
                        timestamp=str(obj.get("timestamp", "")),
                        line_index=idx,
                    )
                )

        elif rtype == "assistant":
            msg = obj.get("message") or {}
            model = str(msg.get("model") or obj.get("requestedModel") or "")
            if model and model != "<synthetic>":
                result.model = model

            msg_id = str(msg.get("id") or "")
            usage = msg.get("usage") or {}
            in_tok = (
                int(usage.get("input_tokens") or 0)
                + int(usage.get("cache_read_input_tokens") or 0)
                + int(usage.get("cache_creation_input_tokens") or 0)
            )
            out_tok = int(usage.get("output_tokens") or 0)
            if msg_id and msg_id not in seen_assistant_msg_ids:
                seen_assistant_msg_ids.add(msg_id)
                result.total_input_tokens += in_tok
                result.total_output_tokens += out_tok

            blocks = msg.get("content") or []
            texts: list[str] = []
            tools: list[str] = []
            if isinstance(blocks, list):
                for b in blocks:
                    if not isinstance(b, dict):
                        continue
                    btype = b.get("type")
                    if btype == "text" and b.get("text"):
                        texts.append(str(b["text"]).strip())
                    elif btype == "tool_use" and b.get("name"):
                        tname = str(b["name"])
                        tools.append(tname)
                        inp = b.get("input") or {}
                        if tname in {"Write", "Edit", "NotebookEdit"} and isinstance(inp, dict):
                            for key in ("file_path", "path", "Path", "notebook_path"):
                                if inp.get(key):
                                    files_seen.add(str(inp[key]))

            joined = "\n".join(t for t in texts if t).strip()
            api_err = str(obj.get("apiError") or "")
            err_type = str(obj.get("apiErrorType") or obj.get("error") or "")
            is_api_error = bool(api_err or obj.get("isApiErrorMessage"))
            # Text only counts on error records: a normal reply may just talk about limits.
            is_limit = (
                api_err == "usage_limit_reached"
                or err_type == "rate_limit_error"
                or obj.get("apiErrorStatus") == 429
                or (is_api_error and bool(_LIMIT_TEXT_RE.search(joined)))
            )
            if is_limit:
                result.hit_limit = True
                plan_line = (obj.get("apiErrorParams") or {}).get("plan_limit_line")
                result.limit_message = str(plan_line or joined or api_err)
                result.messages.append(
                    NormalizedMessage(
                        role="error",
                        text=result.limit_message,
                        timestamp=str(obj.get("timestamp", "")),
                        model=model,
                        is_limit_error=True,
                        line_index=idx,
                    )
                )
            elif is_api_error:
                result.last_error = joined or api_err
            elif joined or tools:
                result.last_error = ""
                result.messages.append(
                    NormalizedMessage(
                        role="assistant",
                        text=joined,
                        timestamp=str(obj.get("timestamp", "")),
                        model=model,
                        tool_calls=tools,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        line_index=idx,
                    )
                )

    result.files_touched = sorted(files_seen)
    return result


def parse_antigravity_transcript(path: Path, start_line: int = 0) -> ParsedTranscript:
    """Parse an Antigravity conversation transcript.jsonl file."""
    rows, total_lines = _read_jsonl_lines(path, start_line=0)
    result = ParsedTranscript(
        provider="antigravity",
        path=str(path),
        session_id=path.parent.parent.parent.name if path.parent.parent.parent else "",
        total_lines=total_lines,
        new_lines_processed=max(0, total_lines - start_line),
    )
    files_seen: set[str] = set()

    for idx, obj in rows:
        if idx < start_line:
            continue
        rtype = obj.get("type")
        if rtype == "USER_INPUT":
            raw = str(obj.get("content", ""))
            m = _USER_REQ_RE.search(raw)
            text = (m.group(1) if m else raw).strip()
            if text:
                result.messages.append(
                    NormalizedMessage(
                        role="user",
                        text=text,
                        timestamp=str(obj.get("created_at", "")),
                        line_index=idx,
                    )
                )
        elif rtype == "PLANNER_RESPONSE":
            model = str(obj.get("model") or "")
            if model:
                result.model = model
            in_tok = int(obj.get("input_tokens") or 0) + int(obj.get("cache_read_tokens") or 0)
            out_tok = int(obj.get("output_tokens") or 0)
            result.total_input_tokens += in_tok
            result.total_output_tokens += out_tok

            tools: list[str] = []
            for tc in obj.get("tool_calls") or []:
                if isinstance(tc, dict) and tc.get("name"):
                    tname = str(tc["name"])
                    tools.append(tname)
                    args = tc.get("args") or {}
                    if tname in {"write_file", "edit_file"} and isinstance(args, dict):
                        for k in ("Path", "path", "file_path"):
                            if k in args and args[k]:
                                files_seen.add(_unquote_arg(args[k]))

            text = str(obj.get("content") or "").strip()
            status = str(obj.get("status") or "")
            # Text only counts on failed turns: a normal reply may just talk about limits.
            is_limit = status == "RATE_LIMITED" or (
                status in {"ERROR", "FAILED"} and bool(_LIMIT_TEXT_RE.search(text))
            )

            if is_limit:
                result.hit_limit = True
                result.limit_message = text[:200] or "Turn status: RATE_LIMITED"
            elif status in {"CANCELED", "ERROR", "FAILED"}:
                result.last_error = f"Turn status: {status}"
            elif status == "DONE":
                result.last_error = ""

            if text or tools:
                result.messages.append(
                    NormalizedMessage(
                        role="assistant",
                        text=text,
                        timestamp=str(obj.get("created_at", "")),
                        model=model,
                        tool_calls=tools,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        is_limit_error=is_limit,
                        line_index=idx,
                    )
                )

    result.files_touched = sorted(files_seen)
    return result


def _codex_title(path: Path, session_id: str) -> str:
    """Look up the thread name in the session_index.jsonl beside the sessions folder."""
    for parent in path.parents:
        if parent.name == "sessions":
            index = parent.parent / "session_index.jsonl"
            if not index.is_file():
                break
            title = ""
            for _, row in _read_jsonl_lines(index)[0]:
                if row.get("id") == session_id:
                    title = str(row.get("thread_name") or "")  # last entry wins
            return title
    return ""


def parse_codex_transcript(path: Path, start_line: int = 0) -> ParsedTranscript:
    """Parse a Codex CLI / desktop rollout-*.jsonl session file."""
    rows, total_lines = _read_jsonl_lines(path, start_line=0)
    result = ParsedTranscript(
        provider="codex",
        path=str(path),
        total_lines=total_lines,
        new_lines_processed=max(0, total_lines - start_line),
    )
    files_seen: set[str] = set()
    pending_tools: list[str] = []

    for idx, obj in rows:
        rtype = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        ptype = payload.get("type")
        timestamp = str(obj.get("timestamp", ""))

        # Session-wide facts are read from the whole file, even before start_line.
        if rtype == "session_meta" and not result.session_id:
            result.session_id = str(payload.get("session_id") or payload.get("id") or "")
            result.cwd = str(payload.get("cwd") or "")
        elif rtype == "turn_context" and payload.get("model"):
            result.model = str(payload["model"])
        elif rtype == "token_usage_record":
            usage = payload.get("thread_token_usage") or {}  # running total
            result.total_input_tokens = int(usage.get("input_tokens") or 0)
            result.total_output_tokens = int(usage.get("output_tokens") or 0)

        item = payload.get("item") if ptype == "item_completed" else None
        item = item if isinstance(item, dict) else {}
        if item.get("type") == "FileChange" and isinstance(item.get("changes"), dict):
            files_seen.update(item["changes"])

        if idx < start_line:
            continue

        role = text = ""
        if item.get("type") in {"UserMessage", "AgentMessage"}:
            role = "user" if item["type"] == "UserMessage" else "assistant"
            text = "\n".join(
                str(c.get("text", "")) for c in item.get("content") or [] if isinstance(c, dict)
            )
        elif rtype == "event_msg" and ptype in {"user_message", "agent_message"}:  # older format
            role = "user" if ptype == "user_message" else "assistant"
            text = str(payload.get("message") or "")
        elif rtype == "response_item" and ptype in {"function_call", "custom_tool_call"}:
            pending_tools.append(str(payload.get("name") or "tool"))
        elif rtype == "event_msg" and ptype in {"error", "stream_error"}:
            message = str(payload.get("message") or "")
            info = str(payload.get("codex_error_info") or "")
            if "usage_limit" in info or _LIMIT_TEXT_RE.search(message) or "usage limit" in message.lower():
                result.hit_limit = True
                result.limit_message = message or info
                result.messages.append(
                    NormalizedMessage(
                        role="error", text=result.limit_message, timestamp=timestamp,
                        is_limit_error=True, line_index=idx,
                    )
                )
            else:
                result.last_error = message or info
        elif rtype == "event_msg" and ptype == "token_count":
            reached = (payload.get("rate_limits") or {}).get("rate_limit_reached_type")
            if reached:
                result.hit_limit = True
                result.limit_message = result.limit_message or f"Codex rate limit reached: {reached}"
        elif rtype == "event_msg" and ptype == "turn_aborted":
            result.last_error = f"Turn aborted: {payload.get('reason', 'unknown')}"
        elif rtype == "event_msg" and ptype == "task_complete":
            result.last_error = ""

        text = _NOISE_TAG_RE.sub("", text).strip()
        if text:
            tools: list[str] = []
            if role == "assistant":
                tools, pending_tools = pending_tools, []
            result.messages.append(
                NormalizedMessage(
                    role=role, text=text, timestamp=timestamp,
                    model=result.model if role == "assistant" else "",
                    tool_calls=tools, line_index=idx,
                )
            )

    if pending_tools:  # cut off mid-work: keep what it was doing
        result.messages.append(
            NormalizedMessage(
                role="assistant", text="", model=result.model,
                tool_calls=pending_tools, line_index=total_lines - 1,
            )
        )

    result.title = _codex_title(path, result.session_id)
    result.files_touched = sorted(files_seen)
    return result


def parse_transcript(
    path: Path, provider: str = "auto", start_line: int = 0
) -> ParsedTranscript:
    """Parse a Claude Code, Antigravity, or Codex transcript."""
    detected = detect_provider(path) if provider == "auto" else provider
    if detected == "claude":
        return parse_claude_transcript(path, start_line=start_line)
    if detected == "antigravity":
        return parse_antigravity_transcript(path, start_line=start_line)
    if detected == "codex":
        return parse_codex_transcript(path, start_line=start_line)
    raise ValueError(f"Unsupported or unrecognized transcript format: {path}")


def encode_claude_project_dir(project_dir: Path) -> str:
    """Encode a filesystem path the way Claude Code names project directories."""
    resolved = str(project_dir.resolve())
    return re.sub(r"[:\\/_\s]", "-", resolved)


def _iter_safe_jsonl(root: Path) -> Iterable[Path]:
    if not root.exists():
        return []
    found: list[Path] = []
    for p in root.rglob("*.jsonl"):
        if p.is_file():
            found.append(p)
    found.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    return found


def discover_transcripts(project_dir: Path, home: Path | None = None) -> list[dict[str, str]]:
    """Find matching Claude Code, Antigravity, and Codex transcripts for a project directory."""
    home_dir = home or Path.home()
    resolved_str = str(project_dir.resolve()).lower()
    encoded = encode_claude_project_dir(project_dir).lower()
    matches: list[dict[str, str]] = []

    claude_projects = home_dir / ".claude" / "projects"
    try:
        claude_exists = claude_projects.exists()
    except OSError:
        claude_exists = False
    if claude_exists:
        for folder in claude_projects.iterdir():
            try:
                if not folder.is_dir():
                    continue
                folder_match = folder.name.lower() == encoded or resolved_str.replace("\\", "-").replace(":", "-") in folder.name.lower()
                jfiles = sorted(folder.glob("*.jsonl"), key=lambda x: x.stat().st_mtime, reverse=True)
            except OSError:
                continue
            for jf in jfiles:
                try:
                    mtime = str(jf.stat().st_mtime)
                    if folder_match:
                        matches.append({"provider": "claude", "path": str(jf), "mtime": mtime})
                    else:
                        with jf.open("r", encoding="utf-8", errors="replace") as fh:
                            head = "".join(fh.readline() for _ in range(5)).lower()
                        if resolved_str in head or resolved_str.replace("\\", "\\\\") in head:
                            matches.append({"provider": "claude", "path": str(jf), "mtime": mtime})
                except OSError:
                    continue

    ag_brain = home_dir / ".gemini" / "antigravity" / "brain"
    try:
        ag_exists = ag_brain.exists()
    except OSError:
        ag_exists = False
    if ag_exists:
        for conv in ag_brain.iterdir():
            tpath = conv / ".system_generated" / "logs" / "transcript.jsonl"
            try:
                if not tpath.is_file():
                    continue
                with tpath.open("r", encoding="utf-8", errors="replace") as fh:
                    sample = fh.read(262144).lower()
                escaped = resolved_str.replace("\\", "\\\\")
                if resolved_str in sample or escaped in sample or project_dir.name.lower() in sample:
                    matches.append({"provider": "antigravity", "path": str(tpath), "mtime": str(tpath.stat().st_mtime)})
            except OSError:
                continue

    codex_sessions = home_dir / ".codex" / "sessions"
    try:
        codex_files = list(codex_sessions.rglob("rollout-*.jsonl*"))
    except OSError:
        codex_files = []
    for rollout in codex_files:
        if not rollout.name.endswith((".jsonl", ".jsonl.zst")):
            continue
        try:
            with _open_text(rollout) as fh:
                meta = json.loads(fh.readline()).get("payload") or {}
            # Codex's own reviewer sub-sessions share the cwd but aren't the user's work.
            source = meta.get("source")
            if isinstance(source, dict) and "subagent" in source:
                continue
            if not meta.get("cwd"):
                continue
            cwd = Path(str(meta["cwd"])).resolve()
            root = project_dir.resolve()
            if cwd == root or root in cwd.parents:
                matches.append({"provider": "codex", "path": str(rollout), "mtime": str(rollout.stat().st_mtime)})
        except (OSError, ValueError, AttributeError):
            continue

    matches.sort(key=lambda item: float(item["mtime"]), reverse=True)
    return matches
