"""Unit tests for the Extra-Credit OptiBot Mini-Clone HTTP endpoints."""

from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from typing import Iterator

import pytest
import requests

from src.web_app import make_handler


class _StubChatBackend:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[dict[str, str]] | None]] = []

    def get_store_info(self) -> dict[str, str]:
        return {
            "status": "ok",
            "store_name": "fileSearchStores/stub-store-123",
            "store_display_name": "optibot-support-kb",
        }

    def chat(self, message: str, history: list[dict[str, str]] | None = None) -> str:
        self.calls.append((message, history))
        return (
            "- Go to **Files/Assets** > **Apps** > **YouTube**.\n\n"
            "Article URL: https://support.optisigns.com/hc/en-us/articles/360051014713"
        )


@pytest.fixture()
def test_server() -> Iterator[tuple[str, _StubChatBackend]]:
    stub = _StubChatBackend()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(stub))
    host, port = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{port}", stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_serves_widget_html_and_status(test_server: tuple[str, _StubChatBackend]) -> None:
    base_url, _ = test_server

    html_resp = requests.get(f"{base_url}/", timeout=5)
    assert html_resp.status_code == 200
    assert "Contact Support Team" in html_resp.text
    assert "OptiBot" in html_resp.text

    status_resp = requests.get(f"{base_url}/api/status", timeout=5)
    assert status_resp.status_code == 200
    assert status_resp.json()["store_display_name"] == "optibot-support-kb"


def test_chat_endpoint_handles_valid_and_invalid_payloads(
    test_server: tuple[str, _StubChatBackend],
) -> None:
    base_url, stub = test_server

    empty_resp = requests.post(f"{base_url}/api/chat", json={"message": "   "}, timeout=5)
    assert empty_resp.status_code == 400

    ok_resp = requests.post(
        f"{base_url}/api/chat",
        json={
            "message": "How do I add a YouTube video?",
            "history": [
                {"role": "user", "text": "Hi"},
                {"role": "invalid_role", "text": "ignored"},
                {"role": "model", "text": "Hello!"},
            ],
        },
        timeout=5,
    )
    assert ok_resp.status_code == 200
    data = ok_resp.json()
    assert "Article URL:" in data["reply"]
    assert data["store_name"] == "fileSearchStores/stub-store-123"

    assert len(stub.calls) == 1
    sent_msg, sent_history = stub.calls[0]
    assert sent_msg == "How do I add a YouTube video?"
    assert sent_history == [
        {"role": "user", "text": "Hi"},
        {"role": "model", "text": "Hello!"},
    ]
