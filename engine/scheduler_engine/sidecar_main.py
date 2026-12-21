"""Sidecar entrypoint launched by Electron (both in dev and PyInstaller bundled builds)."""

from __future__ import annotations

import argparse
import os

import uvicorn

from scheduler_engine.api import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Hospital Scheduler Engine Local API Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18421)
    parser.add_argument("--db", default=None, help="Path to local SQLite database file")
    parser.add_argument("--web-mode", action="store_true", default=None, help="Enable public web mode")
    parser.add_argument("--static-dir", default=None, help="Serve the compiled SPA from this directory")
    args = parser.parse_args()

    if args.db:
        os.environ["SCHEDULER_DB_PATH"] = args.db

    app = create_app(db_path=args.db, web_mode=args.web_mode, static_dir=args.static_dir)
    print(f"SCHEDULER_ENGINE_STARTING:{args.host}:{args.port}", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
