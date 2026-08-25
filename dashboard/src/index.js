(function () {
  "use strict";
  var SDK = (window.__HERMES_PLUGIN_SDK__ || {});
  var React = SDK.React || window.React || null;
  var hooks = SDK.hooks || {};
  var useState = hooks.useState || (React && React.useState) || function (i) { return [i, function () {}]; };
  var useEffect = hooks.useEffect || (React && React.useEffect) || function () {};
  var useCallback = hooks.useCallback || function (fn) { return fn; };
  var comps = SDK.components || {};
  var hasReact = !!React && !!React.createElement;

  function el(type, props) {
    var children = Array.prototype.slice.call(arguments, 2);
    if (!hasReact) {
      var d = document.createElement("div");
      d.textContent = children.join(" ");
      return d;
    }
    return React.createElement.apply(React, [type, props].concat(children));
  }

  function textNode(s) {
    return String(s == null ? "" : s);
  }

  function fetchJSON(path, opts) {
    var sdkFetch = SDK.fetchJSON || (SDK.api && SDK.api.fetchJSON);
    if (sdkFetch) return sdkFetch(path, opts);
    if (window.__HERMES_PLUGIN_SDK__ && window.__HERMES_PLUGIN_SDK__.fetchJSON) return window.__HERMES_PLUGIN_SDK__.fetchJSON(path, opts);
    return Promise.reject(new Error("SDK.fetchJSON unavailable"));
  }

  function A2APeersApp() {
    var _a = useState([]), nodes = _a[0], setNodes = _a[1];
    var _b = useState(null), selected = _b[0], setSelected = _b[1];
    var _c = useState(""), draft = _c[0], setDraft = _c[1];
    var _d = useState(null), curHandle = _d[0], setCurHandle = _d[1];
    var _e = useState([]), transcript = _e[0], setTranscript = _e[1];
    var _f = useState(""), error = _f[0], setError = _f[1];
    var _g = useState(false), loading = _g[0], setLoading = _g[1];
    var _h = useState(false), probing = _h[0], setProbing = _h[1];
    var _j = useState(null), probeInfo = _j[0], setProbeInfo = _j[1];
    var _k = useState(""), taskState = _k[0], setTaskState = _k[1];

    var loadNodes = useCallback(function () {
      setError("");
      return fetchJSON("/api/plugins/hermes-a2a-peers/nodes").then(function (data) {
        var list = (data && data.nodes) ? data.nodes : (Array.isArray(data) ? data : []);
        setNodes(list);
        if (list.length && !selected) setSelected(list[0].id);
        else if (list.length && selected && !list.some(function (n) { return n.id === selected; })) setSelected(list[0].id);
      }).catch(function (e) {
        setError(textNode(e && e.message ? e.message : String(e)));
      });
    }, [selected]);

    useEffect(function () { loadNodes(); }, [loadNodes]);

    useEffect(function () {
      if (!selected) return;
      var node = nodes.find(function (n) { return n.id === selected; });
      if (node && node.card) setProbeInfo(node.card);
    }, [nodes, selected]);

    var doProbe = useCallback(function () {
      if (!selected) return;
      setProbing(true);
      setError("");
      fetchJSON("/api/plugins/hermes-a2a-peers/nodes/" + encodeURIComponent(selected) + "/probe", { method: "POST", body: JSON.stringify({}) }).then(function (data) {
        setProbeInfo(data.card || data);
        setNodes(function (prev) { return prev.map(function (n) { return n.id === selected ? Object.assign({}, n, { status: "online", online: true, last_seen: data.last_seen, last_error: null, latency_ms: data.latency_ms != null ? data.latency_ms : data.latency, card: data.card }) : n; }); });
      }).catch(function (e) {
        var msg = e && e.message ? e.message : String(e);
        setError(textNode(msg));
        setProbeInfo(null);
      }).then(function () { setProbing(false); });
    }, [selected]);

    var loadTranscript = useCallback(function (handle) {
      if (!selected || !handle) return;
      fetchJSON("/api/plugins/hermes-a2a-peers/nodes/" + encodeURIComponent(selected) + "/conversations/" + encodeURIComponent(handle) + "?limit=50").then(function (data) {
        var msgs = data.messages || data.transcript || data.history || [];
        if (Array.isArray(msgs)) setTranscript(msgs);
      }).catch(function () {});
    }, [selected]);

    var send = useCallback(function () {
      if (!selected) return;
      var msg = draft.trim();
      if (!msg) { setError("message is required"); return; }
      if (msg.length > 20000) { setError("message too large"); return; }
      setLoading(true);
      setError("");
      setTaskState("");
      var body = { message: msg };
      if (curHandle) body.handle = curHandle;
      fetchJSON("/api/plugins/hermes-a2a-peers/nodes/" + encodeURIComponent(selected) + "/messages", { method: "POST", body: JSON.stringify(body) }).then(function (data) {
        var h = data.handle || data.id || data.conversation;
        if (h) setCurHandle(h);
        setTaskState(textNode(data.state || "completed"));
        setDraft("");
        if (h) loadTranscript(h);
        else if (curHandle) loadTranscript(curHandle);
      }).catch(function (e) {
        setError(textNode(e && e.message ? e.message : String(e)));
      }).then(function () { setLoading(false); });
    }, [selected, draft, curHandle, loadTranscript]);

    var newConversation = useCallback(function () {
      setCurHandle(null);
      setTranscript([]);
      setTaskState("");
      setError("");
      setDraft("");
    }, []);

    useEffect(function () {
      if (curHandle && selected) loadTranscript(curHandle);
    }, [curHandle, selected, loadTranscript]);

    if (!hasReact) {
      return el("div", { className: "a2a-peers-root" }, textNode("A2A Peers requires host React SDK"));
    }

    var selectedNode = nodes.find(function (n) { return n.id === selected; }) || null;

    var railChildren = nodes.length ? nodes.map(function (n) {
      var isSel = n.id === selected;
      var statusText = n.status || (n.last_error ? "error" : "idle");
      return el("div", {
        key: n.id,
        className: "a2a-peers-card" + (isSel ? " a2a-peers-card-selected" : ""),
        onClick: function () { setSelected(n.id); setCurHandle(null); setTranscript([]); setTaskState(""); setError(""); setProbeInfo(n.card || null); },
        onKeyDown: function (event) {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            setSelected(n.id); setCurHandle(null); setTranscript([]); setTaskState(""); setError(""); setProbeInfo(n.card || null);
          }
        },
        role: "button",
        tabIndex: 0,
        "aria-pressed": isSel
      },
        el("div", { className: "a2a-peers-node-id" }, textNode(n.id)),
        n.description ? el("div", { className: "a2a-peers-meta" }, textNode(n.description)) : null,
        el("div", { className: "a2a-peers-meta" },
          el("span", { className: "a2a-peers-badge " + (n.last_error ? "a2a-peers-badge-err" : "a2a-peers-badge-ok") }, textNode(statusText)),
          n.latency_ms != null ? el("span", { className: "a2a-peers-badge" }, textNode(n.latency_ms + " ms")) : null,
          n.last_seen ? el("span", { className: "a2a-peers-badge" }, textNode("last seen " + String(n.last_seen))) : null
        ),
        n.last_error ? el("div", { className: "a2a-peers-error" }, textNode(n.last_error)) : null
      );
    }) : [el("div", { key: "empty", className: "a2a-peers-empty" }, textNode("No A2A peers are configured in Hermes."))];

    var detailChildren = [];
    if (!selectedNode) {
      detailChildren.push(el("div", { key: "none", className: "a2a-peers-empty" }, textNode("Select a node from the rail.")));
    } else {
      detailChildren.push(el("div", { key: "hdr", className: "a2a-peers-card" },
        el("div", { className: "a2a-peers-node-id" }, textNode(selectedNode.id)),
        selectedNode.description ? el("div", { className: "a2a-peers-meta" }, textNode(selectedNode.description)) : null,
        el("div", { className: "a2a-peers-meta" },
          el("span", { className: "a2a-peers-badge" }, textNode("status " + textNode(selectedNode.status || (selectedNode.last_error ? "error" : "ok")))),
          selectedNode.latency_ms != null ? el("span", { className: "a2a-peers-badge" }, textNode("latency " + String(selectedNode.latency_ms) + " ms")) : null,
          selectedNode.last_seen ? el("span", { className: "a2a-peers-badge" }, textNode("last seen " + String(selectedNode.last_seen))) : null
        ),
        selectedNode.last_error ? el("div", { className: "a2a-peers-error" }, textNode(selectedNode.last_error)) : null,
        el("div", { className: "a2a-peers-actions", style: { marginTop: "0.6rem" } },
          el("button", { className: "a2a-peers-btn-secondary a2a-peers-btn", onClick: doProbe, disabled: probing }, textNode(probing ? "Probing…" : "Probe Agent Card"))
        )
      ));

      if (probeInfo) {
        var skills = probeInfo.skills || [];
        var capabilities = probeInfo.capabilities || {};
        var enabledCapabilities = Object.keys(capabilities).filter(function (key) { return capabilities[key]; });
        detailChildren.push(el("div", { key: "card", className: "a2a-peers-card" },
          el("div", { style: { fontWeight: 600, marginBottom: "0.35rem" } }, textNode(probeInfo.name || selectedNode.id)),
          probeInfo.description ? el("div", { className: "a2a-peers-empty", style: { whiteSpace: "pre-wrap" } }, textNode(probeInfo.description)) : null,
          probeInfo.version ? el("div", { className: "a2a-peers-meta" }, textNode("version " + textNode(probeInfo.version))) : null,
          probeInfo.protocol ? el("div", { className: "a2a-peers-meta" }, textNode("protocol " + textNode(probeInfo.protocol))) : null,
          el("div", { className: "a2a-peers-meta" }, textNode("authRequired " + String(!!probeInfo.authRequired))),
          el("div", { className: "a2a-peers-meta" }, textNode("capabilities " + (enabledCapabilities.length ? enabledCapabilities.join(", ") : "none advertised"))),
          skills.length ? el("div", { className: "a2a-peers-skills" }, skills.map(function (s, i) {
            return el("div", { key: s.id || String(i), className: "a2a-peers-skill" },
              el("div", { className: "a2a-peers-skill-name" }, textNode(s.name || s.id || "skill")),
              s.description ? el("div", { className: "a2a-peers-skill-desc" }, textNode(s.description)) : null,
              s.tags && s.tags.length ? el("div", { className: "a2a-peers-meta" }, textNode(s.tags.join(", "))) : null
            );
          })) : el("div", { className: "a2a-peers-empty" }, textNode("No skills advertised"))
        ));
      }

      detailChildren.push(el("div", { key: "composer", className: "a2a-peers-card a2a-peers-composer" },
        el("div", { style: { fontWeight: 600 } }, textNode(curHandle ? "Continue conversation" : "New conversation")),
        curHandle ? el("div", { className: "a2a-peers-meta" }, textNode("handle " + curHandle.slice(0, 16) + "…")) : null,
        el("textarea", {
          className: "a2a-peers-textarea",
          value: draft,
          placeholder: "Message the peer…",
          "aria-label": "Message the selected A2A peer",
          onChange: function (e) { setDraft(e.target.value); }
        }),
        el("div", { className: "a2a-peers-actions" },
          el("button", { className: "a2a-peers-btn", onClick: send, disabled: loading || !draft.trim() }, textNode(loading ? "Sending…" : "Send")),
          el("button", { className: "a2a-peers-btn a2a-peers-btn-secondary", onClick: newConversation }, textNode("New"))
        ),
        error ? el("div", { className: "a2a-peers-error", role: "alert" }, textNode(error)) : null,
        taskState ? el("div", { className: "a2a-peers-meta", "aria-live": "polite" }, textNode("Remote state: " + taskState)) : null
      ));

      if (transcript.length) {
        detailChildren.push(el("div", { key: "transcript", className: "a2a-peers-card a2a-peers-transcript" },
          el("div", { style: { fontWeight: 600 } }, textNode("Transcript")),
          transcript.map(function (m, idx) {
            var isUser = String(m.role).toLowerCase().indexOf("user") !== -1;
            return el("div", { key: String(idx), className: "a2a-peers-msg " + (isUser ? "a2a-peers-msg-user" : "a2a-peers-msg-agent") }, textNode(m.text || ""));
          })
        ));
      }
    }

    return el("div", { className: "a2a-peers-root" },
      el("div", { className: "a2a-peers-disclosure" }, textNode("Direct A2A — messages go straight to the selected peer. Home routing model bypassed. Only configured a2a_agents are reachable.")),
      el("div", { className: "a2a-peers-layout" },
        el("div", { className: "a2a-peers-rail" }, railChildren),
        el("div", { className: "a2a-peers-main" }, detailChildren)
      )
    );
  }

  var SDK2 = window.__HERMES_PLUGIN_SDK__;
  if (!SDK2 || !SDK2.React) {
    // defensive: still register a placeholder so host does not error
    if (window.__HERMES_PLUGINS__ && window.__HERMES_PLUGINS__.register) {
      window.__HERMES_PLUGINS__.register("hermes-a2a-peers", function () {
        return React ? React.createElement("div", { className: "a2a-peers-root" }, "A2A Peers — SDK not ready") : null;
      });
    }
  } else {
    window.__HERMES_PLUGINS__.register("hermes-a2a-peers", A2APeersApp);
  }
})();
