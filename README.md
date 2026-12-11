# modelhub

When your AI coding agent hits its usage limit, modelhub saves the context and hands the task to the next one.

Works with Claude Code, Codex, and Antigravity.

## How it works

1. Agents keep a shared note, `.hub/HANDOFF.md`, up to date as they work.
2. `hub watch` reads the session log and detects a usage limit.
3. It adds a summary to the note without overwriting what is already there.
4. With `--auto-switch`, it opens the next installed agent and tells it to continue.

## Install

Requires Python 3.10 or later. No required dependencies.

```
pip install -e .
```

## Usage

Run inside your project folder:

```
hub init
hub watch --auto-switch
```

Add `--to codex` to choose which agent takes over.

| Command | What it does |
|---|---|
| `hub init` | Set up `.hub/` and add handoff rules for agents |
| `hub watch` | Wait for a usage limit, then hand off |
| `hub capture` | Hand off now |
| `hub status` | Show the current state and detected sessions |
| `hub prompt` | Print the resume prompt |
| `hub gui` | Open the local web dashboard |

## Notes

- Auto-switch needs the agent's command-line tool: `claude`, `codex`, or `antigravity-ide`.
- Compressed Codex logs (`.jsonl.zst`) need `pip install zstandard`.
- `--summarize-with auto` sends recent session text to Gemini, OpenAI, or Anthropic using your API key. It is off by default.
- Tested on Windows.

## Tests

```
python -m unittest discover -s tests
```
