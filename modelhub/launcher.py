"""Open the next agent in the chain and tell it to resume from the handoff."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

# A fixed string on purpose: Windows .cmd launchers re-interpret special characters,
# so transcript text must never be passed on the command line.
RESUME_PROMPT = "Read .hub/HANDOFF.md and .hub/NEXT_PROMPT.txt, then continue the task."

# provider -> (command names to look for, arguments, is it a terminal program)
_TOOLS: dict[str, tuple[tuple[str, ...], list[str], bool]] = {
    "claude": (("claude",), [RESUME_PROMPT], True),
    "codex": (("codex",), [RESUME_PROMPT], True),
    "antigravity": (("antigravity-ide", "antigravity"), ["chat", RESUME_PROMPT], False),
}


def _provider_of(model_name: str) -> str:
    lowered = model_name.lower()
    return next((p for p in _TOOLS if p in lowered), "")


def find_tool(provider: str) -> str | None:
    """Return the path of the provider's command-line launcher, if installed."""
    names = _TOOLS[provider][0]
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    local = os.environ.get("LOCALAPPDATA")
    if provider == "antigravity" and local:  # Windows installer doesn't always add it to PATH
        for folder in ("Antigravity IDE", "Antigravity"):
            for name in names:
                candidate = Path(local) / "Programs" / folder / "bin" / f"{name}.cmd"
                if candidate.is_file():
                    return str(candidate)
    return None


def switch_to_next_agent(
    project_dir: Path, target_model: str, chain: list[str], from_provider: str
) -> dict[str, Any]:
    """Launch the first installed agent, starting at target_model and following the chain."""
    start = chain.index(target_model) if target_model in chain else 0
    candidates = [target_model] + chain[start:] + chain[:start]
    skipped: list[str] = []

    for model in dict.fromkeys(candidates):
        provider = _provider_of(model)
        if not provider or provider == from_provider:  # that one just hit its limit
            continue
        tool = find_tool(provider)
        if not tool:
            skipped.append(model)
            continue
        _, args, is_terminal = _TOOLS[provider]
        argv = [tool, *args]
        try:
            if os.name == "nt":
                flag = subprocess.CREATE_NEW_CONSOLE if is_terminal else subprocess.CREATE_NO_WINDOW
                subprocess.Popen(argv, cwd=str(project_dir), creationflags=flag)
            elif is_terminal:
                subprocess.run(argv, cwd=str(project_dir), check=False)  # takes over this terminal
            else:
                subprocess.Popen(argv, cwd=str(project_dir))
        except OSError:
            skipped.append(model)
            continue
        return {"launched": model, "skipped": skipped}

    return {"launched": None, "skipped": skipped}
