"""Lightweight stdlib HTTP server for Wool Radar v2 (live SQLite mode + static build)."""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import wool_collect
import wool_store
from wool_ui import render_workbench_html, write_static_index


MARK_ROUTE = re.compile(r"^/api/items/(\d+)/mark$")
REFRESH_COOLDOWN_SECONDS = 60.0


class _AppState:
    def __init__(self, data_dir: Path, sources_path: Path, workers: int = 6):
        self.data_dir = data_dir.expanduser().resolve()
        self.db_path = self.data_dir / "wool.db"
        self.reports_dir = self.data_dir / "reports"
        self.site_dir = self.data_dir / "site"
        self.sources_path = sources_path.expanduser().resolve()
        self.workers = max(1, workers)
        self.refresh_lock = threading.Lock()
        self.last_refresh_mono = 0.0
        wool_store.init_db(self.db_path)


def _split_block_words(raw: str) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in re.split(r"[,，\n]+", raw) if part.strip()]


def _clamp_int(raw: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def make_handler(app: _AppState):
    live_html_bytes = render_workbench_html(static_mode=False).encode("utf-8")

    class WoolHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:
            # Keep server.log concise and free of noisy query strings.
            return

        def _send_bytes(
            self,
            status_code: int,
            body: bytes,
            content_type: str,
            cache_control: str = "no-store",
        ) -> None:
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_json(self, status_code: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status_code, body, "application/json; charset=utf-8")

        def _read_json_body(self, max_bytes: int = 8192) -> dict:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                raise ValueError("Invalid Content-Length")
            if length < 0 or length > max_bytes:
                raise ValueError("Request body size out of range")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            return data

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            path = parsed.path

            if path in {"/", "/index.html"}:
                self._send_bytes(200, live_html_bytes, "text/html; charset=utf-8")
                return

            if path == "/data.json":
                data_file = app.site_dir / "data.json"
                if not data_file.is_file():
                    self._send_json(404, {"error": "data.json not found"})
                    return
                self._send_bytes(200, data_file.read_bytes(), "application/json; charset=utf-8")
                return

            if path == "/api/digest":
                digest_file = app.reports_dir / "latest.md"
                if not digest_file.is_file():
                    self._send_json(404, {"error": "digest not found"})
                    return
                self._send_bytes(200, digest_file.read_bytes(), "text/markdown; charset=utf-8")
                return

            if path == "/api/health":
                snap = wool_store.query_items(app.db_path, status="all", limit=0)
                sources = snap["sources"]
                ok_sources = sum(1 for s in sources if s.get("status") == "ok")
                last_run = max((s.get("last_run_utc") or "" for s in sources), default="")
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "total_sources": len(sources),
                        "ok_sources": ok_sources,
                        "last_run_utc": last_run,
                        "item_count": snap["counts"]["all"],
                    },
                )
                return

            if path == "/api/items":
                qs = parse_qs(parsed.query, keep_blank_values=False)
                channel = (qs.get("channel") or ["all"])[0]
                kind = (qs.get("kind") or ["all"])[0]
                status = (qs.get("status") or ["all"])[0]
                q = (qs.get("q") or [""])[0][:120]
                block_words = _split_block_words((qs.get("block") or [""])[0])
                only_new = (qs.get("only_new") or [""])[0].casefold() in {"1", "true"}
                has_code = (qs.get("has_code") or [""])[0].casefold() in {"1", "true"}
                watch_words = _split_block_words((qs.get("watch") or [""])[0])
                limit = _clamp_int((qs.get("limit") or ["200"])[0], 200, 1, 400)
                offset = _clamp_int((qs.get("offset") or ["0"])[0], 0, 0, 10000)

                if status not in {"all", *wool_store.STATUSES}:
                    self._send_json(400, {"error": "invalid status filter"})
                    return

                result = wool_store.query_items(
                    app.db_path,
                    channel=channel,
                    kind=kind,
                    status=status,
                    q=q,
                    block_words=block_words,
                    only_new=only_new,
                    has_code=has_code,
                    watch_words=watch_words,
                    limit=limit,
                    offset=offset,
                )
                self._send_json(200, result)
                return

            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            path = urlsplit(self.path).path

            match = MARK_ROUTE.match(path)
            if match:
                item_id = int(match.group(1))
                try:
                    body = self._read_json_body()
                    new_status = str(body.get("status") or "")
                    updated = wool_store.set_item_status(app.db_path, item_id, new_status)
                except ValueError as err:
                    self._send_json(400, {"error": str(err)})
                    return
                if not updated:
                    self._send_json(404, {"error": "item not found"})
                    return
                self._send_json(200, {"ok": True, "id": item_id, "status": new_status})
                return

            if path == "/api/refresh":
                if not app.refresh_lock.acquire(blocking=False):
                    self._send_json(429, {"ok": False, "message": "正在抓取中，请稍后再试"})
                    return
                try:
                    now_mono = time.monotonic()
                    elapsed = now_mono - app.last_refresh_mono
                    if app.last_refresh_mono > 0 and elapsed < REFRESH_COOLDOWN_SECONDS:
                        wait_sec = int(REFRESH_COOLDOWN_SECONDS - elapsed) + 1
                        self._send_json(
                            429,
                            {"ok": False, "message": f"刚刷新过，请 {wait_sec} 秒后再试"},
                        )
                        return

                    app.last_refresh_mono = now_mono
                    snapshot = wool_collect.collect_all(
                        app.sources_path,
                        app.db_path,
                        app.reports_dir,
                        app.site_dir,
                        max_workers=app.workers,
                        translate_limit=80,
                    )
                    write_static_index(app.site_dir)
                    self._send_json(200, {"ok": True, **snapshot["summary"]})
                except Exception as err:
                    self._send_json(500, {"ok": False, "message": f"刷新失败：{type(err).__name__}"})
                finally:
                    app.refresh_lock.release()
                return

            self._send_json(404, {"error": "not found"})

    return WoolHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Wool Radar v2 HTTP server & static builder.")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--data-dir", type=Path, default=Path.home() / "radar")
    parser.add_argument(
        "--sources",
        type=Path,
        default=Path(__file__).resolve().parent / "sources.json",
    )
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument(
        "--build-static",
        action="store_true",
        help="Write static-mode site/index.html and exit.",
    )
    args = parser.parse_args(argv)

    site_dir = args.data_dir.expanduser().resolve() / "site"
    if args.build_static:
        out = write_static_index(site_dir)
        print(f"static index written: {out}")
        return 0

    app = _AppState(args.data_dir, args.sources, workers=args.workers)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(app))
    print(f"Wool Radar v2 listening on http://{args.host}:{args.port} (data: {app.data_dir})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
