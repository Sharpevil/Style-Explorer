# Style Combination Explorer — Design Specification

**Status:** v1.1 — build-ready specification (+ deployment/runtime requirements)
**Purpose:** A single coherent design spec, refined through user-journey walkthroughs. Two steps remain before any handoff to Claude Code: a technical-verification pass and a build-sequencing plan (see §13).
**Last updated:** 2026-05-31

---

## 1. Overview & Goals

A local tool for an Illustrious/Forge user to **explore, discover, save, and comparatively rank** combinations of *styles* — and to dial in their weights — scoped per checkpoint and sliceable by subject type.

**North star — low-friction free exploration that leaves something useful behind.** The primary experience is play ("show me cool things from what you know"; "what works on this subject"; "what weighting feels right"); rigorous experiment setup exists but is never required. Every reaction quietly accumulates into preference data, so the tool keeps getting better at surfacing what the user likes. Friction on the user's side is the enemy. (§13 sets the UX rules, feel, and QoL that serve this.)

**Fully local.** The tool makes **zero external calls** — it talks only to a local Forge instance (launched with `--api`). No cloud, no LLM, nothing leaves the machine. (An earlier optional LLM layer was cut as not worth its weight; the code stays structured so a local text hook could be added later, but it is out of this design.)

**Hardware reality.** A single image takes ~20–60s (full-quality judging: hires-fix + large base resolution). So generation and judging are **decoupled** — a background worker keeps a pool of ready images while the user always has something to react to — and the proactive part is **toggleable**.

---

## 2. Core Concepts (Glossary)

- **LoRA (registry entry)** — a known LoRA file: name, path, default weight, trigger words, and a **kind** {style | slider/effect | other}. Over-bake/normalize math applies only to additive *style* LoRAs; slider/effect LoRAs (e.g., a line-weight slider) are bidirectional and exempt. **Weights are unconstrained reals — negatives allowed.** Trigger words are an optional manual field — in practice they already live inside the Style strings the user pastes, so important ones are covered automatically (see §14).
- **Style** — a *reusable, user-pasted prompt fragment* (styles are added manually by copy/paste, and are largely artist-based). Stored as the literal **template string**; the tool auto-parses **weight-bearing slots** within it — `<lora:NAME:W>` and `(tag:W)` — into editable, sweepable knobs, linking LoRA slots to the registry by NAME. Simplest Style = one artist tag. An **optional negative-prompt fragment** field exists but is dormant (positive-only today). **No per-style categories** (the artist names carry the aesthetic); free-form notes only.
- **Combination** — a normalized (order-independent), **weighted** set of Styles. Differing weights make a *different* combination — which is what lets the tool double as a weight-tuning instrument. Carries a heuristic **display name** from its ingredients (e.g., "wlop + studio ghibli @0.7"), editable. Tracks a **parent** for lineage (weight-variants and ingredient-swaps are children).
- **Checkpoint** — a model file; a first-class dimension (rankings are checkpoint-scoped). **Owns its render settings** (sampler, scheduler, steps, CFG, clip-skip, hires-fix block, base width/height) because they're constant within a checkpoint but very different across them, **plus a default prompt** (quality tags / textual-embedding tokens, positive + negative, known to work with it). Importable from the user's existing Claude-made Forge extension that already stores per-checkpoint defaults + settings.
- **Render override** — the only settings commonly changed in-flight: **width/height** and **hires-fix on/off**. Surfaced as quick per-generation toggles on top of the checkpoint's fixed defaults.
- **Subject / Test Prompt** — image *content* (e.g., "1girl, standing, forest"), kept separate from style, tagged with a Content Category. Editing one mid-session creates a tracked **variant**.
- **Content Category** — a label on subjects ("soft portrait", "wide shot", "action"), always including a default **"everything else"**. Rankings filter by any subset, recomputed live. (Distinct from the dropped per-style categories.)
- **Prompt assembly** — every generation's prompt is layered: **positive** = `checkpoint.default_positive` + resolved Combination styles + Subject content; **negative** = `checkpoint.default_negative` + (dormant style negatives) + Subject negatives.
- **Generation / Image** — one render with full reproducible parameters; `generated` (via Forge API) or `imported` (parsed from a PNG). Can be flagged a **keeper**.
- **Comparison Group** — the unit within which 1-v-1 judging is valid: a set **generated together** in an experiment, or a batch **imported together** and declared comparable. Ratings still roll up to a global per-checkpoint ladder via shared combinations.
- **Match** — a 1-v-1 judgement within a comparison group. **Star rating** — an absolute 1–5 for an ungrouped singleton. **Veto** — a persistent "never show this again" (see §7.6).
- **Rating (ladder)** — computed on demand from the judgement log under a filter (§7.1); never a single stored truth.

---

## 3. System Architecture

**Optimized for reliability, speed, and Claude Code's ability to build and debug it** (not for the user's framework familiarity).

- **Single Python process: FastAPI** serving both a JSON-ish API and the UI.
- **SQLite** (via SQLAlchemy) — instant at this data scale, single-file, robust.
- **SQLite-backed job queue** (a `job` table + worker loop) so long Forge runs survive restarts.
- **No-build frontend:** server-rendered HTML + **HTMX** for interactions, **Alpine.js** for the few client-side bits (keyboard-driven voting, hover actions), and a CDN charting lib (e.g., Chart.js / uPlot) for ladders/tiers. One language, conventional patterns, bugs inspectable as plain HTML/Python — no bundler stack traces.
- Launches from a **double-clickable Windows executable** (windowed, no console) into the **system tray**; the server runs in-process and the user opens the UI in a browser — locally or from another device over Tailscale. The only slow thing is Forge generation, handled async. (Runtime + network detail below.)

