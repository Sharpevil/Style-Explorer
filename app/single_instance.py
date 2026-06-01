"""Cross-process single-instance guard (design §3 — one tray host at a time).

A second double-click of the frozen .exe must *not* start a second uvicorn server
(they would fight over the same bind port and SQLite WAL file). Instead the second
launch detects the running instance, notifies/focuses it, and exits.

Implementation notes
--------------------
* On Windows we prefer a **named kernel mutex** (``CreateMutexW`` +
  ``GetLastError() == ERROR_ALREADY_EXISTS``). This is the canonical Win32 way to
  do single-instance and needs no free TCP port. The mutex handle is kept alive at
  module scope so the OS holds the name for this process's lifetime.
* Everywhere else (and as a fallback if the mutex call fails) we bind a localhost
  TCP socket on a fixed, app-port-independent high port. A second process gets
  ``EADDRINUSE`` and knows another instance owns the lock. The socket is likewise
  kept alive at module scope.

Dependency-free: only ``ctypes`` and ``socket`` from the stdlib.
"""
from __future__ import annotations

import socket
import sys

# A fixed lock port deliberately distinct from the app's UI port (8765) and from
# Forge (7860). Used only as a process-presence lock, never served.
_LOCK_PORT = 8766
_ERROR_ALREADY_EXISTS = 183

# Module-scope handles so the lock (mutex handle / bound socket) is NOT garbage
# collected while the process runs. Releasing them would release the lock.
_mutex_handle = None  # type: ignore[var-annotated]
_lock_socket: "socket.socket | None" = None
_acquired: bool | None = None


def _acquire_windows_mutex(name: str) -> bool | None:
    """Try the Win32 named-mutex approach.

    Returns True (first instance), False (already running), or None if the Win32
    call is unavailable (so the caller can fall back to the socket lock).
    """
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = [wintypes.LPCVOID, wintypes.BOOL, wintypes.LPCWSTR]
        # Global\ would require privileges in some sessions; a Local\ name is
        # per-user-session which is exactly the scope we want for a desktop app.
        mutex_name = f"Local\\{name}-single-instance"
        handle = kernel32.CreateMutexW(None, False, mutex_name)
        last_error = kernel32.GetLastError()
        if not handle:
            return None  # creation failed outright -> fall back
        global _mutex_handle
        _mutex_handle = handle  # keep alive at module scope
        return last_error != _ERROR_ALREADY_EXISTS
    except Exception:  # noqa: BLE001 — any ctypes issue -> fall back to socket lock
        return None


def _acquire_socket_lock(name: str) -> bool:
    """Fallback / non-Windows lock: bind a fixed localhost port.

    A successful bind means we're first; ``EADDRINUSE`` means another instance
    already holds it. The bound socket is kept at module scope for the lifetime.
    """
    global _lock_socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # Intentionally do NOT set SO_REUSEADDR/SO_REUSEPORT: we *want* the second
        # bind to fail so we can detect the running instance.
        sock.bind(("127.0.0.1", _LOCK_PORT))
        sock.listen(1)
    except OSError:
        sock.close()
        return False
    _lock_socket = sock  # keep alive
    return True


def acquire_single_instance(name: str = "style-explorer") -> bool:
    """Acquire the single-instance lock for this process.

    Returns ``True`` if this is the first/only instance, ``False`` if another
    instance is already running. Idempotent within a process: repeated calls
    return the first result (the same process always "owns" its own lock).
    """
    global _acquired
    if _acquired is not None:
        return _acquired

    result = _acquire_windows_mutex(name)
    if result is None:  # Win32 unavailable or failed -> socket lock
        result = _acquire_socket_lock(name)
    _acquired = result
    return result


def is_already_running(name: str = "style-explorer") -> bool:
    """Convenience inverse of :func:`acquire_single_instance`."""
    return not acquire_single_instance(name)
