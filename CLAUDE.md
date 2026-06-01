# CLAUDE.md — Style Combination Explorer

Working notes for Claude Code sessions on this project. The authoritative design is
[`style-explorer-design.md`](style-explorer-design.md); this file captures
architecture, conventions, and gotchas so a fresh session can continue smoothly.

## What this is
A fully-local FastAPI app to explore/rank combinations of image-generation *styles*
per checkpoint, judged from the user's reactions (Glicko-2). Talks only to a local
Forge `--api` instance. Built bottom-up per design §15 milestones (M0→M4).

## Architecture
- **Single process:** FastAPI (`app/main.py`) serves both the JSON-ish API and the UI.
- **Data/service core kept separate from views** (design build-note): business logic in
  `app/core/`, HTMX/Jinja views in `app/web/` + `app/templates/`. Don't put logic in routes.
- **DB:** SQLite via SQLAlchemy 2.0 (`app/db/`). WAL mode (worker + multiple tailnet
  clients). Full data model in `app/db/models.py` (design §4) — enums stored as string
  *values* via the `_Enum()` helper.
- **Forge client:** thin, purpose-built, sync (`app/forge/client.py`). `status()` never
  raises and distinguishes *unreachable* vs *reachable-but-no-`--api`*. Checkpoint
  switching is **per-request `override_settings`**, never stateful `/options`. Hires key
  is `enable_hr` (not `hires_fix`) and `denoising_strength` must be > 0.
- **Frontend:** server-rendered HTML + HTMX + Alpine, **vendored locally** under
  `app/static/vendor/` (fully local — no CDN at runtime). Charts (Chart.js/uPlot) to be
  vendored when M2 needs them.
- **Config:** `app/config.py` (pydantic-settings, `SE_*` env / `.env`). Data dir is
  external + configurable; server bind defaults to tailnet-only (localhost + `tailscale
  serve`).

## UX design principle (apply to EVERY screen — user directive, 2026-06-01)
**Lead with the assumed intent as the single biggest control; keep complexity out of
sight until asked.** Each page should guess what the user most likely wants and make
that a large, ideally one-click action (some may need minimal input). The app should
*decide sensible values itself* rather than asking (e.g. Dial-In picks which weight
levels to test; Play auto-picks checkpoint/styles/subject). Secondary/precise control
lives behind a smaller "Advanced"/"Customize" affordance (more clicks is fine). Reducing
friction wins even at the cost of hiding options. Reference implementations: the **Play**
hub (`/judge`) and the **Dial-In** rework (one-click "test weights for me"). When adding a
screen, ask "what's the one thing they almost certainly want here?" and make that the hero.

## Conventions
- Match the existing module style; keep core logic pure/testable (no DB) where practical,
  with a thin DB layer on top (see `app/core/checkpoint_defaults.py` as the pattern).
- Unit-test logic-heavy pieces (ranking math, parsers). Live-Forge checks live in
  `scripts/` (not pytest — tests must be hermetic).