```
[ Forge (--api) ] <--HTTP, local only--> [ FastAPI (single process) ]
                                  |  Forge client: txt2img (+ hires params), set-checkpoint, list models/samplers/loras
                                  |  PNG metadata parser (A1111 "parameters" chunk) for imports
                                  |  Background generation worker (toggleable auto-ahead; SQLite job queue; batch per ckpt)
                                  |  Style parser (template -> slots; normalization; exact import matching)
                                  |  Weight tuning: batch sweep (1D->2D) + Dial-In local search (hill-climb on A/B picks)
                                  |  Glicko-2 engine (replay judgements under a filter) + star-prior fusion + veto exclusion
                                  |  Matchmaker (uncertainty-targeted) + Explore engine (bandit; mix-size; constrained/seeded)
                                  |  SQLite via SQLAlchemy; serves images + UI
                                  v
                          [ Browser UI: HTMX + Alpine + CDN charts ]
                             Explore · LoRA registry · Style library · Combination builder · Subjects + Categories
                             Checkpoints (settings + default prompt) · Experiment + Weight-sweep setup · Weight Dial-In
                             Judge view (1-v-1 keyboard + stars + veto; blind w/ hover reveal; live tweak-and-regenerate)
                             Rankings dashboard (per ckpt; All-checkpoints w/ 2 lenses; category filter; per-prompt + averaged;
                               tier list; ingredient view; confidence; lineage; Rejected) · Import · copy-to-clipboard everywhere
```

