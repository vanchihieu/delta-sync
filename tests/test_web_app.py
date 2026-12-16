"""Unit tests for the Extra-Credit OptiBot Mini-Clone HTTP & Vercel endpoints."""

from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer
from typing import Iterator

import pytest
import requests

from src.web_app import SlidingWindowRateLimiter, make_handler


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
    limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=60.0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(stub, rate_limiter=limiter))
    host, port = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{port}", stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_serves_widget_html_noindex_and_status(test_server: tuple[str, _StubChatBackend]) -> None:
    base_url, _ = test_server

    html_resp = requests.get(f"{base_url}/", timeout=5)
    assert html_resp.status_code == 200
    assert "Contact Support Team" in html_resp.text
    assert 'name="robots" content="noindex, nofollow"' in html_resp.text
    assert html_resp.headers.get("X-Robots-Tag") == "noindex, nofollow"

    # Verify Vercel rewrite query-param routes (`?route=home` and `?route=status`)
    vercel_home = requests.get(f"{base_url}/api/index?route=home", timeout=5)
    assert vercel_home.status_code == 200
    assert "OptiBot" in vercel_home.text

    status_resp = requests.get(f"{base_url}/api/index?route=status", timeout=5)
    assert status_resp.status_code == 200
    assert status_resp.json()["store_display_name"] == "optibot-support-kb"


def test_chat_endpoint_handles_valid_and_invalid_payloads(
    test_server: tuple[str, _StubChatBackend],
) -> None:
    base_url, stub = test_server

    empty_resp = requests.post(f"{base_url}/api/chat", json={"message": "   "}, timeout=5)
    assert empty_resp.status_code == 400

    ok_resp = requests.post(
        f"{base_url}/api/index?route=chat",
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


def test_per_ip_rate_limiter_blocks_excessive_bursts(
    test_server: tuple[str, _StubChatBackend],
) -> None:
    base_url, _ = test_server
    headers = {"X-Forwarded-For": "203.0.113.42"}

    for _ in range(3):
        r = requests.post(
            f"{base_url}/api/chat",
            json={"message": "Ping"},
            headers=headers,
            timeout=5,
        )
        assert r.status_code == 200

    blocked = requests.post(
        f"{base_url}/api/chat",
        json={"message": "Burst 4"},
        headers=headers,
        timeout=5,
    )
    assert blocked.status_code == 429
    assert "Rate limit" in blocked.json()["error"]
