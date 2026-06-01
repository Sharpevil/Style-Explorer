"""Windows system-tray host for Style Explorer (design §3 — Packaging & runtime).

The shipped app is a *windowed* (no-console) Windows .exe launched by double-click.
It runs uvicorn **in-process, in a background daemon thread** (NOT uvicorn's
reload/worker modes — those spawn subprocesses that don't survive PyInstaller
freezing) and lives in the system tray. Closing the browser tab does nothing to
the server; only **Quit** stops it.

Layering:
  * :func:`run_server_thread` is fully importable/testable without any GUI — it
    starts the server and returns the thread, exposing the live ``uvicorn.Server``
    via :func:`get_server` so a test (or the Quit handler) can set
    ``server.should_exit = True``.
  * :func:`run_tray` builds the pystray icon + menu and blocks on the icon loop.
  * :func:`main` wires single-instance + server thread + tray together.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser

import uvicorn

from app.config import get_settings
from app.single_instance import acquire_single_instance

log = logging.getLogger("style_explorer.tray")

APP_NAME = "Style Explorer"

# Module-scope references so the Quit handler / tests can reach the running server
# and the menu items can reach the worker. Kept simple and explicit.
_server: "uvicorn.Server | None" = None
_server_thread: "threading.Thread | None" = None


# ---------------------------------------------------------------------------
# Server thread (importable + testable; no GUI)
# ---------------------------------------------------------------------------
def get_server() -> "uvicorn.Server | None":
    """The live uvicorn server (or None if not started). For Quit / tests."""
    return _server


def request_server_shutdown() -> None:
    """Ask the in-thread uvicorn server to exit its run loop."""
    if _server is not None:
        _server.should_exit = True


def run_server_thread() -> threading.Thread:
    """Start uvicorn in a daemon thread serving the in-process FastAPI ``app``.

    We import the ``app`` object directly (rather than the ``"app.main:app"``
    import string) so the frozen build doesn't depend on re-import-by-string, and
    construct a single :class:`uvicorn.Server` we keep a handle to. Returns the
    started thread; the server is reachable via :func:`get_server`.
    """
    global _server, _server_thread
    if _server_thread is not None and _server_thread.is_alive():
        return _server_thread

    from app.main import app as fastapi_app

    settings = get_settings()
    config = uvicorn.Config(
        fastapi_app,
        host=settings.bind_host,
        port=settings.bind_port,
        log_level="warning",
        # No reload / no workers: those fork subprocesses that don't survive
        # freezing. A single in-process server is exactly what we want.
    )
    server = uvicorn.Server(config)
    # uvicorn normally installs SIGINT/SIGTERM handlers; that only works on the
    # main thread. We drive shutdown explicitly via ``should_exit`` instead.
    server.install_signal_handlers = lambda: None  # type: ignore[assignment]
    _server = server

    def _serve() -> None:
        try:
            server.run()
        except Exception:  # noqa: BLE001 — never let the thread die silently
            log.exception("uvicorn server thread crashed")

    thread = threading.Thread(target=_serve, name="uvicorn-server", daemon=True)
    thread.start()
    _server_thread = thread
    log.info("server thread started on http://%s:%s", settings.bind_host, settings.bind_port)
    return thread


def wait_until_serving(timeout: float = 15.0) -> bool:
    """Block until the in-thread uvicorn server reports it has started."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _server is not None and getattr(_server, "started", False):
            return True
        time.sleep(0.1)
    return False


# ---------------------------------------------------------------------------
# URLs / clipboard
# ---------------------------------------------------------------------------
def _local_url() -> str:
    return f"http://127.0.0.1:{get_settings().bind_port}/"


def _tailnet_url() -> str:
    """Best-effort tailnet URL.

    We can't reliably know the MagicDNS name / 100.x address from inside the app,
    so we surface the configured bind host. The recommended exposure is
    ``tailscale serve`` (see BUILD.md); this is a copy-paste hint, not a promise.
    """
    s = get_settings()
    return f"http://{s.bind_host}:{s.bind_port}/"


