# hermes-a2a-peers

Standalone Hermes Dashboard plugin that exposes configured `a2a_agents` as safe peers for direct A2A messaging.

**Disclosure:** Messages go straight to the selected peer; the home routing model is bypassed. Only configured peers are reachable — no arbitrary URL or token UI.

## Layout
```
plugin.yaml
dashboard/manifest.json
dashboard/plugin_api.py
dashboard/src/index.js
dashboard/src/style.css
dashboard/dist/index.js  # copy of src (documented build)
dashboard/dist/style.css # copy of src
```

## Build
No bundler. Source is the dist — copy on change:

```bash
cp dashboard/src/index.js dashboard/dist/index.js
cp dashboard/src/style.css dashboard/dist/style.css
```

## Backend
- FastAPI `APIRouter` at `router` in `dashboard/plugin_api.py`
- Config via `hermes_cli.config.load_config` lazily (patchable, HERMES_HOME aware)
- Only `a2a_agents` IDs with strict `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`
- Secret-safe DTOs omit url/auth/token/headers/tenant/raw/connection
- Messages use Hermes' A2A protocol, redaction, audit, persistence and metrics helpers through a same-origin transport adapter; browser input is limited to peer id, message and opaque handle
- Probe and send both enforce the configured origin for Agent Card JSON-RPC URLs and redirects; no Agent Card can move bearer auth to another host
- Sanitized card DTO: name/description/version/capabilities/skills(id/name/description/tags)/protocol/authRequired; configured peer secrets are redacted even if a malicious peer reflects them
- Network hardening: configured-peer allowlist only, timeout ≤10s probe (≤300s messages), bounded card/RPC responses (256 KiB/1 MiB), JSON object only, normalized errors without URL/token leakage
- Opaque handles via `secrets.token_urlsafe`, process-memory map handle→node+remoteCtx with TTL/size pruning, cross-node denied, never exposes remote context
- Limits: message ≤20000 chars, reply/error/transcript bounded, transcript via `protocol.load_conversation` after handle validation
- In-memory health under lock, no poller, async endpoints with `asyncio.to_thread`

## Frontend
- Plain IIFE using host `window.__HERMES_PLUGIN_SDK__` React/SDK, `SDK.fetchJSON` only, no `window.fetch`/imports/JSX
- Dark, responsive, content-first full-width; keyboard-operable node rail/cards + selected details + status/latency/lastSeen/error, sanitized capabilities/skills, prompt composer, task state, new/continue conversation and transcript
- Text via text nodes/pre-wrap, no innerHTML, CSS scoped `.a2a-peers-*`

## Plugin meta
- name `hermes-a2a-peers`, version `0.1.0`, kind `standalone`, icon `Globe`, tab `/a2a-peers` after chat, api `plugin_api.py`
