"""Project initialization, incremental handoff capture, and session watching."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from modelhub.clipboard import copy_to_clipboard
from modelhub.models import HandoffSummary, HubState, ParsedTranscript
from modelhub.launcher import switch_to_next_agent
from modelhub.parsers import discover_transcripts, parse_transcript
from modelhub.summarizer import (
    build_handoff_summary,
    render_handoff_markdown,
    render_next_prompt,
)
from modelhub.templates import (
    build_agent_rule_block,
    build_initial_handoff,
    upsert_marked_block,
)

HUB_DIR_NAME = ".hub"
STATE_FILE_NAME = "state.json"
HANDOFF_FILE_NAME = "HANDOFF.md"
NEXT_PROMPT_FILE_NAME = "NEXT_PROMPT.txt"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hub_dir_of(project_dir: Path) -> Path:
    return project_dir.resolve() / HUB_DIR_NAME


def load_state(project_dir: Path) -> HubState:
    state_path = hub_dir_of(project_dir) / STATE_FILE_NAME
    if not state_path.is_file():
        return HubState(project_name=project_dir.resolve().name)
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    return HubState(
        project_name=str(raw.get("project_name") or project_dir.resolve().name),
        active_provider=str(raw.get("active_provider") or "claude"),
        active_model=str(raw.get("active_model") or ""),
        model_chain=list(raw.get("model_chain") or ["claude-code", "antigravity-gemini", "codex"]),
        transcript_offsets=dict(raw.get("transcript_offsets") or {}),
        handoff_history=list(raw.get("handoff_history") or []),
        last_updated=str(raw.get("last_updated") or ""),
    )


def save_state(project_dir: Path, state: HubState) -> Path:
    hdir = hub_dir_of(project_dir)
    hdir.mkdir(parents=True, exist_ok=True)
    state.last_updated = _now_iso()
    state_path = hdir / STATE_FILE_NAME
    state_path.write_text(json.dumps(asdict(state), indent=2) + "\n", encoding="utf-8")
    return state_path


def init_project(
    project_dir: Path,
    project_name: str | None = None,
    model_chain: list[str] | None = None,
) -> dict[str, Any]:
    """Initialize .hub/ and rolling-checkpoint rule files in a project directory."""
    root = project_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    name = project_name or root.name
    hdir = hub_dir_of(root)
    hdir.mkdir(parents=True, exist_ok=True)

    state = load_state(root)
    state.project_name = name
    if model_chain:
        state.model_chain = model_chain
    state_path = save_state(root, state)

    handoff_path = hdir / HANDOFF_FILE_NAME
    handoff_created = False
    if not handoff_path.exists():
        handoff_path.write_text(build_initial_handoff(name, root), encoding="utf-8")
        handoff_created = True

    rule_block = build_agent_rule_block(name)
    rule_targets = {
        "CLAUDE.md": root / "CLAUDE.md",
        "AGENTS.md": root / "AGENTS.md",
        ".agent/rules/modelhub.md": root / ".agent" / "rules" / "modelhub.md",
    }
    rule_actions = {
        label: upsert_marked_block(path, rule_block) for label, path in rule_targets.items()
    }

    return {
        "project_dir": str(root),
        "project_name": name,
        "state_path": str(state_path),
        "handoff_path": str(handoff_path),
        "handoff_created": handoff_created,
        "rules": rule_actions,
    }


AUTO_START = "<!-- hub:auto:start (replaced on every capture; write your own notes above this line) -->"
AUTO_END = "<!-- hub:auto:end -->"
_AUTO_BLOCK_RE = re.compile(r"<!-- hub:auto:start.*?<!-- hub:auto:end -->", re.DOTALL)


def merge_handoff(existing: str, auto_markdown: str) -> str:
    """Put the new capture in a marked block, leaving hand-written notes untouched."""
    block = f"{AUTO_START}\n{auto_markdown.rstrip()}\n{AUTO_END}\n"
    manual = _AUTO_BLOCK_RE.sub("", existing).strip()
    # The blank template, and files written entirely by older captures, have nothing to keep.
    is_template = "Describe the active task or experiment here." in manual
    is_old_capture = "- **Previous Agent:**" in manual and "- **Handoff Reason:**" in manual
    if not manual or is_template or is_old_capture:
        return block
    return f"{manual}\n\n{block}"


def _pick_next_model(state: HubState, current_provider: str, explicit_target: str | None) -> str:
    if explicit_target:
        return explicit_target
    chain = state.model_chain or ["claude-code", "antigravity-gemini", "codex"]
    for idx, candidate in enumerate(chain):
        if current_provider in candidate.lower():
            return chain[(idx + 1) % len(chain)]
    return chain[0]


def resolve_transcript(
    project_dir: Path,
    transcript_path: Path | None = None,
    home: Path | None = None,
) -> Path:
    if transcript_path is not None:
        resolved = transcript_path.expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Transcript file not found: {resolved}")
        return resolved

    discovered = discover_transcripts(project_dir, home=home)
    if not discovered:
        raise FileNotFoundError(
            f"No Claude Code, Antigravity, or Codex transcripts found for {project_dir}. "
            "Pass --transcript <path> explicitly."
        )
    return Path(discovered[0]["path"])


def capture_handoff(
    project_dir: Path,
    transcript_path: Path | None = None,
    provider: str = "auto",
    target_model: str | None = None,
    reset_offset: bool = False,
    copy: bool = False,
    summarize_with: str = "none",
    home: Path | None = None,
) -> dict[str, Any]:
    """Parse transcript tail, update .hub/HANDOFF.md + NEXT_PROMPT.txt, and advance offset."""
    root = project_dir.resolve()
    if not hub_dir_of(root).exists():
        init_project(root)

    state = load_state(root)
    tpath = resolve_transcript(root, transcript_path=transcript_path, home=home)
    tkey = str(tpath)
    prev_offset = 0 if reset_offset else int(state.transcript_offsets.get(tkey, 0))

    parsed: ParsedTranscript = parse_transcript(tpath, provider=provider, start_line=prev_offset)
    # If the user runs manual capture after already reaching EOF, re-read full file for context.
    if not parsed.messages and prev_offset > 0:
        parsed = parse_transcript(tpath, provider=provider, start_line=0)

    next_model = _pick_next_model(state, parsed.provider, target_model)
    handoff_path = hub_dir_of(root) / HANDOFF_FILE_NAME
    summary: HandoffSummary = build_handoff_summary(
        parsed=parsed,
        project_name=state.project_name,
        project_dir=root,
        target_model=next_model,
        existing_handoff_path=handoff_path if handoff_path.exists() else None,
        summarize_with=summarize_with,
    )

    handoff_md = render_handoff_markdown(summary)
    next_prompt = render_next_prompt(summary)
    existing = handoff_path.read_text(encoding="utf-8", errors="replace") if handoff_path.exists() else ""
    if existing:
        (handoff_path.parent / "HANDOFF.prev.md").write_text(existing, encoding="utf-8")
    handoff_path.write_text(merge_handoff(existing, handoff_md), encoding="utf-8")
    prompt_path = hub_dir_of(root) / NEXT_PROMPT_FILE_NAME
    prompt_path.write_text(next_prompt, encoding="utf-8")

    state.transcript_offsets[tkey] = parsed.total_lines
    state.active_provider = next_model
    state.active_model = next_model
    state.handoff_history.append(
        {
            "at": summary.generated_at,
            "from_provider": parsed.provider,
            "from_model": parsed.model or parsed.provider,
            "to_model": next_model,
            "reason": summary.reason,
            "hit_limit": parsed.hit_limit,
            "transcript": tkey,
            "lines_processed": parsed.total_lines,
        }
    )
    state.handoff_history = state.handoff_history[-30:]
    save_state(root, state)

    copied = copy_to_clipboard(next_prompt) if copy else False
    return {
        "handoff_path": str(handoff_path),
        "prompt_path": str(prompt_path),
        "transcript_path": tkey,
        "from_provider": parsed.provider,
        "from_model": parsed.model or parsed.provider,
        "to_model": next_model,
        "hit_limit": parsed.hit_limit,
        "limit_message": parsed.limit_message,
        "total_input_tokens": parsed.total_input_tokens,
        "total_output_tokens": parsed.total_output_tokens,
        "copied": copied,
        "next_prompt": next_prompt,
    }


def watch_session(
    project_dir: Path,
    transcript_path: Path | None = None,
    provider: str = "auto",
    target_model: str | None = None,
    interval: float = 5.0,
    copy: bool = True,
    summarize_with: str = "none",
    launch_cmd: str | None = None,
    max_polls: int | None = None,
    home: Path | None = None,
    auto_switch: bool = False,
) -> dict[str, Any] | None:
    """Poll an active transcript and trigger handoff automatically on rate/quota limit."""
    root = project_dir.resolve()
    tpath = resolve_transcript(root, transcript_path=transcript_path, home=home)
    state = load_state(root)
    offset = int(state.transcript_offsets.get(str(tpath), 0))
    polls = 0

    while max_polls is None or polls < max_polls:
        polls += 1
        parsed = parse_transcript(tpath, provider=provider, start_line=offset)
        if parsed.hit_limit:
            result = capture_handoff(
                project_dir=root,
                transcript_path=tpath,
                provider=provider,
                target_model=target_model,
                copy=copy,
                summarize_with=summarize_with,
                home=home,
            )
            if auto_switch:
                result["switch"] = switch_to_next_agent(
                    root, result["to_model"], load_state(root).model_chain, result["from_provider"]
                )
            if launch_cmd:
                argv = shlex.split(launch_cmd)
                subprocess.run(argv, cwd=str(root), check=False)
            return result
        if max_polls is not None and polls >= max_polls:
            break
        time.sleep(interval)

    return None