## Running / gotchas
- Dev env var `PYTHONPATH=.` is needed when running files under `scripts/` directly
  (a script's own dir is `sys.path[0]`, not the project root). `run.py` and pytest
  (`pythonpath=["."]` in `pyproject.toml`) don't need it.
- Run server: `.venv\Scripts\python.exe run.py` (port 8765). Preview via `.claude/launch.json`.
- Tests: `.venv\Scripts\python.exe -m pytest`.
- The dev `.env` points `SE_DATA_DIR` at `./data` (gitignored) so the DB/images are easy
  to inspect; production defaults to `%LOCALAPPDATA%\StyleExplorer`.
- **Post-build convention (user directive, 2026-06-01): after every exe rebuild, LEAVE the
  app running on the user's REAL library** so they can test immediately (don't `Stop-Process`
  it at the end). The rebuild/relaunch dance:
  1. **Stop any running instance first** — a running exe locks `dist\StyleExplorer\`, so
     PyInstaller's `Removing dir` step fails otherwise: `Get-Process StyleExplorer |
     Stop-Process -Force` + free port 8765.
  2. `pytest`, then build: `.venv\Scripts\python.exe -m PyInstaller style_explorer.spec
     --noconfirm --distpath V:\Style-Explorer\dist --workpath V:\Style-Explorer\build`.
  3. **Launch with the exe's own folder as CWD** so it opens the user's real data, NOT the
     dev examples: `Start-Process -FilePath dist\StyleExplorer\StyleExplorer.exe
     -WorkingDirectory V:\Style-Explorer\dist\StyleExplorer`. Poll `/healthz`, verify the
     changed pages over HTTP — then **leave it running** (tell the user the URL).
  4. `Remove-Item build\ -Recurse -Force` (scratch only; `dist\` stays, unaffected by the
     running exe). Screenshots time out (judge page polls) — verify via HTTP/`preview_eval`.
  - **CRITICAL data-dir gotcha:** pydantic-settings reads `.env` **relative to the CWD**. The
    project root has a dev `.env` with `SE_DATA_DIR=V:\Style-Explorer\data` (sparse example
    library: ~18 gens). If the exe is `Start-Process`ed from the project root it inherits that
    CWD, picks up the dev `.env`, and shows the **example data** instead of the user's REAL
    library in `%LOCALAPPDATA%\StyleExplorer` (~600 gens, 500+ imported). ALWAYS launch with
    `-WorkingDirectory` set to the exe's folder (which has no `.env`) — that reproduces a
    double-click and uses the production data dir. (Running `run.py` for dev is the opposite:
    it *should* use `./data`.) Additive migrations apply to the real DB on first launch — verified.

## Project-specific findings
- **Forge build quirks (validated 2026-05-31 against the live `--api`; both M0
  validations PASS):**
  - **Hires over the API requires `hr_additional_modules` in the txt2img payload**
    or Forge 500s with `TypeError: argument of type 'NoneType' is not iterable`.
    `ForgeClient.txt2img` auto-injects `hr_additional_modules: []` when `enable_hr`
    is set. With it, hires upscales correctly (verified 512→1024).
  - **`override_settings` checkpoint switching works** (per-request, not `/options`);
    `info.sd_model_name` reflects the loaded model. Narrow failures to route around:
    some checkpoints can't be loaded by this build at all ("Failed to recognize
    model type!" — seen on the `10Eros` fp8/bf16 variants), and occasionally
    overriding to the model the Gradio UI loaded at startup throws
    `'NoneType' ... 'sd_checkpoint_info'`. M2 worker: batch per checkpoint, track
    the loaded model, and log-and-skip a failed render (per §6).
  - Forge model identifier to use for `sd_model_checkpoint`: the **title**
    (`sd\name.safetensors [hash]`). The checkpoint-defaults JSON keys lack the
    `[hash]` suffix — match by substring when reconciling.
- **checkpoint-defaults extension** (`Q:\StabilityMatrix\...\extensions\checkpoint-defaults`):
  `checkpoint_defaults.json` is keyed by Forge id (`sd\\name.safetensors`), values are
  `elem_id -> {type, value}`; skip the `__auto_load__` key. The full captured field set is
  the JS `SETTINGS_MAP`. It stores a **positive** default prompt (prepended by Forge) +
  hires prompt + render settings, but **no negative prompt and no clip-skip** — so the
  importer leaves `default_negative`/`clip_skip` unset. 44 checkpoints imported cleanly.

## Post-build fixes (on-device feedback)
- **Checkpoints "Import from extension" was a no-op in the frozen app** — the packaged exe
  doesn't read the dev `.env`, so `checkpoint_defaults_path` was unset and the template
  disabled the button. Fixed: `config.py` now defaults the path to the known StabilityMatrix
  location, and the Checkpoints screen has an editable+remembered path field (persisted to
  `<data_dir>/ui_state.json` via `app/core/app_state.py`); button always enabled.
- **Import reworked to be frictionless** (user feedback): primary action is now **point at a
  folder** of existing renders — images are **referenced in place** (`Generation.external_path`,
  no copy, no regeneration; only a thumbnail is cached) and each image's **checkpoint is
  auto-detected** from its `Model` metadata (match existing, else create), so **no checkpoint
  selection is required** and one import can span many checkpoints. Drag-drop upload (copies)
  and paste-metadata are demoted to "Advanced". New: `import_folder`/`import_uploads`,
  `find_or_create_checkpoint`, `/img/{id}` + `/thumb/{id}` serving (`app/web/media_routes.py`,
  resolves in-place vs copied), judge view uses `/img/{id}`. Schema: `Generation.external_path`
  + a lightweight `init_db` column-ensure migration (`_ensure_columns`) for existing DBs.
- **Unified "Play" hub** (Explore + Judge merged; friction-first, user-directed): `/judge`
  leads with the *assumed intent* as the dominant action. If images are ready you land
  **straight in a judging pair** (zero clicks; checkpoint auto-resolved via
  `judging_service.checkpoint_with_ready_images`). If nothing's ready, one big
  **Generate & judge** button (`POST /judge/generate`, all defaults) auto-picks a checkpoint
  (`default_generation_checkpoint`), bandit-proposes styles (`explore.propose`), a subject if
  any, **hires ON**, queues a batch, and shows a self-polling "baking…" state that advances to
  pairs as they finish. A small **Customize** `<details>` (checkpoint/subject/mix/hires) + a
  "More control" link to `/explore` are the side-paths. `_deck.html` now renders all states
  (pair / star / baking / landing / setup-nudge); judge images served via `/img/{id}`.
  Nav: "Judge"+"Explore" → a single **Play**; home's primary card → Play.
- **UX feel pass — first cut** (design §13, deferred until real use): guided **home hub**
  (`index.html`) with large action cards (Explore / Drop-in images / Judge / Rankings) + an
  adaptive "what now?" next-step banner driven by library state; nav reordered (play actions
  first) with guiding `title=` tooltips; import result has a "Start judging →" CTA. The deeper
  feel work (unify explore↔judge so you don't tab-hop; in-loop "queue more"/"dial-in"; first-run
  flow) is ongoing/iterative.

- **Imported images weren't judgeable** (regression from the in-place import): "ready to
  judge" was filtered on `image_path IS NOT NULL`, but in-place imports set only
  `external_path`. Fixed with a shared `judging_service.ready_image_clause()`
  (`image_path OR external_path`) used by `_ready_generations`, `matchmaker._ready_grouped`,
  and the gallery compare query. Regression-tested (`test_in_place_imported_images_are_judgeable`).

- **Play/rankings round of feedback (2026-06-01):**
  - Rankings now default to **All checkpoints** (pooled): `ladder_from_db(checkpoint_id=None)`
    pools matches/stars across checkpoints; `_vetoed_combo_ids(None)` honours all vetoes. The
    scope picker lists "All checkpoints" first then checkpoints ordered by `checkpoint_activity`.
  - **Per-image actions:** `Generation.is_hidden` (+migration) removes a single bad image from
    the pool (vs vetoing the whole combo); folded into the shared `ready_image_clause()`
    (= has image AND not hidden). **Re-roll** (`requeue_with_new_seed` + worker
    `build_payload_from_generation` for raw/imported images). **Re-roll = remove + wait +
    replace:** hides the source, queues the regen, shows a "Re-rolling…" wait state that **pins
    the partner** and polls `/judge/reroll/status?job_id=` until the fresh draw is ready, then
    swaps it in. `Generation.job_id` (+migration) links a job to its produced image so the poll
    finds it. Routes `/judge/hide`, `/judge/reroll`, `/judge/reroll/status`.
  - **Generated images save location:** worker writes the PNG to `generated_images_dir`
    (`SE_GENERATED_IMAGES_DIR`, default `Q:\StabilityMatrix\Images\Text2Img`) in a `YYYY-MM-DD`
    subfolder (matching Forge), referenced **in place** via `external_path` (single copy, no dup);
    only the thumbnail lives in the app data dir. Falls back to `<data_dir>/images` if unwritable.
    (Privacy: never read images under that folder.)
  - **Action bar** moved to a larger, always-visible bottom-center bar over each image
    (`.judge-actionbar`): reveal · re-roll · remove · keep · dial-in · veto, each with a clear
    `title=` tooltip.
  - **Single-image rating:** a **Compare ⇄ Rate** toggle in Play; `next_judgement(prefer_star=)`
    leads with star rating in Rate mode (cycles unrated images). `mode` threaded through the deck
    + all judge actions.

- **Advanced subject prompting (2026-06-01):**
  - **Dynamic Prompts + wildcards:** the app **passes prompts through untouched** so templates
    (`{a|b|c}`, `__wildcards__`) stay visible (matching how the user's txt2img grids show them) and
    **Forge's Dynamic Prompts extension resolves them at render** — verified to process API prompts
    (enabled by default; sent `{a|b}` came back resolved), giving fresh variety per render and on
    re-roll. `app/core/dynamic_prompts.py` is a tested client-side resolver kept as an **unused
    fallback** (e.g. for a future "preview a sample resolution" / if the extension is ever disabled);
    NOT applied in the worker. (`scripts/probe_dynamic.py` documents the API behaviour.)
  - **Regional Prompter** confirmed driveable via the API (`alwayson_scripts["Regional Prompter"]
    ["args"]`, 20-arg schema; both RP + Dynamic Prompts extensions installed). `app/core/regional.py`:
    `fetch_schema(client)`, `args_from_metadata` (rebuild from the `RP *` metadata keys via a
    validated index map), `alwayson_scripts`, `summary`. `metadata_parser` exposes
    `.regional`/`.has_regional`. `TestPrompt.regional` (JSON +migration) stores `{args, summary, meta}`;
    `assembly.build_render_payload` attaches RP alwayson_scripts when a subject has it. **Verified
    end-to-end:** metadata→subject→payload→RP actually ran on a live render. (`scripts/probe_regional.py`
    documents the schema.)
  - **Import as Subjects:** `subject_service.create_subject_from_metadata` +
    `import_service.import_as_subjects` + `/import/subjects/{folder,files,text}` + an Import-page
    section "turn images into Subjects" — drop in an image/grid and its prompt (BREAKs + `{}`) + RP
    regions become a reusable Subject. Subjects list shows 🧩 Regional / 🎲 dynamic badges.
  - Rough edge (documented): styles/checkpoint-default prepend before the first BREAK on an RP
    subject (land in region 1 / common).

- **Dial-In rework — one-click uniform weight (2026-06-01, friction-first per the UX principle):**
  The Dial-In page now **leads with the assumed intent**: one big **"⚖️ Test weights for me"**
  button renders the whole combination at an auto-picked spread of weights and drops you straight
  into judging. All the old precise controls (per-style sliders, normalize, 1-D sweep) still exist
  but are tucked inside an **Advanced** `<details>`.
  - **Uniform reweighting** (the core new semantic): a weight level **sets every LoRA *and* tag to
    the same value** — bare tags get **wrapped**, already-weighted tags/loras get **replaced** (not
    nested). Canonical example: `<lora:MyLora:1> my_lora` @0.8 → `<lora:MyLora:0.8> (my_lora:0.8)`;
    `(masterpiece:1.2)` @0.8 → `(masterpiece:0.8)`. Implemented as **pure** `styles.set_uniform_weight(text, weight)`
    (placeholder-protects loras, then wraps/replaces tag weights segment-by-segment via `split_top_level`).
  - **Recognizes existing weights:** the page shows a per-style chip list of the weights already in
    the templates (pre-weighted loras + `(tag:#)`), via `styles.recognized_weights(text)` →
    `[WeightLabel(kind, token, weight)]` (bare tags are implicit-1.0, omitted). Plus a collapsible
    prompt preview at a representative level.
  - **Auto-picked levels:** `dialin.default_weight_levels()` = `[0.5, 0.7, 0.85, 1.0, 1.15]` (brackets
    full strength; `include=` folds in a current weight, clamped/de-duped). The app decides — never asks.
  - **Data model:** uniform mode is a *distinct combination* (so it ranks separately and dedupes
    cleanly). `CombinationStyle.uniform_weight` (nullable Float, +`_ADDED_COLUMNS` migration);
    threaded through `combinations.ComboStyleSpec.uniform_weight` (folded into `normalized_key` as
    `sid:mult=W`, so a flat-0.8 combo ≠ base ≠ 0.8-*multiplier*), `combination_service.StyleWeightInput.uniform_weight`,
    `build_combination` (sets `cs.uniform_weight`), and `resolve_combination` (uses `set_uniform_weight`
    + counts the uniform value in the style-LoRA total).
  - **Route:** `POST /dialin/{id}/auto-sweep` builds one lineage-child combo per level (uniform),
    optionally keeps the as-authored combo as a baseline, `start_comparison_batch(...)`, then
    `303 → /judge?checkpoint_id=` (the Play GET now takes an optional `checkpoint_id` so you land on
    exactly that batch). Verified end-to-end: chips render, preview reweights correctly, POST creates
    5 variants + redirects.

- **Play/subjects/queue round of feedback (2026-06-01):**
  - **Judge by source (Generated vs Imported), easy toggle:** a `source` filter (`GenSource`)
    threads through `judging_service` (`_ready_generations`/`next_pair`/`next_singleton`/
    `_best_pair`/`next_judgement`/`checkpoint_with_ready_images`, all `source=` kwargs) and the
    `matchmaker` (`_ready_grouped`/`candidates_with_rd`/`next_pair_uncertain`). The Play deck has a
    **✨ Generated · 📥 Imported** segmented toggle (beside Compare/Rate) with pooled per-source
    counts (`ready_source_counts`); switching **re-resolves the best checkpoint for that source**
    (`checkpoint_id=0`) since the two pools may live on different checkpoints. Default lead =
    `default_judging_source` (whichever has more ready images). `source` is threaded through every
    judge action (vote/star/veto/keeper/hide/reroll/undo + the page's initial load + baking/reroll
    polls). `_deck_context`/`_explicit_deck`/`_rerolling_deck` carry `source`.
  - **Subjects: width/height + hires preference + edit.** `TestPrompt.width/height/hires`
    (nullable; +migrations). `create_subject`/`update_subject` accept them; the add form + a new
    inline **Edit** form (`POST /subjects/{id}/edit`, Alpine-toggled) expose them; list shows
    📐 W×H / 🔍 hi-res badges. `create_subject_from_metadata` captures `Size:` from the image
    metadata. (hires is tri-state: Auto/On/Off.)
  - **Queue size + hires with precedence:** `build_render_payload` resolves width/height/hires as
    **explicit override → subject default → checkpoint default** (single choke point the worker
    uses). width/height threaded through `enqueue_batch`/`start_comparison_batch`/
    `explore.queue_candidates`. The Play **Customize** form and the **Explore** queue form gained
    Width/Height inputs + an **Auto/On/Off** hi-res select (Auto = use the precedence chain). The
    big one-click "Generate & judge" now leaves hires on Auto (was force-on) per the new precedence.

- **Queue priority + visualization/controls (2026-06-01):**
  - **Re-rolls run *next*, not last.** The worker used to grab *all* queued jobs for a checkpoint
    in one `_run_once` and run them by ascending id — so a re-roll (newest id) waited behind the
    whole batch. Now the worker picks **one job per cycle** by `generation_service.queue_sort_key`
    = `(-priority, checkpoint_id, id)` (re-evaluated each job), so an urgent re-roll jumps ahead.
    Grouping by checkpoint within a priority tier still avoids model-reload thrash in steady state.
  - **`Job.priority` + `Job.origin`** (+migration). Origin→priority: `reroll`=100, `requested`=10,
    `auto`=0 (`priority_for`). `requeue_with_new_seed` ⇒ reroll/100. `start_comparison_batch`
    defaults origin=`requested` (Dial-In sweep, quick-compare); `explore.queue_candidates` takes
    `origin` (Play one-click `/judge/generate` ⇒ `auto`; Explore page ⇒ `requested`). So deliberate
    requests run before background auto-fill, and re-rolls before everything.
  - **/queue page** (`queue_service.list_queue` + `queue_routes` + `templates/queue/*`): shows the
    in-flight render + the pending jobs **in execution order**, each with an origin badge
    (re-roll / requested / auto-queued), checkpoint + combo/subject summary, and a **Cancel**
    button. Bulk **Cancel auto-queued** / **Cancel all**. Self-refreshes (`/queue/list` every 4s).
    `cancel_job` (QUEUED only — the rendering one is out of reach) / `cancel_queued(origin=)`.
    Nav gets a **Queue** link; the Play queue-status pill links to `/queue`.
  - **Interrupted-job recovery:** a job left `RUNNING` (worker/app killed mid-render) is requeued
    to `QUEUED` on `worker.start()` (`_requeue_interrupted`) — no more phantom "rendering…" rows.

## Milestone status
- M0: skeleton ✅, Forge client ✅, checkpoint-defaults importer ✅ (44 imported),
  blocking Forge validations ⏳ (need `--api`).
- M1: **done & verified end-to-end.** Core logic (`app/core/styles.py`,
  `combinations.py`, `prompt_assembly.py`) + DB services (`lora_service`,
  `style_service`, `combination_service`, `checkpoint_service`, `subject_service`,
  `assembly.py`) + HTMX UIs (`app/web/library_routes.py`, `checkpoint_routes.py`,
  `subject_routes.py`; templates under `templates/library|checkpoints|subjects`).
  LoRA registry scans live (1194), checkpoints import (44) + reconcile to Forge titles
  (40 matched), styles bulk-paste/preview/commit, combinations build/dedupe/resolve,
  subjects CRUD, and the assemble preview layers checkpoint+combo+subject correctly.
  `scripts/setup_dev.py` bootstraps the library. Dial-in/break-out/normalize-button +
  lineage UI are deferred to M3 (Weight Dial-In), per MoSCoW.
- M2: **done & verified end-to-end** (generate → judge → live ranking, on one checkpoint).
  - Ranking engine: `app/ranking/glicko2.py` (in-house, validated vs Glickman's worked
    example *and* the `glicko2` reference lib) + `app/ranking/ladder.py` (replay-under-filter,
    star-prior seeding, veto exclusion, conservative `mu-k*RD` tiering).
  - Generation: `app/core/generation_service.py` + `app/worker.py` (daemon worker, batch
    per checkpoint, log-and-skip, stores PNG+thumb+`Generation`). `SE_WORKER_ENABLED` toggles it.
  - Judging backend: `app/core/judging_service.py` (voting sessions, comparison batches,
    basic matchmaker, record match/star/veto, undo, `ladder_from_db`).
  - UI: `app/web/judge_routes.py` + `templates/judge/*` (1-v-1 keyboard+tap, stars, veto,
    blind+hover-reveal, keeper, queue-a-batch, status poll) and `app/web/ranking_routes.py`
    + `templates/rankings/*` (tier list + ladder table + category filter + confidence labels).
    Built by two concurrent subagents (disjoint new files); integration (router registration
    in `main.py`, nav link, `[x-cloak]` + judge/tier CSS in `app.css`) done in the main thread.
  - Verified: real render via worker, then UI vote → ladder put the winner on top (1662 vs 1338).
  - **Carry-forward to M3** (coupled to features that land there): auto-ahead "keep N queued"
    buffer loop (needs the explore engine to decide *what*), and the re-roll-seed hover action
    (part of live tweak-and-regenerate).
  - Screenshot tooling note: the judge page polls (`every 4s`/`15s`), so `preview_screenshot`
    (waits for network idle) times out — use HTTP probes / `preview_eval` to verify instead.
- M3: **core done & verified** (built by 3 concurrent subagents + main-thread integration).
  - Import (cold-start): `app/core/metadata_parser.py` (quote-aware A1111/Forge params parser,
    validated vs a real stored PNG) + `app/core/import_service.py` (scaffold strip + exact
    normalized segment-boundary matching → Combinations + IMPORTED Generations + Unmatched list)
    + `app/web/import_routes.py` + `templates/import/*`. **Primary UX = image file upload**
    (`POST /import/files`, multipart): reads each PNG's embedded `parameters` chunk, stores the
    image + thumbnail (so imports are judgeable), matches styles; pasted-metadata text is a
    secondary "Advanced" option. (`import_uploads`/`_save_image_bytes`; images without a
    metadata chunk are still imported as star-rateable singletons.)
  - Explore engine: `app/core/explore.py` (bandit exploit-by-ladder-score + wildcards, mix-size
    int/range, constrained pool, pinned styles) + `app/web/explore_routes.py` + `templates/explore/*`.
  - Matchmaker: `app/core/matchmaker.py` (uncertainty-targeted intra-group pairing; `firm_up`,
    `settle_top` focus helpers) — **wired into `judging_service.next_judgement`** (lazy import).
  - Weight Dial-In: `app/core/dialin.py` (hill-climb step, 1D/2D sweep w/ guardrails, normalize)
    + `app/web/dialin_routes.py` (manual sliders, normalize, commit→lineage child, batch sweep)
    + `templates/dialin/*`. Entry from the combinations list ("Dial in" link, `?return_to=`).
  - Integration: routers registered in `main.py`; nav links Import/Explore added (home link
    renamed "Home"); matchmaker wired into judge.
  - **Deferred refinements (carry to M4 polish):** focus-mode *UI* buttons in the judge loop
    (backend `firm_up`/`settle_top` exist), the interactive hill-climb "suggest" A/B loop UI
    (pure `hill_climb_step` exists + tested), before/after *image* A/B in dial-in (currently
    shows rendered-text preview), live tweak-and-regenerate from the judge view, subject-rotation
    session mode, and the M2 auto-ahead buffer (now unblocked by explore).
- M4: **core done** (built by 3 concurrent subagents + main-thread integration).
  - Insight dashboard: `app/core/insights.py` + `app/web/insight_routes.py` + `templates/insights/*`
    — cross-checkpoint roll-up (avg vs consistent/floor lenses, consistency stdev, specialist
    flag), ingredient stats (recurrence / avg-combo-conservative / best combo / co-occurrence),
    Rejected list + un-veto. Routes: `/insights/cross`, `/insights/ingredients`, `/rejected`.
  - Lineage/gallery: `app/core/lineage.py` + `app/web/gallery_routes.py` + `templates/gallery/*`
    — keeper gallery (`/keepers`), lineage family tree + diff (`/lineage/{id}`), quick-compare
    (`/compare?a=&b=` + `/compare/queue`), peek-params (`/generation/{id}/params`).
  - Packaging: `app/tray.py` (uvicorn-in-thread + pystray tray: Open UI / Status / Pause-Resume /
    Copy URLs / Quit), `app/single_instance.py` (Win32 named mutex w/ socket fallback),
    `style_explorer.spec` (one-dir, console=False, bundles app/templates + app/static, uvicorn
    hiddenimports), `scripts/build_exe.py`, `BUILD.md`. **PyInstaller build succeeds** →
    `dist/StyleExplorer/StyleExplorer.exe` (12.4MB) with templates+static bundled, and the
    **windowed exe serves verified** (healthz 200, index + static load).
    - **Frozen-windowed gotcha fixed:** in a no-console PyInstaller app `sys.stdout`/`sys.stderr`
      are `None`; uvicorn/worker/httpx logging to stderr crashed the server thread. `tray.py`
      `_ensure_std_streams()` redirects `None` streams to `<data_dir>/tray.log` before any logging.
      (Diagnosed via a temporary `console=True` build.)
  - Integration: routers registered; nav links (Cross/Ingredients/Keepers/Rejected); Lineage link
    on combinations; pyinstaller/pystray pinned in requirements.
  - **Needs on-device validation** (only the user can): double-click exe shows no console + tray
    works; closing browser doesn't quit; single-instance; UI reachable from another tailnet device
    via `tailscale serve` while Forge stays on loopback.
  - **Deferred polish** (low-priority, documented): focus-mode UI buttons (uncertainty matchmaker
    already defaults to firm-up behavior), hill-climb "suggest" A/B loop UI, before/after image A/B
    in dial-in, live tweak-and-regenerate, subject-rotation session mode, auto-ahead buffer loop,
    session presets + resume-last-session, per-image notes/flags. The "?" shortcut overlay.
