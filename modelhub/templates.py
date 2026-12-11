"""Templates for rolling-checkpoint instructions across Claude, Gemini/Antigravity, and Codex."""

from __future__ import annotations

from pathlib import Path

START_MARKER = "<!-- modelhub:start -->"
END_MARKER = "<!-- modelhub:end -->"


def build_agent_rule_block(project_name: str) -> str:
    """Return the shared rolling-checkpoint instruction block for any coding agent."""
    return f"""{START_MARKER}
## Cross-Model Handoff Protocol (modelhub)

This project (`{project_name}`) uses `.hub/HANDOFF.md` as shared memory across models
(Claude Code, Antigravity/Gemini, Codex, etc.).

**Mandatory Rules for Whichever Model Is Active:**
1. **On session start:** Read `.hub/HANDOFF.md` before exploring or editing files so you continue seamlessly from the previous model.
2. **Rolling checkpoint (summarize before finishing or hitting limits):**
   - After every major milestone, finished experiment/run, or before concluding a long turn, update `.hub/HANDOFF.md` with:
     - **Current Goal**
     - **Completed Work & Exact Metrics** (only verified numbers/outputs)
     - **Files Changed**
     - **Pending / Exact Next Step**
   - Keep `.hub/HANDOFF.md` concise (under ~80 lines) so the next model can ingest it immediately with minimal tokens.
3. **Never delete `.hub/state.json`**; it tracks processed transcript offsets for `hub capture`.
{END_MARKER}"""


def build_initial_handoff(project_name: str, project_dir: Path) -> str:
    """Return an initial .hub/HANDOFF.md skeleton."""
    return f"""# Project Handoff — {project_name}

- **Project Dir:** `{project_dir}`
- **Active Model:** initialized (not yet captured)
- **Reason:** Initial setup

## Current Goal
- Describe the active task or experiment here.

## Completed Work & Key Metrics
- None captured yet.

## Files Touched
- None yet.

## Exact Next Steps
1. Run your session in Claude Code, Antigravity, or Codex.
2. Update this file at milestones, or run `hub capture` / `hub watch` when switching models.
"""


def upsert_marked_block(target_file: Path, block: str) -> str:
    """Insert or replace the modelhub marked block in a markdown instruction file."""
    target_file.parent.mkdir(parents=True, exist_ok=True)
    if not target_file.exists():
        target_file.write_text(block.rstrip() + "\n", encoding="utf-8")
        return "created"

    existing = target_file.read_text(encoding="utf-8")
    if START_MARKER in existing and END_MARKER in existing:
        before, rest = existing.split(START_MARKER, 1)
        _, after = rest.split(END_MARKER, 1)
        updated = before.rstrip()
        if updated:
            updated += "\n\n"
        updated += block.strip()
        if after.strip():
            updated += "\n\n" + after.lstrip()
        else:
            updated += "\n"
        target_file.write_text(updated, encoding="utf-8")
        return "updated"

    sep = "\n\n" if existing.strip() else ""
    target_file.write_text(existing.rstrip() + sep + block.strip() + "\n", encoding="utf-8")
    return "appended"
