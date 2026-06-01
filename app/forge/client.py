"""A thin, purpose-built Forge client over ``/sdapi/v1`` (design §3, §14).

We deliberately do *not* depend on the ``webuiapi`` PyPI client: Forge
compatibility isn't guaranteed across versions, so a small client we control is
lower-risk (§14).

Design decisions baked in here:
  * **Checkpoint switching uses per-request ``override_settings``**, never a
    stateful POST to ``/options`` (Forge has had bugs where ``/options`` changes
    don't persist into subsequent ``txt2img`` calls — §6, §14).
  * **Hires key is ``enable_hr``** (not ``hires_fix``) and ``denoising_strength``
    must be > 0 or the second pass is a no-op (§14).
  * ``status()`` never raises — it distinguishes *unreachable* from
    *reachable-but-no-``--api``* (sdapi routes 404) so the UI can give a precise
    first-run message and retry gracefully (§9 flow 1).

The client is synchronous (used from the background worker thread and, via the
threadpool, from request handlers).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import httpx


class ForgeError(RuntimeError):
    """Raised when a Forge API call fails (connection or HTTP error)."""


@dataclass
class ForgeStatus:
    reachable: bool                 # the Forge web server answered at all
    api_enabled: bool               # /sdapi/v1 routes are registered (--api)
    model_count: Optional[int] = None
    current_model: Optional[str] = None
    detail: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.reachable and self.api_enabled


class ForgeClient:
    def __init__(
        self,
        base_url: str,
        timeout: float = 600.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport  # injected in tests (httpx.MockTransport)

    # ----- low-level helpers -------------------------------------------------
    def _client(self, timeout: Optional[float] = None) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=timeout or self.timeout,
            transport=self._transport,
        )

    @staticmethod
    def _body_snippet(resp: httpx.Response, limit: int = 600) -> str:
        try:
            text = resp.text
        except Exception:  # noqa: BLE001
            return ""
        return text[:limit].replace("\n", " ")

    def _get(self, path: str, *, timeout: Optional[float] = None) -> Any:
        try:
            with self._client(timeout) as c:
                r = c.get(path)
                r.raise_for_status()
                return r.json()
        except httpx.HTTPStatusError as e:  # noqa: PERF203
            raise ForgeError(
                f"GET {path} -> HTTP {e.response.status_code}: {self._body_snippet(e.response)}"
            ) from e
        except httpx.HTTPError as e:
            raise ForgeError(f"GET {path} failed: {e}") from e

    def _post(self, path: str, payload: dict, *, timeout: Optional[float] = None) -> Any:
        try:
            with self._client(timeout) as c:
                r = c.post(path, json=payload)
                r.raise_for_status()
                return r.json()
        except httpx.HTTPStatusError as e:
            raise ForgeError(
                f"POST {path} -> HTTP {e.response.status_code}: {self._body_snippet(e.response)}"
            ) from e
        except httpx.HTTPError as e:
            raise ForgeError(f"POST {path} failed: {e}") from e

    # ----- connectivity / status (never raises) ------------------------------
    def status(self) -> ForgeStatus:
        """Probe Forge without raising. Distinguishes unreachable vs no-``--api``."""
        # 1) Is the web server up at all? Cheap probe.
        reachable = False
        for probe in ("/internal/ping", "/"):
            try:
                with self._client(timeout=5.0) as c:
                    resp = c.get(probe)
                if resp.status_code < 500:
                    reachable = True
                    break
            except httpx.HTTPError:
                continue
        if not reachable:
            return ForgeStatus(
                reachable=False,
                api_enabled=False,
                detail=f"Forge not reachable at {self.base_url}. Is it running?",
            )

        # 2) Are the sdapi routes registered (i.e. launched with --api)?
        try:
            with self._client(timeout=10.0) as c:
                resp = c.get("/sdapi/v1/sd-models")
            if resp.status_code == 404:
                return ForgeStatus(
                    reachable=True,
                    api_enabled=False,
                    detail=(
                        "Forge is running but the API is disabled. "
                        "Relaunch Forge with the --api command-line flag."
                    ),
                )
            resp.raise_for_status()
            models = resp.json()
            current = None
            try:
                opts = self._get("/sdapi/v1/options", timeout=10.0)
                current = opts.get("sd_model_checkpoint") if isinstance(opts, dict) else None
            except ForgeError:
                current = None
            return ForgeStatus(
                reachable=True,
                api_enabled=True,
                model_count=len(models) if isinstance(models, list) else None,
                current_model=current,
                detail="Connected.",
            )
        except httpx.HTTPError as e:
            return ForgeStatus(
                reachable=True,
                api_enabled=False,
                detail=f"Forge reachable but API check failed: {e}",
            )

    # ----- discovery ---------------------------------------------------------
    def get_sd_models(self) -> list[dict]:
        return self._get("/sdapi/v1/sd-models", timeout=30.0)

    def get_samplers(self) -> list[dict]:
        return self._get("/sdapi/v1/samplers", timeout=30.0)

    def get_schedulers(self) -> list[dict]:
        return self._get("/sdapi/v1/schedulers", timeout=30.0)

    def get_upscalers(self) -> list[dict]:
        return self._get("/sdapi/v1/upscalers", timeout=30.0)

    def get_loras(self) -> list[dict]:
        return self._get("/sdapi/v1/loras", timeout=30.0)

    def get_embeddings(self) -> dict:
        return self._get("/sdapi/v1/embeddings", timeout=30.0)

    def get_options(self) -> dict:
        return self._get("/sdapi/v1/options", timeout=15.0)

    def get_vaes(self) -> list[dict]:
        return self._get("/sdapi/v1/sd-vae", timeout=30.0)

    def get_scripts(self) -> dict:
        """{'txt2img': [...names...], 'img2img': [...]} — incl. alwayson extensions."""
        return self._get("/sdapi/v1/scripts", timeout=30.0)

    def get_script_info(self) -> list[dict]:
        """Per-script metadata incl. ``is_alwayson`` and the ordered ``args`` schema
        (needed to drive an extension like Regional Prompter via alwayson_scripts)."""
        return self._get("/sdapi/v1/script-info", timeout=30.0)

    # ----- generation --------------------------------------------------------
    def txt2img(self, payload: dict) -> dict:
        """POST /sdapi/v1/txt2img. Caller assembles the payload (incl.
        ``override_settings`` for the checkpoint and ``enable_hr`` for hires).

        Forge build quirk (validated 2026-05-31): when ``enable_hr`` is set, the
        payload MUST include ``hr_additional_modules`` (a list) or Forge raises
        ``TypeError: argument of type 'NoneType' is not iterable`` in its hires
        path. We default it to ``[]`` so every hires call works; callers can
        override it. With this present, hires upscales correctly over the API.
        """
        if payload.get("enable_hr") and "hr_additional_modules" not in payload:
            payload = {**payload, "hr_additional_modules": []}
        return self._post("/sdapi/v1/txt2img", payload)

    def img2img(self, payload: dict) -> dict:
        return self._post("/sdapi/v1/img2img", payload)

    # ----- import / progress / control --------------------------------------
    def png_info(self, image_b64: str) -> dict:
        return self._post("/sdapi/v1/png-info", {"image": image_b64}, timeout=30.0)

    def progress(self, skip_current_image: bool = True) -> dict:
        return self._get(
            f"/sdapi/v1/progress?skip_current_image={'true' if skip_current_image else 'false'}",
            timeout=15.0,
        )

    def interrupt(self) -> None:
        self._post("/sdapi/v1/interrupt", {}, timeout=15.0)

    # ----- on-demand registry refresh ---------------------------------------
    def refresh_checkpoints(self) -> None:
        try:
            self._post("/sdapi/v1/refresh-checkpoints", {}, timeout=60.0)
        except ForgeError:
            pass  # endpoint not present on all builds; non-fatal

    def refresh_loras(self) -> None:
        try:
            self._post("/sdapi/v1/refresh-loras", {}, timeout=60.0)
        except ForgeError:
            pass


def make_client() -> ForgeClient:
    """Build a client from current settings."""
    from app.config import get_settings

    s = get_settings()
    return ForgeClient(s.forge_url, timeout=s.forge_timeout)
