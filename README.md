# A2A Peers

Standalone [Hermes](https://github.com/NousResearch/hermes-agent) Dashboard plugin for talking to configured A2A peers **directly**.

Pick a node. See if it is online. Send a prompt. Keep more than one conversation per node. The browser never sees peer URLs, bearer tokens, or remote context IDs.

**Disclosure:** an explicit peer send bypasses the home Hermes routing / finalization model. Only peers already listed in `a2a_agents` are reachable. There is no “paste any URL” box.

---

## Install

Requires a working Hermes install with the web Dashboard.

```bash
hermes plugins install kadiratesdev/hermes-a2a-peers --enable
```

Then restart the Dashboard process so the plugin backend mounts:

```bash
# systemd user unit, if you use one
systemctl --user restart hermes-dashboard.service

# or stop/start whatever launches `hermes dashboard`
```

Hard-refresh the Dashboard and open **A2A Peers** (`/a2a-peers`).

`hermes plugins install` clones into `~/.hermes/plugins/hermes-a2a-peers`.  
`/api/dashboard/plugins/rescan` refreshes the tab/JS only. A **new** `plugin_api.py` needs a Dashboard restart.

Update later:

```bash
hermes plugins update hermes-a2a-peers
# restart Dashboard again if backend routes changed
```

---

## Configure a peer

The plugin does **not** store credentials. Add the peer in Hermes config (`a2a_agents`), then it appears in the tab.

Example shape:

```yaml
a2a_agents:
  studio:
    url: http://100.x.x.x:9900
    auth:
      type: bearer
      token: YOUR_TOKEN
```

Prefer `hermes config` / the Dashboard config UI over casual hand-edits. A bad indent in `config.yaml` can take the live gateway down.

Tips:

- Keep tailnet / private HTTP peers off the public internet.
- The Dashboard talks to the peer **server-side**. The browser never opens the node URL, so mixed-content and token leakage to the page are avoided.
- Do not put the token in chat, screenshots, or this plugin. There is no token field on purpose.

---

## What you get

| Area | Behavior |
| --- | --- |
| Peers | Allowlisted `a2a_agents` only. Status, latency, last seen, last error. |
| Probe | Reads the Agent Card. Skills stay in a collapsed panel. |
| Chat | Prompt goes to the selected node. `Ctrl+Enter` / `⌘+Enter` sends. |
| WhatsApp / CLI | `/node <id> <message>` sends to a configured peer. `/node` lists ids only. |
| Conversations | Many conversations per node. Titles default to the first user line; rename anytime. |
| Theme | Inherits the active Dashboard theme. No private color palette. |

Right rail: **Skills** starts closed. The leftover space is the conversation list. Open Skills and the list slides down; close it and the list comes back.

---

## Security model

Browser may send only:

- configured `node_id`
- message text
- opaque local conversation handle (`h_…`)
- optional conversation title

The plugin backend:

- injects auth on the server
- refuses arbitrary URLs, remote context IDs, timeouts, and metrics paths from the browser
- `/node` accepts only configured peer ids (no `http://` target) and redacts configured secrets in the reply
- keeps Authorization on same-origin redirects only
- redacts configured secrets even if a peer reflects them
- bounds message size, response size, and timeouts
- maps opaque handles → remote context in process memory (24h TTL, max 1000)

Conversation handles survive a browser reload while the Dashboard process stays up. A Dashboard restart clears the in-memory index on purpose.

---

## Develop

No bundler. `dashboard/src/` is copied to `dashboard/dist/`.

```bash
cp dashboard/src/index.js dashboard/dist/index.js
cp dashboard/src/style.css dashboard/dist/style.css
python -m pytest -q
```

Layout:

```
plugin.yaml
__init__.py
node_command.py
dashboard/manifest.json
dashboard/plugin_api.py
dashboard/src/{index.js,style.css}
dashboard/dist/{index.js,style.css}   # what the Dashboard loads
tests/
```

IIFE only: host `window.__HERMES_PLUGIN_SDK__`, `SDK.fetchJSON`, no `import` / JSX / bundled React.

---

## License

MIT © Abdulkadir Ateş
