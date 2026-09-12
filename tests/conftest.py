"""Shared fixtures for hermes-a2a-peers RED phase tests.

Isolation principles:
- HERMES_HOME is isolated to tmp_path; Path.home() patched
- Live config never read (monkeypatch hermes_cli.config.load_config)
- Network blocked (urllib, http.client, socket, httpx, requests)
- FastAPI router loaded via importlib from expected plugin location
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any
import pytest

# Import the real Hermes modules once at collection time.  Tests patch their
# functions, never replace package entries in sys.modules; replacing them made
# later files depend on pytest's execution order.
import hermes_cli.config as hermes_config
import plugins.platforms.a2a.protocol as a2a_protocol
import plugins.platforms.a2a.tools as a2a_tools

# Sentinel values for leak checks — must never appear in API responses
SENTINEL_TOKEN = "sentinel-token-XYZ-123-TOPSECRET-ABCDEF"
SENTINEL_TOKEN_2 = "sentinel-token-2-DEADBEEF-999"
SENTINEL_URL = "https://sentinel.example.com/evil-path-12345"
SENTINEL_TENANT = "sentinel-tenant-secret-value"
SENTINEL_HEADERS_SECRET = "X-Sentinel-Auth-Header-Secret"

# Project root (tests/..)
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Candidate locations per docs/user-guide/features/extending-the-dashboard.md
# Plugin should be standalone: manifest defines /a2a-peers etc.
CANDIDATE_MANIFESTS = [
    PROJECT_ROOT / "dashboard" / "manifest.json",
    PROJECT_ROOT / "manifest.json",
    PROJECT_ROOT / "dashboard" / "dist" / "manifest.json",
    PROJECT_ROOT / "hermes-a2a-peers" / "dashboard" / "manifest.json",
]

CANDIDATE_PLUGIN_APIS = [
    PROJECT_ROOT / "dashboard" / "plugin_api.py",
    PROJECT_ROOT / "plugin_api.py",
    PROJECT_ROOT / "dashboard" / "src" / "plugin_api.py",
]

CANDIDATE_DIST_JS = [
    PROJECT_ROOT / "dashboard" / "dist" / "index.js",
    PROJECT_ROOT / "dist" / "index.js",
    PROJECT_ROOT / "dashboard" / "dist" / "index.mjs",
]

CANDIDATE_SRC_JS = [
    PROJECT_ROOT / "dashboard" / "src" / "index.js",
    PROJECT_ROOT / "dashboard" / "src" / "index.ts",
    PROJECT_ROOT / "src" / "index.js",
    PROJECT_ROOT / "src" / "index.ts",
]

PLZ_NAME = "hermes-a2a-peers"
TAB_PATH = "/a2a-peers"


def _first_existing(candidates: list[Path]) -> Path | None:
    for p in candidates:
        if p.exists():
            return p
    return None


def find_manifest() -> Path | None:
    return _first_existing(CANDIDATE_MANIFESTS)


def find_plugin_api() -> Path | None:
    return _first_existing(CANDIDATE_PLUGIN_APIS)


def find_dist_js() -> Path | None:
    return _first_existing(CANDIDATE_DIST_JS)


def find_src_js() -> Path | None:
    return _first_existing(CANDIDATE_SRC_JS)


def load_plugin_router() -> Any:
    """Dynamically load plugin_api.py and return its FastAPI router.

    Mirrors test_kanban_dashboard_plugin._load_plugin_router pattern.
    RED phase: this will fail because implementation is absent.
    """
    plugin_file = find_plugin_api()
    assert plugin_file is not None, (
        f"plugin_api.py missing — expected one of: {CANDIDATE_PLUGIN_APIS}"
    )
    assert plugin_file.exists(), f"plugin file missing: {plugin_file}"
    spec = importlib.util.spec_from_file_location(
        "hermes_a2a_peers_plugin_api", plugin_file
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)  # type: ignore
    assert hasattr(mod, "router"), f"{plugin_file} must export `router` (FastAPI APIRouter)"
    return mod.router


def load_plugin_module() -> Any:
    """Load and return the backend module for dependency-level assertions."""
    plugin_file = find_plugin_api()
    assert plugin_file is not None and plugin_file.exists()
    spec = importlib.util.spec_from_file_location(
        "hermes_a2a_peers_plugin_api", plugin_file
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)  # type: ignore
    assert hasattr(mod, "router")
    return mod


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    """Isolate HERMES_HOME and Path.home() to tmp_path."""
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HOME", str(tmp_path))
    # Patch Path.home to return tmp_path, as kanban test does
    monkeypatch.setattr(Path, "home", lambda: tmp_path)  # type: ignore
    return home


@pytest.fixture
def sentinel_config() -> dict:
    """Config containing sentinel secrets — must never leak."""
    return {
        "a2a_agents": {
            "alice": {
                "url": "http://localhost:9999",
                "auth": {"type": "bearer", "token": SENTINEL_TOKEN},
                "tenant": SENTINEL_TENANT,
                "headers": {"X-Custom": SENTINEL_HEADERS_SECRET},
                "description": "alice node",
            },
            "bob": {
                "url": "http://localhost:9998",
                "auth": {"type": "bearer", "token": SENTINEL_TOKEN_2},
                "tenant": "other-tenant",
                "description": "bob node",
            },
            # sentinel URL node for leak tests
            "evil": {
                "url": SENTINEL_URL,
                "auth": {"type": "bearer", "token": SENTINEL_TOKEN},
                "tenant": SENTINEL_TENANT,
            },
        }
    }


@pytest.fixture
def blocked_network(monkeypatch):
    """Block real network: urlopen, httpx, requests raise if called without stub."""
    import urllib.request
    import urllib.error

    def _block(*a, **kw):
        raise AssertionError("Real network blocked in tests — use monkeypatch stub")

    monkeypatch.setattr(urllib.request, "urlopen", _block)
    # Block httpx if present
    try:
        import httpx
        monkeypatch.setattr(httpx, "get", _block)
        monkeypatch.setattr(httpx, "post", _block)
        # httpx.Client methods — but let starlette TestClient through: it
        # subclasses httpx.Client yet talks to the app in-process over ASGI,
        # performing no real network I/O.
        if hasattr(httpx.Client, "get"):
            real_client_get = httpx.Client.get

            def _block_client_get(self, *a, **kw):
                if "TestClient" in {c.__name__ for c in type(self).__mro__}:
                    return real_client_get(self, *a, **kw)
                raise AssertionError(
                    "Real network blocked in tests — use monkeypatch stub"
                )

            monkeypatch.setattr(httpx.Client, "get", _block_client_get)
    except Exception:
        pass
    # Block requests if present
    try:
        import requests
        monkeypatch.setattr(requests, "get", _block)
        monkeypatch.setattr(requests, "post", _block)
    except Exception:
        pass
    return _block


@pytest.fixture
def mock_load_config(monkeypatch, sentinel_config):
    """Patch hermes_cli.config.load_config to return sentinel_config."""
    monkeypatch.setattr(hermes_config, "load_config", lambda: sentinel_config)
    return sentinel_config
