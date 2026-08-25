(function () {
  "use strict";

  var SDK = window.__HERMES_PLUGIN_SDK__ || {};
  var React = SDK.React || window.React || null;
  var hooks = SDK.hooks || {};
  var useState = hooks.useState || (React && React.useState) || function (initial) { return [initial, function () {}]; };
  var useEffect = hooks.useEffect || (React && React.useEffect) || function () {};
  var useCallback = hooks.useCallback || (React && React.useCallback) || function (fn) { return fn; };
  var useRef = hooks.useRef || (React && React.useRef) || function (value) { return { current: value }; };
  var comps = SDK.components || {};
  var Button = comps.Button || "button";
  var Badge = comps.Badge || "span";
  var Label = comps.Label || "label";
  var hasReact = !!React && !!React.createElement;
  var isoTimeAgo = SDK.utils && SDK.utils.isoTimeAgo;
  var timeAgo = SDK.utils && SDK.utils.timeAgo;

  function el(type, props) {
    var children = Array.prototype.slice.call(arguments, 2);
    if (!hasReact) {
      var fallback = document.createElement("div");
      fallback.textContent = children.join(" ");
      return fallback;
    }
    return React.createElement.apply(React, [type, props].concat(children));
  }

  function textNode(value) {
    return String(value == null ? "" : value);
  }

  function fetchJSON(path, options) {
    var sdkFetch = SDK.fetchJSON || (SDK.api && SDK.api.fetchJSON);
    if (sdkFetch) return sdkFetch(path, options);
    return Promise.reject(new Error("SDK.fetchJSON unavailable"));
  }

  function nodeState(node) {
    if (!node) return "unknown";
    if (node.last_error || node.status === "offline" || node.online === false) return "offline";
    if (node.online || node.status === "online") return "online";
    return "unchecked";
  }

  function nodeStateLabel(node, probing) {
    if (probing) return "Checking";
    var state = nodeState(node);
    if (state === "online") return "Online";
    if (state === "offline") return "Offline";
    return "Not checked";
  }

  function nodeStateTone(node) {
    var state = nodeState(node);
    if (state === "online") return "success";
    if (state === "offline") return "destructive";
    return "outline";
  }

  function formatLastSeen(value) {
    if (!value) return "Never";
    if (isoTimeAgo) {
      try { return isoTimeAgo(String(value)); } catch (_error) {}
    }
    return String(value);
  }

  function conversationLabel(conversation, index) {
    var title = conversation && conversation.title && String(conversation.title).trim();
    if (title) return title;
    return "Conversation " + String(index + 1);
  }

  function A2APeersApp() {
    var _nodes = useState([]), nodes = _nodes[0], setNodes = _nodes[1];
    var _selected = useState(null), selected = _selected[0], setSelected = _selected[1];
    var _draft = useState(""), draft = _draft[0], setDraft = _draft[1];
    var _handle = useState(null), curHandle = _handle[0], setCurHandle = _handle[1];
    var _conversations = useState([]), conversations = _conversations[0], setConversations = _conversations[1];
    var _transcript = useState([]), transcript = _transcript[0], setTranscript = _transcript[1];
    var _error = useState(""), error = _error[0], setError = _error[1];
    var _loading = useState(false), loading = _loading[0], setLoading = _loading[1];
    var _loadingNodes = useState(true), loadingNodes = _loadingNodes[0], setLoadingNodes = _loadingNodes[1];
    var _probing = useState(false), probing = _probing[0], setProbing = _probing[1];
    var _probeInfo = useState(null), probeInfo = _probeInfo[0], setProbeInfo = _probeInfo[1];
    var _taskState = useState(""), taskState = _taskState[0], setTaskState = _taskState[1];
    var _inspectorOpen = useState(false), inspectorOpen = _inspectorOpen[0], setInspectorOpen = _inspectorOpen[1];
    var _renamingHandle = useState(null), renamingHandle = _renamingHandle[0], setRenamingHandle = _renamingHandle[1];
    var _renameDraft = useState(""), renameDraft = _renameDraft[0], setRenameDraft = _renameDraft[1];
    var composerRef = useRef(null);
    var selectedRef = useRef(selected);
    var probeRequestRef = useRef(0);
    var transcriptRequestRef = useRef(0);
    selectedRef.current = selected;

    var loadNodes = useCallback(function () {
      setLoadingNodes(true);
      setError("");
      return fetchJSON("/api/plugins/hermes-a2a-peers/nodes").then(function (data) {
        var list = data && data.nodes ? data.nodes : (Array.isArray(data) ? data : []);
        setNodes(list);
        setSelected(function (current) {
          if (current && list.some(function (node) { return node.id === current; })) return current;
          return list.length ? list[0].id : null;
        });
        return list;
      }).catch(function (requestError) {
        setError(textNode(requestError && requestError.message ? requestError.message : requestError));
        return [];
      }).then(function (list) {
        setLoadingNodes(false);
        return list;
      });
    }, []);

    var doProbe = useCallback(function (nodeId) {
      var target = nodeId || selectedRef.current;
      if (!target) return Promise.resolve(null);
      var requestId = probeRequestRef.current + 1;
      probeRequestRef.current = requestId;
      if (target === selectedRef.current) {
        setProbing(true);
        setError("");
      }
      return fetchJSON(
        "/api/plugins/hermes-a2a-peers/nodes/" + encodeURIComponent(target) + "/probe",
        { method: "POST", body: JSON.stringify({}) }
      ).then(function (data) {
        if (requestId !== probeRequestRef.current) return data;
        var card = data.card || data;
        if (target === selectedRef.current) setProbeInfo(card);
        setNodes(function (previous) {
          return previous.map(function (node) {
            if (node.id !== target) return node;
            return Object.assign({}, node, {
              status: "online",
              online: true,
              last_seen: data.last_seen,
              last_error: null,
              latency_ms: data.latency_ms != null ? data.latency_ms : data.latency,
              card: data.card || card
            });
          });
        });
        return data;
      }).catch(function (requestError) {
        if (requestId !== probeRequestRef.current) return null;
        var message = textNode(requestError && requestError.message ? requestError.message : requestError);
        if (target === selectedRef.current) setProbeInfo(null);
        setNodes(function (previous) {
          return previous.map(function (node) {
            return node.id === target
              ? Object.assign({}, node, { status: "offline", online: false, last_error: message })
              : node;
          });
        });
        if (target === selectedRef.current) setError("Probe failed: " + message);
        return null;
      }).then(function (result) {
        if (requestId === probeRequestRef.current && target === selectedRef.current) setProbing(false);
        return result;
      });
    }, []);

    var loadTranscript = useCallback(function (handle, nodeId) {
      var target = nodeId || selectedRef.current;
      if (!target || !handle) return Promise.resolve([]);
      var requestId = transcriptRequestRef.current + 1;
      transcriptRequestRef.current = requestId;
      return fetchJSON(
        "/api/plugins/hermes-a2a-peers/nodes/" + encodeURIComponent(target) +
        "/conversations/" + encodeURIComponent(handle) + "?limit=50"
      ).then(function (data) {
        var messages = data.messages || data.transcript || data.history || [];
        if (
          requestId === transcriptRequestRef.current &&
          target === selectedRef.current &&
          Array.isArray(messages)
        ) {
          setTranscript(messages);
        }
        return messages;
      }).catch(function (requestError) {
        if (requestId === transcriptRequestRef.current && target === selectedRef.current) {
          setError("Could not refresh transcript: " + textNode(requestError && requestError.message ? requestError.message : requestError));
        }
        return [];
      });
    }, []);

    var loadConversations = useCallback(function (nodeId) {
      var target = nodeId || selectedRef.current;
      if (!target) return Promise.resolve([]);
      return fetchJSON(
        "/api/plugins/hermes-a2a-peers/nodes/" + encodeURIComponent(target) +
        "/conversations?limit=100"
      ).then(function (data) {
        var list = data && Array.isArray(data.conversations) ? data.conversations : [];
        if (target !== selectedRef.current) return list;
        setConversations(list);
        if (!list.length) {
          transcriptRequestRef.current += 1;
          setCurHandle(null);
          setTranscript([]);
          return list;
        }
        var nextHandle = textNode(list[0].handle);
        setCurHandle(nextHandle);
        setTranscript([]);
        return loadTranscript(nextHandle, target).then(function () { return list; });
      }).catch(function (requestError) {
        if (target === selectedRef.current) {
          setError("Could not list conversations: " + textNode(requestError && requestError.message ? requestError.message : requestError));
        }
        return [];
      });
    }, [loadTranscript]);

    var send = useCallback(function () {
      if (!selected || loading) return;
      var target = selected;
      var message = draft.trim();
      if (!message) {
        setError("Message is required");
        return;
      }
      if (message.length > 20000) {
        setError("Message is too large");
        return;
      }

      setLoading(true);
      setError("");
      setTaskState("sending");
      var body = { message: message };
      if (curHandle) body.handle = curHandle;

      fetchJSON(
        "/api/plugins/hermes-a2a-peers/nodes/" + encodeURIComponent(target) + "/messages",
        { method: "POST", body: JSON.stringify(body) }
      ).then(function (data) {
        if (target !== selectedRef.current) return [];
        var handle = data.handle || data.id || data.conversation || curHandle;
        if (handle) {
          var now = Date.now() / 1000;
          setCurHandle(handle);
          setConversations(function (previous) {
            var existing = previous.find(function (item) { return item.handle === handle; });
            var current = {
              handle: handle,
              created_at: existing ? existing.created_at : now,
              last_used: now,
              title: existing && existing.title ? existing.title : message.split("\n")[0].trim().slice(0, 80)
            };
            return [current].concat(previous.filter(function (item) { return item.handle !== handle; }));
          });
        }
        setTaskState(textNode(data.state || "completed"));
        setDraft("");
        if (handle) return loadTranscript(handle, target);
        return [];
      }).catch(function (requestError) {
        if (target === selectedRef.current) {
          setTaskState("failed");
          setError(textNode(requestError && requestError.message ? requestError.message : requestError));
        }
      }).then(function () {
        setLoading(false);
        if (target === selectedRef.current && composerRef.current && composerRef.current.focus) composerRef.current.focus();
      });
    }, [selected, loading, draft, curHandle, loadTranscript]);

    var newConversation = useCallback(function () {
      transcriptRequestRef.current += 1;
      setCurHandle(null);
      setTranscript([]);
      setTaskState("");
      setError("");
      setDraft("");
      setRenamingHandle(null);
      if (composerRef.current && composerRef.current.focus) composerRef.current.focus();
    }, []);

    var renameConversation = useCallback(function (handle, title) {
      var target = selectedRef.current;
      var nextTitle = String(title || "").trim();
      if (!target || !handle || !nextTitle) return Promise.resolve(null);
      return fetchJSON(
        "/api/plugins/hermes-a2a-peers/nodes/" + encodeURIComponent(target) +
        "/conversations/" + encodeURIComponent(handle),
        { method: "PATCH", body: JSON.stringify({ title: nextTitle }) }
      ).then(function (data) {
        if (target !== selectedRef.current) return data;
        var saved = textNode(data && data.title ? data.title : nextTitle);
        setConversations(function (previous) {
          return previous.map(function (item) {
            return item.handle === handle ? Object.assign({}, item, { title: saved }) : item;
          });
        });
        setRenamingHandle(null);
        return data;
      }).catch(function (requestError) {
        if (target === selectedRef.current) {
          setError("Could not rename conversation: " + textNode(requestError && requestError.message ? requestError.message : requestError));
        }
        return null;
      });
    }, []);

    useEffect(function () {
      loadNodes();
    }, [loadNodes]);

    useEffect(function () {
      if (selected) {
        doProbe(selected);
        loadConversations(selected);
      }
    }, [selected, doProbe, loadConversations]);


    if (!hasReact) {
      return el("div", { className: "a2a-peers-root" }, "A2A Peers requires the host React SDK");
    }

    var selectedNode = nodes.find(function (node) { return node.id === selected; }) || null;
    var capabilities = probeInfo && probeInfo.capabilities && !Array.isArray(probeInfo.capabilities)
      ? probeInfo.capabilities
      : {};
    var enabledCapabilities = Object.keys(capabilities).filter(function (key) { return !!capabilities[key]; });
    var skills = probeInfo && Array.isArray(probeInfo.skills) ? probeInfo.skills : [];

    function chooseNode(node) {
      if (node.id === selected) return;
      selectedRef.current = node.id;
      transcriptRequestRef.current += 1;
      setSelected(node.id);
      setProbeInfo(node.card || null);
      setCurHandle(null);
      setConversations([]);
      setTranscript([]);
      setTaskState("");
      setError("");
      setDraft("");
      setRenamingHandle(null);
      setInspectorOpen(false);
    }

    function chooseConversation(handle) {
      if (!handle) {
        newConversation();
        return;
      }
      if (handle === curHandle) return;
      transcriptRequestRef.current += 1;
      setCurHandle(handle);
      setTranscript([]);
      setTaskState("");
      setError("");
      setDraft("");
      loadTranscript(handle, selected);
    }

    var peerOptions = loadingNodes
      ? [el("div", { key: "loading", className: "a2a-peers-nav-empty" }, "Loading peers…")]
      : nodes.length
        ? nodes.map(function (node) {
            var isSelected = node.id === selected;
            var state = nodeState(node);
            return el(Button, {
              key: node.id,
              type: "button",
              ghost: !isSelected,
              className: "a2a-peers-peer-option" + (isSelected ? " a2a-peers-peer-option-selected" : ""),
              "aria-pressed": isSelected,
              "aria-current": isSelected ? "true" : undefined,
              "aria-label": textNode(node.id) + ", " + nodeStateLabel(node, probing && isSelected),
              onClick: function () { chooseNode(node); },
              onKeyDown: function (event) {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  chooseNode(node);
                }
              }
            },
              el("span", { className: "a2a-peers-peer-copy" },
                el("span", { className: "a2a-peers-node-id" }, textNode(node.id)),
                node.description
                  ? el("span", { className: "a2a-peers-peer-description" }, textNode(node.description))
                  : null
              ),
              el("span", {
                className: "a2a-peers-status-dot a2a-peers-status-dot-" + state,
                title: nodeStateLabel(node, probing && isSelected),
                "aria-hidden": "true"
              })
            );
          })
        : [el("div", { key: "empty", className: "a2a-peers-nav-empty" },
            el("strong", null, "No peers configured"),
            el("span", null, "Enable an A2A agent to start a direct session.")
          )];

    var transcriptContent = transcript.length
      ? transcript.map(function (message, index) {
          var role = textNode(message.role).toLowerCase();
          var isUser = role.indexOf("user") !== -1;
          return el("article", {
            key: textNode(message.id || index),
            className: "a2a-peers-message " + (isUser ? "a2a-peers-message-user" : "a2a-peers-message-agent")
          },
            el("div", { className: "a2a-peers-message-role" }, isUser ? "You" : textNode((probeInfo && probeInfo.name) || (selectedNode && selectedNode.id) || "Peer")),
            el("div", { className: "a2a-peers-message-body" }, textNode(message.text || message.content || ""))
          );
        })
      : [el("div", { key: "empty", className: "a2a-peers-conversation-empty" },
          el("div", { className: "a2a-peers-empty-mark", "aria-hidden": "true" }, "↗"),
          el("h2", null, selectedNode ? "Start a direct conversation" : "Select a peer"),
          el("p", null, selectedNode
            ? "Your message goes directly to " + selectedNode.id + " without a home routing model turn."
            : "Choose a configured A2A peer from the left to inspect and message it."),
          selectedNode && skills.length
            ? el("div", { className: "a2a-peers-empty-hint" }, skills.length + " advertised skills available in Agent details")
            : null
        )];

    var conversation = el("main", { className: "a2a-peers-conversation", "aria-label": "Direct A2A conversation" },
      el("header", { className: "a2a-peers-conversation-header" },
        el("div", { className: "a2a-peers-conversation-title" },
          el("div", { className: "a2a-peers-title-row" },
            el("h2", null, selectedNode ? textNode(selectedNode.id) : "No peer selected"),
            selectedNode ? el(Badge, {
              tone: nodeStateTone(selectedNode),
              className: "a2a-peers-state-badge " + (nodeState(selectedNode) === "offline" ? "a2a-peers-badge-err" : "")
            }, nodeStateLabel(selectedNode, probing)) : null
          ),
          selectedNode && selectedNode.description
            ? el("p", null, textNode(selectedNode.description))
            : el("p", null, "Direct A2A session")
        ),
        selectedNode ? el("div", { className: "a2a-peers-header-actions" },
          el(Button, {
            type: "button",
            outlined: true,
            size: "sm",
            onClick: function () { doProbe(selected); },
            disabled: probing
          }, probing ? "Checking…" : "Probe"),
          el(Button, {
            type: "button",
            outlined: true,
            size: "sm",
            onClick: newConversation,
            disabled: loading || (!curHandle && !transcript.length && !draft)
          }, "New conversation")
        ) : null
      ),
      el("section", { className: "a2a-peers-transcript-viewport", "aria-live": "polite" },
        transcriptContent,
        taskState ? el("div", { className: "a2a-peers-task-state" },
          el("span", { className: "a2a-peers-task-state-label" }, "Remote state"),
          el(Badge, { tone: taskState === "failed" ? "destructive" : "outline" }, textNode(taskState))
        ) : null,
        error ? el("div", { className: "a2a-peers-error", role: "alert" }, textNode(error)) : null
      ),
      el("footer", { className: "a2a-peers-composer-dock" },
        el(Label, { htmlFor: "a2a-peers-message", className: "a2a-peers-composer-label" },
          selectedNode ? "Message " + selectedNode.id : "Message"
        ),
        el("textarea", {
          id: "a2a-peers-message",
          ref: composerRef,
          className: "a2a-peers-textarea",
          value: draft,
          rows: 3,
          maxLength: 20000,
          placeholder: selectedNode ? "Ask " + selectedNode.id + " to do something…" : "Select a peer first…",
          "aria-label": "Message the selected A2A peer",
          disabled: !selectedNode || loading,
          onChange: function (event) { setDraft(event.target.value); },
          onKeyDown: function (event) {
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
              event.preventDefault();
              if (selectedNode && !loading && draft.trim()) send();
            }
          }
        }),
        el("div", { className: "a2a-peers-composer-footer" },
          el("div", { className: "a2a-peers-composer-meta" },
            curHandle ? el("span", null, "Continuing conversation") : el("span", null, "New conversation"),
            el("span", null, draft.length.toLocaleString() + " / 20,000"),
            el("span", null, "Ctrl/⌘ + Enter to send")
          ),
          el(Button, {
            type: "button",
            onClick: send,
            disabled: !selectedNode || loading || !draft.trim()
          }, loading ? "Sending…" : "Send message")
        )
      )
    );

    var conversationItems = conversations.length
      ? conversations.map(function (conversation, index) {
          var isActive = conversation.handle === curHandle;
          var isRenaming = renamingHandle === conversation.handle;
          var lastUsed = Number(conversation.last_used);
          var when = "";
          if (timeAgo && Number.isFinite(lastUsed) && lastUsed > 0) {
            try { when = timeAgo(lastUsed * 1000); } catch (_error) {}
          }
          return el("div", {
            key: conversation.handle,
            className: "a2a-peers-conversation-item" + (isActive ? " a2a-peers-conversation-item-active" : "")
          },
            isRenaming
              ? el("form", {
                  className: "a2a-peers-rename-form",
                  onSubmit: function (event) {
                    event.preventDefault();
                    renameConversation(conversation.handle, renameDraft);
                  }
                },
                  el("input", {
                    className: "a2a-peers-rename-input",
                    value: renameDraft,
                    maxLength: 80,
                    "aria-label": "Rename conversation",
                    autoFocus: true,
                    onChange: function (event) { setRenameDraft(event.target.value); },
                    onKeyDown: function (event) {
                      if (event.key === "Escape") {
                        event.preventDefault();
                        setRenamingHandle(null);
                      }
                    }
                  }),
                  el(Button, { type: "submit", outlined: true, size: "sm" }, "Save")
                )
              : el(Button, {
                  type: "button",
                  ghost: !isActive,
                  className: "a2a-peers-conversation-pick",
                  "aria-pressed": isActive,
                  "aria-label": "Switch conversation",
                  onClick: function () { chooseConversation(conversation.handle); }
                },
                  el("span", { className: "a2a-peers-conversation-name" }, conversationLabel(conversation, index)),
                  when ? el("span", { className: "a2a-peers-conversation-when" }, when) : null
                ),
            isRenaming
              ? null
              : el(Button, {
                  type: "button",
                  ghost: true,
                  size: "sm",
                  className: "a2a-peers-rename-trigger",
                  "aria-label": "Rename conversation",
                  onClick: function (event) {
                    event.preventDefault();
                    event.stopPropagation();
                    setRenamingHandle(conversation.handle);
                    setRenameDraft(conversationLabel(conversation, index));
                  }
                }, "Rename")
          );
        })
      : [el("div", { key: "empty", className: "a2a-peers-nav-empty" },
          el("strong", null, "No conversations yet"),
          el("span", null, "Send a message to start one. The first line becomes the title.")
        )];

    var inspector = el("aside", { className: "a2a-peers-inspector", "aria-label": "Agent details and conversations" },
      el("details", {
        className: "a2a-peers-skills-panel",
        open: inspectorOpen,
        onToggle: function (event) { setInspectorOpen(!!event.target.open); }
      },
        el("summary", null,
          el("span", null, "Skills"),
          probeInfo ? el(Badge, { tone: "outline" }, skills.length + " skills") : null
        ),
        selectedNode ? el("div", { className: "a2a-peers-inspector-body" },
          el("section", { className: "a2a-peers-inspector-section" },
            el("h3", null, "Health"),
            el("dl", { className: "a2a-peers-facts" },
              el("div", null, el("dt", null, "Status"), el("dd", null, nodeStateLabel(selectedNode, probing))),
              el("div", null, el("dt", null, "Latency"), el("dd", null, selectedNode.latency_ms != null ? selectedNode.latency_ms + " ms" : "—")),
              el("div", null, el("dt", null, "Last seen"), el("dd", null, formatLastSeen(selectedNode.last_seen)))
            ),
            selectedNode.last_error
              ? el("div", { className: "a2a-peers-error" }, textNode(selectedNode.last_error))
              : null
          ),
          probeInfo ? el("section", { className: "a2a-peers-inspector-section" },
            el("h3", null, textNode(probeInfo.name || selectedNode.id)),
            probeInfo.description ? el("p", null, textNode(probeInfo.description)) : null,
            el("dl", { className: "a2a-peers-facts" },
              probeInfo.version ? el("div", null, el("dt", null, "Version"), el("dd", null, textNode(probeInfo.version))) : null,
              probeInfo.protocol ? el("div", null, el("dt", null, "Protocol"), el("dd", null, textNode(probeInfo.protocol))) : null,
              el("div", null, el("dt", null, "Auth"), el("dd", null, (probeInfo.authRequired || probeInfo.auth_required) ? "Required" : "Not advertised"))
            )
          ) : el("div", { className: "a2a-peers-inspector-empty" }, probing ? "Reading Agent Card…" : "Probe this peer to load its Agent Card."),
          probeInfo ? el("section", { className: "a2a-peers-inspector-section" },
            el("h3", null, "Capabilities"),
            enabledCapabilities.length
              ? el("div", { className: "a2a-peers-chip-list" }, enabledCapabilities.map(function (capability) {
                  return el(Badge, { key: capability, tone: "outline" }, textNode(capability));
                }))
              : el("p", null, "None advertised")
          ) : null,
          probeInfo ? el("section", { className: "a2a-peers-inspector-section a2a-peers-skills-section" },
            el("div", { className: "a2a-peers-section-heading" },
              el("h3", null, "Skills"),
              el(Badge, { tone: "outline" }, textNode(skills.length))
            ),
            skills.length
              ? el("div", { className: "a2a-peers-skills-list" }, skills.map(function (skill, index) {
                  return el("article", { key: textNode(skill.id || index), className: "a2a-peers-skill-row" },
                    el("strong", null, textNode(skill.name || skill.id || "Skill")),
                    skill.description ? el("p", null, textNode(skill.description)) : null,
                    skill.tags && skill.tags.length
                      ? el("div", { className: "a2a-peers-skill-tags" }, textNode(skill.tags.join(" · ")))
                      : null
                  );
                }))
              : el("p", null, "No skills advertised")
          ) : null
        ) : el("div", { className: "a2a-peers-inspector-empty" }, "Select a peer to inspect it.")
      ),
      el("div", { className: "a2a-peers-conversation-list", "aria-label": "Conversations" },
        el("div", { className: "a2a-peers-nav-heading" },
          el("span", null, "Conversations"),
          el("span", null, conversations.length)
        ),
        el("div", { className: "a2a-peers-conversation-items" }, conversationItems)
      )
    );

    return el("div", { className: "a2a-peers-root" },
      el("header", { className: "a2a-peers-toolbar" },
        el("div", { className: "a2a-peers-toolbar-copy" },
          el("h1", null, "A2A Peers"),
          el("p", null, "Direct sessions with configured agents — home routing is bypassed.")
        ),
        el("div", { className: "a2a-peers-toolbar-actions" },
          el(Badge, { tone: "outline" }, nodes.length + (nodes.length === 1 ? " peer" : " peers")),
          el(Button, {
            type: "button",
            outlined: true,
            size: "sm",
            onClick: function () {
              loadNodes().then(function () {
                if (selected) doProbe(selected);
              });
            },
            disabled: loadingNodes || probing
          }, loadingNodes ? "Refreshing…" : "Refresh")
        )
      ),
      el("div", { className: "a2a-peers-workspace" },
        el("aside", { className: "a2a-peers-peer-nav", "aria-label": "A2A peers" },
          el("div", { className: "a2a-peers-nav-heading" },
            el("span", null, "Peers"),
            el("span", null, nodes.length)
          ),
          el("div", { className: "a2a-peers-peer-list", "aria-label": "Configured A2A peers" }, peerOptions)
        ),
        conversation,
        inspector
      )
    );
  }

  var registry = window.__HERMES_PLUGINS__;
  if (!SDK || !SDK.React) {
    if (registry && registry.register) {
      registry.register("hermes-a2a-peers", function () {
        return React ? React.createElement("div", { className: "a2a-peers-root" }, "A2A Peers — SDK not ready") : null;
      });
    }
  } else {
    window.__HERMES_PLUGINS__.register("hermes-a2a-peers", A2APeersApp);
  }
})();
