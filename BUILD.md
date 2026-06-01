# Building the Style Explorer Windows app

This packages Style Explorer as a **windowed Windows `.exe`** (no console window)
that you launch by double-click. It runs the FastAPI server **in-process in a
background thread** and lives in the **system tray**. Closing the browser does not
stop it — only **Quit** does. (Design §3 "Packaging & runtime", §15 M4.)

---

## 1. Install the build dependencies

Into the project venv (one time):

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller pystray
```

`pystray` and `pillow` are also runtime dependencies of the tray host. (`pillow`
is already in the project.) Someone will add `pyinstaller`/`pystray` to
`requirements.txt`; this doc just lists what the build needs.

## 2. Build

Either:

```powershell
.venv\Scripts\python.exe scripts\build_exe.py
```

or directly:

```powershell
.venv\Scripts\pyinstaller.exe style_explorer.spec --noconfirm
```

(The build can take a few minutes the first time.)

## 3. Output

A **one-dir** bundle lands in:

```
dist\StyleExplorer\StyleExplorer.exe
```

Ship the whole `dist\StyleExplorer\` folder (the `.exe` needs the sibling files).
Double-click `StyleExplorer.exe` to run.

> ⚠️ **Run the exe from `dist\`, not `build\`.** PyInstaller also leaves a
> `build\style_explorer\` scratch directory containing a *bootloader* `StyleExplorer.exe`
> with **no** runtime DLLs. Launching that one fails with
> *"Failed to load Python DLL …\build\…\_internal\python313.dll"*. The runnable app
> is only ever `dist\StyleExplorer\StyleExplorer.exe`. (`build\` is safe to delete;
> it's regenerated each build.)

### One-dir vs one-file

The spec uses **one-dir** (`EXE` + `COLLECT`) on purpose: faster cold start (no
per-launch self-extraction to a temp dir), which matters for a resident tray app.
To produce a single portable `.exe` instead, fold the binaries into the `EXE(...)`
call and drop the `COLLECT` step in `style_explorer.spec` — accept a slower first
launch in exchange for one file.

---

## Runtime behavior

- **Windowed, no console.** `console=False` in the spec → double-click launches
  silently into the tray; no terminal window appears.
- **In-tray.** A tray icon (an indigo "S") with this menu:
  - **Open UI** — opens `http://127.0.0.1:<port>/` in the default browser (also
    the default double-click action on the icon).
  - **Status** (info line, auto-refreshing) — Forge connectivity + queue counts,
    e.g. `Forge: connected (44 models) · 2 baking · 6 queued · 18 ready`. Shows
    `PAUSED` when the queue is paused.
  - **Pause queue / Resume queue** — toggles the background generation worker.
  - **Copy local URL** / **Copy tailnet URL** — copies the loopback URL and the
    configured-bind-host URL to the clipboard (via the Windows `clip` utility).
  - **Quit** — the *only* thing that stops the app: asks uvicorn to exit, stops
    the worker, and removes the tray icon.
- **Closing the browser does nothing** to the server — it keeps running in the
  tray until you Quit.
- **Single-instance.** A second double-click detects the running instance (Win32
  named mutex; socket-port fallback), opens the running instance's UI, and exits
  immediately rather than starting a second server.
- **External data dir.** The SQLite DB + images live outside the bundle in a
  configurable folder (`app/config.py`): default `%LOCALAPPDATA%\StyleExplorer`,
  overridable via `SE_DATA_DIR` (or `.env`). Nothing is written inside `dist\`.
- **Frozen-uvicorn caveat.** The server runs as `uvicorn.Server(...).run()` in a
  daemon thread — **not** uvicorn's `--reload` or multi-worker modes. Those spawn
  subprocesses that re-import by module string and **do not survive PyInstaller
  freezing**. Keep it single-process/in-thread.

---

## Tailscale exposure (recommended)

The UI binds to **loopback only** by default (`SE_BIND_HOST=127.0.0.1`,
`SE_BIND_PORT=8765`). To reach it from other devices on your tailnet without
opening any firewall port, use Tailscale Serve:

```powershell
tailscale serve --bg http://127.0.0.1:8765
```

(or `tailscale serve https / --bg http://127.0.0.1:8765` to terminate TLS at the
tailnet edge). This keeps the app reachable **only** from your tailnet. The
**Copy tailnet URL** menu item copies `http://<bind_host>:<port>/` as a starting
hint — replace the host with your node's MagicDNS name (`<machine>.<tailnet>.ts.net`)
or `100.x` address once `tailscale serve` is up.

> Forge stays on its own loopback connection (`SE_FORGE_URL`, default
> `http://127.0.0.1:7860`) and is **independent** of how the UI is exposed — the
> tailnet exposure never touches Forge.

---

## Still needs validation on your machine

Already verified during the build: the PyInstaller build **succeeds**, templates +
static/vendor are bundled, and the **windowed exe serves** (`/healthz` 200, index +
`/static/app.css` load). What still needs a real interactive desktop session +
a second device:

1. **No console window** — double-clicking `dist\StyleExplorer\StyleExplorer.exe`
   shows *no* terminal, only a tray icon appears.
3. **Tray menu works** — Open UI launches the browser; Status shows live Forge +
   queue info; Pause/Resume toggles the worker; Copy local/tailnet URL puts the
   right text on the clipboard; Quit fully stops the app (icon disappears, server
   exits, no orphan process).
4. **Browser-close persistence** — closing the browser tab leaves the app running
   in the tray.
5. **Single-instance** — a second double-click does not start a second server; it
   focuses/opens the running UI and exits.
6. **Tailnet reach** — after `tailscale serve --bg http://127.0.0.1:8765`, the UI
   is reachable from another tailnet device.
7. **Frozen assets** — templates and static/vendor assets (HTMX, Alpine, CSS)
   load correctly from the frozen bundle (no 404s for `/static/...`).