def copy_to_clipboard(text: str) -> bool:
    """Copy ``text`` to the Windows clipboard.

    Uses the built-in ``clip`` utility via subprocess: it's always present on
    Windows, works in a frozen no-console process, and needs no extra deps or a
    tkinter root. Returns True on success.
    """
    try:
        proc = subprocess.run(
            ["clip"],
            input=text.encode("utf-16-le"),  # clip expects UTF-16LE on Windows
            shell=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except Exception:  # noqa: BLE001
        log.exception("clipboard copy failed")
        return False


# ---------------------------------------------------------------------------
# Status string (Forge connectivity + queue counts)
# ---------------------------------------------------------------------------
def status_text() -> str:
    """Build the tray "Status" line. Never raises (guarded for the menu)."""
    parts: list[str] = []

    # Forge connectivity
    try:
        from app.forge import make_client

        st = make_client().status()
        if st.ok:
            models = f" ({st.model_count} models)" if st.model_count is not None else ""
            parts.append(f"Forge: connected{models}")
        elif st.reachable:
            parts.append("Forge: no --api")
        else:
            parts.append("Forge: unreachable")
    except Exception:  # noqa: BLE001
        parts.append("Forge: unknown")

    # Queue counts
    try:
        from app.core.generation_service import queue_status
        from app.db.session import SessionLocal

        with SessionLocal() as db:
            q = queue_status(db)
        parts.append(f"{q.running} baking · {q.queued} queued · {q.ready_images} ready")
    except Exception:  # noqa: BLE001
        parts.append("queue: unknown")

    # Worker pause state
    try:
        from app.worker import get_worker

        worker = get_worker()
        if worker is not None and worker.is_paused:
            parts.append("PAUSED")
    except Exception:  # noqa: BLE001
        pass

    return " · ".join(parts)


# ---------------------------------------------------------------------------
# Icon image
# ---------------------------------------------------------------------------
def build_icon_image():
    """Draw a simple 64×64 tray glyph (filled rounded square + an "S")."""
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded square background (a calm indigo).
    bg = (79, 70, 229, 255)
    try:
        draw.rounded_rectangle([4, 4, size - 4, size - 4], radius=14, fill=bg)
    except AttributeError:  # very old Pillow without rounded_rectangle
        draw.rectangle([4, 4, size - 4, size - 4], fill=bg)

    # An "S" glyph. Use the largest built-in font we can scale to; fall back to
    # the default bitmap font if truetype isn't available in the frozen bundle.
    text = "S"
    fill = (255, 255, 255, 255)
    font = None
    try:
        from PIL import ImageFont

        font = ImageFont.truetype("arialbd.ttf", 40)
    except Exception:  # noqa: BLE001
        try:
            from PIL import ImageFont

            font = ImageFont.load_default()
        except Exception:  # noqa: BLE001
            font = None

    try:
        if font is not None:
            bbox = draw.textbbox((0, 0), text, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.text(
                ((size - tw) / 2 - bbox[0], (size - th) / 2 - bbox[1]),
                text,
                font=font,
                fill=fill,
            )
        else:
            draw.text((size / 2 - 6, size / 2 - 8), text, fill=fill)
    except Exception:  # noqa: BLE001
        draw.text((size / 2 - 6, size / 2 - 8), text, fill=fill)

    return img


# ---------------------------------------------------------------------------
# Menu actions
# ---------------------------------------------------------------------------
def _open_ui(icon=None, item=None) -> None:  # noqa: ANN001
    webbrowser.open(_local_url())


def _copy_local(icon=None, item=None) -> None:  # noqa: ANN001
    copy_to_clipboard(_local_url())


def _copy_tailnet(icon=None, item=None) -> None:  # noqa: ANN001
    copy_to_clipboard(_tailnet_url())


def _is_paused() -> bool:
    try:
        from app.worker import get_worker

        worker = get_worker()
        return bool(worker is not None and worker.is_paused)
    except Exception:  # noqa: BLE001
        return False


def _pause_queue(icon=None, item=None) -> None:  # noqa: ANN001
    try:
        from app.worker import get_worker

        worker = get_worker()
        if worker is not None:
            worker.pause()
    except Exception:  # noqa: BLE001
        log.exception("pause failed")
    _refresh_icon(icon)


def _resume_queue(icon=None, item=None) -> None:  # noqa: ANN001
    try:
        from app.worker import get_worker

        worker = get_worker()
        if worker is not None:
            worker.resume()
    except Exception:  # noqa: BLE001
        log.exception("resume failed")
    _refresh_icon(icon)


def _refresh_icon(icon) -> None:  # noqa: ANN001
    """Recompute dynamic menu labels (Status / Pause-Resume)."""
    try:
        if icon is not None:
            icon.update_menu()
    except Exception:  # noqa: BLE001
        pass


def _quit(icon=None, item=None) -> None:  # noqa: ANN001
    log.info("quit requested")
    # 1) tell the server to exit its run loop
    request_server_shutdown()
    # 2) stop the generation worker cleanly
    try:
        from app.worker import stop_worker

        stop_worker()
    except Exception:  # noqa: BLE001
        log.exception("stop_worker failed during quit")
    # 3) tear down the tray icon (unblocks run_tray)
    try:
        if icon is not None:
            icon.stop()
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# Tray
# ---------------------------------------------------------------------------
def build_menu():
    """Build the pystray menu. Dynamic items use callables so labels refresh."""
    import pystray
    from pystray import MenuItem as Item

    return pystray.Menu(
        Item("Open UI", _open_ui, default=True),
        # Disabled info line; ``lambda item: status_text()`` makes the label
        # re-evaluate each time the menu is shown / updated.
        Item(lambda item: status_text(), None, enabled=False),
        pystray.Menu.SEPARATOR,
        Item(
            lambda item: "Resume queue" if _is_paused() else "Pause queue",
            lambda icon, item: _resume_queue(icon, item) if _is_paused() else _pause_queue(icon, item),
        ),
        pystray.Menu.SEPARATOR,
        Item("Copy local URL", _copy_local),
        Item("Copy tailnet URL", _copy_tailnet),
        pystray.Menu.SEPARATOR,
        Item("Quit", _quit),
    )


def run_tray():
    """Build and run the tray icon. Blocks on the icon loop until Quit.

    Also kicks a lightweight background refresher so the Status line stays roughly
    current even when the menu isn't reopened.
    """
    import pystray

    icon = pystray.Icon(
        "style-explorer",
        icon=build_icon_image(),
        title=APP_NAME,
        menu=build_menu(),
    )

    def _setup(ic: "pystray.Icon") -> None:
        ic.visible = True
        # Periodically refresh the menu so Status reflects live queue/Forge state.
        stop = threading.Event()

        def _loop() -> None:
            while not stop.wait(5.0):
                try:
                    ic.update_menu()
                except Exception:  # noqa: BLE001
                    break

        ic._se_refresh_stop = stop  # type: ignore[attr-defined]
        threading.Thread(target=_loop, name="tray-refresh", daemon=True).start()

    icon.run(setup=_setup)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def _notify_already_running() -> None:
    """A second launch: open the running instance's UI and inform the user."""
    log.warning("another Style Explorer instance is already running")
    try:
        webbrowser.open(_local_url())
    except Exception:  # noqa: BLE001
        pass


def _ensure_std_streams() -> None:
    """In a PyInstaller *windowed* (no-console) build ``sys.stdout``/``sys.stderr``
    are ``None``. uvicorn / the worker / httpx all log to stderr, so the first log
    emit would raise and kill the server thread. Redirect any ``None`` stream to a
    log file in the data dir (so crashes are still capturable), falling back to
    devnull. No-op when running with a real console (dev / console build)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    sink = None
    try:
        settings = get_settings()
        settings.ensure_dirs()
        sink = open(settings.data_dir / "tray.log", "a", encoding="utf-8", buffering=1)
    except Exception:  # noqa: BLE001
        try:
            sink = open(os.devnull, "w")  # noqa: SIM115
        except Exception:  # noqa: BLE001
            sink = None
    if sink is not None:
        if sys.stdout is None:
            sys.stdout = sink
        if sys.stderr is None:
            sys.stderr = sink


def main(open_browser: bool = True) -> int:
    _ensure_std_streams()  # must precede any logging / uvicorn startup
    logging.basicConfig(level=logging.INFO)

    if not acquire_single_instance():
        _notify_already_running()
        return 0

    run_server_thread()
    if not wait_until_serving(timeout=15.0):
        log.warning("server did not report started within timeout; continuing anyway")

    if open_browser:
        try:
            webbrowser.open(_local_url())
        except Exception:  # noqa: BLE001
            pass

    try:
        run_tray()  # blocks until Quit
    finally:
        # Defensive: ensure a clean shutdown even if the loop exits abnormally.
        request_server_shutdown()
        try:
            from app.worker import stop_worker

            stop_worker()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
