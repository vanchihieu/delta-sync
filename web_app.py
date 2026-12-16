"""Convenience launcher for the Extra-Credit OptiBot Mini-Clone Web Chat UI."""

from __future__ import annotations

import argparse

from src.web_app import run_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run OptiBot Mini-Clone Web Chat UI.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