**Packaging & runtime (desktop host).**
- Ships as a **Windows executable** (PyInstaller, windowed / no-console) launched by double-click — **no lingering terminal**. It runs the FastAPI/uvicorn server **in-process** (a background thread — *not* a child process, and *not* uvicorn reload/worker mode, which don't survive freezing) and lives in the **system tray**.
- **Tray menu:** open the UI in the browser; status (Forge connected? · N baking · M ready); pause/resume the generation queue; copy the local + tailnet URLs; **Quit** (clean shutdown of server + worker). Closing the browser doesn't stop it — only Quit does. **Single-instance** (a second launch focuses the running one).
- **Data directory:** the SQLite DB, images, and config live in a persistent, **configurable** writable folder (default a per-user location; user can point it at a chosen drive) — never inside the bundle.
- Libs: PyInstaller + `pystray` + Pillow; uvicorn run programmatically. [VERIFY@BUILD: frozen-uvicorn in-thread without reload; PyInstaller `datas` for templates/static.]

**Network exposure (Tailscale + local).**
- The **app→Forge** link is an outbound client call to `127.0.0.1:7860` (configurable local address) and is **independent** of how the app's own UI is exposed — making the UI reachable over Tailscale does **not** complicate the Forge connection; both run on this PC and talk directly over loopback.
- To reach the UI from other tailnet devices — **recommended:** keep the server on **localhost** and expose it with **`tailscale serve`** (tailnet-only, HTTPS, no LAN broadcast; tailnet membership is the auth). **Alternative:** bind the server to the **Tailscale interface IP** (or `0.0.0.0`) and hit the MagicDNS name / `100.x` address. Bind address is **configurable**, defaulting to a **tailnet-only** posture (the app has no auth and can drive generation, so avoid broadcasting on the wider LAN). [VERIFY@BUILD: exact `tailscale serve` invocation for the chosen port.]
- Multiple tailnet devices may connect at once (shared SQLite state); simultaneous use is tolerated, not specially optimized.

---

## 4. Data Model (representative fields; SQLite)

- **lora**: id, name, file_path, file_hash, default_weight, trigger_words, **kind {style|slider_effect|other}**, notes, scanned_at
- **style**: id, name, template_text, negative_text (dormant), normalized_text (underscore/space-folded, lowercased — for matching), notes, created_at
- **style_slot**: id, style_id, slot_type {lora|weighted_tag}, token, lora_id?, default_weight, position
- **combination**: id, display_name, normalized_key (sorted style_ids + resolved weights; unique), style_set_key (sorted style_ids, weights ignored — for style-set vetoes), parent_combination_id (lineage), notes, created_at
- **combination_style**: combination_id, style_id, weight_multiplier, slot_overrides(JSON)
- **checkpoint**: id, name, file_path, file_hash, base_family, **sampler, scheduler, steps, cfg_scale, clip_skip, base_width, base_height, hires_fix(JSON: enabled, upscaler, hires_steps, denoise, scale/target), extra_params(JSON), default_positive, default_negative**, notes, created_at
- **content_category**: id, name, is_default
- **test_prompt**: id, name, positive_content, negative_content, content_category_id, parent_prompt_id (variants), notes
- **comparison_group**: id, origin {generated|imported_batch}, experiment_id?, checkpoint_id, label, created_at
- **experiment**: id, name, checkpoint_id, seed_policy {matched|pooled}, seeds, overrides(JSON: width/height/hires_enabled), sweep_spec(JSON for 1D/2D weight exploration), notes, created_at
- **job**: id, experiment_id?, type {generate|import}, status {queued|running|done|error}, params(JSON), error_text, created_at, updated_at
- **generation**: id, combination_id?, checkpoint_id, test_prompt_id?, content_category_id, comparison_group_id?, seed, full_positive, full_negative, sampler, scheduler, steps, cfg_scale, width, height, hires_fix(JSON), image_path, thumb_path, source {generated|imported}, is_keeper(bool), raw_metadata, created_at
- **voting_session**: id, started_at, ended_at, note  *(= a Glicko rating period)*
- **match**: id, voting_session_id, comparison_group_id, checkpoint_id, content_category_id?, test_prompt_id?, generation_a_id, generation_b_id, combination_a_id, combination_b_id (denormalized for fast replay), winner {a|b|tie|skip}, created_at
- **star_rating**: id, voting_session_id, generation_id, combination_id?, checkpoint_id, content_category_id?, stars(1–5), created_at
- **veto**: id, scope {style_set|exact_combination}, combination_id?, style_set_key?, checkpoint_id? (null = all checkpoints), reason, created_at
- **rating_cache** *(optional perf)*: scope_key, combination_id, mu, rd, sigma, n_judgements, computed_at

---

## 5. Building Blocks

**5.1 LoRA registry.** Pulled from Forge's API (fallback: filesystem scan); trigger words an optional manual field (they typically live in the pasted Style strings already — §14). Every LoRA defaults to kind = *style*; the user only flips the handful of slider/effect LoRAs. Re-scan on demand.

**5.2 Styles.** Added by **pasting** — including a **bulk paste of a whole dynamic-prompting block** on first run. The block is Dynamic-Prompts alternation — **`{styleA|styleB|styleC|…}`** (curly-brace-wrapped, pipe-delimited) — so the splitter strips the outer braces and splits on top-level pipes (handling any Dynamic-Prompts weight prefixes), showing a **preview list** to fix the rare mis-split before committing. Each style stores its literal string; its LoRA and weighted-tag slots are parsed out and wired to the registry. No categories; free-form notes only.

**5.3 Combinations.** Normalized & de-duplicated by `normalized_key` (a one-word style matches only as its own comma-segment, so order and trivial formatting never create dupes). Lineage via `parent_combination_id`. Heuristic display name from ingredients, editable. Weight control is **hybrid**: a per-Style multiplier for everyday use, a "break out" power mode exposing each LoRA/tag weight, a visible **total style-LoRA weight** readout (sum of |weights| of `kind=style` LoRAs only), and a one-click **normalize**.

**5.4 Checkpoints.** Own their render settings and default prompt (§2). Importable from the user's existing Forge extension; a new checkpoint can also **copy settings + default prompt from a similar existing checkpoint** as a starting point. The two in-flight render overrides are width/height and hires-on/off.

**5.5 Subjects & Content Categories.** Subjects are content-only, category-tagged; "everything else" always exists. Imports default to "everything else" (content is never inferred). Editing a subject mid-session forks a variant.

---

## 6. Generation & the Job Queue

- **Decoupled from judging.** A background worker drains the SQLite job queue; the user is never blocked waiting on a render (imports and solo-star singletons fill any gap).
- **Toggleable auto-generate-ahead:** "keep N queued" (the expected everyday mode) maintains a buffer; off means generate only on explicit request.
- **One-shot pre-load:** "queue K images and ping me" — fire-and-forget; come back to a full judging deck (this is the "burn down a backlog" rhythm).
- **Batch per checkpoint** to avoid model-reload thrash. A single failed render is logged and skipped, never crashing the session. If the queue empties with auto-ahead off, the UI says so plainly and offers to keep-ahead or queue more.
- **Live tweak-and-regenerate** (active gens only): from the judge/compare view, edit the prompt and the hires-fix internals (on/off, upscaler, steps, denoise, scale) and re-queue. Edited prompts become tracked variants. Judging is always at **full quality** (no preview tier).
- **Forge specifics (see §14):** select the checkpoint *per request* via `override_settings` (Forge's stateful `/options` has persistence bugs); the hires key is `enable_hr` with `denoising_strength` > 0; hires-over-API is validated against the user's Forge build at startup, with a fallback path if it's broken on their build.

---

## 7. The Ranking Engine

**7.1 Judgement log as source of truth.** All matches and star ratings are the truth; **ratings are computed views** — pick a filter (checkpoint; category subset; one prompt; pairwise-only vs include-stars) and the relevant subset is replayed through Glicko-2 to produce a ladder, in milliseconds. Hence "filter categories → averaged score recalculates" is free. Vetoed combos are excluded/hidden but their history is kept.

**7.2 Glicko-2.** Each combination carries **Rating (μ)** (~1500 start), **Rating Deviation (RD)** (uncertainty — huge when new, shrinks with data, slowly grows back if uncompared), and **Volatility (σ)**. Each voting session is a rating period. ~40 lines of dependency-free Python or a tiny library. Chosen because single-user data is sparse and lumpy, and explicit uncertainty keeps the ladder honest.

**7.3 Two judging tracks + fusion.** **1-v-1 (Glicko)** inside comparison groups; **1–5 stars** for ungrouped singletons. They roll into one ladder with pairwise as the backbone: stars enter as an **informative prior** (a 5-star import starts higher but with high RD, so comparisons quickly overrule it) and optionally as **pseudo-comparisons** (a higher-starred image beats a lower-starred one in the same view). *Research basis:* fusing pairwise + absolute onto one scale is an established problem (Pérez-Ortiz et al., *From pairwise comparisons and rating to a unified quality scale*, Cambridge 2019); absolute category ratings are known to be biased/inconsistent (scale-interpretation, ceiling effects), so pairwise is primary and stars are mapped onto it rather than trusted equally.

**7.4 Comparison groups; per-prompt vs global.** 1-v-1 is offered only within a group (so the two images are genuinely comparable). Within-group, same-prompt matches feed that prompt's ladder *and* the global one; the global pools across prompts and propagates strength transitively through shared combinations. The matchmaker keeps the comparison graph connected so pooled order stays meaningful.

**7.5 Tier list.** Derived from a **conservative** estimate (`μ − k·RD`) so under-tested combos can't vault to S-tier. Bands are **quantiles within the current filter** with an **absolute floor** (S-tier requires a minimum conservative rating, so a thin/weak ladder can't crown a mediocre leader).

**7.6 Veto ("Reject this").** A persistent "don't do this again", available in **both** judging contexts with a hotkey. Default scope: **the style-set at any weights, on the current checkpoint**; modifiers: "only this exact weighting" and "all checkpoints". Effects: excluded from the explore engine, matchmaker, and sweeps; hidden by default in rankings/tiers (a Rejected list with easy un-veto); history preserved. A veto is an **exclusion flag, not** a synthetic Glicko loss; vetoing mid-1-v-1 ends that matchup unscored. (Mis-weighted ≠ bad: if it's merely off, the user dials in instead — §10.)

**7.7 Cross-checkpoint view.** Beyond per-checkpoint ladders, an **All-checkpoints** roll-up with, per combination, a **per-checkpoint breakdown** and a **consistency indicator**. Two sort lenses: **best on average** across checkpoints, and **most consistent / highest floor** (the lens for "trustworthy on whatever I load next"). Combos that prove to be **checkpoint-specialists** (strong on one merge) are surfaced and labeled automatically — so the view doubles as a discovery surface for a checkpoint's gems without combing each ladder separately. (Soft note: a combo using a LoRA trained for a different base may render oddly; the tool tracks this quietly but doesn't nag — it just shows up as a low score.)

---

## 8. Matchmaking & Exploration

- **Matchmaker (which pairs to judge).** Uncertainty-targeted within groups: prioritize high-RD combos, pair close-rated ones, keep the graph connected. Always allow **user-directed** ("compare these two") and **focus modes** ("settle the top 10", "just portraits", "firm up my rankings" — a focused pass on the least-certain combos).
- **Explore engine (what new things to generate).** Bandit **explore/exploit**: bias toward ingredients that have been winning while steadily throwing in wildcards (so promising-but-untested ingredients get a shot and the user keeps being surprised).
- **Mix-size control (per session).** Set how many styles combine: an exact count (1/2/3) or a range (1–2, 2–3, 1–3). "1" ranks individual ingredients; "2–3" is the combo sweet spot.
- **Subject mode (per session).** Default: stay on one subject until switched. Opt-in at session start: randomly rotate across the user's subjects (optionally a chosen subset).
- **Constrained / seeded explore (the targeted-discovery flow, no LLM).** Optionally restrict the engine's ingredient pool to a chosen subset of styles and/or pin a style, then set subject + mix size; the engine generates a focused candidate set to rank. The user curates the pool (what they're good at); the tool does the combinatorics + ranking.

