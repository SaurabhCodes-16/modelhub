"""Local HTTP server and background watcher controller for the modelhub GUI."""

from __future__ import annotations

import ipaddress
import json
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from modelhub.clipboard import copy_to_clipboard
from modelhub.gui_page import DASHBOARD_HTML
from modelhub.handoff import (
    HANDOFF_FILE_NAME,
    NEXT_PROMPT_FILE_NAME,
    capture_handoff,
    hub_dir_of,
    init_project,
    load_state,
    resolve_transcript,
)
from modelhub.parsers import discover_transcripts, parse_transcript


class WatcherController:
    """Manages a single background polling thread for the web GUI."""

    def __init__(self, home: Path | None = None) -> None:
        self._home = home
        self._lock = threading.Lock()
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._status: dict[str, Any] = {
            "running": False,
            "project_dir": "",
            "transcript_path": "",
            "last_trigger": "",
            "last_error": "",
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def stop(self) -> dict[str, Any]:
        with self._lock:
            ev = self._stop_event
            th = self._thread
            self._stop_event = None
            self._thread = None
            self._status["running"] = False
        if ev is not None:
            ev.set()
        if th is not None and th.is_alive():
            th.join(timeout=2.0)
        return self.status()

    def start(
        self,
        project_dir: Path,
        transcript_path: Path | None = None,
        target_model: str | None = None,
        summarize_with: str = "none",
        interval: float = 4.0,
    ) -> dict[str, Any]:
        self.stop()
        resolved_proj = project_dir.resolve()
        tpath = resolve_transcript(resolved_proj, transcript_path=transcript_path, home=self._home)
        state = load_state(resolved_proj)
        offset = int(state.transcript_offsets.get(str(tpath), 0))
        stop_ev = threading.Event()

        def _loop() -> None:
            while not stop_ev.is_set():
                try:
                    parsed = parse_transcript(tpath, start_line=offset)
                    if parsed.hit_limit:
                        res = capture_handoff(
                            project_dir=resolved_proj,
                            transcript_path=tpath,
                            target_model=target_model,
                            copy=True,
                            summarize_with=summarize_with,
                            home=self._home,
                        )
                        with self._lock:
                            self._status["running"] = False
                            self._status["last_trigger"] = (
                                f"{res['from_model']} -> {res['to_model']} ({res['limit_message']})"
                            )
                            self._status["last_error"] = ""
                        return
                except Exception as exc:  # noqa: BLE001
                    with self._lock:
                        self._status["running"] = False
                        self._status["last_error"] = str(exc)
                    return
                stop_ev.wait(max(0.5, interval))

        th = threading.Thread(target=_loop, daemon=True)
        with self._lock:
            self._stop_event = stop_ev
            self._thread = th
            self._status = {
                "running": True,
                "project_dir": str(resolved_proj),
                "transcript_path": str(tpath),
                "last_trigger": "",
                "last_error": "",
            }
        th.start()
        return self.status()


class HubServerContext:
    """Shared state passed to HTTP request handlers."""

    def __init__(self, default_project: Path, home: Path | None = None) -> None:
        self.default_project = default_project.resolve()
        self.home = home
        self.watcher = WatcherController(home=home)


def _peek_transcript_summary(item: dict[str, str]) -> dict[str, str | bool]:
    info: dict[str, str | bool] = dict(item)
    try:
        parsed = parse_transcript(Path(item["path"]), provider=item["provider"], start_line=0)
        info["model"] = parsed.model or parsed.provider
        info["title"] = parsed.title or Path(item["path"]).stem
        info["hit_limit"] = parsed.hit_limit
    except (OSError, ValueError):
        info["model"] = item.get("provider", "unknown")
        info["title"] = Path(item["path"]).stem
        info["hit_limit"] = False
    return info


def build_state_payload(ctx: HubServerContext, project_dir: Path) -> dict[str, Any]:
    root = project_dir.resolve()
    hdir = hub_dir_of(root)
    handoff_path = hdir / HANDOFF_FILE_NAME
    prompt_path = hdir / NEXT_PROMPT_FILE_NAME
    state = load_state(root)
    discovered = [_peek_transcript_summary(x) for x in discover_transcripts(root, home=ctx.home)[:8]]
    return {
        "project_dir": str(root),
        "hub_initialized": hdir.is_dir() and (hdir / "state.json").is_file(),
        "state": {
            "project_name": state.project_name,
            "active_provider": state.active_provider,
            "active_model": state.active_model,
            "model_chain": state.model_chain,
            "handoff_history": state.handoff_history,
            "last_updated": state.last_updated,
        },
        "handoff_md": handoff_path.read_text(encoding="utf-8") if handoff_path.is_file() else "",
        "next_prompt": prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else "",
        "discovered": discovered,
        "watcher": ctx.watcher.status(),
    }


def _is_allowed_host(host_header: str, bind_host: str) -> bool:
    """Reject unknown hostnames so a DNS-rebinding page cannot reach the server."""
    try:
        name = urlparse(f"//{host_header}").hostname or ""
    except ValueError:
        return False
    if name in {"127.0.0.1", "localhost", "::1", bind_host.lower()}:
        return bool(name)
    if bind_host in {"", "0.0.0.0", "::"}:
        # Listening on all interfaces: allow raw IP addresses, never domain names.
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return False
        return True
    return False


def _make_handler(ctx: HubServerContext, bind_host: str) -> type[BaseHTTPRequestHandler]:
    class HubRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            data = json.loads(body)
            return data if isinstance(data, dict) else {}

        def _reject_foreign_request(self) -> bool:
            """Send an error and return True if the request did not come from the dashboard."""
            host = self.headers.get("Host") or ""
            if not _is_allowed_host(host, bind_host):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Host not allowed"})
                return True
            origin = self.headers.get("Origin")
            if origin is not None and origin.lower() != f"http://{host}".lower():
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin request blocked"})
                return True
            return False

        def do_GET(self) -> None:  # noqa: N802
            if self._reject_foreign_request():
                return
            parsed = urlparse(self.path)
            if parsed.path == "/":
                raw = DASHBOARD_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if parsed.path == "/api/state":
                qs = parse_qs(parsed.query)
                proj_str = (qs.get("project") or [""])[0].strip()
                proj = Path(proj_str).expanduser() if proj_str else ctx.default_project
                self._send_json(HTTPStatus.OK, build_state_payload(ctx, proj))
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {parsed.path}"})

        def do_POST(self) -> None:  # noqa: N802
            if self._reject_foreign_request():
                return
            # Other sites cannot send this content type without a CORS preflight.
            if self.headers.get_content_type() != "application/json":
                self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Content-Type must be application/json"})
                return
            parsed = urlparse(self.path)
            try:
                body = self._read_json()
                if parsed.path == "/api/init":
                    proj = Path(str(body.get("project_dir") or ctx.default_project)).expanduser()
                    chain = body.get("model_chain")
                    res = init_project(
                        proj,
                        project_name=body.get("project_name"),
                        model_chain=chain if isinstance(chain, list) else None,
                    )
                    self._send_json(HTTPStatus.OK, res)
                    return

                if parsed.path == "/api/capture":
                    proj = Path(str(body.get("project_dir") or ctx.default_project)).expanduser()
                    tstr = body.get("transcript_path")
                    tpath = Path(str(tstr)).expanduser() if tstr else None
                    res = capture_handoff(
                        project_dir=proj,
                        transcript_path=tpath,
                        provider=str(body.get("provider") or "auto"),
                        target_model=body.get("target_model"),
                        reset_offset=bool(body.get("full")),
                        copy=bool(body.get("copy", True)),
                        summarize_with=str(body.get("summarize_with") or "none"),
                        home=ctx.home,
                    )
                    self._send_json(HTTPStatus.OK, res)
                    return

                if parsed.path == "/api/handoff":
                    proj = Path(str(body.get("project_dir") or ctx.default_project)).expanduser().resolve()
                    hdir = hub_dir_of(proj)
                    if not hdir.is_dir():
                        init_project(proj)
                    content = str(body.get("content") or "")
                    (hdir / HANDOFF_FILE_NAME).write_text(content, encoding="utf-8")
                    self._send_json(HTTPStatus.OK, {"saved": True})
                    return

                if parsed.path == "/api/copy":
                    ok = copy_to_clipboard(str(body.get("text") or ""))
                    self._send_json(HTTPStatus.OK, {"copied": ok})
                    return

                if parsed.path == "/api/watch/start":
                    proj = Path(str(body.get("project_dir") or ctx.default_project)).expanduser()
                    tstr = body.get("transcript_path")
                    tpath = Path(str(tstr)).expanduser() if tstr else None
                    status = ctx.watcher.start(
                        project_dir=proj,
                        transcript_path=tpath,
                        target_model=body.get("target_model"),
                        summarize_with=str(body.get("summarize_with") or "none"),
                        interval=float(body.get("interval") or 4.0),
                    )
                    self._send_json(HTTPStatus.OK, {"watcher": status})
                    return

                if parsed.path == "/api/watch/stop":
                    status = ctx.watcher.stop()
                    self._send_json(HTTPStatus.OK, {"watcher": status})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {parsed.path}"})
            except Exception as exc:  # noqa: BLE001
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return HubRequestHandler


def create_server(
    project_dir: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    home: Path | None = None,
) -> tuple[ThreadingHTTPServer, HubServerContext]:
    """Create the local HTTP server bound to host:port."""
    ctx = HubServerContext(default_project=project_dir, home=home)
    server = ThreadingHTTPServer((host, port), _make_handler(ctx, host))
    return server, ctx


def run_gui(
    project_dir: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    """Run the local web dashboard until Ctrl+C."""
    server, ctx = create_server(project_dir=project_dir, host=host, port=port)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"modelhub GUI running at {url} (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down modelhub GUI...")
    finally:
        ctx.watcher.stop()
        server.server_close()
