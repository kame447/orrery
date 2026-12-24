"""The spawn dialog's catalog, built from the dashboard's ``/api/spawn-names`` answer."""

from __future__ import annotations

import json
from typing import Any


def normalize_spawn_catalog(remote: Any) -> dict[str, Any] | None:
    """Convert ``/api/spawn-names`` output to the cockpit catalog contract."""
    if not isinstance(remote, dict):
        return None

    providers = remote.get("providers")
    if isinstance(providers, list):
        normalized_providers: list[Any] = []
        for provider in providers:
            if not isinstance(provider, dict):
                normalized_providers.append(provider)
                continue
            normalized = dict(provider)
            # Optional picker capabilities inherit from provider to model. Old
            # catalogs still describe the same single, available launch path.
            normalized.setdefault("locality", "cloud")
            program = provider.get("program") or {
                "claude": "claude-code", "codex": "codex-cli",
            }.get(provider.get("id"), provider.get("id"))
            normalized.setdefault("harnesses", [{
                "id": program, "label": {"claude-code": "Claude Code", "codex-cli": "Codex"}.get(program, program),
                "available": True, "default": True,
            }] if program else [])
            models = provider.get("models")
            default_model = provider.get("default_model")
            # Previous models the dashboard names from the Claude catalog; the
            # cockpit folds them away. The default model is never one of them.
            overflow = provider.get("overflow_models")
            overflow_ids: list[str] = []
            if isinstance(overflow, list):
                for model in overflow:
                    if isinstance(model, str) and model != default_model \
                            and model not in overflow_ids:
                        overflow_ids.append(model)
                normalized["overflow_models"] = overflow_ids
            if isinstance(models, list):
                normalized["models"] = [
                    {
                        "id": model,
                        "label": model,
                        **({"default": True} if model == default_model else {}),
                        **({"overflow": True} if model in overflow_ids else {}),
                    }
                    if isinstance(model, str)
                    else {**model, "label": model["id"]} if isinstance(model, dict) and model.get("id")
                    else model
                    for model in models
                ]
            normalized_providers.append(normalized)
        remote["providers"] = normalized_providers

    dirs = remote.get("dirs")
    if isinstance(dirs, list):
        remote["dirs"] = [
            {"path": path, "label": path}
            if isinstance(path, str)
            else path
            for path in dirs
        ]

    naming = remote.get("naming")
    if not isinstance(naming, dict):
        names = remote.get("names")
        scientists = (
            [
                entry["name"]
                for entry in names
                if isinstance(entry, dict)
                and isinstance(entry.get("name"), str)
                and entry.get("status") != "occupied"
            ]
            if isinstance(names, list)
            else []
        )
        adjectives = remote.get("adjectives")
        remote["naming"] = {
            "scientists": scientists,
            "adjectives": adjectives if isinstance(adjectives, list) else [],
            # The compact API exposes per-scientist availability rather than
            # the full historical identity set. Exact collisions remain
            # authoritative at POST /api/spawn.
            "taken": [],
        }
    remote.setdefault("schema", 1)
    return remote


def merge_spawn_catalog(payload: bytes, *, runtime_mode: str | None = None) -> bytes:
    """Normalize telemetry data without local model or provider name overrides."""
    try:
        remote = normalize_spawn_catalog(json.loads(payload))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return payload
    if remote is None:
        return payload
    if runtime_mode is not None:
        remote["runtime_mode"] = runtime_mode
    return json.dumps(remote, ensure_ascii=False).encode("utf-8")
