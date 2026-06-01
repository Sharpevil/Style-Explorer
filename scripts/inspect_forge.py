"""Print the shape of Forge discovery endpoints (loras, embeddings, samplers, ...)."""
from __future__ import annotations

import json

from app.forge import make_client


def show(label: str, value, n: int = 2) -> None:
    if isinstance(value, list):
        print(f"\n{label}: list[{len(value)}]")
        print(json.dumps(value[:n], indent=2, default=str)[:1400])
    elif isinstance(value, dict):
        print(f"\n{label}: dict keys={list(value.keys())[:12]}")
        print(json.dumps({k: value[k] for k in list(value)[:n]}, indent=2, default=str)[:1400])
    else:
        print(f"\n{label}: {type(value)} {value!r}")


def main() -> None:
    c = make_client()
    show("loras", c.get_loras())
    show("embeddings", c.get_embeddings())
    show("samplers", c.get_samplers(), n=3)
    show("schedulers", c.get_schedulers(), n=3)


if __name__ == "__main__":
    main()
