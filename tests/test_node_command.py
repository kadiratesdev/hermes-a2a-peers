"""Slash command /node — allowlisted A2A send for CLI/gateway (WhatsApp)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from tests.conftest import PROJECT_ROOT, SENTINEL_TOKEN, SENTINEL_URL


def _load(name: str, rel: str):
    path = PROJECT_ROOT / rel
    search = [str(PROJECT_ROOT)] if rel == "__init__.py" else None
    spec = importlib.util.spec_from_file_location(
        name, path, submodule_search_locations=search
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    if search:
        mod.__package__ = name
        mod.__path__ = search  # type: ignore[attr-defined]
    import sys

    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_plugin_registers_node_slash_command():
    init = _load("hermes_a2a_peers_init", "__init__.py")
    recorded = {}

    class Ctx:
        def register_command(self, name, handler, description="", args_hint=""):
            recorded["name"] = name
            recorded["handler"] = handler
            recorded["description"] = description
            recorded["args_hint"] = args_hint

    init.register(Ctx())
    assert recorded["name"] == "node"
    assert callable(recorded["handler"])
    assert "A2A" in recorded["description"] or "peer" in recorded["description"].lower()
    assert "<id>" in recorded["args_hint"]


def test_node_without_args_lists_only_configured_ids():
    cmd = _load("hermes_a2a_peers_node_command", "node_command.py")
    text = cmd.handle_node(
        "",
        load_peers=lambda: {
            "desk02": {"url": SENTINEL_URL, "auth": {"token": SENTINEL_TOKEN}},
            "fivem-node": {"url": "http://127.0.0.1:9"},
        },
    )
    assert "desk02" in text
    assert "fivem-node" in text
    assert SENTINEL_URL not in text
    assert SENTINEL_TOKEN not in text
    assert "http" not in text.lower()


def test_node_rejects_unknown_and_url_targets():
    cmd = _load("hermes_a2a_peers_node_command", "node_command.py")
    peers = {"desk02": {"url": "http://127.0.0.1:9"}}
    unknown = cmd.handle_node("ghost hi", load_peers=lambda: peers, send=lambda *_: "nope")
    assert "unknown" in unknown.lower()
    url = cmd.handle_node(f"{SENTINEL_URL} hi", load_peers=lambda: peers, send=lambda *_: "nope")
    assert "unknown" in url.lower() or "invalid" in url.lower()
    assert SENTINEL_URL not in url
    assert "nope" not in unknown
    assert "nope" not in url


def test_node_sends_allowlisted_id_and_redacts_secrets():
    cmd = _load("hermes_a2a_peers_node_command", "node_command.py")
    seen = {}

    def send(node_id, message):
        seen["node_id"] = node_id
        seen["message"] = message
        return f"ok from {node_id} token={SENTINEL_TOKEN} url={SENTINEL_URL}"

    text = cmd.handle_node(
        "desk02 ping the node",
        load_peers=lambda: {"desk02": {"url": SENTINEL_URL, "auth": {"token": SENTINEL_TOKEN}}},
        send=send,
    )
    assert seen == {"node_id": "desk02", "message": "ping the node"}
    assert "ok from desk02" in text
    assert SENTINEL_TOKEN not in text
    assert SENTINEL_URL not in text
    assert "[REDACTED]" in text
