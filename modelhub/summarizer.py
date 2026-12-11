"""Deterministic + optional LLM-backed session summarization for handoffs."""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from modelhub.models import HandoffSummary, ParsedTranscript

_METRIC_LINE_RE = re.compile(
    r"(?:0\.\d{3,4}|[+-]\d\.\d{3,4}|95%\s*CI|rows:|score|accuracy|recall|RMSE|AUC|loss|"
    r"submitted|Version\s+\d+|passed|failed)",
    re.IGNORECASE,
)


def collect_git_status(project_dir: Path) -> str:
    """Return short git status + branch if project_dir is inside a git repo."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(project_dir), "status", "--short", "--branch"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return "\n".join(lines[:25])


def _truncate(text: str, limit: int = 320) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


_LATEST_PREFIX = "Latest request: "

# Replies made up only of these words approve something and don't say what to work on.
_ACK_WORDS = set(
    "a ahead and bhai continue do done go it lets now ok okay please proceed run sure "
    "start thanks that the then this yeah yep yes".split()
)


def _latest_request(user_texts: list[str]) -> str:
    """Return the newest user message that says what to do, skipping bare approvals."""
    for text in reversed(user_texts):
        words = re.findall(r"\w+", text.lower())
        if text.lstrip().startswith(("<", "/")) or all(w in _ACK_WORDS for w in words):
            continue
        return _truncate(text, 180)
    return ""


def _extract_existing_section(handoff_path: Path, heading: str) -> list[str]:
    if not handoff_path.is_file():
        return []
    text = handoff_path.read_text(encoding="utf-8", errors="replace")
    pattern = re.compile(
        rf"^##\s+{re.escape(heading)}\s*\n(.*?)(?=^##\s+|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    m = pattern.search(text)
    if not m:
        return []
    items: list[str] = []
    for line in m.group(1).splitlines():
        s = line.strip()
        if s.startswith("- ") or re.match(r"^\d+\.\s+", s):
            items.append(re.sub(r"^(?:-\s+|\d+\.\s+)", "", s).strip())
    return items


def _dedupe_keep_order(items: list[str], limit: int = 10) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        norm = item.strip()
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append(norm)
        if len(out) >= limit:
            break
    return out


def _call_fallback_llm(provider: str, prompt_text: str) -> str:
    """Optionally summarize the unsummarized transcript tail using stdlib urllib."""
    if provider == "gemini":
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            return ""
        model = os.environ.get("HUB_GEMINI_MODEL", "gemini-2.5-flash")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={key}"
        )
        payload = {"contents": [{"parts": [{"text": prompt_text}]}]}
        headers = {"Content-Type": "application/json"}
    elif provider == "openai":
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            return ""
        model = os.environ.get("HUB_OPENAI_MODEL", "gpt-4.1-mini")
        url = "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt_text}],
            "temperature": 0.2,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
    elif provider == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            return ""
        model = os.environ.get("HUB_ANTHROPIC_MODEL", "claude-haiku-4-5")
        url = "https://api.anthropic.com/v1/messages"
        payload = {
            "model": model,
            "max_tokens": 600,
            "messages": [{"role": "user", "content": prompt_text}],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        }
    else:
        return ""

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return ""

    if provider == "gemini":
        cands = data.get("candidates") or []
        if cands:
            parts = (cands[0].get("content") or {}).get("parts") or []
            return "\n".join(str(p.get("text", "")) for p in parts).strip()
    elif provider == "openai":
        choices = data.get("choices") or []
        if choices:
            return str((choices[0].get("message") or {}).get("content") or "").strip()
    elif provider == "anthropic":
        content = data.get("content") or []
        return "\n".join(str(b.get("text", "")) for b in content if b.get("type") == "text").strip()
    return ""


def _resolve_llm_provider(requested: str) -> str:
    if requested == "none":
        return "none"
    if requested != "auto":
        return requested
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    return "none"


def build_handoff_summary(
    parsed: ParsedTranscript,
    project_name: str,
    project_dir: Path,
    target_model: str,
    existing_handoff_path: Path | None = None,
    summarize_with: str = "none",
) -> HandoffSummary:
    """Create a structured HandoffSummary from a parsed transcript + project state."""
    user_msgs = [m for m in parsed.messages if m.role == "user"]
    asst_msgs = [m for m in parsed.messages if m.role == "assistant" and m.text]

    goal = parsed.title or (
        _truncate(user_msgs[0].text, 180) if user_msgs else "Continue active project work"
    )
    latest_request = _latest_request([m.text for m in user_msgs])
    if existing_handoff_path:
        prev_goal = _extract_existing_section(existing_handoff_path, "Current Goal")
        if prev_goal and prev_goal[0] != "Describe the active task or experiment here.":
            goal = prev_goal[0]
        if not latest_request and existing_handoff_path.is_file():
            text = existing_handoff_path.read_text(encoding="utf-8", errors="replace")
            found = re.findall(rf"^- {_LATEST_PREFIX}(.+)$", text, re.MULTILINE)
            latest_request = found[-1].strip() if found else ""

    reason = (
        f"Rate/quota limit hit ({parsed.limit_message})"
        if parsed.hit_limit
        else parsed.last_error or "Manual model handoff / checkpoint"
    )

    completed: list[str] = []
    metrics: list[str] = []
    next_steps: list[str] = []

    for msg in asst_msgs[-10:]:
        lines = [ln.strip() for ln in msg.text.splitlines() if ln.strip()]
        for ln in lines:
            if _METRIC_LINE_RE.search(ln) and len(ln) <= 220:
                metrics.append(ln.lstrip("-* ").strip())
            if ln.endswith("?") and len(ln) <= 180:
                next_steps.append(ln)
        summary_line = _truncate(msg.text, 220)
        if summary_line:
            completed.append(summary_line)

    if existing_handoff_path:
        prev_completed = [
            x
            for x in _extract_existing_section(existing_handoff_path, "Completed Work & Key Metrics")
            if x != "None captured yet."
        ]
        completed = prev_completed + completed

    recent_exchanges: list[str] = []
    for m in parsed.messages[-8:]:
        if m.role == "error":
            recent_exchanges.append(f"[LIMIT] {m.text}")
        else:
            prefix = "User" if m.role == "user" else f"Assistant ({m.model or parsed.provider})"
            txt = _truncate(m.text, 240) if m.text else f"[tools: {', '.join(m.tool_calls[:5])}]"
            recent_exchanges.append(f"- **{prefix}:** {txt}")

    llm_summary = ""
    chosen_llm = _resolve_llm_provider(summarize_with)
    if chosen_llm != "none" and recent_exchanges:
        prompt = (
            "Summarize this coding/ML session tail into 4 concise bullet points: "
            "(1) Current Goal, (2) Verified Findings/Metrics, (3) Files/State, "
            "(4) Exact Next Step for the incoming model. Be strictly factual.\n\n"
            + "\n".join(recent_exchanges)
        )
        llm_summary = _call_fallback_llm(chosen_llm, prompt)

    if not next_steps:
        next_steps = [
            "Review the recent exchanges and modified files below, then continue the interrupted task."
        ]

    return HandoffSummary(
        project_name=project_name,
        project_dir=str(project_dir),
        source_provider=parsed.provider,
        source_model=parsed.model or parsed.provider,
        target_model=target_model,
        reason=reason,
        goal=goal,
        latest_request=latest_request,
        completed=_dedupe_keep_order(completed, limit=8),
        key_metrics=_dedupe_keep_order(metrics, limit=10),
        files_touched=parsed.files_touched[:20],
        next_steps=_dedupe_keep_order(next_steps, limit=5),
        recent_exchanges=recent_exchanges,
        git_status=collect_git_status(project_dir),
        llm_summary=llm_summary,
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    )


def render_handoff_markdown(summary: HandoffSummary) -> str:
    """Render HandoffSummary into .hub/HANDOFF.md."""
    lines = [
        f"# Project Handoff — {summary.project_name}",
        "",
        f"- **Updated:** {summary.generated_at}",
        f"- **Project Dir:** `{summary.project_dir}`",
        f"- **Previous Agent:** `{summary.source_provider}` (`{summary.source_model}`)",
        f"- **Next Agent:** `{summary.target_model}`",
        f"- **Handoff Reason:** {summary.reason}",
        "",
        "## Current Goal",
        f"- {summary.goal}",
    ]
    if summary.latest_request and summary.latest_request != summary.goal:
        lines.append(f"- {_LATEST_PREFIX}{summary.latest_request}")
    lines.append("")

    if summary.llm_summary:
        lines.extend(["## Executive Summary (Fallback LLM)", summary.llm_summary, ""])

    lines.append("## Completed Work & Key Metrics")
    if summary.key_metrics:
        for item in summary.key_metrics:
            lines.append(f"- {item}")
    elif summary.completed:
        for item in summary.completed:
            lines.append(f"- {item}")
    else:
        lines.append("- No completed turns captured yet.")
    lines.append("")

    lines.append("## Files Touched")
    if summary.files_touched:
        for f in summary.files_touched:
            lines.append(f"- `{f}`")
    else:
        lines.append("- None recorded in transcript.")
    lines.append("")

    if summary.git_status:
        lines.extend(["## Git Status", "```text", summary.git_status, "```", ""])

    lines.append("## Exact Next Steps")
    for idx, step in enumerate(summary.next_steps, start=1):
        lines.append(f"{idx}. {step}")
    lines.append("")

    lines.append("## Recent Exchanges")
    if summary.recent_exchanges:
        lines.extend(summary.recent_exchanges)
    else:
        lines.append("- None.")
    lines.append("")
    return "\n".join(lines)


def render_next_prompt(summary: HandoffSummary) -> str:
    """Render a compact ready-to-paste continuation prompt for the incoming model."""
    parts = [
        f"Continue working on `{summary.project_name}` in `{summary.project_dir}`.",
        f"Previous model (`{summary.source_model}`) stopped because: {summary.reason}.",
        f"Goal: {summary.goal}",
    ]
    if summary.latest_request and summary.latest_request != summary.goal:
        parts.append(
            f"{_LATEST_PREFIX}{summary.latest_request}\n"
            "If this differs from the goal, follow the latest request."
        )
    if summary.key_metrics:
        parts.append("Verified findings/metrics so far:\n- " + "\n- ".join(summary.key_metrics[:6]))
    if summary.files_touched:
        parts.append("Files touched: " + ", ".join(f"`{f}`" for f in summary.files_touched[:10]))
    parts.append(
        "Read `.hub/HANDOFF.md` for full context, continue from the exact next step, "
        "and keep `.hub/HANDOFF.md` updated after major milestones."
    )
    return "\n\n".join(parts) + "\n"
