"""Data structures for normalized transcripts, hub state, and handoff reports."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class NormalizedMessage:
    """Single user, assistant, or system-limit event extracted from a transcript."""

    role: str  # "user" | "assistant" | "error"
    text: str
    timestamp: str = ""
    model: str = ""
    tool_calls: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    is_limit_error: bool = False
    line_index: int = 0


@dataclass
class ParsedTranscript:
    """Structured view of a single agent session transcript."""

    provider: str  # "claude" | "antigravity" | "unknown"
    path: str
    session_id: str = ""
    title: str = ""
    cwd: str = ""
    model: str = ""
    total_lines: int = 0
    new_lines_processed: int = 0
    hit_limit: bool = False
    limit_message: str = ""
    last_error: str = ""
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    files_touched: list[str] = field(default_factory=list)
    messages: list[NormalizedMessage] = field(default_factory=list)


@dataclass
class HandoffSummary:
    """Structured summary rendered into HANDOFF.md and NEXT_PROMPT.txt."""

    project_name: str
    project_dir: str
    source_provider: str
    source_model: str
    target_model: str
    reason: str
    goal: str
    completed: list[str] = field(default_factory=list)
    key_metrics: list[str] = field(default_factory=list)
    files_touched: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    recent_exchanges: list[str] = field(default_factory=list)
    git_status: str = ""
    llm_summary: str = ""
    latest_request: str = ""
    generated_at: str = ""


@dataclass
class HubState:
    """Persistent state stored at .hub/state.json."""

    project_name: str
    active_provider: str = "claude"
    active_model: str = ""
    model_chain: list[str] = field(
        default_factory=lambda: ["claude-code", "antigravity-gemini", "codex"]
    )
    transcript_offsets: dict[str, int] = field(default_factory=dict)
    handoff_history: list[dict[str, Any]] = field(default_factory=list)
    last_updated: str = ""