---

## 9. Key User Flows (acceptance scenarios, condensed from the journey walkthroughs)

1. **Setup & library grooming.** First run: connect to Forge (graceful retry if it's down) → pull/select checkpoints, LoRAs (auto-read triggers; default kind=style, flag sliders) → **bulk-paste the style block** (auto-split + preview + commit) → import or copy per-checkpoint settings & default prompts → add a couple of subjects. Ongoing: rescan LoRAs, add/edit styles, fix kinds/triggers, rename/archive — same screens, no bulk.
2. **Cold-start import.** Manual batch import → choose batch type (**unrelated → stars**, or **comparable → a group for 1-v-1**) → parse metadata, strip checkpoint scaffold, **exact normalized segment-boundary match** against existing styles (cosmetic noise auto-absorbed; no fuzzy, no discovery, no disambiguation prompts) → matched images become combinations; unmatched land in a passive **Unmatched** list → fast star pass to **seed the ladder** before any new generation.
3. **Exploration & judging (flagship).** One-click Explore: pick checkpoint, subject mode, mix size (+ optional constrained pool). Judge from the ready pool — **1-v-1** (keyboard A/B/tie/skip), solo **stars** when no fair pair exists, **veto** the duds. **Blind by default** (judge the image); a **hover icon cluster** offers eye (reveal recipe/prompt), re-roll seed, veto, open dial-in, mark keeper. Stockpile via "keep N queued" or "queue K and ping me". Steer mid-flow (switch subject/checkpoint, drop into dial-in and return).
4. **Refining a promising combination.** From any image: **Dial-In** sub-screen (remembers your place, returns you). Tune weights by **hand** (sliders + before/after A/B on the retained prior render) or by **suggestion** (hill-climb your A/B picks); total-weight readout + normalize; re-roll seed. Commit saves a **lineage child**. **Ingredient swaps** spin off lineage variants compared head-to-head against the parent; the lineage view shows the family and which branch won. Mis-weighted → dial in; fundamentally wrong → veto.
5. **New-checkpoint shakedown + cross-checkpoint view.** Rescan → set up the new checkpoint (copy from a similar one / re-import) → **"run my top combos here"** to seed its ladder with high-signal candidates → judge → plus fresh Explore for checkpoint-specific finds. Later, flip the dashboard to **All-checkpoints** with the two lenses.
6. **Reviewing what you like.** The rankings dashboard at rest: tier list, scope + category filters (live recompute), per-prompt vs averaged, **ingredient view** (recurrence, polarizing ingredients, co-occurrence pairings, checkpoint-specific value), **confidence surfacing** (proven vs promising; thin-category honesty; "firm up my rankings" shortcut), lineage, the Rejected pile + un-veto.
7. **Grab-and-go retrieval.** Filter to checkpoint + category (or All-checkpoints/consistent), pick a top combo, **copy** (a button on every combination everywhere). Default copies the **style portion** (styles + dialed-in weights + inline `<lora:…>`), ready to drop into the user's prompt/dynamic block; full-assembly is an option. Heads-up if a referenced LoRA is missing.

---

## 10. Judge View & Weight Dial-In (UX detail)

- **Judge view:** image(s) large; recipe hidden by default; per-image hover cluster (eye / re-roll / veto / dial-in / keeper); keyboard-first.
- **Dial-In — friction-first (primary):** lead with the *assumed intent* as one big button — **"Test weights for me."** The app picks a sensible spread of weights itself and tests the **whole combination at each one uniformly** (every LoRA *and* tag set to the same value), then drops the user straight into judging to pick the look they like. It also makes plain it **recognizes the weights already present** (pre-weighted loras `<lora:X:0.8>`, weighted tags `(tag:0.8)`). Reweighting rule: bare tags get **wrapped**, existing weights get **replaced** — e.g. `<lora:MyLora:1> my_lora` @0.8 → `<lora:MyLora:0.8> (my_lora:0.8)`. (This is the §13 "lead with assumed intent, hide complexity" principle applied; it is universal — see CLAUDE.md.)
- **Dial-In — Advanced (out of sight until asked):** enter-from-anywhere, return-to-place; **manual** (per-Style multiplier + per-slot break-out sliders, live regenerate, before/after A/B) and **suggested** (guided local search hill-climbing the user's current-vs-candidate picks); total style-LoRA weight + normalize; commit → lineage child.
- **Batch sweep (systematic alternative):** 1D range → optional 2D grid around the winner; matched-seed for clean isolation; explosion guardrails (coarse-then-fine; size warning).

---

## 11. Retrieval & Export

- **v1: copy to clipboard**, from a button present on every combination throughout the app. Default = the **style portion** (styles + resolved weights + inline LoRAs); option = the **full assembled prompt** (checkpoint scaffold + styles + subject). Warns on missing LoRAs.
- **Later/Could:** Forge `styles.csv` line, structured JSON, wildcard file, "push into a Forge txt2img".

---

## 12. Feature Scope (MoSCoW — for build sequencing, not scope-cutting)

**Must:** Forge connection + model/sampler/LoRA discovery; LoRA registry (incl. kind); Style library (bulk paste/split + slot parsing + normalization); Combination builder (weights/dedupe/normalize/lineage); Checkpoints (own settings + default prompt + overrides) with extension/copy import; Subjects + Content Categories; prompt assembly; decoupled generation + toggleable auto-ahead + one-shot batch; Judge view (1-v-1 keyboard + stars + veto; blind + hover reveal); Glicko-2 engine w/ star-prior fusion + veto exclusion (per-checkpoint, per-prompt + averaged, multi-category live filter); tier list; rankings dashboard; deterministic import (cold-start); copy-to-clipboard; **windowed Windows .exe + system-tray host (no console)**; **Tailscale-reachable UI (tailnet-only by default) with the Forge link kept local**; **responsive, touch-first UI**.

**Should:** uncertainty-targeted matchmaker + bandit explore + mix-size + subject mode + constrained/seeded explore + focus modes; **Weight Dial-In** (manual + hill-climb suggestions, before/after A/B) and **batch sweep** (1D→2D); cross-checkpoint view (2 lenses + consistency + specialist surfacing); ingredient view; confidence surfacing + "firm up my rankings"; live tweak-and-regenerate (incl. hires); lineage view; search/filter; Rejected list + un-veto.

**Could:** best-of-N / drag-rank voting; recipe-mining from imports; per-image notes/flags; styles.csv / JSON / wildcard / push-to-Forge export; fully-unified probabilistic rating scale; base-incompatibility flags.

**Won't (now):** multi-user/cloud; training/upscaling/video; any LLM (cloud or local); vision models; folder-watch import; sending prompts/content anywhere.

---

## 13. UX Philosophy — Feel, Rules & Quality of Life

*This pass sets behavioral rules, the overall feel, and friction-reducing QoL — deliberately not specific widgets or layouts, which the build should shape.*

### 13.1 Experience pillars (the feel)
- **An instrument, not an admin panel.** The dominant verb is *react*, not *configure* — a tasting table you poke at, not a database you maintain.
- **Calm and low-stakes.** Nothing is a "project" to finish; stop anytime and lose nothing; every judgment is reversible. Play without fear of "messing up the data."
- **Responsive despite slow renders.** Decoupling means the UI never feels stuck — there's always something to react to while images bake.
- **Rigor stays backstage.** Glicko, comparison groups, rating periods never intrude during play; the machinery surfaces only when you go looking (the dashboard).
- **It learns you, quietly.** You feel the explore engine sharpen and the dashboard fill in, without being lectured about it.

### 13.2 The freeform ↔ focused spectrum (the core tension)
Loose exploration and deliberate tinkering are not two modes you toggle — they're a spectrum you slide along without friction. Three mechanisms keep both first-class:
- **Smart defaults, reachable overrides.** Everything has a sensible default so you can start instantly (the engine picks combos, seeds are random, checkpoints use their own settings). Every default is *one gesture away* from precise control (pin/constrain ingredients, lock a seed, override W/H + hires). Freeform costs zero setup; focus costs one reach.
- **Dive in, pop back.** From anywhere in the flow you can lock onto the thing in front of you — dial in its weights, branch a variant, inspect its lineage — and return to *exactly* where you were. A focused detour never costs you your place. (The Dial-In is the archetype; the pattern is universal.)
- **Saveable session shapes.** A session's configuration (checkpoint + subject mode + mix size + any constrained pool) can be saved and re-launched in one click. A focused setup, once found, becomes frictionless to re-enter.

### 13.3 Behavioral rules
1. **Never block on a render.** There is always something to react to; a dead spinner is never the only thing on screen.
2. **Reacting beats configuring.** No screen forces field-filling before you can play; configuration is optional and minimal.
3. **One primary action per moment.** The dominant interaction (pick A or B) is unmistakable; secondary actions recede into hover/keys.
4. **Keyboard for rhythm, hover for depth.** Repetitive judging is keyboard-first (no mouse travel); deeper per-item actions live in hover. Both always available.
5. **Reveal on demand, blind by default.** You judge the image; the recipe is one hover away, never forced on you.
6. **Honesty over false confidence.** Thin data is labeled tentative; undertested combos are flagged; the UI never dresses a guess as a verdict.
7. **Reversible and low-stakes.** Misclicks are cheap (undo the last judgment); vetoes un-veto; nothing is destructive.
8. **Always-on copy.** Any combination, anywhere, is one click to the clipboard; retrieval is never a special trip.
9. **The dashboard is the hub, not a destination.** Rankings are glanceable from wherever you are; "reviewing" is just lingering in them.
10. **Steering is always live.** Switch subject, checkpoint, mix size, or constrain the pool mid-session without restarting.
11. **Inline/side panels over interrupting modals.** Keep the flow unbroken.
12. **Friendly empty states.** First-run, empty queue, empty ladder all guide rather than show a blank panel.
13. **Responsive & touch-first.** The UI works on phone/tablet over the tailnet: every keyboard/hover action in the judge loop has a clear **tap equivalent** (tap the winning image; tap targets for star, veto, reveal, re-roll, keeper).

### 13.4 Quality-of-Life features
**Greasing freeform:**
- **Resume last session** on reopen (same checkpoint/subject/mode + queue status); no re-setup.
- **Session presets ("moods")** — save and one-click-launch recurring setups ("portrait noodling", "landscape 2–3 mix").
- **Undo stack** for judgments — fast voting without fear of misclicks.
- **Unobtrusive queue/status indicator** — always know what's baking and what's ready ("3 baking · 6 ready") without it dominating.
- **Quick keep-ahead toggle + buffer control** — throttle generation in one gesture.
- **Discoverable shortcut overlay** ("?") — power-user speed without a manual.

**Protecting focused tinkering:**
- **Quick "compare these two"** — from the dashboard, pit two specific combos head-to-head on a hunch (review → focused judging).
- **Lineage diff** — at a glance, what changed between a parent and child (which style/weight).
- **Seed lock + re-roll** — pin a seed for clean tinkering, or re-roll an unlucky draw, from the image itself.
- **Batch actions in the dashboard** — multi-select combos to veto, copy, or re-queue for testing.
- **Peek params** — reveal the full assembled prompt + seed + resolved weights on demand.

**Cross-cutting:**
- **Keeper/favorite** — bookmark a *great image itself* (distinct from a combo's rank), with a keepers gallery to find it again.
- **Quick notes/flags** on an image or combo ("great colors", "bad hands") for your own memory.
- **Gentle staleness nudge** (optional) — "haven't compared X in a while" once its certainty has decayed, feeding the "firm up" flow.
- **"Why this?" (optional, on demand)** — the explore engine can explain a pick ("building on wlop" / "wildcard") if asked; never volunteered.

---

## 14. Technical Verification — Findings & Remaining Inputs

*Researched against current Forge/A1111 sources; resolves the prior [VERIFY@SPEC] tags. Forge differs from A1111 in places — findings are Forge-aware.*

**Forge API (confirmed).** Forge serves the A1111-compatible `/sdapi/v1` API **only when launched with `--api`** (most "endpoints missing from /docs" reports are a missing `--api` or a docs-listing quirk; the endpoints work). Available: `txt2img`, `img2img`, `options`, `sd-models`, `samplers`, `schedulers`, `upscalers`, `loras`, `sd-vae`, `embeddings`, `png-info`, `progress`, `interrupt`. We build a thin purpose-built Forge client over these (the `webuiapi` PyPI client is a useful reference, but depending on it is riskier than a small client, since Forge compatibility isn't guaranteed across versions).

**Checkpoint switching — use per-request `override_settings`.** Set the model via the `txt2img` payload `override_settings: {"sd_model_checkpoint": "<name|filename|hash>"}` rather than a stateful POST to `/options`, because **Forge has had bugs where `/options` changes don't persist into subsequent `txt2img` calls**. Per-request override is more reliable; batching all work for one checkpoint still avoids redundant reloads.

**txt2img + hires-fix parameters.** Core: `prompt`, `negative_prompt`, `sampler_name`, `scheduler`, `steps`, `cfg_scale`, `width`, `height`, `seed`, `batch_size`, `n_iter`, `override_settings`. Hires: `enable_hr` (bool — the key is `enable_hr`, **not** `hires_fix`), `denoising_strength` (**must be > 0** or the second pass is a no-op), `hr_scale` *or* `hr_resize_x/y`, `hr_upscaler`, `hr_second_pass_steps`, optional `hr_sampler_name`/`hr_scheduler`. Response: `images` (base64), `info` (JSON incl. the resolved seed), `parameters`.
- ⚠️ **Biggest integration risk — validate on the user's Forge build:** hires-fix over the API has been reported **not to upscale on some Forge builds** (image stays at base resolution). Since the user judges at full quality *with* hires, this matters most. Build-time check: run one hires `txt2img` and confirm the returned image is the upscaled size. Fallbacks if broken: (a) two-step generate → API `img2img`/`extras` upscale; (b) update Forge; (c) explore at base res, hires only the keepers. Decide after validating.

**Import / metadata.** A1111/Forge embeds generation data in the PNG `parameters` text chunk: the prompt, then `Negative prompt:`, then a params line (`Steps`, `Sampler`, `Schedule type`, `CFG scale`, `Seed`, `Size`, `Model hash`, `Model`, `Denoising strength`, `Hires upscale/upscaler/steps`, `Lora hashes`, `Version`, …). Parse directly (or via `/sdapi/v1/png-info`). **Validate the parser against a sample of the user's actual Forge PNGs** (Forge metadata has minor quirks). LoRAs appear inline as `<lora:name:weight>` in the prompt — reliable for our exact-match import.

**LoRA trigger words — manual, and mostly already covered.** Trigger words are **not** reliably in the `.safetensors` file, and (per the user) don't need auto-detection: they're an optional manual field on a LoRA, and in practice already live inside the pasted Style strings, so the important ones come along for free. **No sidecar/header scraping to build.** §2 and §5.1 updated to match.

**Glicko-2 — vendor in-house.** Mature libraries exist (`glicko2` (sublee, MIT), `skelo` (Elo+Glicko2, time-aware, sklearn-style), `pyglicko2`), but the algorithm is ~40–80 lines and we need custom behavior anyway (star-prior seeding, pseudo-comparisons, `μ − k·RD` for tiers, replay-under-filter). Recommend a small **in-house implementation** validated against a known library's outputs, rather than depending on a low-maintenance single-purpose package.

**Stack libraries.** FastAPI, SQLAlchemy + SQLite, HTMX, Alpine.js, and a charting lib (Chart.js or uPlot) — all stable; exact versions pinned at build time (they may have moved since this writing).

**Bespoke inputs — resolved.**
1. **Checkpoint-defaults extension:** the user gives Claude Code the storage **location** at build time; Claude Code inspects the format there and writes the importer (M0). No format spec needed now.
2. **Style block:** confirmed Dynamic-Prompts alternation — `{styleA|styleB|styleC|…}`. Bulk-split handled accordingly.

**To validate on your Forge build (first thing in the build):**
- Hires-fix over the API actually upscales (the risk above).
- `override_settings` checkpoint switching loads the intended model for the request.

**Also validate at build (runtime / network):** the frozen exe runs uvicorn in-thread with no console and the tray host works; the configurable bind/exposure makes the UI reachable from another tailnet device (via `tailscale serve` or a Tailscale-IP bind) while the Forge link stays on loopback.

**Deferred — dedicated UX layout/feel pass** (§13; revisited after first real use).

**To produce next — Build Sequencing / Milestones** for Claude Code (e.g., M1 data model + Forge client + registries + the two validations; M2 generation + queue + judge view + Glicko ladder; M3 explore/matchmaker + dial-in + import; M4 cross-checkpoint + ingredient/confidence views + export).

---

## 15. Build Sequencing / Milestones (for Claude Code)

Built bottom-up, with the two Forge integration risks (§14) validated **before** anything depends on them, and a genuinely usable end-to-end slice by M2. Each milestone is independently runnable and manually verifiable. Section refs point to the detail.

**M0 — Foundations & risk validation** *(de-risk first)*
- Skeleton: FastAPI single process, SQLite + SQLAlchemy, the full data model (§4), one-command run, a stub page. Keep a **data/service core** cleanly separate from HTMX views (so the core stays reusable/swappable).
- Thin Forge client (§3, §14): connect; list checkpoints/samplers/upscalers/LoRAs; `txt2img` with `override_settings`.
- **Blocking validations (§14):** (a) hires-fix over the API actually upscales on the user's Forge build — if not, choose a fallback *now*; (b) `override_settings` checkpoint switching loads the intended model.
- Checkpoint-defaults importer: point at the user-provided extension location, inspect its format, build the importer.
- From day one: an **external, configurable data directory** (DB + images + config outside any bundle) and a **configurable server bind/exposure** (default tailnet-only) — these underpin the packaged/tray + Tailscale requirements (§3).
- *Exit:* app runs; a hires `txt2img` round-trips at the correct size (or a fallback is chosen); registries populate from Forge; checkpoints import their defaults.

**M1 — Building blocks (the library)** (§5)
- LoRA registry (Forge scan/import; manual `kind` + optional manual triggers — no scraping).
- Style library: paste-a-block bulk import (`{a|b|c}` split + preview), slot parsing (LoRAs + weighted tags), normalization.
- Combinations: build, normalize/dedupe, weights (per-Style multiplier + break-out + total/normalize), lineage, heuristic names.
- Checkpoints: settings + default prompt (+ importer), copy-from-similar.
- Subjects + content categories; prompt assembly (§2).
- *Exit:* the user can stand up their whole library, and the tool assembles a valid prompt for any (combination, subject, checkpoint).

**M2 — Generate · judge · rank (first usable slice)** (§6, §7, §9 flow 3, §10)
- Generation through the job queue: background worker, batch per checkpoint, error handling; decoupled; toggleable auto-ahead + one-shot batch.
- Judge view: 1-v-1 keyboard + stars + veto; blind + hover (reveal / re-roll / keeper); comparison groups. **Responsive & touch-first** (usable on phone over Tailscale — tap equivalents for every keyboard/hover action).
- Glicko-2 (in-house, §7 + §14): judgement log as truth; ratings computed under filter; star-prior fusion; veto exclusion; conservative tiering.
- Rankings dashboard v1: per-checkpoint ladder + tier list + content-category live filter.
- Copy-to-clipboard (style portion).
- *Exit:* generate → judge → watch a live ranking form, end-to-end on one checkpoint. Genuinely usable.

**M3 — Exploration intelligence · refinement · import** (§8, §9 flows 2/4, §10)
- Explore engine: bandit explore/exploit; mix-size; subject mode; constrained/seeded explore.
- Matchmaker: uncertainty-targeted; focus modes ("firm up", "settle top 10", "just X").
- Weight Dial-In (manual + hill-climb suggestions, before/after A/B, return-to-place) + batch sweep (1D→2D).
- Import: manual batch; metadata parse (validate on the user's PNGs); exact normalized segment-boundary matching; Unmatched list; batch type (stars vs comparable); cold-start.
- Live tweak-and-regenerate.
- *Exit:* the full explore / discover / refine experience; cold-start import seeds the ladder.

**M4 — Insight, breadth & polish** (§7.7, §9 flows 5/6/7, §13.4)
- Cross-checkpoint view (two lenses + consistency + specialist surfacing).
- Ingredient view; confidence surfacing + "firm up my rankings"; lineage view; Rejected list + un-veto.
- QoL set: resume last session, session presets, undo stack, queue indicator, "?" overlay, quick "compare these two", dashboard batch actions, peek-params, keeper gallery, notes/flags.
- Package as a windowed Windows **.exe** with a **system-tray host** (no console; in-thread uvicorn; single-instance; tray menu per §3); confirm **Tailscale reachability** (recommend `tailscale serve`) from another device, and the frozen-uvicorn runtime.
- *Exit:* the complete v1 vision.

**After M4:** the deferred **UX layout/feel pass** (§13, once there's real usage to react to); then optional "Could" items (best-of-N, recipe-mining, extra export formats, …) as desired.

### Build notes & principles
- **Front-load the Forge validations** (M0) — they gate the architecture; don't build the judge loop on hires before it's confirmed (or a fallback chosen).
- **Develop against fixtures, not live renders.** Since generation is 20–60s, build the judge/rank/dashboard against a cached set of sample images (and synthetic match data for the Glicko math) so development isn't bottlenecked on generation.
- **Vendor Glicko-2** and validate its output against `glicko2`/`skelo` on a known sequence.
- **Keep the data/service core separate** from the HTMX/Alpine views, so the frontend could be swapped later without touching the engine.
- **Fully local, always** — no external calls anywhere; the only network target is the local Forge API.
- Each milestone ships runnable; prefer manual verifiability, but unit-test the **ranking math** and the **import parser** (logic-heavy, easy to get subtly wrong).

---

## 16. Changelog
- **v1.1 (2026-05-31):** Added deployment/runtime requirements (§3): windowed Windows .exe + system-tray host (no lingering console; in-thread uvicorn; single-instance; external configurable data dir); UI reachable over Tailscale (recommend `tailscale serve`, tailnet-only by default) while the app→Forge link stays on loopback and independent; responsive/touch-first UI (§13 rule 13). Threaded into the build plan (M0 data-dir/bind, M2 touch judge view, M4 packaging/tray/Tailscale) and MoSCoW Must.
- **v1.0 (2026-05-31):** Build-ready. Final inputs folded in: LoRA triggers are manual (no scraping); checkpoint-defaults importer deferred to build-time inspection at a user-given path; style-block split confirmed as `{a|b|c}` Dynamic-Prompts alternation. Added §15 Build Sequencing (M0 de-risk + foundations → M1 building blocks → M2 generate/judge/rank usable slice → M3 explore/refine/import → M4 insight/breadth/QoL) + build notes (front-load Forge validations; develop against fixtures; vendor+validate Glicko-2; separate core from views; fully local). Remaining: deferred UX layout/feel pass + two build-time Forge validations.
- **v0.9 (2026-05-31):** Technical verification pass (§14): confirmed Forge serves /sdapi only with --api; switched checkpoint selection to per-request override_settings (Forge /options persistence bug); documented txt2img+hires params and flagged the Forge hires-over-API risk + fallbacks; specified PNG-metadata parsing (validate on user's PNGs); corrected LoRA trigger-word sourcing (sidecars > header > manual, no online lookup); chose in-house Glicko-2. Remaining: two bespoke inputs (extension format, style-block sample) + two build-time Forge validations.
- **v0.8 (2026-05-31):** Added §13 UX Philosophy — experience pillars, the freeform<->focused spectrum (smart-defaults/reachable-overrides; dive-in/pop-back; saveable session shapes), 12 behavioral rules, and a QoL set (resume, presets, undo, queue indicator, quick-compare, lineage diff, seed lock, batch actions, keeper/favorites, notes, optional staleness nudge & 'why this?'). Renumbered trailing sections.
- **v0.7 (2026-05-31):** Consolidated specification — all journey-phase parking-lot deltas folded into the body; reads as one coherent spec. Captures: fully-local (LLM dropped); checkpoints own render settings + default prompt + prompt assembly; styles as pasted templates w/ bulk-split; exact non-fuzzy import + Unmatched list; mix-size + subject-mode + constrained/seeded explore; decoupled/toggleable generation; Glicko-2 + two-track fusion + veto + cross-checkpoint two-lens view + specialist surfacing; Dial-In (manual + hill-climb) + batch sweep; ingredient + confidence dashboard views; copy-to-clipboard retrieval. Remaining: verification pass + UX pass + build sequencing (§14).
- **v0.1–v0.6.7:** Iterative design + seven user-journey walkthroughs (history condensed).
