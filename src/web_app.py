"""Lightweight HTTP server & REST API powering the OptiBot Mini-Clone Chat Widget."""

from __future__ import annotations

import json
import logging
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol

from src.config import Settings
from src.vector_store import GeminiVectorStoreSync

logger = logging.getLogger(__name__)
STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"


class ChatBackend(Protocol):
    """Protocol implemented by GeminiVectorStoreSync (and mocks in unit tests)."""

    def get_store_info(self) -> dict[str, str]: ...

    def chat(self, message: str, history: list[dict[str, str]] | None = None) -> str: ...


class LiveVectorStoreChatBackend:
    """Caches the resolved Gemini Vector Store name and serves multi-turn grounded chats."""

    def __init__(self, syncer: GeminiVectorStoreSync) -> None:
        self.syncer = syncer
        store = self.syncer.get_or_create_store()
        self.store_name = store.name or ""
        self.store_display_name = store.display_name or syncer.store_display_name

    def get_store_info(self) -> dict[str, str]:
        return {
            "status": "ok",
            "store_name": self.store_name,
            "store_display_name": self.store_display_name,
        }

    def chat(self, message: str, history: list[dict[str, str]] | None = None) -> str:
        return self.syncer.ask_assistant(
            message,
            store_name=self.store_name,
            history=history,
        )


def make_handler(backend: ChatBackend) -> type[BaseHTTPRequestHandler]:
    """Create an HTTP request handler bound to the given chat backend."""

    class OptiBotRequestHandler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                html_bytes = STATIC_INDEX_PATH.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            if path == "/api/status":
                self._send_json(HTTPStatus.OK, backend.get_store_info())
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path != "/api/chat":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return

            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                content_length = 0

            if content_length <= 0 or content_length > 65_536:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid request payload size."})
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
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Message exceeds 2000 characters."})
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
    """Start the OptiBot Mini-Clone web application server."""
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

    syncer = GeminiVectorStoreSync(
        api_key=settings.api_key,
        store_name=settings.vector_store_name,
        store_display_name=settings.store_display_name,
        max_tokens_per_chunk=settings.max_tokens_per_chunk,
        max_overlap_tokens=settings.max_overlap_tokens,
    )
    backend = LiveVectorStoreChatBackend(syncer)
    server = ThreadingHTTPServer((host, port), make_handler(backend))
    logger.info(
        "OptiBot Mini-Clone Web UI listening on http://%s:%d (Vector Store: %s)",
        host,
        port,
        backend.store_name,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down OptiBot web server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
