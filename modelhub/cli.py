"""Command-line interface for modelhub (`hub`)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from modelhub.clipboard import copy_to_clipboard
from modelhub.gui import run_gui
from modelhub.handoff import (
    HANDOFF_FILE_NAME,
    NEXT_PROMPT_FILE_NAME,
    capture_handoff,
    hub_dir_of,
    init_project,
    load_state,
    watch_session,
)
from modelhub.parsers import discover_transcripts


def _cmd_init(args: argparse.Namespace) -> int:
    chain = [c.strip() for c in args.chain.split(",") if c.strip()] if args.chain else None
    res = init_project(Path(args.path), project_name=args.name, model_chain=chain)
    print(f"Initialized modelhub in: {res['project_dir']}")
    print(f"  State:   {res['state_path']}")
    print(f"  Handoff: {res['handoff_path']} ({'created' if res['handoff_created'] else 'kept'})")
    for label, action in res["rules"].items():
        print(f"  Rule:    {label} ({action})")
    return 0


def _cmd_capture(args: argparse.Namespace) -> int:
    tpath = Path(args.transcript) if args.transcript else None
    res = capture_handoff(
        project_dir=Path(args.project),
        transcript_path=tpath,
        provider=args.provider,
        target_model=args.to,
        reset_offset=args.full,
        copy=args.copy,
        summarize_with=args.summarize_with,
    )
    print(f"Captured {res['from_provider']} ({res['from_model']}) -> {res['to_model']}")
    print(f"  Transcript: {res['transcript_path']}")
    print(f"  Limit hit:  {res['hit_limit']} {res['limit_message']}".rstrip())
    print(f"  Handoff:    {res['handoff_path']}")
    print(f"  Prompt:     {res['prompt_path']}")
    if args.copy:
        print(f"  Clipboard:  {'copied' if res['copied'] else 'unavailable'}")
    print("\n--- NEXT PROMPT ---\n" + res["next_prompt"].rstrip())
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    tpath = Path(args.transcript) if args.transcript else None
    print(f"Watching project {Path(args.project).resolve()} every {args.interval}s (Ctrl+C to stop)...")
    try:
        res = watch_session(
            project_dir=Path(args.project),
            transcript_path=tpath,
            provider=args.provider,
            target_model=args.to,
            interval=args.interval,
            copy=not args.no_copy,
            summarize_with=args.summarize_with,
            launch_cmd=args.launch_cmd,
            max_polls=args.max_polls,
            auto_switch=args.auto_switch,
        )
    except KeyboardInterrupt:
        print("\nStopped watching.")
        return 0

    if res is None:
        print("No limit event detected within poll limit.")
        return 0
    print(f"\nLimit detected! Switched {res['from_model']} -> {res['to_model']}")
    print(f"Updated: {res['handoff_path']}")
    switch = res.get("switch")
    if switch:
        if switch["skipped"]:
            print(f"Not installed, skipped: {', '.join(switch['skipped'])}")
        if switch["launched"]:
            print(f"Opened {switch['launched']} and told it to resume.")
        else:
            print("No other agent could be opened. Paste the prompt below into one yourself.")
    if res["copied"]:
        print("Resume prompt copied to clipboard.")
    print("\n--- NEXT PROMPT ---\n" + res["next_prompt"].rstrip())
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    state = load_state(root)
    hdir = hub_dir_of(root)
    print(f"Project: {state.project_name} ({root})")
    print(f"Active model: {state.active_model or state.active_provider}")
    print(f"Model chain:  {' -> '.join(state.model_chain)}")
    print(f"Last updated: {state.last_updated or 'never'}")
    print(f"Handoff file: {hdir / HANDOFF_FILE_NAME} (exists={ (hdir / HANDOFF_FILE_NAME).is_file() })")
    discovered = discover_transcripts(root)
    print(f"Discovered transcripts: {len(discovered)}")
    for item in discovered[:5]:
        print(f"  - [{item['provider']}] {item['path']}")
    if state.handoff_history:
        last = state.handoff_history[-1]
        print(
            f"Last handoff: {last.get('from_model')} -> {last.get('to_model')} "
            f"({last.get('reason')}) at {last.get('at')}"
        )
    return 0


def _cmd_prompt(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    ppath = hub_dir_of(root) / NEXT_PROMPT_FILE_NAME
    if not ppath.is_file():
        print(f"No {NEXT_PROMPT_FILE_NAME} yet in {root}. Run `hub capture` first.", file=sys.stderr)
        return 1
    text = ppath.read_text(encoding="utf-8")
    if args.copy:
        ok = copy_to_clipboard(text)
        print(f"Clipboard: {'copied' if ok else 'unavailable'}", file=sys.stderr)
    print(text, end="")
    return 0


def _cmd_gui(args: argparse.Namespace) -> int:
    run_gui(
        project_dir=Path(args.project),
        host=args.host,
        port=args.port,
        open_browser=not args.no_open,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hub",
        description="Cross-model session handoff hub for Claude Code, Antigravity, and Codex.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize .hub/ and rolling-checkpoint agent rules.")
    p_init.add_argument("path", nargs="?", default=".", help="Project directory (default: .)")
    p_init.add_argument("--name", help="Project display name")
    p_init.add_argument("--chain", help="Comma-separated model chain (e.g. claude-code,antigravity-gemini,codex)")
    p_init.set_defaults(func=_cmd_init)

    p_cap = sub.add_parser("capture", help="Capture transcript state into .hub/HANDOFF.md and NEXT_PROMPT.txt.")
    p_cap.add_argument("--project", default=".", help="Project directory (default: .)")
    p_cap.add_argument("--transcript", help="Explicit path to transcript JSONL")
    p_cap.add_argument("--provider", default="auto", choices=["auto", "claude", "antigravity", "codex"])
    p_cap.add_argument("--to", help="Target next model/agent name")
    p_cap.add_argument("--full", action="store_true", help="Re-parse full transcript from line 0")
    p_cap.add_argument("--copy", action="store_true", help="Copy NEXT_PROMPT.txt to system clipboard")
    p_cap.add_argument(
        "--summarize-with",
        default="none",
        choices=["none", "auto", "gemini", "openai", "anthropic"],
        help="Optionally summarize tail via fallback LLM API (requires API key env var)",
    )
    p_cap.set_defaults(func=_cmd_capture)

    p_watch = sub.add_parser("watch", help="Watch a transcript and auto-capture on quota/rate limit.")
    p_watch.add_argument("--project", default=".", help="Project directory (default: .)")
    p_watch.add_argument("--transcript", help="Explicit path to transcript JSONL")
    p_watch.add_argument("--provider", default="auto", choices=["auto", "claude", "antigravity", "codex"])
    p_watch.add_argument("--to", help="Target next model/agent name")
    p_watch.add_argument("--interval", type=float, default=5.0, help="Polling interval in seconds")
    p_watch.add_argument("--no-copy", action="store_true", help="Do not copy prompt to clipboard")
    p_watch.add_argument(
        "--auto-switch",
        action="store_true",
        help="On a limit, open the next installed agent (Claude Code, Codex, Antigravity) to resume",
    )
    p_watch.add_argument("--launch-cmd", help="Optional CLI command to run in project dir upon handoff")
    p_watch.add_argument("--max-polls", type=int, help="Maximum poll iterations (mainly for testing)")
    p_watch.add_argument(
        "--summarize-with",
        default="none",
        choices=["none", "auto", "gemini", "openai", "anthropic"],
    )
    p_watch.set_defaults(func=_cmd_watch)

    p_stat = sub.add_parser("status", help="Show hub status and discovered transcripts.")
    p_stat.add_argument("project", nargs="?", default=".", help="Project directory (default: .)")
    p_stat.set_defaults(func=_cmd_status)

    p_prompt = sub.add_parser("prompt", help="Print (and optionally copy) the latest NEXT_PROMPT.txt.")
    p_prompt.add_argument("project", nargs="?", default=".", help="Project directory (default: .)")
    p_prompt.add_argument("--copy", action="store_true", help="Copy prompt to system clipboard")
    p_prompt.set_defaults(func=_cmd_prompt)

    p_gui = sub.add_parser("gui", help="Launch the local web dashboard GUI.")
    p_gui.add_argument("project", nargs="?", default=".", help="Project directory (default: .)")
    p_gui.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_gui.add_argument("--port", type=int, default=8765, help="Port (default: 8765, 0 for random)")
    p_gui.add_argument("--no-open", action="store_true", help="Do not auto-open browser tab")
    p_gui.set_defaults(func=_cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
