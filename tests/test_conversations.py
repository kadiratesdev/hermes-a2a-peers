"""Behavior 4: GET /nodes/{id}/conversations/{handle}

- returns bounded persisted transcript only for matching node
- raw context id never returned
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import (
    SENTINEL_TOKEN,
    SENTINEL_URL,
    load_plugin_module,
)


@pytest.fixture
def client(isolated_home, mock_load_config, blocked_network, monkeypatch):
    fake_ctx = {}

    def fake_send_task(agent_label, peer, message, context_id):
        # Simulate remote context id distinct from handle
        remote = context_id or "ctx-remote-secret-999"
        fake_ctx["remote"] = remote
        return (f"ok: {message}", remote, "TASK_STATE_COMPLETED")

    module = load_plugin_module()
    monkeypatch.setattr(module, "_call_send_task", fake_send_task)
    app = FastAPI()
    app.include_router(module.router, prefix="/api/plugins/hermes-a2a-peers")
    c = TestClient(app)
    c.fake_ctx = fake_ctx  # type: ignore
    return c


def _create_handle(client):
    r = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "hello"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    handle = data.get("handle") or data.get("id") or data.get("conversation")
    assert handle, f"no handle in {data}"
    return handle


def test_conversations_returns_bounded_transcript_for_matching_node(client):
    handle = _create_handle(client)
    # Add another message to have transcript length 2
    r2 = client.post(
        "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
        json={"message": "second turn", "handle": handle},
    )
    assert r2.status_code == 200

    r = client.get(f"/api/plugins/hermes-a2a-peers/nodes/alice/conversations/{handle}")
    assert r.status_code == 200, r.text
    data = r.json()
    # Expect transcript list under "messages" or "transcript" or "history"
    transcript = data.get("messages") or data.get("transcript") or data.get("history") or data
    assert isinstance(transcript, (list, dict)), f"expected transcript list, got {data}"
    if isinstance(transcript, dict):
        # unwrap if {messages: [...]}
        transcript = transcript.get("messages") or transcript.get("transcript") or []
    assert isinstance(transcript, list)
    assert len(transcript) >= 2, f"transcript too short: {transcript}"
    # Bounded: each message has role/text etc., not huge
    dumped = json.dumps(transcript)
    assert len(dumped) < 500 * 1024, "transcript not bounded"
    assert SENTINEL_TOKEN not in dumped
    assert SENTINEL_URL not in dumped


def test_conversations_raw_context_id_never_returned(client):
    handle = _create_handle(client)
    remote = client.fake_ctx.get("remote")  # type: ignore
    assert remote
    r = client.get(f"/api/plugins/hermes-a2a-peers/nodes/alice/conversations/{handle}")
    assert r.status_code == 200, r.text
    # Raw context id (ctx-remote-...) must NOT appear in response; only handle
    assert remote not in r.text, f"raw context id leaked: {remote}"
    assert SENTINEL_TOKEN not in r.text
    assert SENTINEL_URL not in r.text
    data = r.json()
    flat = json.dumps(data)
    # Also ensure keys like contextId/context_id not present with raw
    assert "context_id" not in flat.lower() or remote not in flat
    assert "contextid" not in flat.lower() or remote not in flat


def test_conversations_cross_node_handle_denied(client):
    handle = _create_handle(client)
    # bob must not read alice's handle
    r = client.get(f"/api/plugins/hermes-a2a-peers/nodes/bob/conversations/{handle}")
    assert r.status_code in (400, 403, 404), r.text
    assert client.fake_ctx.get("remote") not in r.text  # type: ignore


def test_conversations_unknown_node_404(client):
    handle = _create_handle(client)
    r = client.get(f"/api/plugins/hermes-a2a-peers/nodes/unknown999/conversations/{handle}")
    assert r.status_code == 404, r.text


def test_conversations_bounded_persisted_limit(client, monkeypatch):
    # Create many messages to exceed bound, then fetch transcript should be limited
    handle = _create_handle(client)
    for i in range(30):
        r = client.post(
            "/api/plugins/hermes-a2a-peers/nodes/alice/messages",
            json={"message": f"msg {i}", "handle": handle},
        )
        assert r.status_code in (200, 400), r.text  # oversize not here

    r = client.get(f"/api/plugins/hermes-a2a-peers/nodes/alice/conversations/{handle}")
    assert r.status_code == 200, r.text
    data = r.json()
    transcript = data.get("messages") or data.get("transcript") or data.get("history") or data
    if isinstance(transcript, dict):
        transcript = transcript.get("messages", [])
    assert isinstance(transcript, list)
    # Must be bounded (e.g., limit param default 50, max 200); 30 should fit but test that limit param works
    r2 = client.get(f"/api/plugins/hermes-a2a-peers/nodes/alice/conversations/{handle}?limit=2")
    if r2.status_code == 200:
        t2 = r2.json().get("messages") or r2.json().get("transcript") or r2.json().get("history") or r2.json()
        if isinstance(t2, dict):
            t2 = t2.get("messages", [])
        assert isinstance(t2, list) and len(t2) <= 2
