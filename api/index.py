"""Vercel Python Serverless entrypoint serving the OptiBot Mini-Clone UI & Chat API."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.web_app import (  # noqa: E402
    LiveVectorStoreChatBackend,
    SlidingWindowRateLimiter,
    make_handler,
)

for _noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "google_genai"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

_backend = LiveVectorStoreChatBackend()
_limiter = SlidingWindowRateLimiter(max_requests=15, window_seconds=60.0)
_BaseHandler = make_handler(_backend, rate_limiter=_limiter)


class handler(_BaseHandler):  # noqa: N801
    """Vercel `@vercel/python` entrypoint subclassing BaseHTTPRequestHandler."""
