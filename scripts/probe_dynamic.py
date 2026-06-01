"""Does Forge's Dynamic Prompts extension process prompts sent over the API?
Sends a raw {a|b} alternation (no client-side resolution) and checks whether the
prompt Forge actually used was resolved. Reads only metadata; image not saved."""
from __future__ import annotations

import json

from app.forge import make_client


def main() -> None:
    c = make_client()

    info = c.get_script_info()
    dp = next((s for s in info if (s.get("name") or "").lower().startswith("dynamic prompts")), None)
    if dp and dp.get("args"):
        a0 = dp["args"][0]
        print("Dynamic Prompts 'enabled' default:", a0.get("value") if isinstance(a0, dict) else a0)

    sent = "zqx {alphaword|bravoword} qwz"
    payload = {"prompt": sent, "steps": 4, "width": 256, "height": 256,
               "sampler_name": "Euler a", "seed": 5}
    resp = c.txt2img(payload)
    d = json.loads(resp["info"]) if isinstance(resp.get("info"), str) else {}
    used_prompt = (d.get("infotexts") or [""])[0].split("\n")[0]
    echoed = d.get("prompt", "")
    print("sent prompt :", sent)
    print("info.prompt :", echoed[:120])
    print("used (infotext):", used_prompt[:120])
    resolved = "{alphaword|bravoword}" not in used_prompt and (
        "alphaword" in used_prompt or "bravoword" in used_prompt
    )
    print("=> Dynamic Prompts resolved {a|b} over the API:", resolved)


if __name__ == "__main__":
    main()
