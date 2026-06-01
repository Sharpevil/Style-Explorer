# Style Combination Explorer

A fully-local tool for an Illustrious/Forge user to **explore, discover, save, and
comparatively rank** combinations of *styles* for image generation — and to dial in
their weights — scoped per checkpoint and sliceable by subject type.

See [`style-explorer-design.md`](style-explorer-design.md) for the full design spec.

> **Fully local.** The app makes zero external calls at runtime; it talks only to a
> local Forge instance (launched with `--api`). JS libraries (HTMX, Alpine) are
> vendored under `app/static/vendor/`, not pulled from a CDN.

## Status

Built bottom-up per the milestone plan (design §15):

| Milestone | Scope | State |
|-----------|-------|-------|
| **M0** | Foundations: FastAPI + SQLite skeleton, data model, Forge client, checkpoint-defaults importer, **2 blocking Forge validations** | ✅ done (both validations pass) |
| M1 | Building blocks: LoRA registry, Style library, Combinations, Checkpoints, Subjects, prompt assembly | ✅ done & verified |
| M2 | Generate · judge · rank (first usable slice) | ✅ done & verified |
| M3 | Exploration · refinement · import | ✅ core done & verified |
| M4 | Insight, breadth & packaging (.exe + tray + Tailscale) | ✅ core done; tray/Tailscale need on-device check |

## Requirements

- Python 3.11+ (developed on 3.13)
- A local [Forge](https://github.com/lllyasviel/stable-diffusion-webui-forge) instance
  **launched with `--api`** (only then does it serve `/sdapi/v1/*`).

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Configuration is via `SE_*` environment variables or a `.env` file (see `.env`):

| Variable | Meaning | Default |
|----------|---------|---------|
| `SE_DATA_DIR` | External data dir (DB + images + config) | `%LOCALAPPDATA%\StyleExplorer` |
| `SE_FORGE_URL` | Local Forge base URL | `http://127.0.0.1:7860` |
| `SE_BIND_HOST` / `SE_BIND_PORT` | UI server bind (tailnet-only default) | `127.0.0.1` / `8765` |
| `SE_CHECKPOINT_DEFAULTS_PATH` | Path to the Forge checkpoint-defaults extension JSON | _(unset)_ |

## Run

```powershell
.\.venv\Scripts\python.exe run.py            # serve on the configured host/port
.\.venv\Scripts\python.exe run.py --reload    # dev auto-reload
```

Open <http://127.0.0.1:8765/>.

## Useful scripts

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe scripts\smoke.py                      # schema + Forge-status sanity
.\.venv\Scripts\python.exe -m scripts.import_checkpoint_defaults  # import per-checkpoint defaults
.\.venv\Scripts\python.exe -m scripts.validate_forge              # the 2 M0 Forge validations (needs --api)
```

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Logic-heavy parts (ranking math, import parser) are unit-tested; everything else is
manually verifiable per milestone.
```
