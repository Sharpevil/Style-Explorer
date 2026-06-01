"""One-command run for development and headless use.

    python run.py            # serve on the configured bind host/port
    python run.py --reload    # dev auto-reload
    python run.py --host 0.0.0.0 --port 8080

In M4 the packaged .exe will run uvicorn programmatically in a background thread
under a system-tray host; this module keeps that path simple by exposing
``serve()`` (in-thread, no reload) which the tray host can call directly.
"""
from __future__ import annotations

import argparse

import uvicorn

from app.config import get_settings


def serve(host: str | None = None, port: int | None = None, reload: bool = False) -> None:
    settings = get_settings()
    host = host or settings.bind_host
    port = port or settings.bind_port
    if reload:
        # reload needs the import-string form
        uvicorn.run("app.main:app", host=host, port=port, reload=True)
    else:
        from app.main import app

        uvicorn.run(app, host=host, port=port, reload=False)


def main() -> None:
    p = argparse.ArgumentParser(description="Style Combination Explorer")
    p.add_argument("--host", default=None, help="bind host (default from config)")
    p.add_argument("--port", type=int, default=None, help="bind port (default from config)")
    p.add_argument("--reload", action="store_true", help="dev auto-reload")
    args = p.parse_args()
    serve(host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
