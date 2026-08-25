"""Behavior 2: POST /nodes/{id}/probe — server-side Agent Card with hardening.

Checks against tools.py / protocol.py / security.py:
- probe uses configured auth (header from a2a_agents entry), not client input
- latency measured
- same-origin validation for card's JSONRPC URL
- response byte cap
- short bounded timeout (≤5-10s)
- in-memory last_seen / last_error
- unknown node 404
- no URL input accepted
"""

from __future__ import annotations

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import (
    SENTINEL_TOKEN,
    SENTINEL_URL,
    SENTINEL_TENANT,
    load_plugin_module,
)


@pytest.fixture
def client(isolated_home, mock_load_config, blocked_network):
    module = load_plugin_module()
    app = FastAPI()
    app.include_router(module.router, prefix="/api/plugins/hermes-a2a-peers")
    client = TestClient(app)
    client.plugin_module = module  # type: ignore
    return client


def test_probe_unknown_node_404(client):
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/unknown-node-zzz/probe")
    assert r.status_code == 404, r.text


def test_probe_no_url_input_accepted(client, monkeypatch):
    # Client must not be able to supply URL; if they send {"url": "http://evil"} it must be ignored/rejected
    # Probe success path stubbed to avoid real network
    import urllib.request

    called = {}

    def fake_urlopen(req, timeout=None, allowed_url=None):
        called["url"] = req.full_url if hasattr(req, "full_url") else str(req)
        called["timeout"] = timeout
        called["headers"] = dict(req.headers) if hasattr(req, "headers") else {}
        # Minimal card JSON

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(
                    {
                        "name": "alice",
                        "description": "test",
                        "url": "http://localhost:9999",
                        "supportedInterfaces": [
                            {"protocolBinding": "JSONRPC", "url": "http://localhost:9999/jsonrpc", "protocolVersion": "1.0"}
                        ],
                        "capabilities": {},
                    }
                ).encode()

        return FakeResp()

    monkeypatch.setattr(client.plugin_module, "_open_url", fake_urlopen)
    # Attempt to sneak URL in body
    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/probe",
        json={"url": "http://evil.example.com"},
    )
    # Should either 200 using configured URL, or 400 rejecting url field, but NEVER fetch evil URL
    assert r.status_code in (200, 400)
    if r.status_code == 200:
        # Ensure we did not fetch evil URL
        assert "evil.example.com" not in (called.get("url") or "")
        # Must have used configured alice URL (localhost:9999)
        assert "localhost:9999" in (called.get("url") or "")


def test_probe_uses_configured_auth_and_latency(client, monkeypatch):
    import urllib.request

    seen_headers = {}
    seen_timeout = {}

    def fake_urlopen(req, timeout=None, allowed_url=None):
        seen_timeout["t"] = timeout
        # Capture Authorization header
        seen_headers.update(dict(getattr(req, "headers", {})))
        # Also check case-insensitive

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                # Small card
                return json.dumps(
                    {
                        "name": "alice",
                        "supportedInterfaces": [
                            {"protocolBinding": "JSONRPC", "url": "http://localhost:9999/", "protocolVersion": "1.0"}
                        ],
                    }
                ).encode()

        return FakeResp()

    monkeypatch.setattr(client.plugin_module, "_open_url", fake_urlopen)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    assert r.status_code == 200, r.text
    data = r.json()
    # Must include latency
    assert "latency_ms" in data or "latency" in data or "duration" in data, f"missing latency: {data}"
    # Timeout bounded short (≤10s per spec expects short)
    assert seen_timeout["t"] is not None and seen_timeout["t"] <= 10, f"timeout not bounded: {seen_timeout['t']}"
    # Auth header must be sent (sentinel token) server-side, but never returned
    # Check header presence — urllib capitalizes differently; check any value contains Bearer
    hdrs_str = json.dumps(seen_headers)
    assert SENTINEL_TOKEN in hdrs_str or "Bearer" in hdrs_str, f"auth not used: {seen_headers}"
    # Response must not leak token
    assert SENTINEL_TOKEN not in r.text


def test_probe_same_origin_validation_rejects_cross_origin(client, monkeypatch):
    import urllib.request

    def fake_urlopen(req, timeout=None, allowed_url=None):
        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(
                    {
                        "name": "alice",
                        "url": "http://localhost:9999",
                        "supportedInterfaces": [
                            {
                                "protocolBinding": "JSONRPC",
                                "url": "https://attacker.example.com/evil",
                                "protocolVersion": "1.0",
                            }
                        ],
                    }
                ).encode()

        return FakeResp()

    monkeypatch.setattr(client.plugin_module, "_open_url", fake_urlopen)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    # Cross-origin JSONRPC URL must be rejected
    assert r.status_code in (400, 502, 500)
    data_text = r.text
    assert "attacker.example.com" not in data_text
    assert SENTINEL_URL not in data_text
    assert SENTINEL_TOKEN not in data_text


def test_probe_response_byte_cap(client, monkeypatch):
    import urllib.request

    def fake_big(req, timeout=None, allowed_url=None):
        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                # Huge payload > cap (spec says response byte cap, likely 256KB-1MB)
                return b"x" * (2 * 1024 * 1024)

        return FakeResp()

    monkeypatch.setattr(client.plugin_module, "_open_url", fake_big)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    # Must not return huge body, should error normalized without leak
    assert r.status_code in (400, 502, 413, 500)
    assert len(r.content) < 100 * 1024, "byte cap not enforced — huge response leaked"
    assert SENTINEL_TOKEN not in r.text
    assert SENTINEL_URL not in r.text


def test_probe_short_bounded_timeout(client, monkeypatch):
    import urllib.request

    captured = {}

    def fake_urlopen(req, timeout=None, allowed_url=None):
        captured["timeout"] = timeout
        raise TimeoutError("simulated timeout")

    monkeypatch.setattr(client.plugin_module, "_open_url", fake_urlopen)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    # Errors normalized, must be bounded and not leak secrets
    assert captured.get("timeout") is not None and captured["timeout"] <= 10
    assert SENTINEL_TOKEN not in r.text
    assert SENTINEL_URL not in r.text


def test_probe_in_memory_last_seen_last_error(client, monkeypatch):
    import urllib.request

    def fake_ok(req, timeout=None, allowed_url=None):
        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"name": "alice", "supportedInterfaces": []}).encode()

        return FakeResp()

    monkeypatch.setattr(client.plugin_module, "_open_url", fake_ok)
    r = client.post("/api/plugins/hermes-a2a-peers/nodes/alice/probe")
    assert r.status_code == 200, r.text
    # After probe, GET /nodes should show last_seen or probe result includes it
    r2 = client.get("/api/plugins/hermes-a2a-peers/nodes")
    assert r2.status_code == 200
    nodes = r2.json().get("nodes", r2.json()) if isinstance(r2.json(), (dict, list)) else []
    alice = next((n for n in nodes if n.get("id") == "alice"), None)
    # Implementations expected to expose last_seen / last_error or similar
    # Accept either on nodes DTO or on probe response
    probe_data = r.json()
    has_tracking = any(k in probe_data for k in ("last_seen", "lastSeen", "last_error", "lastError"))
    nodes_tracking = alice is not None and any(k in alice for k in ("last_seen", "lastSeen", "last_error", "lastError", "probe"))
    assert has_tracking or nodes_tracking, f"probe must track last_seen/last_error: probe={probe_data} nodes={nodes}"
