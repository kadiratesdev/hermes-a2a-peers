"""Behavior 6: Static layout/frontend contract.

- standalone plugin metadata
- manifest /a2a-peers + api
- IIFE registers hermes-a2a-peers
- SDK.fetchJSON only (no direct window fetch/import/export/JSX)
- source and dist present
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.conftest import (
    PROJECT_ROOT,
    CANDIDATE_MANIFESTS,
    CANDIDATE_DIST_JS,
    CANDIDATE_SRC_JS,
    find_manifest,
    find_dist_js,
    find_src_js,
    PLZ_NAME,
    TAB_PATH,
)


def test_manifest_exists():
    m = find_manifest()
    assert m is not None, f"manifest.json missing — expected one of {CANDIDATE_MANIFESTS}"
    assert m.exists()


def test_manifest_defines_a2a_peers_path_and_api():
    m = find_manifest()
    assert m is not None, f"missing manifest {CANDIDATE_MANIFESTS}"
    data = json.loads(m.read_text(encoding="utf-8"))
    # name must be hermes-a2a-peers
    assert data.get("name") == PLZ_NAME, f"name must be {PLZ_NAME!r}, got {data.get('name')!r}"
    tab = data.get("tab") or {}
    assert tab.get("path") == TAB_PATH, f"tab.path must be {TAB_PATH!r}, got {tab.get('path')!r}"
    # api field must exist
    assert "api" in data, f"manifest missing 'api' field: {data}"
    api_val = data["api"]
    assert "plugin_api" in api_val, f"api should point to plugin_api.py, got {api_val!r}"
    # entry must exist
    assert "entry" in data, f"manifest missing 'entry': {data}"
    entry = data["entry"]
    assert "dist" in entry and entry.endswith(".js"), f"entry must be dist/*.js, got {entry!r}"


def test_manifest_standalone_plugin_metadata():
    m = find_manifest()
    assert m is not None
    data = json.loads(m.read_text(encoding="utf-8"))
    # Must have label, version, optional icon/description etc but at least label+version
    assert data.get("label"), "manifest missing label"
    assert data.get("version"), "manifest missing version"
    # Must NOT be a theme-only package; must have entry and tab
    assert data.get("entry"), "standalone plugin must have entry"
    # Ensure manifest is at dashboard/ or root and is valid JSON
    assert isinstance(data, dict)


def test_dist_exists_and_contains_iife_register():
    d = find_dist_js()
    assert d is not None, f"dist/index.js missing — expected one of {CANDIDATE_DIST_JS}"
    assert d.exists(), f"dist file missing: {d}"
    js = d.read_text(encoding="utf-8", errors="ignore")
    # IIFE pattern
    assert "(function" in js or "!function" in js or "(()=>" in js, "dist must be IIFE"
    # Must register hermes-a2a-peers
    assert PLZ_NAME in js, f"dist must contain {PLZ_NAME!r}"
    # Registration call
    assert "register" in js, "dist must call window.__HERMES_PLUGINS__.register"
    # Check literal register string
    assert f'register("{PLZ_NAME}"' in js or f"register('{PLZ_NAME}'" in js or f"register(`{PLZ_NAME}`" in js or 'register("hermes-a2a-peers"' in js, \
        f"dist must contain register(\"{PLZ_NAME}\", ...) : {js[:600]}"


def test_src_and_dist_both_present():
    src = find_src_js()
    dist = find_dist_js()
    assert src is not None and src.exists(), f"source file missing — expected one of {CANDIDATE_SRC_JS}"
    assert dist is not None and dist.exists(), f"dist file missing — expected one of {CANDIDATE_DIST_JS}"
    # src should be different file from dist
    assert src.resolve() != dist.resolve(), "src and dist must be separate files"
    src_text = src.read_text(encoding="utf-8", errors="ignore")
    assert len(src_text.strip()) > 0, "src file empty"


def test_sdk_fetchjson_only_no_direct_fetch():
    d = find_dist_js()
    assert d is not None and d.exists()
    js = d.read_text(encoding="utf-8", errors="ignore")
    # Must use SDK.fetchJSON
    assert "fetchJSON" in js, "dist must use SDK.fetchJSON (window.__HERMES_PLUGIN_SDK__.fetchJSON)"
    assert "SDK.fetchJSON" in js or "SDK .fetchJSON" in js or "__HERMES_PLUGIN_SDK__" in js, "dist must reference SDK.fetchJSON via __HERMES_PLUGIN_SDK__"
    # Forbidden: direct window.fetch, import, export, JSX (<Foo)
    # Forbid bare `window.fetch` (but allow commented? just check source)
    assert "window.fetch" not in js, "dist must not use direct window.fetch—use SDK.fetchJSON"
    # import/export as JS keywords at start of line (IIFE should not use ESM)
    assert not re.search(r"^\s*import\s+", js, flags=re.MULTILINE), "dist must not contain ESM import"
    assert not re.search(r"^\s*export\s+", js, flags=re.MULTILINE), "dist must not contain ESM export"
    # JSX heuristic: presence of React.createElement is allowed, but angle-bracket JSX like "<div" or "<Card" should not appear in raw IIFE
    # Allow < in comments may false-positive; check for JSX-like `<[A-Z]` patterns outside strings? Simple heuristic forbid "<" followed by capital letter
    if re.search(r"<[A-Z][A-Za-z]*\s*[>/]", js):
        # Could be inside string, but disallow obvious JSX
        assert False, "dist must not contain JSX syntax (e.g., <Card>); use React.createElement"

    src = find_src_js()
    if src is not None and src.exists():
        src_text = src.read_text(encoding="utf-8", errors="ignore")
        # Source should also use SDK.fetchJSON
        # Forbidden in source as well (enforces author discipline)
        assert "window.fetch" not in src_text or "SDK.fetchJSON" in src_text, "src should not use window.fetch"
        assert not re.search(r"^\s*import\s+.*from\s+[\"']react", src_text, flags=re.MULTILINE | re.IGNORECASE) or "SDK.React" in src_text or "SDK" in src_text, \
            "src should use SDK.React not direct react import"


def test_iife_registers_hermes_a2a_peers_exactly():
    d = find_dist_js()
    assert d is not None and d.exists()
    js = d.read_text(encoding="utf-8", errors="ignore")
    # Exact check: window.__HERMES_PLUGINS__.register("hermes-a2a-peers", ...)
    pattern = re.compile(r"window\.__HERMES_PLUGINS__\.register\s*\(\s*[\"']hermes-a2a-peers[\"']")
    assert pattern.search(js), f"dist must contain window.__HERMES_PLUGINS__.register(\"hermes-a2a-peers\", ...): not found in {js[:800]}"
    # IIFE closure: should end with )(); or })();
    assert ")();" in js or "})();" in js or "})()" in js, "dist must be closed IIFE with )();"


def test_manifest_api_file_exists():
    m = find_manifest()
    assert m is not None
    data = json.loads(m.read_text(encoding="utf-8"))
    api_rel = data.get("api")
    assert api_rel
    manifest_dir = m.parent
    api_path = (manifest_dir / api_rel).resolve()
    # Also handle case where api path is at dashboard/plugin_api.py relative to dashboard/
    candidates = [api_path, PROJECT_ROOT / api_rel, PROJECT_ROOT / "dashboard" / api_rel]
    exists = any(p.exists() for p in candidates)
    assert exists, f"api file {api_rel!r} referenced in manifest not found — tried {candidates}"


def test_frontend_peer_cards_are_keyboard_operable():
    js = find_dist_js().read_text(encoding="utf-8")
    assert "onKeyDown" in js
    assert "Enter" in js
    assert "aria-pressed" in js or "aria-selected" in js


def test_frontend_renders_capabilities_and_remote_task_state():
    js = find_dist_js().read_text(encoding="utf-8")
    assert "capabilities" in js
    assert "taskState" in js
    assert "Remote state" in js


def test_frontend_does_not_tell_user_to_hand_edit_config_yaml():
    js = find_dist_js().read_text(encoding="utf-8")
    assert "Add a2a_agents in config.yaml" not in js


def test_frontend_has_accessible_message_composer():
    js = find_dist_js().read_text(encoding="utf-8")
    assert '"aria-label": "Message' in js
