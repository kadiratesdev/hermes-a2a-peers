"""Register the A2A Peers plugin with Hermes."""

from __future__ import annotations

from pathlib import Path


def register(ctx) -> None:
    import importlib.util

    path = Path(__file__).resolve().parent / "node_command.py"
    spec = importlib.util.spec_from_file_location("hermes_a2a_peers_node_command", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ctx.register_command(
        "node",
        handler=mod.handle_node,
        description="Send a prompt to a configured A2A peer.",
        args_hint="<id> <message>",
    )
