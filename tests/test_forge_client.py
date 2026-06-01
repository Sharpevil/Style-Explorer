"""Forge client status logic — exercised with a mocked transport (no live Forge)."""
from __future__ import annotations

import httpx

from app.forge.client import ForgeClient


def _client(handler) -> ForgeClient:
    return ForgeClient("http://127.0.0.1:7860", timeout=5.0, transport=httpx.MockTransport(handler))


def test_status_ok() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/internal/ping":
            return httpx.Response(200, text="pong")
        if path == "/sdapi/v1/sd-models":
            return httpx.Response(200, json=[{"model_name": "a"}, {"model_name": "b"}])
        if path == "/sdapi/v1/options":
            return httpx.Response(200, json={"sd_model_checkpoint": "a.safetensors"})
        return httpx.Response(404)

    st = _client(handler).status()
    assert st.ok
    assert st.reachable and st.api_enabled
    assert st.model_count == 2
    assert st.current_model == "a.safetensors"


def test_status_reachable_but_no_api() -> None:
    """Forge running without --api: server answers, sdapi routes 404."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/ping":
            return httpx.Response(200, text="pong")
        if request.url.path == "/sdapi/v1/sd-models":
            return httpx.Response(404)
        return httpx.Response(404)

    st = _client(handler).status()
    assert st.reachable
    assert not st.api_enabled
    assert not st.ok
    assert "--api" in st.detail


def test_status_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    st = _client(handler).status()
    assert not st.reachable
    assert not st.ok
