"""Probe Regional Prompter over the API: dump its alwayson arg schema, then attempt
a minimal 2-region render and report whether RP ran (from the returned metadata only —
no image is saved or opened)."""
from __future__ import annotations

import json

from app.forge import make_client


def main() -> None:
    c = make_client()
    info = c.get_script_info()
    rp = next((s for s in info if (s.get("name") or "").lower() == "regional prompter"), None)
    if rp is None:
        raise SystemExit("Regional Prompter not found in script-info")

    args_meta = rp.get("args") or []
    print(f"Regional Prompter: {len(args_meta)} args")
    labels = []
    defaults = []
    for i, a in enumerate(args_meta):
        if isinstance(a, dict):
            labels.append(a.get("label") or "")
            defaults.append(a.get("value"))
            print(f"  [{i}] label={a.get('label')!r} default={a.get('value')!r} "
                  f"type={a.get('type')!r} choices={a.get('choices')!r}")
        else:
            labels.append("")
            defaults.append(None)
            print(f"  [{i}] {a!r}")

    # Build args from defaults, override only what we need for a 2-column test.
    args = list(defaults)

    def setarg(substr: str, val) -> int:
        for i, lbl in enumerate(labels):
            if lbl and substr.lower() in lbl.lower():
                args[i] = val
                return i
        return -1

    args[0] = True  # 'Regional Prompter' active
    print("\noverrides:",
          "active=0", "split=", setarg("Main Splitting", "Columns"),
          "ratio=", setarg("Divide Ratio", "1,1"),
          "genmode=", setarg("Generation Mode", "Attention"))

    payload = {
        "prompt": "masterpiece, best quality BREAK a red dress BREAK a blue sky",
        "negative_prompt": "",
        "steps": 8,
        "width": 512,
        "height": 512,
        "sampler_name": "Euler a",
        "seed": 1,
        "alwayson_scripts": {"Regional Prompter": {"args": args}},
    }
    try:
        resp = c.txt2img(payload)
    except Exception as e:  # noqa: BLE001
        print("\nRESULT: FAILED ->", str(e)[:400])
        return

    info_str = resp.get("info", "")
    d = json.loads(info_str) if isinstance(info_str, str) else {}
    itext = (d.get("infotexts") or [""])[0]
    rp_bits = [seg.strip() for seg in itext.split(",") if "RP " in seg or seg.strip().lower().startswith("rp")]
    print("\nRESULT: render OK, image returned =", bool(resp.get("images")))
    print("RP metadata present in result =", bool(rp_bits))
    for b in rp_bits[:25]:
        print("   ", b)


if __name__ == "__main__":
    main()
