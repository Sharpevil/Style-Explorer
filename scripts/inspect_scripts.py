"""Inspect Forge's txt2img scripts to assess Dynamic Prompts / Regional Prompter
API support. Prints the alwayson script list + the arg schema for the ones we care about."""
from __future__ import annotations

from app.forge import make_client


def main() -> None:
    c = make_client()
    scripts = c.get_scripts()
    txt2img = scripts.get("txt2img") or []
    print(f"txt2img scripts ({len(txt2img)}):")
    for name in txt2img:
        print("  -", name)

    targets = ("regional", "dynamic", "prompt")
    info = c.get_script_info()
    print("\n--- script-info for matches ---")
    for s in info:
        name = (s.get("name") or "").lower()
        if not any(t in name for t in targets):
            continue
        if not s.get("is_alwayson") and "regional" not in name and "dynamic" not in name:
            continue
        print(f"\n### {s.get('name')}  (alwayson={s.get('is_alwayson')} img2img={s.get('is_img2img')})")
        for i, arg in enumerate(s.get("args") or []):
            label = arg.get("label") if isinstance(arg, dict) else arg
            print(f"   arg[{i}] {label!r}")


if __name__ == "__main__":
    main()
