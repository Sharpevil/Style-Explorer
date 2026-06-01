"""M0 blocking Forge validations (design §14, §15).

Run once the local Forge is launched with ``--api``:

    python -m scripts.validate_forge

Checks the two integration risks that gate the architecture:

  A. **Hires-fix over the API actually upscales.** On this Forge build the payload
     must include ``hr_additional_modules`` (auto-injected by ForgeClient.txt2img)
     or the hires path 500s with ``TypeError: ... 'NoneType' is not iterable``.
     With it, hires upscales correctly. If this ever FAILS, choose a fallback
     (§14): (a) two-step generate -> img2img/extras upscale; (b) update Forge;
     (c) explore at base res, hires only keepers.

  B. **``override_settings`` checkpoint switching loads the intended model.**
     Per-request override (not stateful ``/options``). Reliable for real switches.
     Known narrow failures we route around: fp8-mixed checkpoints Forge can't load
     ("Failed to recognize model type!"), and the occasional state error when
     overriding to the model the Gradio UI loaded at startup.

Saves the produced images under ``<data_dir>/validation/`` for eyeballing.
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path

from PIL import Image

from app.config import get_settings
from app.forge import make_client
from app.forge.client import ForgeError


def _decode_image(b64: str) -> Image.Image:
    if b64.strip().startswith("data:") and "," in b64[:32]:
        b64 = b64.split(",", 1)[1]
    return Image.open(io.BytesIO(base64.b64decode(b64)))


def _parse_info(resp: dict) -> dict:
    info = resp.get("info")
    if isinstance(info, str):
        try:
            return json.loads(info)
        except json.JSONDecodeError:
            return {}
    return info or {}


def _save(img: Image.Image, name: str) -> Path:
    out_dir = get_settings().data_dir / "validation"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    img.save(path)
    return path


def _curated_first(titles: list[str], current: str | None) -> list[str]:
    """Order titles so the user's curated checkpoint-defaults set comes first
    (more likely loadable + meaningful), excluding the currently-loaded model."""
    keys: list[str] = []
    path = get_settings().checkpoint_defaults_path
    if path and Path(path).exists():
        try:
            from app.core.checkpoint_defaults import parse_file

            keys = [p.key for p in parse_file(path)]
        except Exception:  # noqa: BLE001
            keys = []

    def is_curated(t: str) -> bool:
        tl = t.lower()
        return any(k.lower() in tl for k in keys)

    pool = [t for t in titles if t and t != current]
    return [t for t in pool if is_curated(t)] + [t for t in pool if not is_curated(t)]


def find_switchable(client, ordered: list[str], need: int = 2, max_probe: int = 25):
    """Probe override_settings switching: return (good_titles, results).

    A tiny gen per candidate; some models can't be loaded by this Forge build
    ("Failed to recognize model type!") and are skipped. This doubles as
    Validation B — a successful probe means switching loaded the requested model.
    """
    good: list[str] = []
    results: list[tuple[str, str | None, str | None]] = []
    for t in ordered[:max_probe]:
        payload = {
            "prompt": "a blue cube", "steps": 2, "width": 192, "height": 192,
            "sampler_name": "Euler a", "seed": 7,
            "override_settings": {"sd_model_checkpoint": t},
        }
        try:
            resp = client.txt2img(payload)
        except ForgeError as e:
            results.append((t, None, str(e)[-90:]))
            continue
        used = _parse_info(resp).get("sd_model_name", "") or ""
        results.append((t, used, None))
        if used and used in t:
            good.append(t)
            if len(good) >= need:
                break
    return good, results


def _pick_upscaler(client) -> str:
    names = [u.get("name") for u in client.get_upscalers()]
    for want in ("R-ESRGAN 4x+ Anime6B", "4x-UltraSharp", "R-ESRGAN 4x+"):
        if want in names:
            return want
    return next((n for n in names if n not in ("None", "Lanczos", "Nearest")), "Latent")


def validate_hires(client, target_model: str, upscaler: str) -> bool:
    print("\n=== Validation A: hires-fix over the API upscales ===")
    base = 512
    scale = 2.0
    payload = {
        "prompt": "a red apple on a wooden table",
        "steps": 6,
        "cfg_scale": 5,
        "width": base,
        "height": base,
        "sampler_name": "Euler a",
        "seed": 1234,
        "enable_hr": True,            # NOT "hires_fix"
        "denoising_strength": 0.4,    # MUST be > 0
        "hr_scale": scale,
        "hr_second_pass_steps": 6,
        "hr_upscaler": upscaler,
        # hr_additional_modules: [] is auto-injected by the client.
        "override_settings": {"sd_model_checkpoint": target_model},
    }
    try:
        resp = client.txt2img(payload)
    except ForgeError as e:
        print(f"  FAIL: txt2img errored: {e}")
        return False
    imgs = resp.get("images") or []
    if not imgs:
        print("  FAIL: no image returned")
        return False
    img = _decode_image(imgs[0])
    expected = int(base * scale)
    path = _save(img, "hires_check.png")
    print(f"  upscaler={upscaler!r} base={base}x{base} scale={scale} -> expected ~{expected}x{expected}")
    print(f"  actual={img.width}x{img.height}  (saved {path})")
    if img.width >= expected and img.height >= expected:
        print("  PASS: image was upscaled.")
        return True
    if img.width > base or img.height > base:
        print("  PARTIAL: upscaled but not to expected size — inspect the image.")
        return True
    print("  FAIL: image stayed at base resolution — pick a fallback (§14).")
    return False


def main() -> None:
    client = make_client()
    st = client.status()
    print(f"Forge: reachable={st.reachable} api_enabled={st.api_enabled} :: {st.detail}")
    if not st.ok:
        print("\nCannot validate: launch Forge with the --api flag, then re-run.")
        raise SystemExit(2)

    titles = [m["title"] for m in client.get_sd_models()]
    current = client.get_options().get("sd_model_checkpoint")
    print(f"Models available: {len(titles)} (current: {current})")

    print("\n=== Validation B: override_settings checkpoint switch ===")
    ordered = _curated_first(titles, current)
    good, results = find_switchable(client, ordered, need=2)
    n_unloadable = sum(1 for _, used, err in results if err and "recognize model type" in (err or ""))
    for t, used, err in results:
        if err is None:
            print(f"  [OK]  {t}\n          -> used={used!r}")
        else:
            print(f"  [skip] {t}  ({err})")
    b = len(good) >= 1
    print("  PASS." if b else "  FAIL: no model switched correctly via override_settings.")
    if n_unloadable:
        print(f"  note: {n_unloadable} model(s) couldn't be loaded by this Forge build "
              f"(\"Failed to recognize model type!\") — skipped.")

    upscaler = _pick_upscaler(client)
    target = good[0] if good else (ordered[0] if ordered else current)
    a = validate_hires(client, target, upscaler)

    print("\n================ SUMMARY ================")
    print(f"  A hires upscales:           {'PASS' if a else 'FAIL'}")
    print(f"  B override_settings switch: {'PASS' if b else 'FAIL'}")
    if not a:
        print("\n  ACTION: hires-over-API failed — choose a fallback before M2 (§14).")
    raise SystemExit(0 if (a and b) else 1)


if __name__ == "__main__":
    main()
