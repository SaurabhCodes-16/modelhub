"""Cross-platform clipboard helper using OS utilities."""

from __future__ import annotations

import shutil
import subprocess
import sys


def copy_to_clipboard(text: str) -> bool:
    """Copy text to the system clipboard. Returns True on success."""
    commands: list[list[str]] = []
    if sys.platform.startswith("win"):
        if shutil.which("clip"):
            commands.append(["clip"])
        if shutil.which("powershell"):
            commands.append(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"])
    elif sys.platform == "darwin":
        if shutil.which("pbcopy"):
            commands.append(["pbcopy"])
    else:
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(cmd[0]):
                commands.append(cmd)

    for cmd in commands:
        try:
            proc = subprocess.run(
                cmd,
                input=text,
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False
