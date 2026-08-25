"""WhatsApp/CLI `/node` slash command — allowlisted A2A send only."""

from __future__ import annotations

import re
from typing import Any, Callable

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_MAX_MESSAGE_CHARS = 20_000
_USAGE = "Usage: /node <id> <message>\n/node — list configured peer ids"


def _load_peers_default() -> dict[str, Any]:
    try:
        from hermes_cli.config import load_config

        peers = (load_config() or {}).get("a2a_agents") or {}
        return peers if isinstance(peers, dict) else {}
    except Exception:
        return {}


def _peer_secrets(peer: dict[str, Any]) -> list[str]:
    secrets: list[str] = []
    auth = peer.get("auth") if isinstance(peer.get("auth"), dict) else {}
    for key in ("token", "api_key", "password", "secret"):
        value = auth.get(key) if isinstance(auth, dict) else None
        if isinstance(value, str) and value:
            secrets.append(value)
    url = peer.get("url")
    if isinstance(url, str) and url:
        secrets.append(url)
    return secrets


def _redact(text: str, peers: dict[str, Any]) -> str:
    out = str(text or "")
    for peer in peers.values():
        if not isinstance(peer, dict):
            continue
        for secret in _peer_secrets(peer):
            out = out.replace(secret, "[REDACTED]")
    return out


def _default_send(node_id: str, message: str) -> str:
    from plugins.platforms.a2a.tools import a2a_call

    return a2a_call({"agent": node_id, "message": message})


def handle_node(
    raw_args: str,
    *,
    load_peers: Callable[[], dict[str, Any]] | None = None,
    send: Callable[[str, str], str] | None = None,
) -> str:
    peers = load_peers() if load_peers is not None else _load_peers_default()
    send_fn = send or _default_send
    raw = str(raw_args or "").strip()
    if not raw or raw in {"help", "-h", "--help"}:
        ids = sorted(key for key in peers if _ID_RE.fullmatch(str(key)))
        listed = ", ".join(ids) if ids else "(none configured)"
        return f"{_USAGE}\nPeers: {listed}"

    node_id, _, message = raw.partition(" ")
    node_id = node_id.strip()
    message = message.strip()
    if not _ID_RE.fullmatch(node_id) or node_id not in peers:
        return "Unknown or invalid peer id."
    if not message:
        return f"{_USAGE}\nSelected: {node_id}"
    if len(message) > _MAX_MESSAGE_CHARS:
        return f"Message too long (max {_MAX_MESSAGE_CHARS} characters)."
    try:
        reply = send_fn(node_id, message)
    except Exception as exc:
        return _redact(f"Error: {exc}", peers)
    return _redact(str(reply or "(no text reply)"), peers)
