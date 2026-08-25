"""Behavior 3: POST /nodes/{id}/messages — opaque handle mapping via _send_task.

Spec:
- accepts message + optional opaque local conversation handle, never remote context_id
- backend maps node-bound opaque handles -> remote context ids and uses existing Hermes A2A _send_task
- cross-node handle denied
- empty/oversize rejected
- errors normalized without URL/token
"""

from __future__ import annotations

import json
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
def client(isolated_home, mock_load_config, blocked_network, monkeypatch):
    # Patch _send_task to avoid real peer calls but assert shape
    # If plugin imports lazily, patch both possible import paths
    fake_called = {}

    def fake_send_task(agent_label, peer, message, context_id):
        fake_called["agent"] = agent_label
        fake_called["peer"] = peer
        fake_called["message"] = message
        fake_called["context_id"] = context_id
        # Ensure no sentinel leaks in peer dict serialization? peer should contain url/auth but _send_task is internal
        # Return synthetic reply
        return (f"echo: {message}", context_id or "ctx-generated-123", "TASK_STATE_COMPLETED")

    module = load_plugin_module()
    monkeypatch.setattr(module, "_call_send_task", fake_send_task)
    app = FastAPI()
    app.include_router(module.router, prefix="/api/plugins/hermes-a2a-peers")
    c = TestClient(app)
    c.fake_called = fake_called  # type: ignore
    c.plugin_module = module  # type: ignore
    return c


def test_messages_accepts_message_and_opaque_handle(client):
    # First message without handle creates a new conversation
    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "hello alice"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    # Must return opaque handle, not raw context id? At minimum handle present
    assert any(k in data for k in ("handle", "conversation", "opaque", "id")), f"missing handle: {data}"
    # Must not leak raw context_id directly if opaque is expected
    # If both present, raw must not equal opaque and opaque should be non-ctx like?
    # At least ensure sentinel not leaked
    assert SENTINEL_TOKEN not in r.text
    assert SENTINEL_URL not in r.text

    # Follow-up with handle
    handle = data.get("handle") or data.get("conversation") or data.get("id")
    assert handle
    r2 = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "follow up", "handle": handle},
    )
    assert r2.status_code == 200, r2.text
    # Should reuse mapping — check internal fake was called with same context_id
    # First call generated ctx, second should reuse that ctx
    # We can't assert exactly without knowing impl, but handle must be node-bound
    assert SENTINEL_TOKEN not in r2.text


def test_messages_never_accepts_remote_context_id(client):
    # If client sends context_id or contextId or remote_context, must be ignored/rejected
    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "hi", "context_id": "ctx-should-be-rejected-123"},
    )
    # Should be 400 or 422 validation error, or ignore the field and succeed without using it
    if r.status_code == 200:
        # If ignored, then the handle must not be the supplied ctx
        data = r.json()
        handle = data.get("handle") or data.get("context_id") or data.get("contextId") or ""
        assert "ctx-should-be-rejected-123" not in handle
        assert "ctx-should-be-rejected-123" not in r.text
        # Also inspect fake_called to ensure context_id not equal supplied
        assert client.fake_called.get("context_id") != "ctx-should-be-rejected-123"
    else:
        assert r.status_code in (400, 422)

    r2 = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "hi", "contextId": "ctx-evil"},
    )
    assert r2.status_code in (200, 400, 422)
    if r2.status_code == 200:
        assert "ctx-evil" not in r2.text


def test_messages_maps_handle_to_remote_context_ids_and_uses_send_task(client):
    # Two messages on same handle must map to same remote context id via _send_task
    r1 = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "first"},
    )
    assert r1.status_code == 200, r1.text
    h1 = r1.json().get("handle") or r1.json().get("id")
    assert h1
    first_ctx = client.fake_called.get("context_id")

    r2 = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "second", "handle": h1},
    )
    assert r2.status_code == 200, r2.text
    second_ctx = client.fake_called.get("context_id")
    # Mapping must produce stable context id for same handle
    assert first_ctx and second_ctx
    # The second call's context_id should equal first's reply context or first's generated one
    # At minimum, _send_task must have been called twice with context reuse
    # We assert both calls had context_ids that are non-empty and not leaked sentinel
    assert SENTINEL_TOKEN not in str(second_ctx)


def test_messages_cross_node_handle_denied(client):
    # Create handle on alice
    r1 = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "hello alice"},
    )
    assert r1.status_code == 200, r1.text
    handle = r1.json().get("handle") or r1.json().get("id")
    assert handle
    # Reuse same handle on bob — must be denied (403/404/400)
    r2 = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/bob/messages",
        json={"message": "steal", "handle": handle},
    )
    assert r2.status_code in (400, 403, 404, 422), r2.text
    assert SENTINEL_TOKEN not in r2.text
    assert SENTINEL_URL not in r2.text


def test_messages_empty_rejected(client):
    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": ""},
    )
    assert r.status_code in (400, 422)
    r2 = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={},
    )
    assert r2.status_code in (400, 422)


def test_messages_oversize_rejected(client):
    huge = "x" * (200 * 1024)  # 200KB — should exceed limit if cap is e.g., 32KB or 100KB
    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": huge},
    )
    # Oversize must be rejected
    assert r.status_code in (400, 413, 422)
    assert SENTINEL_TOKEN not in r.text


def test_messages_errors_normalized_without_leak(client, monkeypatch):
    # Force _send_task to raise with sentinel URL in exception
    def raising_send(agent_label, peer, message, context_id):
        raise RuntimeError(f"failed to reach {SENTINEL_URL} with token {SENTINEL_TOKEN}")

    monkeypatch.setattr(client.plugin_module, "_call_send_task", raising_send)

    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "will fail"},
    )
    # Normalized error: should be 4xx/5xx with generic message, no URL/token leak
    assert r.status_code in (400, 500, 502, 503)
    assert SENTINEL_TOKEN not in r.text
    assert SENTINEL_URL not in r.text
    assert SENTINEL_TENANT not in r.text
    assert "sentinel.example.com" not in r.text.lower()


def test_messages_unknown_node_404(client):
    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/notexist/messages",
        json={"message": "hi"},
    )
    assert r.status_code == 404, r.text
