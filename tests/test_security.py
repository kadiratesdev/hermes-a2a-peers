"""Behavior 5: Security — sentinel token/URL never leak; cross-origin rejected; limits bounded."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import (
    SENTINEL_TOKEN,
    SENTINEL_URL,
    SENTINEL_TOKEN_2,
    SENTINEL_TENANT,
    SENTINEL_HEADERS_SECRET,
    load_plugin_module,
)


@pytest.fixture
def client(isolated_home, mock_load_config, blocked_network, monkeypatch):
    import urllib.request

    # Default stub that returns benign card for probe, and echoes for messages
    def fake_ok(req, timeout=None, allowed_url=None):
        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"name": "alice", "supportedInterfaces": []}).encode()

        return FakeResp()

    # Patch _send_task
    def fake_send(agent, peer, message, ctx):
        if "raise" in message:
            raise RuntimeError(f"peer error at {SENTINEL_URL} token {SENTINEL_TOKEN}")
        return ("ok", ctx or "ctx-123", "TASK_STATE_COMPLETED")

    module = load_plugin_module()
    monkeypatch.setattr(module, "_open_url", fake_ok)
    monkeypatch.setattr(module, "_call_send_task", fake_send)
    app = FastAPI()
    app.include_router(module.router, prefix="/api/plugins/hermes-a2a-peers")
    client = TestClient(app)
    client.plugin_module = module  # type: ignore
    return client


def test_sentinel_token_never_leaks_in_dto(client):
    r = client.get("/api/plugins/hermes-a2a-peers/nodes")
    assert r.status_code == 200
    assert SENTINEL_TOKEN not in r.text
    assert SENTINEL_TOKEN_2 not in r.text


def test_sentinel_url_never_leaks_in_dto(client):
    r = client.get("/api/plugins/hermes-a2a-peers/nodes")
    assert r.status_code == 200
    assert SENTINEL_URL not in r.text
    assert "sentinel.example.com" not in r.text


def test_sentinel_never_leaks_in_normalized_probe_error(client, monkeypatch):
    import urllib.request

    def raising(req, timeout=None, allowed_url=None):
        raise RuntimeError(f"boom at {SENTINEL_URL} with {SENTINEL_TOKEN}")

    monkeypatch.setattr(client.plugin_module, "_open_url", raising)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    assert r.status_code in (400, 500, 502)
    assert SENTINEL_TOKEN not in r.text
    assert SENTINEL_URL not in r.text
    assert "evil-path-12345" not in r.text


def test_sentinel_never_leaks_in_normalized_message_error(client):
    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "please raise"},
    )
    assert r.status_code in (400, 500, 502)
    assert SENTINEL_TOKEN not in r.text
    assert SENTINEL_URL not in r.text
    assert SENTINEL_TENANT not in r.text
    assert SENTINEL_HEADERS_SECRET not in r.text


def test_cross_origin_card_interface_rejected(client, monkeypatch):
    import urllib.request

    def fake_cross(req, timeout=None, allowed_url=None):
        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(
                    {
                        "name": "alice",
                        "supportedInterfaces": [
                            {"protocolBinding": "JSONRPC", "url": "https://evil.example.com/rpc", "protocolVersion": "1.0"}
                        ],
                    }
                ).encode()

        return FakeResp()

    monkeypatch.setattr(client.plugin_module, "_open_url", fake_cross)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    assert r.status_code in (400, 502, 500)
    assert "evil.example.com" not in r.text
    assert SENTINEL_TOKEN not in r.text


def test_unknown_nodes_rejected_everywhere(client):
    for path, method in [
        ("/api/plugins/hermes-a2a-peers/nodes/nope/probe", "post"),
        ("/api/plugins/hermes-a2a-peers/nodes/nope/messages", "post"),
        ("/api/plugins/hermes-a2a-peers/nodes/nope/conversations/anything", "get"),
    ]:
        if method == "post":
            r = client.post(path, json={"message": "hi"} if "messages" in path else None)
        else:
            r = client.get(path)
        assert r.status_code == 404, f"{path} should 404 but got {r.status_code}: {r.text}"
        assert SENTINEL_TOKEN not in r.text
        assert SENTINEL_URL not in r.text


def test_byte_limits_bounded(client, monkeypatch):
    import urllib.request

    def big(req, timeout=None, allowed_url=None):
        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"x" * (5 * 1024 * 1024)

        return FakeResp()

    monkeypatch.setattr(client.plugin_module, "_open_url", big)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    # Must not return 5MB; capped
    assert len(r.content) < 200 * 1024
    assert r.status_code in (400, 413, 500, 502)


def test_timeout_bounded(client, monkeypatch):
    import urllib.request

    seen = {}

    def capture(req, timeout=None, allowed_url=None):
        seen["t"] = timeout
        raise TimeoutError("t")

    monkeypatch.setattr(client.plugin_module, "_open_url", capture)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    assert seen.get("t") is not None and seen["t"] <= 10, f"timeout not bounded: {seen}"
    assert SENTINEL_TOKEN not in r.text


def test_headers_and_tenant_never_leaked_on_any_endpoint(client):
    # GET nodes, probe, messages error all must not leak tenant/headers
    r1 = client.get("/api/plugins/hermes-a2a-peers/nodes")
    assert SENTINEL_TENANT not in r1.text
    assert SENTINEL_HEADERS_SECRET not in r1.text

    r2 = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    assert SENTINEL_TENANT not in r2.text
    assert SENTINEL_HEADERS_SECRET not in r2.text


@pytest.mark.parametrize("extra", [
    {"timeout": 1},
    {"taskId": "remote-task"},
    {"polling_interval": 1},
    {"metrics_path": "/metrics"},
])
def test_message_rejects_every_non_contract_field(client, extra):
    response = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "hello", **extra},
    )
    assert response.status_code in (400, 422)


def test_probe_rejects_every_nonempty_body(client):
    response = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/probe",
        json={"timeout": 1},
    )
    assert response.status_code in (400, 422)


def test_invalid_configured_url_is_normalized_without_leak(
    isolated_home, monkeypatch
):
    import hermes_cli.config as hc

    secret_url = "http://user:password@127.0.0.1:9"
    monkeypatch.setattr(hc, "load_config", lambda: {
        "a2a_agents": {"bad-peer": {"url": secret_url}}
    })
    module = load_plugin_module()
    app = FastAPI()
    app.include_router(module.router, prefix="/api/plugins/hermes-a2a-peers")
    local_client = TestClient(app, raise_server_exceptions=False)

    response = local_client.post(
        "/api/plugins/hermes-a2a-peers/nodes/bad-peer/probe"
    )
    assert response.status_code == 400
    assert "password" not in response.text
    assert secret_url not in response.text
