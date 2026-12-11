"""Unit and end-to-end tests for modelhub."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from modelhub.cli import main as cli_main
from modelhub.gui import create_server
from modelhub.handoff import capture_handoff, init_project, load_state, watch_session
from modelhub.parsers import detect_provider, discover_transcripts, parse_transcript
from modelhub.templates import END_MARKER, START_MARKER, build_agent_rule_block, upsert_marked_block


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


class ModelHubTests(unittest.TestCase):
    def test_claude_transcript_parsing_and_limit_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / "sess.jsonl"
            _write_jsonl(
                tpath,
                [
                    {"type": "api-request-route", "sessionId": "s-1"},
                    {
                        "type": "user",
                        "timestamp": "2026-12-11T04:00:00Z",
                        "cwd": "C:\\proj",
                        "sessionId": "s-1",
                        "message": {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "<system-reminder>ignore</system-reminder>"},
                                {"type": "text", "text": "Run extra_data_cv.py on Open Pool"},
                            ],
                        },
                    },
                    {
                        "type": "file-history-snapshot",
                        "snapshot": {"trackedFileBackups": {"extra_data_cv.py": {}, "sibling_cv.py": {}}},
                    },
                    {
                        "type": "assistant",
                        "timestamp": "2026-12-11T05:00:00Z",
                        "message": {
                            "id": "msg_1",
                            "model": "claude-sonnet-5-5",
                            "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000, "output_tokens": 50},
                            "content": [
                                {"type": "text", "text": "extra 4800/model, weight 0.1: 0.4949"},
                                {"type": "tool_use", "name": "Bash", "input": {"command": "python extra_data_cv.py"}},
                            ],
                        },
                    },
                    {
                        "type": "assistant",
                        "timestamp": "2026-12-11T05:00:01Z",
                        "message": {
                            "id": "msg_1",  # duplicate message id block should not double-count tokens
                            "model": "claude-sonnet-5-5",
                            "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000, "output_tokens": 50},
                            "content": [
                                {"type": "tool_use", "name": "Read", "input": {"file_path": "extra_data_results_big.txt"}},
                                {"type": "tool_use", "name": "Write", "input": {"file_path": "new_script.py"}},
                            ],
                        },
                    },
                    {
                        "type": "assistant",
                        "timestamp": "2026-12-11T06:55:13Z",
                        "apiError": "usage_limit_reached",
                        "apiErrorStatus": 429,
                        "apiErrorType": "rate_limit_error",
                        "apiErrorParams": {"plan_limit_line": "You've hit your 5-hour limit · resets 1:20pm"},
                        "message": {
                            "id": "msg_err",
                            "model": "<synthetic>",
                            "content": [{"type": "text", "text": "You've hit your 5-hour limit · resets 1:20pm"}],
                        },
                    },
                ],
            )
            self.assertEqual(detect_provider(tpath), "claude")
            parsed = parse_transcript(tpath)
            self.assertEqual(parsed.provider, "claude")
            self.assertEqual(parsed.model, "claude-sonnet-5-5")
            self.assertTrue(parsed.hit_limit)
            self.assertIn("5-hour limit", parsed.limit_message)
            self.assertEqual(parsed.total_input_tokens, 1010)
            self.assertEqual(parsed.total_output_tokens, 50)
            self.assertIn("extra_data_cv.py", parsed.files_touched)
            self.assertIn("new_script.py", parsed.files_touched)
            self.assertNotIn("extra_data_results_big.txt", parsed.files_touched)
            self.assertEqual([m.role for m in parsed.messages], ["user", "assistant", "assistant", "error"])
            self.assertEqual(parsed.messages[0].text, "Run extra_data_cv.py on Open Pool")

    def test_antigravity_transcript_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
            _write_jsonl(
                tpath,
                [
                    {
                        "step_index": 0,
                        "source": "USER_EXPLICIT",
                        "type": "USER_INPUT",
                        "status": "DONE",
                        "created_at": "2026-12-11T07:00:00Z",
                        "content": "<USER_REQUEST>\nBuild modelhub CLI\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n...\n</ADDITIONAL_METADATA>",
                    },
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "created_at": "2026-12-11T07:00:10Z",
                        "model": "gemini-4-hydrogen-high",
                        "input_tokens": 500,
                        "cache_read_tokens": 1200,
                        "output_tokens": 200,
                        "content": (
                            "Created modelhub/cli.py and all tests passed. "
                            + ("Discussion note: " * 20)
                            + "Even if text mentions you've hit your 5-hour limit in prose, status=DONE is not a limit."
                        ),
                        "tool_calls": [{"name": "write_file", "args": {"Path": '"C:\\\\proj\\\\modelhub\\\\cli.py"'}}],
                    },
                ],
            )
            self.assertEqual(detect_provider(tpath), "antigravity")
            parsed = parse_transcript(tpath)
            self.assertEqual(parsed.provider, "antigravity")
            self.assertFalse(parsed.hit_limit)
            self.assertEqual(parsed.session_id, "conv-1")
            self.assertEqual(parsed.total_input_tokens, 1700)
            self.assertEqual(parsed.total_output_tokens, 200)
            self.assertEqual(parsed.messages[0].text, "Build modelhub CLI")
            self.assertEqual(parsed.files_touched, ["C:\\proj\\modelhub\\cli.py"])

    def test_mentioning_a_limit_is_not_hitting_one(self) -> None:
        prose = "The parser looks for rate_limit_error, usage_limit_reached or quota exceeded."
        with tempfile.TemporaryDirectory() as tmp:
            claude = Path(tmp) / "claude.jsonl"
            _write_jsonl(
                claude,
                [{"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": prose}]}}],
            )
            self.assertFalse(parse_transcript(claude, provider="claude").hit_limit)

            for status in ("DONE", "CANCELED", "RUNNING"):
                ag = Path(tmp) / f"{status}.jsonl"
                _write_jsonl(ag, [{"type": "PLANNER_RESPONSE", "status": status, "content": prose}])
                self.assertFalse(parse_transcript(ag, provider="antigravity").hit_limit, status)

    def test_real_limit_errors_are_still_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            claude = Path(tmp) / "claude.jsonl"
            _write_jsonl(
                claude,
                [
                    {
                        "type": "assistant",
                        "isApiErrorMessage": True,
                        "message": {"id": "m1", "content": [{"type": "text", "text": "Quota exceeded"}]},
                    }
                ],
            )
            self.assertTrue(parse_transcript(claude, provider="claude").hit_limit)

            cases = [("ERROR", "429 Too Many Requests"), ("FAILED", "quota exceeded"), ("RATE_LIMITED", "")]
            for status, text in cases:
                ag = Path(tmp) / f"{status}.jsonl"
                _write_jsonl(ag, [{"type": "PLANNER_RESPONSE", "status": status, "content": text}])
                parsed = parse_transcript(ag, provider="antigravity")
                self.assertTrue(parsed.hit_limit, status)
                self.assertTrue(parsed.limit_message, status)

    def test_handoff_shows_latest_request_next_to_goal(self) -> None:
        from modelhub.models import NormalizedMessage, ParsedTranscript
        from modelhub.summarizer import build_handoff_summary, render_handoff_markdown

        def _parsed(*texts: str) -> ParsedTranscript:
            msgs = [NormalizedMessage(role="user", text=x) for x in texts]
            return ParsedTranscript(provider="claude", path="x", title="Build parser", messages=msgs)

        with tempfile.TemporaryDirectory() as tmp:
            handoff = Path(tmp) / "HANDOFF.md"
            first = build_handoff_summary(
                _parsed("Build the parser", "Now fix the GUI instead", "yeah go ahead"),
                "p", Path(tmp), "next", existing_handoff_path=handoff,
            )
            self.assertEqual(first.goal, "Build parser")
            self.assertEqual(first.latest_request, "Now fix the GUI instead")
            handoff.write_text(render_handoff_markdown(first), encoding="utf-8")

            # A later capture with only an approval keeps both lines.
            second = build_handoff_summary(
                _parsed("ok"), "p", Path(tmp), "next", existing_handoff_path=handoff
            )
            self.assertEqual(second.goal, "Build parser")
            self.assertEqual(second.latest_request, "Now fix the GUI instead")

    def test_codex_transcript_parsing_and_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            project = home / "proj"
            project.mkdir()
            folder = home / ".codex" / "sessions" / "2026" / "12" / "11"
            folder.mkdir(parents=True)
            rollout = folder / "rollout-a.jsonl"

            def _item(item: dict) -> dict:
                return {"type": "event_msg", "payload": {"type": "item_completed", "item": item}}

            meta = {"type": "session_meta", "payload": {"id": "c1", "cwd": str(project)}}
            _write_jsonl(rollout, [
                meta,
                {"type": "turn_context", "payload": {"model": "gpt-test"}},
                _item({"type": "UserMessage", "content": [{"type": "text", "text": "Fix the bug"}]}),
                {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec"}},
                _item({"type": "FileChange", "changes": {"app.py": {}}}),
                _item({"type": "AgentMessage", "content": [{"type": "Text", "text": "Fixed it"}]}),
                {"type": "event_msg", "payload": {
                    "type": "error", "message": "You've hit your usage limit.",
                    "codex_error_info": "usage_limit_exceeded"}},
            ])
            _write_jsonl(folder / "rollout-b.jsonl", [
                {"type": "session_meta", "payload": {
                    "id": "c2", "cwd": str(project), "source": {"subagent": {"other": "guardian"}}}},
            ])
            _write_jsonl(home / ".codex" / "session_index.jsonl", [{"id": "c1", "thread_name": "Bug fix"}])

            self.assertEqual(detect_provider(rollout), "codex")
            parsed = parse_transcript(rollout)
            self.assertEqual(
                (parsed.title, parsed.model, parsed.files_touched), ("Bug fix", "gpt-test", ["app.py"])
            )
            self.assertEqual([m.role for m in parsed.messages], ["user", "assistant", "error"])
            self.assertEqual(parsed.messages[1].tool_calls, ["exec"])
            self.assertTrue(parsed.hit_limit)

            found = discover_transcripts(project, home=home)
            self.assertEqual([(x["provider"], Path(x["path"]).name) for x in found], [("codex", "rollout-a.jsonl")])

    def test_auto_switch_skips_limited_and_missing_agents(self) -> None:
        from modelhub import launcher

        chain = ["claude-code", "antigravity-gemini", "codex"]
        installed = {"claude": "claude.exe", "codex": "codex.exe"}
        with mock.patch.object(launcher, "find_tool", installed.get), \
                mock.patch.object(launcher.subprocess, "Popen") as popen, \
                mock.patch.object(launcher.subprocess, "run"):
            res = launcher.switch_to_next_agent(Path("."), "antigravity-gemini", chain, "claude")
            self.assertEqual(res, {"launched": "codex", "skipped": ["antigravity-gemini"]})

            # The agent that hit the limit is never reopened, even if it is the only one.
            installed.pop("codex")
            popen.reset_mock()
            res = launcher.switch_to_next_agent(Path("."), "antigravity-gemini", chain, "claude")
            self.assertIsNone(res["launched"])
            popen.assert_not_called()

    def test_capture_keeps_hand_written_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            project.mkdir()
            init_project(project)
            handoff = project / ".hub" / "HANDOFF.md"
            notes = "# My notes\n\n## Current Goal\n- Ship v1\n\n## Gotchas\n- Never delete state.json"
            handoff.write_text(notes, encoding="utf-8")
            transcript = Path(tmp) / "s.jsonl"
            _write_jsonl(transcript, [
                {"type": "user", "sessionId": "s", "message": {"content": "Add dark mode"}},
            ])

            for _ in range(2):
                capture_handoff(project, transcript_path=transcript, reset_offset=True)
            text = handoff.read_text(encoding="utf-8")
            self.assertTrue(text.startswith(notes))
            self.assertEqual(text.count("<!-- hub:auto:start"), 1)
            self.assertIn("Latest request: Add dark mode", text)
            self.assertTrue((project / ".hub" / "HANDOFF.prev.md").is_file())

    def test_upsert_marked_block_preserves_existing_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            claude_md = Path(tmp) / "CLAUDE.md"
            claude_md.write_text("# My Repo Rules\n\nAlways run pytest.\n", encoding="utf-8")
            block1 = build_agent_rule_block("demo")
            self.assertEqual(upsert_marked_block(claude_md, block1), "appended")
            text1 = claude_md.read_text(encoding="utf-8")
            self.assertIn("Always run pytest.", text1)
            self.assertIn(START_MARKER, text1)
            self.assertIn(END_MARKER, text1)

            block2 = build_agent_rule_block("demo-v2")
            self.assertEqual(upsert_marked_block(claude_md, block2), "updated")
            text2 = claude_md.read_text(encoding="utf-8")
            self.assertIn("Always run pytest.", text2)
            self.assertIn("demo-v2", text2)
            self.assertEqual(text2.count(START_MARKER), 1)

    def test_end_to_end_init_capture_watch_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            proj = root / "my_ml_project"
            proj.mkdir()

            # Place a Claude transcript under fake_home/.claude/projects/...
            tpath = fake_home / ".claude" / "projects" / "my_ml_project" / "abc.jsonl"
            _write_jsonl(
                tpath,
                [
                    {
                        "type": "custom-title",
                        "customTitle": "NTL Experiment",
                        "sessionId": "abc",
                    },
                    {
                        "type": "user",
                        "cwd": str(proj),
                        "sessionId": "abc",
                        "message": {"role": "user", "content": "Test 4800/model extra data"},
                    },
                    {
                        "type": "assistant",
                        "apiError": "usage_limit_reached",
                        "apiErrorStatus": 429,
                        "apiErrorParams": {"plan_limit_line": "You've hit your 5-hour limit"},
                        "message": {
                            "id": "m2",
                            "model": "claude-sonnet-5-5",
                            "content": [{"type": "text", "text": "You've hit your 5-hour limit"}],
                        },
                    },
                ],
            )

            discovered = discover_transcripts(proj, home=fake_home)
            self.assertEqual(len(discovered), 1)
            self.assertEqual(discovered[0]["provider"], "claude")

            init_res = init_project(proj, project_name="NTL")
            self.assertTrue(init_res["handoff_created"])
            self.assertTrue((proj / "CLAUDE.md").is_file())
            self.assertTrue((proj / "AGENTS.md").is_file())
            self.assertTrue((proj / ".agent" / "rules" / "modelhub.md").is_file())

            cap = capture_handoff(proj, copy=False, home=fake_home)
            self.assertTrue(cap["hit_limit"])
            self.assertEqual(cap["to_model"], "antigravity-gemini")
            handoff_text = (proj / ".hub" / "HANDOFF.md").read_text(encoding="utf-8")
            self.assertIn("NTL Experiment", handoff_text)
            self.assertIn("5-hour limit", handoff_text)

            state = load_state(proj)
            self.assertEqual(state.transcript_offsets[str(tpath.resolve())], 3)

            # Append new limit line and verify watch_session triggers immediately on max_polls=1
            with tpath.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "type": "assistant",
                            "apiError": "usage_limit_reached",
                            "apiErrorStatus": 429,
                            "message": {
                                "id": "m3",
                                "model": "claude-opus-5-5",
                                "content": [{"type": "text", "text": "You've hit your 5-hour limit"}],
                            },
                        }
                    )
                    + "\n"
                )
            watched = watch_session(proj, transcript_path=tpath, copy=False, max_polls=1, home=fake_home)
            self.assertIsNotNone(watched)
            self.assertTrue(watched["hit_limit"])

            # Verify CLI commands run cleanly
            self.assertEqual(cli_main(["status", str(proj)]), 0)
            self.assertEqual(cli_main(["prompt", str(proj)]), 0)

    def test_gui_server_endpoints_and_watcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            proj = root / "gui_proj"
            proj.mkdir()
            tpath = fake_home / ".claude" / "projects" / "gui_proj" / "sess.jsonl"
            _write_jsonl(
                tpath,
                [
                    {"type": "custom-title", "customTitle": "GUI Session", "sessionId": "g1"},
                    {"type": "user", "cwd": str(proj), "sessionId": "g1", "message": {"role": "user", "content": "Train YOLO"}},
                ],
            )

            server, ctx = create_server(proj, host="127.0.0.1", port=0, home=fake_home)
            port = server.server_address[1]
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()

            def _req(path: str, method: str = "GET", payload: dict | None = None) -> tuple[int, str]:
                data = json.dumps(payload).encode("utf-8") if payload is not None else None
                headers = {"Content-Type": "application/json"} if data is not None else {}
                req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status, resp.read().decode("utf-8")

            try:
                st_code, html = _req("/")
                self.assertEqual(st_code, 200)
                self.assertIn("modelhub", html)

                _, init_raw = _req("/api/init", "POST", {"project_dir": str(proj), "model_chain": ["claude-code", "gemini"]})
                self.assertIn("handoff_path", json.loads(init_raw))

                _, cap_raw = _req("/api/capture", "POST", {"project_dir": str(proj), "copy": False})
                cap = json.loads(cap_raw)
                self.assertEqual(cap["to_model"], "gemini")

                _, save_raw = _req("/api/handoff", "POST", {"project_dir": str(proj), "content": "# Custom Handoff\n"})
                self.assertTrue(json.loads(save_raw)["saved"])

                _, watch_raw = _req("/api/watch/start", "POST", {"project_dir": str(proj), "interval": 0.5})
                self.assertTrue(json.loads(watch_raw)["watcher"]["running"])

                with tpath.open("a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps(
                            {
                                "type": "assistant",
                                "apiError": "usage_limit_reached",
                                "apiErrorStatus": 429,
                                "apiErrorParams": {"plan_limit_line": "Hit limit"},
                                "message": {"id": "m_lim", "model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "Hit limit"}]},
                            }
                        )
                        + "\n"
                    )

                triggered = False
                for _ in range(20):
                    _, s_raw = _req("/api/state")
                    st_data = json.loads(s_raw)
                    if st_data["watcher"]["last_trigger"]:
                        triggered = True
                        break
                    time.sleep(0.2)
                self.assertTrue(triggered)
            finally:
                ctx.watcher.stop()
                server.shutdown()
                server.server_close()
                th.join(timeout=2)


    def test_gui_rejects_requests_from_other_websites(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            proj.mkdir()
            server, ctx = create_server(proj, host="127.0.0.1", port=0, home=Path(tmp) / "home")
            port = server.server_address[1]
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()
            own = f"http://127.0.0.1:{port}"
            body = json.dumps({"project_dir": str(proj), "content": "injected"}).encode("utf-8")
            json_type = {"Content-Type": "application/json"}

            def _status(path: str, headers: dict, data: bytes | None = None) -> int:
                req = urllib.request.Request(own + path, data=data, headers=headers)
                try:
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        return resp.status
                except urllib.error.HTTPError as err:
                    err.close()
                    return err.code

            try:
                # Cross-site POST, including the "simple request" that skips CORS preflight.
                self.assertEqual(_status("/api/handoff", {**json_type, "Origin": "https://evil.example"}, body), 403)
                self.assertEqual(_status("/api/handoff", {**json_type, "Origin": "null"}, body), 403)
                self.assertEqual(_status("/api/handoff", {"Content-Type": "text/plain"}, body), 415)
                # DNS rebinding: attacker domain resolving to 127.0.0.1.
                self.assertEqual(_status("/api/state", {"Host": f"evil.example:{port}"}), 403)
                self.assertEqual(_status("/api/handoff", {**json_type, "Host": f"evil.example:{port}"}, body), 403)
                self.assertFalse((proj / ".hub").exists())

                # The dashboard itself still works.
                self.assertEqual(_status("/api/state", {"Host": f"localhost:{port}"}), 200)
                self.assertEqual(_status("/api/handoff", {**json_type, "Origin": own}, body), 200)
            finally:
                server.shutdown()
                server.server_close()
                th.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
