"""Authenticated Dashboard API for configured Hermes A2A peers.

The browser supplies only a configured peer id, message text, and an opaque
local conversation handle.  URLs, credentials, remote context ids, and raw
Agent Cards never cross the browser boundary.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request

log = logging.getLogger(__name__)
router = APIRouter()

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_MAX_MESSAGE_CHARS = 20_000
_MAX_REPLY_CHARS = 20_000
_MAX_TRANSCRIPT_CHARS = 256 * 1024
_MAX_CARD_BYTES = 256 * 1024
_MAX_RPC_BYTES = 1024 * 1024
_MAX_PROBE_TIMEOUT = 10
_MAX_MESSAGE_TIMEOUT = 300
_DEFAULT_MESSAGE_TIMEOUT = 120
_HANDLE_TTL_SECONDS = 24 * 60 * 60
_MAX_HANDLES = 1_000
_MAX_TITLE_CHARS = 80

_health: dict[str, dict[str, Any]] = {}
_health_lock = threading.RLock()
_handles: dict[str, dict[str, Any]] = {}
_handles_lock = threading.RLock()
# Test/failure fallback only.  The canonical transcript is Hermes' persisted
# A2A conversation log; this cache is not written to disk and never stores ids.
_transcripts: dict[str, list[dict[str, Any]]] = {}
_transcripts_lock = threading.RLock()


class UnsafePeerResponse(ValueError):
    """A peer attempted to move an authenticated request outside its origin."""


class PeerResponseTooLarge(ValueError):
    """A bounded peer response exceeded the permitted size."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _load_config() -> dict:
    try:
        from hermes_cli.config import load_config

        config = load_config() or {}
        return config if isinstance(config, dict) else {}
    except Exception:
        return {}


def _get_peers() -> dict[str, dict]:
    peers = _load_config().get("a2a_agents") or {}
    return peers if isinstance(peers, dict) else {}


def _is_safe_id(node_id: str) -> bool:
    return bool(_ID_RE.fullmatch(node_id or ""))


def _validate_node(node_id: str) -> dict:
    if not _is_safe_id(node_id):
        raise HTTPException(status_code=404, detail="unknown peer")
    peer = _get_peers().get(node_id)
    if not isinstance(peer, dict) or not peer.get("url"):
        raise HTTPException(status_code=404, detail="unknown peer")
    # Validate the configured URL before any network operation.  Credentials in
    # the URL are unnecessary (auth is a separate config field) and easy to leak.
    try:
        _origin(str(peer["url"]))
    except UnsafePeerResponse:
        raise HTTPException(status_code=400, detail="peer configuration invalid") from None
    return peer


def _origin(url: str) -> tuple[str, str, int]:
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        raise UnsafePeerResponse("invalid configured peer URL")
    if parsed.username is not None or parsed.password is not None:
        raise UnsafePeerResponse("credentials in peer URL are not allowed")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafePeerResponse("invalid configured peer URL") from exc
    return scheme, parsed.hostname.lower().rstrip("."), port


def _same_origin(left: str, right: str) -> bool:
    try:
        return _origin(left) == _origin(right)
    except UnsafePeerResponse:
        return False


def _auth_headers(peer: dict) -> dict[str, str]:
    auth = peer.get("auth") or {}
    if isinstance(auth, dict) and auth.get("type") == "bearer" and auth.get("token"):
        return {"Authorization": f"Bearer {auth['token']}"}
    return {}


def _peer_secret_values(peer: dict) -> list[str]:
    """Configured values that a peer must never reflect to the browser."""
    values: list[str] = []
    auth = peer.get("auth") or {}
    if isinstance(auth, dict):
        for key in ("token", "api_key", "password", "secret"):
            value = auth.get(key)
            if isinstance(value, str) and value:
                values.append(value)
    headers = peer.get("headers") or {}
    if isinstance(headers, dict):
        values.extend(
            value for value in headers.values()
            if isinstance(value, str) and value
        )
    tenant = peer.get("tenant")
    if isinstance(tenant, str) and tenant:
        values.append(tenant)
    return sorted(set(values), key=len, reverse=True)


