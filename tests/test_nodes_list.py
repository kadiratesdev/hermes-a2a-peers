"""Behavior 1: GET /nodes lists only configured a2a_agents as secret-safe DTOs.

RED phase: these tests MUST FAIL because plugin_api.py is absent.
They assert the contract against authoritative refs:
- plugins/platforms/a2a/tools.py::_resolve_peer (allowlist)
- plugins/kanban/dashboard/plugin_api.py (FastAPI pattern)
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import (
    SENTINEL_TOKEN,
    SENTINEL_TOKEN_2,
    SENTINEL_URL,
    SENTINEL_TENANT,
    SENTINEL_HEADERS_SECRET,
    load_plugin_router,
)


@pytest.fixture
def client(isolated_home, mock_load_config, blocked_network):
    router = load_plugin_router()
    app = FastAPI()
    # Dashboard plugins mount at /api/plugins/<name>/
    # Spec: manifest /a2a-peers => api under /api/plugins/hermes-a2a-peers
    app.include_router(router, prefix="/api/plugins/hermes-a2a-peers")
    # Fallback: also try /nodes prefix if router already absolute
    return TestClient(app)


def test_nodes_returns_allowlist_dtos_without_secrets(client):
    r = client.get("/api/plugins/hermes-a2a-peers/nodes")
    assert r.status_code == 200, r.text
    data = r.json()
    # Shape: list or {"nodes": [...]} — accept either, but must be list-like
    nodes = data.get("nodes", data) if isinstance(data, dict) else data
    assert isinstance(nodes, list), f"expected list, got {type(nodes)}: {data}"
    ids = {n.get("id") for n in nodes}
    assert ids == {"alice", "bob", "evil"}, f"allowlist ids mismatch: {ids}"


def test_nodes_never_exposes_url_auth_token_headers_tenant_raw_config(client):
    r = client.get("/api/plugins/hermes-a2a-peers/nodes")
    assert r.status_code == 200, r.text
    body = r.text  # raw text to catch nested leaks
    # Forbidden leak substrings — must never appear
    for secret in [SENTINEL_TOKEN, SENTINEL_TOKEN_2, SENTINEL_URL, SENTINEL_TENANT, SENTINEL_HEADERS_SECRET]:
        assert secret not in body, f"Leaked secret in DTO: {secret!r}"
    data = r.json()
    nodes = data.get("nodes", data) if isinstance(data, dict) else data
    for node in nodes:
        flat = json.dumps(node)
        for secret in [SENTINEL_TOKEN, SENTINEL_URL]:
            assert secret not in flat
        # DTO must not contain forbidden keys
        for forbidden in ["url", "auth", "token", "headers", "tenant", "raw", "config", "connection"]:
            assert forbidden not in node, f"DTO leaks forbidden key {forbidden!r}: {node}"
            # case-insensitive check
            for k in node.keys():
                assert k.lower() not in forbidden.lower().split()


def test_nodes_id_allowlist_only(client, mock_load_config):
    # Even if client injects extra query ?ids=evil,evil2 only configured ids appear
    r = client.get("/api/plugins/hermes-a2a-peers/nodes")
    nodes = r.json().get("nodes", r.json()) if isinstance(r.json(), (dict, list)) else []
    # No unknown node injected
    assert isinstance(nodes, list)
    for node in nodes:
        assert node.get("id") in {"alice", "bob", "evil"}


def test_nodes_dto_does_not_contain_connection_strings(client):
    r = client.get("/api/plugins/hermes-a2a-peers/nodes")
    assert r.status_code == 200
    body = r.text.lower()
    # Connection-string like substrings must not leak even partial URL scheme
    assert "sentinel.example.com" not in body
    assert "evil-path-12345" not in body


def test_nodes_does_not_read_live_config_without_isolation(isolated_home, monkeypatch):
    # Without mock_load_config, if plugin reads live HERMES_HOME/config.yaml it would see empty
    # Here we ensure isolated_home has no a2a_agents; plugin must not fall back to real host config
    home = isolated_home
    # no config.yaml created — should be empty
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    # Do NOT apply mock_load_config — expect empty list because isolated_home empty
    # If implementation mistakenly reads /home/kadir/.hermes/config.yaml it would see different data
    try:
        from tests.conftest import load_plugin_router
        router = load_plugin_router()
    except AssertionError as e:
        pytest.fail(str(e))
    app = FastAPI()
    app.include_router(router, prefix="/api/plugins/hermes-a2a-peers")
    c2 = TestClient(app)
    # Patch the real module rather than replacing sys.modules; replacement
    # leaked into later test files and made the suite order-dependent.
    import hermes_cli.config as hc
    monkeypatch.setattr(hc, "load_config", lambda: {})
    r = c2.get("/api/plugins/hermes-a2a-peers/nodes")
    # Should be empty list, not leaking real user's peers
    assert r.status_code == 200
    nodes = r.json().get("nodes", r.json()) if isinstance(r.json(), (dict, list)) else []
    assert nodes == [] or set(n.get("id") for n in nodes) == set()
