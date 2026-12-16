"""Lightweight HTTP server & REST API powering the OptiBot Mini-Clone Chat Widget."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict, deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from src.config import Settings
from src.vector_store import GeminiVectorStoreSync

logger = logging.getLogger(__name__)
STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"


class ChatBackend(Protocol):
    """Protocol implemented by chat backends (and mocks in unit tests)."""

    def get_store_info(self) -> dict[str, str]: ...

    def chat(self, message: str, history: list[dict[str, str]] | None = None) -> str: ...


class SlidingWindowRateLimiter:
    """Thread-safe per-IP sliding-window rate limiter protecting free-tier API quota."""

    def __init__(self, max_requests: int = 15, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, client_key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits[client_key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True


class LiveVectorStoreChatBackend:
    """Lazily resolves & caches the Gemini Vector Store name and serves multi-turn chats."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings
        self._syncer: GeminiVectorStoreSync | None = None
        self._store_name: str = ""
        self._store_display_name: str = ""
        self._lock = threading.Lock()

    def _ensure_initialized(self) -> GeminiVectorStoreSync:
        with self._lock:
            if self._syncer is None:
                cfg = self._settings or Settings.from_env()
                if not cfg.api_key:
                    raise RuntimeError(
                        "Missing GEMINI_API_KEY or API_KEY environment variable."
                    )
                syncer = GeminiVectorStoreSync(
                    api_key=cfg.api_key,
                    store_name=cfg.vector_store_name,
                    store_display_name=cfg.store_display_name,
                    max_tokens_per_chunk=cfg.max_tokens_per_chunk,
                    max_overlap_tokens=cfg.max_overlap_tokens,
                )
                store = syncer.get_or_create_store()
                self._store_name = store.name or ""
                self._store_display_name = store.display_name or syncer.store_display_name
                self._syncer = syncer
            return self._syncer

    def get_store_info(self) -> dict[str, str]:
        self._ensure_initialized()
        return {
            "status": "ok",
            "store_name": self._store_name,
            "store_display_name": self._store_display_name,
        }

    def chat(self, message: str, history: list[dict[str, str]] | None = None) -> str:
        syncer = self._ensure_initialized()
        return syncer.ask_assistant(
            message,
            store_name=self._store_name,
            history=history,
        )


def _resolve_route(raw_path: str) -> str:
    """Normalize direct paths (`/`, `/api/chat`) and Vercel rewrite query (`?route=chat`)."""
    parsed = urlparse(raw_path)
    route_param = (parse_qs(parsed.query).get("route") or [""])[0].strip().lower()
    if route_param == "home":
        return "/"
    if route_param in ("status", "chat"):
        return f"/api/{route_param}"
    return parsed.path.rstrip("/") or "/"


def make_handler(
    backend: ChatBackend,
    rate_limiter: SlidingWindowRateLimiter | None = None,
) -> type[BaseHTTPRequestHandler]:
    """Create an HTTP request handler bound to the given chat backend and rate limiter."""
    limiter = rate_limiter or SlidingWindowRateLimiter(max_requests=15, window_seconds=60.0)

    class OptiBotRequestHandler(BaseHTTPRequestHandler):
        def _client_ip(self) -> str:
            forwarded = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            if forwarded:
                return forwarded
            return self.client_address[0] if self.client_address else "unknown"

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            route = _resolve_route(self.path)
            if route in ("/", "/index.html"):
                html_bytes = STATIC_INDEX_PATH.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("X-Robots-Tag", "noindex, nofollow")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            if route == "/api/status":
                try:
                    self._send_json(HTTPStatus.OK, backend.get_store_info())
                except Exception as exc:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"status": "error", "error": str(exc)},
                    )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            route = _resolve_route(self.path)
            if route != "/api/chat":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return

            if not limiter.allow(self._client_ip()):
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": "Rate limit exceeded (max 15 requests/minute). Please wait briefly."},
                )
                return

            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                content_length = 0

            if content_length <= 0 or content_length > 65_536:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Invalid request payload size."},
                )
                return

            try:
                body = json.loads(self.rfile.read(content_length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Malformed JSON body."})
                return

            message = str(body.get("message") or "").strip()
            if not message:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Message cannot be empty."})
                return
            if len(message) > 2000:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Message exceeds 2000 characters."},
                )
                return

            raw_history = body.get("history")
            history: list[dict[str, str]] = []
            if isinstance(raw_history, list):
                for turn in raw_history[-8:]:
                    if isinstance(turn, dict):
                        role = str(turn.get("role") or "")
                        text = str(turn.get("text") or "").strip()
                        if role in ("user", "model") and text:
                            history.append({"role": role, "text": text})

            try:
                reply = backend.chat(message, history=history)
                info = backend.get_store_info()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "reply": reply,
                        "store_name": info.get("store_name", ""),
                    },
                )
            except Exception as exc:
                logger.exception("Chat completion error")
                self._send_json(
                    HTTPStatus.BAD_GATEWAY,
                    {"error": f"Assistant query failed: {exc}"},
                )

        def log_message(self, fmt: str, *args: Any) -> None:
            logger.info("%s - %s", self.address_string(), fmt % args)

    return OptiBotRequestHandler


def run_server(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Start the OptiBot Mini-Clone web application server locally."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    settings = Settings.from_env()
    if not settings.api_key:
        raise RuntimeError("Missing GEMINI_API_KEY or API_KEY environment variable.")

    backend = LiveVectorStoreChatBackend(settings)
    info = backend.get_store_info()
    server = ThreadingHTTPServer((host, port), make_handler(backend))
    logger.info(
        "OptiBot Mini-Clone Web UI listening on http://%s:%d (Vector Store: %s)",
        host,
        port,
        info["store_name"],
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down OptiBot web server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