def _redact_peer_secrets(value: Any, peer: dict) -> str:
    text = str(value or "")
    for secret in _peer_secret_values(peer):
        text = text.replace(secret, "[REDACTED]")
    return text


def _sanitize_title(value: Any, peer: dict) -> str:
    text = _redact_peer_secrets(value, peer)
    first = text.splitlines()[0].strip() if text else ""
    first = re.sub(r"\s+", " ", first)
    return first[:_MAX_TITLE_CHARS]


def _conversation_dto(handle: str, record: dict[str, Any], peer: dict) -> dict[str, Any]:
    title = _sanitize_title(record.get("title"), peer)
    if not title:
        title = "New conversation"
    return {
        "handle": handle,
        "created_at": float(record.get("created_at") or 0),
        "last_used": float(record.get("last_used") or 0),
        "title": title,
    }


def _bounded_timeout(value: Any, *, maximum: int, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(1, min(parsed, maximum))


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow ordinary redirects only while they stay on one trusted origin."""

    def __init__(self, allowed_origin: tuple[str, str, int]) -> None:
        super().__init__()
        self.allowed_origin = allowed_origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            destination = urllib.parse.urljoin(req.full_url, newurl)
            if _origin(destination) != self.allowed_origin:
                raise UnsafePeerResponse("cross-origin redirect blocked")
        except UnsafePeerResponse as exc:
            raise urllib.error.HTTPError(
                req.full_url,
                502,
                "cross-origin redirect blocked",
                headers,
                fp,
            ) from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url(req: urllib.request.Request, timeout: int, allowed_url: str):
    """Open with a per-request redirect policy; never mutate urllib globals."""
    opener = urllib.request.build_opener(_SameOriginRedirectHandler(_origin(allowed_url)))
    return opener.open(req, timeout=timeout)


def _read_bounded_json(response, maximum: int, allowed_url: str) -> dict:
    final_url = response.geturl() if hasattr(response, "geturl") else allowed_url
    if not _same_origin(final_url, allowed_url):
        raise UnsafePeerResponse("cross-origin response blocked")
    try:
        raw = response.read(maximum + 1)
    except TypeError:  # small test doubles may expose read() without a size
        raw = response.read()
    if len(raw) > maximum:
        raise PeerResponseTooLarge("peer response too large")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid peer response") from exc
    if not isinstance(value, dict):
        raise ValueError("invalid peer response")
    return value


def _get_json(url: str, headers: dict[str, str], timeout: int, allowed_url: str) -> dict:
    request = urllib.request.Request(url, headers=headers, method="GET")
    with _open_url(request, timeout, allowed_url) as response:
        return _read_bounded_json(response, _MAX_CARD_BYTES, allowed_url)


def _post_json(
    url: str,
    body: dict,
    headers: dict[str, str],
    timeout: int,
    allowed_url: str,
) -> dict:
    from plugins.platforms.a2a import protocol

    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "A2A-Version": protocol.PROTOCOL_VERSION,
            **headers,
        },
        method="POST",
    )
    with _open_url(request, timeout, allowed_url) as response:
        return _read_bounded_json(response, _MAX_RPC_BYTES, allowed_url)


def _card_urls(base_url: str) -> tuple[str, str]:
    base = base_url.rstrip("/")
    return (
        base + "/.well-known/agent-card.json",
        base + "/.well-known/agent.json",
    )


def _fetch_card(peer: dict, timeout: int) -> dict:
    base_url = str(peer["url"])
    canonical, legacy = _card_urls(base_url)
    headers = _auth_headers(peer)
    try:
        return _get_json(canonical, headers, timeout, base_url)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    return _get_json(legacy, headers, timeout, base_url)


def _select_rpc_url(base_url: str, card: dict) -> tuple[str, str]:
    """Return (same-origin JSON-RPC URL, optional tenant)."""
    interfaces = card.get("supportedInterfaces") or []
    if isinstance(interfaces, list):
        for interface in interfaces:
            if not isinstance(interface, dict):
                continue
            if interface.get("protocolBinding") != "JSONRPC" or not interface.get("url"):
                continue
            candidate = str(interface["url"])
            if not _same_origin(candidate, base_url):
                raise UnsafePeerResponse("cross-origin Agent Card interface blocked")
            return candidate, str(interface.get("tenant") or "")
    top_level = card.get("url")
    if isinstance(top_level, str) and top_level:
        if not _same_origin(top_level, base_url):
            raise UnsafePeerResponse("cross-origin Agent Card URL blocked")
        return top_level, ""
    return base_url.rstrip("/"), ""


def _sanitize_card(card: dict, peer: dict) -> dict:
    capabilities: dict[str, bool] = {}
    raw_capabilities = card.get("capabilities")
    if isinstance(raw_capabilities, dict):
        for key in (
            "streaming",
            "pushNotifications",
            "stateTransitionHistory",
            "extendedAgentCard",
        ):
            if key in raw_capabilities:
                capabilities[key] = bool(raw_capabilities[key])

    skills: list[dict[str, Any]] = []
    raw_skills = card.get("skills")
    if isinstance(raw_skills, list):
        for skill in raw_skills[:50]:
            if not isinstance(skill, dict):
                continue
            tags = skill.get("tags") if isinstance(skill.get("tags"), list) else []
            skills.append({
                "id": _redact_peer_secrets(skill.get("id"), peer)[:128],
                "name": _redact_peer_secrets(skill.get("name"), peer)[:160],
                "description": _redact_peer_secrets(skill.get("description"), peer)[:1_000],
                "tags": [_redact_peer_secrets(tag, peer)[:80] for tag in tags[:20]],
            })

    protocols: list[str] = []
    interfaces = card.get("supportedInterfaces")
    if isinstance(interfaces, list):
        for interface in interfaces:
            if isinstance(interface, dict):
                binding = _redact_peer_secrets(interface.get("protocolBinding") or "?", peer)[:32]
                version = _redact_peer_secrets(interface.get("protocolVersion") or "?", peer)[:32]
                protocols.append(f"{binding} v{version}")

    return {
        "name": _redact_peer_secrets(card.get("name"), peer)[:200],
        "description": _redact_peer_secrets(card.get("description"), peer)[:2_000],
        "version": _redact_peer_secrets(card.get("version") or card.get("protocolVersion"), peer)[:64],
        "protocol": ", ".join(protocols)[:500] if protocols else "unknown",
        "authRequired": bool(card.get("security") or card.get("securitySchemes")),
        "capabilities": capabilities,
        "skills": skills,
    }


def _probe_sync(peer: dict) -> tuple[dict, int]:
    timeout = _bounded_timeout(
        peer.get("timeout"), maximum=_MAX_PROBE_TIMEOUT, default=_MAX_PROBE_TIMEOUT
    )
    started = time.monotonic()
    card = _fetch_card(peer, timeout)
    # Validate the URL the sender would select, even though probe never POSTs.
    _select_rpc_url(str(peer["url"]), card)
    latency_ms = max(0, round((time.monotonic() - started) * 1_000))
    return _sanitize_card(card, peer), latency_ms


def _secure_send_task(
    node_id: str,
    peer: dict,
    message: str,
    context_id: str,
) -> tuple[str, str, str]:
    """Send through Hermes A2A framing with a same-origin transport boundary."""
    from plugins.platforms.a2a import protocol, security, tools

    base_url = str(peer["url"])
    timeout = _bounded_timeout(
        peer.get("timeout"),
        maximum=_MAX_MESSAGE_TIMEOUT,
        default=_DEFAULT_MESSAGE_TIMEOUT,
    )
    card = _fetch_card(peer, min(timeout, _MAX_PROBE_TIMEOUT))
    rpc_url, card_tenant = _select_rpc_url(base_url, card)

    ctx = context_id or protocol.new_context_id()
    task_id = protocol.new_task_id()
    safe_message = security.redact_outbound(_redact_peer_secrets(message, peer))
    rpc_body: dict[str, Any] = {
        "jsonrpc": "2.0",
        "id": task_id,
        "method": "SendMessage",
        "params": {
            "message": protocol.text_message(
                protocol.ROLE_USER,
                safe_message,
                context_id=ctx,
            )
        },
    }
    tenant = card_tenant or str(peer.get("tenant") or "")
    if tenant:
        rpc_body["params"]["tenant"] = tenant

    security.audit("outbound", node_id, task_id, safe_message)
    protocol.persist_message(ctx, "user", safe_message, task_id)
    protocol.metrics.outbound_total += 1

    response = _post_json(
        rpc_url,
        rpc_body,
        _auth_headers(peer),
        timeout,
        base_url,
    )
    if "error" in response:
        raise ValueError("peer returned an A2A error")

    payload = protocol.unwrap_send_message_response(response.get("result", {}))
    reply = tools._reply_text_from_result(payload)
    reply_ctx = ctx
    state = ""
    if isinstance(payload, dict):
        reply_ctx = str(payload.get("contextId") or ctx)
        status = payload.get("status") or {}
        if isinstance(status, dict):
            state = str(status.get("state") or "")
    reply = _redact_peer_secrets(reply, peer)
    state = _redact_peer_secrets(state, peer)[:100]
    protocol.persist_message(reply_ctx, "agent", reply, task_id)
    protocol.metrics.inbound_total += 1
    return reply, reply_ctx, state


# Kept as a narrow injection seam for unit tests and a future public PeerService.
def _call_send_task(node_id: str, peer: dict, message: str, context_id: str):
    return _secure_send_task(node_id, peer, message, context_id)


def _safe_error(exc: Exception) -> tuple[int, str]:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return 401, "peer authentication failed"
        if exc.code == 429:
            return 429, "peer rate limited"
        return 502, "peer request rejected"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return 504, "peer request timed out"
    if isinstance(exc, urllib.error.URLError):
        if isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout)):
            return 504, "peer request timed out"
        return 502, "peer unreachable"
    if isinstance(exc, PeerResponseTooLarge):
        return 413, "peer response too large"
    if isinstance(exc, UnsafePeerResponse):
        return 502, "unsafe peer response blocked"
    return 502, "peer request failed"


def _health_dto(node_id: str) -> dict[str, Any]:
    with _health_lock:
        return dict(_health.get(node_id) or {})


def _node_dto(node_id: str, peer: dict) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": node_id,
        "status": "unknown",
        "online": False,
    }
    description = peer.get("description")
    if isinstance(description, str) and description.strip():
        result["description"] = description.strip()[:500]
    label = peer.get("label") or peer.get("name")
    if isinstance(label, str) and label.strip():
        result["label"] = label.strip()[:200]
    result.update(_health_dto(node_id))
    return result


def _prune_handles(now: float) -> None:
    expired = [
        handle
        for handle, record in _handles.items()
        if now - float(record.get("last_used") or 0) > _HANDLE_TTL_SECONDS
    ]
    for handle in expired:
        _handles.pop(handle, None)
        with _transcripts_lock:
            _transcripts.pop(handle, None)
    if len(_handles) > _MAX_HANDLES:
        oldest = sorted(
            _handles,
            key=lambda handle: float(_handles[handle].get("last_used") or 0),
        )[: len(_handles) - _MAX_HANDLES]
        for handle in oldest:
            _handles.pop(handle, None)
            with _transcripts_lock:
                _transcripts.pop(handle, None)


def _resolve_handle(node_id: str, handle: str) -> str:
    with _handles_lock:
        _prune_handles(time.time())
        record = _handles.get(handle)
        if not record:
            raise HTTPException(status_code=404, detail="unknown conversation handle")
        if record.get("node_id") != node_id:
            # Use 404 to avoid confirming that another peer owns the handle.
            raise HTTPException(status_code=404, detail="unknown conversation handle")
        record["last_used"] = time.time()
        return str(record.get("context_id") or "")


def _new_handle(node_id: str, context_id: str) -> str:
    now = time.time()
    with _handles_lock:
        _prune_handles(now)
        handle = "h_" + secrets.token_urlsafe(24)
        while handle in _handles:
            handle = "h_" + secrets.token_urlsafe(24)
        _handles[handle] = {
            "node_id": node_id,
            "context_id": context_id,
            "created_at": now,
            "last_used": now,
            "title": "",
            "title_custom": False,
        }
    return handle


def _remember_fallback(handle: str, message: str, reply: str) -> None:
    now = time.time()
    with _transcripts_lock:
        transcript = _transcripts.setdefault(handle, [])
        transcript.extend([
            {"role": "user", "text": message[:2_000], "ts": now},
            {"role": "agent", "text": reply[:2_000], "ts": now},
        ])
        del transcript[:-200]


@router.get("/nodes")
async def list_nodes():
    def build() -> list[dict[str, Any]]:
        nodes = [
            _node_dto(node_id, peer)
            for node_id, peer in _get_peers().items()
            if isinstance(node_id, str)
            and _is_safe_id(node_id)
            and isinstance(peer, dict)
            and peer.get("url")
        ]
        return sorted(nodes, key=lambda node: node["id"])

    return {"nodes": await asyncio.to_thread(build)}


@router.post("/nodes/{node_id}/probe")
async def probe_node(node_id: str, request: Request):
    peer = _validate_node(node_id)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if body:
        raise HTTPException(status_code=400, detail="probe request body must be empty")

    try:
        card, latency_ms = await asyncio.to_thread(_probe_sync, peer)
    except Exception as exc:
        status_code, detail = _safe_error(exc)
        log.warning("A2A peer probe failed for %s (%s)", node_id, type(exc).__name__)
        with _health_lock:
            previous = _health.get(node_id) or {}
            _health[node_id] = {
                "status": "offline",
                "online": False,
                "last_seen": previous.get("last_seen"),
                "latency_ms": previous.get("latency_ms"),
                "last_error": detail,
            }
        raise HTTPException(status_code=status_code, detail=detail) from None

    last_seen = _now_iso()
    health = {
        "status": "online",
        "online": True,
        "last_seen": last_seen,
        "last_error": None,
        "latency_ms": latency_ms,
        "card": card,
    }
    with _health_lock:
        _health[node_id] = health
    return {"id": node_id, **health}


@router.post("/nodes/{node_id}/messages")
async def post_message(node_id: str, request: Request):
    peer = _validate_node(node_id)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="message is required")
    if set(body) - {"message", "handle"}:
        raise HTTPException(status_code=400, detail="unsupported request field")

    raw_message = body.get("message")
    if not isinstance(raw_message, str) or not raw_message.strip():
        raise HTTPException(status_code=400, detail="message is required")
    message = raw_message.strip()
    if len(message) > _MAX_MESSAGE_CHARS:
        raise HTTPException(status_code=413, detail="message too large")

    supplied_handle = body.get("handle")
    if supplied_handle is not None and not isinstance(supplied_handle, str):
        raise HTTPException(status_code=400, detail="invalid conversation handle")
    handle = supplied_handle.strip() if isinstance(supplied_handle, str) else ""
    if handle:
        context_id = _resolve_handle(node_id, handle)
    else:
        from plugins.platforms.a2a import protocol

        context_id = protocol.new_context_id()

    # Keep only fields the existing A2A client itself understands.
    internal_peer = {
        "url": str(peer["url"]),
        "auth": peer.get("auth") or {},
        "timeout": peer.get("timeout", _DEFAULT_MESSAGE_TIMEOUT),
        "tenant": peer.get("tenant") or "",
        "headers": peer.get("headers") or {},
    }
    try:
        reply, reply_context, state = await asyncio.to_thread(
            _call_send_task,
            node_id,
            internal_peer,
            message,
            context_id,
        )
    except Exception as exc:
        status_code, detail = _safe_error(exc)
        log.warning("A2A peer message failed for %s (%s)", node_id, type(exc).__name__)
        raise HTTPException(status_code=status_code, detail=detail) from None

    reply = _redact_peer_secrets(reply, peer)
    state = _redact_peer_secrets(state, peer)[:100]
    if len(reply) > _MAX_REPLY_CHARS:
        reply = reply[:_MAX_REPLY_CHARS] + " …[truncated]"
    if handle:
        with _handles_lock:
            record = _handles.get(handle)
            if record is not None:
                record["context_id"] = str(reply_context or context_id)
                record["last_used"] = time.time()
    else:
        handle = _new_handle(node_id, str(reply_context or context_id))
    safe_message = _redact_peer_secrets(message, peer)
    with _handles_lock:
        record = _handles.get(handle)
        if record is not None and not record.get("title_custom") and not str(record.get("title") or "").strip():
            record["title"] = _sanitize_title(safe_message, peer)
    _remember_fallback(
        handle,
        safe_message,
        reply,
    )
    return {"handle": handle, "reply": reply, "state": state}


@router.get("/nodes/{node_id}/conversations")
async def list_conversations(
    node_id: str,
    limit: int = Query(100, ge=1, le=200),
):
    _validate_node(node_id)

    def build() -> list[dict[str, Any]]:
        peer = _get_peers().get(node_id) or {}
        with _handles_lock:
            _prune_handles(time.time())
            conversations = [
                _conversation_dto(handle, record, peer if isinstance(peer, dict) else {})
                for handle, record in _handles.items()
                if record.get("node_id") == node_id
            ]
        conversations.sort(key=lambda item: item["last_used"], reverse=True)
        return conversations[:limit]

    return {"conversations": await asyncio.to_thread(build)}


@router.patch("/nodes/{node_id}/conversations/{handle}")
async def rename_conversation(node_id: str, handle: str, request: Request):
    peer = _validate_node(node_id)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict) or set(body) - {"title"}:
        raise HTTPException(status_code=400, detail="unsupported request field")
    raw_title = body.get("title")
    if not isinstance(raw_title, str) or not raw_title.strip():
        raise HTTPException(status_code=400, detail="title is required")
    title = _sanitize_title(raw_title, peer)
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    _resolve_handle(node_id, handle)
    with _handles_lock:
        record = _handles.get(handle)
        if record is None or record.get("node_id") != node_id:
            raise HTTPException(status_code=404, detail="unknown conversation handle")
        record["title"] = title
        record["title_custom"] = True
        record["last_used"] = time.time()
    return {"handle": handle, "title": title}


@router.get("/nodes/{node_id}/conversations/{handle}")
async def get_conversation(
    node_id: str,
    handle: str,
    limit: int = Query(50, ge=1, le=200),
):
    peer = _validate_node(node_id)
    context_id = _resolve_handle(node_id, handle)
    from plugins.platforms.a2a import protocol

    messages = await asyncio.to_thread(protocol.load_conversation, context_id, limit)
    if not messages:
        with _transcripts_lock:
            messages = list((_transcripts.get(handle) or [])[-limit:])

    sanitized: list[dict[str, Any]] = []
    for message in messages[-limit:]:
        if not isinstance(message, dict):
            continue
        sanitized.append({
            "role": str(message.get("role") or "unknown")[:20],
            "text": _redact_peer_secrets(message.get("text"), peer)[:4_000],
            "ts": message.get("ts"),
        })
    while sanitized and len(json.dumps(sanitized, ensure_ascii=False)) > _MAX_TRANSCRIPT_CHARS:
        sanitized.pop(0)
    return {"handle": handle, "messages": sanitized}
