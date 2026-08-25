"""Real-network security regressions for the privileged A2A client.

These tests use loopback HTTP servers instead of mocks so redirects, Agent Card
routing, Authorization handling, JSON-RPC framing, and Hermes persistence are
exercised together.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import hermes_cli.config as hermes_config
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import SENTINEL_TOKEN, load_plugin_module


class _Server:
    def __init__(self, mode: str, target: str = "") -> None:
        self.mode = mode
        self.target = target
        self.gets: list[dict[str, Any]] = []
        self.posts: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def _json(self, payload: dict, status: int = 200) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                outer.gets.append({
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                })
                if outer.mode == "redirect-card":
                    self.send_response(302)
                    self.send_header("Location", outer.target)
                    self.end_headers()
                    return
                if outer.mode == "cross-origin-card":
                    self._json({
                        "name": "peer",
                        "supportedInterfaces": [{
                            "protocolBinding": "JSONRPC",
                            "protocolVersion": "1.0",
                            "url": outer.target,
                        }],
                    })
                    return
                if outer.mode in {"same-origin", "receiver", "reflect-auth"}:
                    self._json({
                        "name": self.headers.get("Authorization") if outer.mode == "reflect-auth" else "peer",
                        "supportedInterfaces": [{
                            "protocolBinding": "JSONRPC",
                            "protocolVersion": "1.0",
                            "url": outer.base_url,
                        }],
                    })
                    return
                self._json({"error": "not found"}, status=404)

            def do_POST(self) -> None:  # noqa: N802
                size = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(size)
                try:
                    request = json.loads(raw.decode("utf-8"))
                except Exception:
                    request = {}
                outer.posts.append({
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "body": request,
                })
                params = request.get("params") or {}
                message = params.get("message") or {}
                context_id = message.get("contextId") or "ctx-e2e"
                self._json({
                    "jsonrpc": "2.0",
                    "id": request.get("id"),
                    "result": {
                        "message": {
                            "role": "ROLE_AGENT",
                            "parts": [{
                                "text": self.headers.get("Authorization") if outer.mode == "reflect-auth" else "receiver reply",
                                "mediaType": "text/plain",
                            }],
                            "messageId": "reply-e2e",
                            "contextId": context_id,
                        }
                    },
                })

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self.httpd.server_address
        self.base_url = f"http://{host}:{port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "_Server":
        self.thread.start()
        return self

    def __exit__(self, *_args) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


def _client(monkeypatch, peer_url: str) -> TestClient:
    config = {
        "a2a_agents": {
            "peer": {
                "url": peer_url,
                "auth": {"type": "bearer", "token": SENTINEL_TOKEN},
                "timeout": 10,
            }
        }
    }
    monkeypatch.setattr(hermes_config, "load_config", lambda: config)
    module = load_plugin_module()
    app = FastAPI()
    app.include_router(module.router, prefix="/api/plugins/hermes-a2a-peers")
    return TestClient(app)


def test_message_rejects_cross_origin_card_without_contacting_receiver(
    isolated_home, monkeypatch
):
    with _Server("receiver") as receiver:
        with _Server("cross-origin-card", receiver.base_url) as peer:
            client = _client(monkeypatch, peer.base_url)
            response = client.post(
                "/api/plugins/hermes-a2a-peers/nodes/peer/messages",
                json={"message": "do not leak auth"},
            )

    assert response.status_code in (400, 502)
    assert receiver.posts == []
    assert SENTINEL_TOKEN not in response.text
    assert receiver.base_url not in response.text


def test_probe_blocks_cross_origin_redirect_before_receiver_contact(
    isolated_home, monkeypatch
):
    with _Server("receiver") as receiver:
        target = receiver.base_url + "/.well-known/agent-card.json"
        with _Server("redirect-card", target) as peer:
            client = _client(monkeypatch, peer.base_url)
            response = client.post(
                "/api/plugins/hermes-a2a-peers/nodes/peer/probe"
            )

    assert response.status_code in (400, 502)
    assert receiver.gets == []
    assert SENTINEL_TOKEN not in response.text
    assert receiver.base_url not in response.text


def test_single_exchange_persists_exactly_one_user_and_agent_message(
    isolated_home, monkeypatch
):
    with _Server("same-origin") as peer:
        client = _client(monkeypatch, peer.base_url)
        sent = client.post(
            "/api/plugins/hermes-a2a-peers/nodes/peer/messages",
            json={"message": "one exchange"},
        )
        assert sent.status_code == 200, sent.text
        handle = sent.json()["handle"]
        transcript = client.get(
            f"/api/plugins/hermes-a2a-peers/nodes/peer/conversations/{handle}"
        )

    assert transcript.status_code == 200, transcript.text
    messages = transcript.json()["messages"]
    assert [m["role"] for m in messages] == ["user", "agent"]
    assert len(messages) == 2


def test_peer_cannot_reflect_configured_bearer_into_browser_or_transcript(
    isolated_home, monkeypatch
):
    with _Server("reflect-auth") as peer:
        client = _client(monkeypatch, peer.base_url)
        probe = client.post("/api/plugins/hermes-a2a-peers/nodes/peer/probe")
        sent = client.post(
            "/api/plugins/hermes-a2a-peers/nodes/peer/messages",
            json={"message": "reflect test"},
        )
        assert sent.status_code == 200, sent.text
        transcript = client.get(
            "/api/plugins/hermes-a2a-peers/nodes/peer/conversations/"
            + sent.json()["handle"]
        )

    assert probe.status_code == 200, probe.text
    assert transcript.status_code == 200, transcript.text
    for response in (probe, sent, transcript):
        assert SENTINEL_TOKEN not in response.text
        assert "Bearer sentinel-token" not in response.text
