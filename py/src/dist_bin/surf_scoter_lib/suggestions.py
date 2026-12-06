#SPDX:MIT
"""The project's suggestions for the dev environment, merged into your settings file.

A project file may suggest values for the `dev` service (`container:
runtime`): the generator checks their shape (no `$`, no raw compose, only
the settings file's keys, and features by the name they're provided by).
They never reach a run as they are.  Seeding (each pull, lock and review)
writes them into the configuration's settings file, below its marker line,
with each suggested feature mapped to the one feature file that provides it
(`provides`), or null when none does, or more than one; the review shows the
result, and approval stores it.  A run then applies each suggestion that
your own values don't set and `declined` doesn't refuse, within the `dev`
variant's rules (`compose.assemble`).
"""
from collections.abc import Mapping
from typing import Any

from . import compose, settings_file
from .user_config import UserConfig

RUNTIME_KEY = "runtime"


def project_runtime(config: UserConfig) -> Mapping[str, Any] | None:
    """The project file's `container: runtime`, as the generator checked it; None without one."""
    project = config.project_setup() or {}
    container = project.get("container") if isinstance(project, Mapping) else None
    runtime = container.get(RUNTIME_KEY) if isinstance(container, Mapping) else None
    return runtime if isinstance(runtime, Mapping) else None


def providers(config: UserConfig, name: str) -> list[str]:
    """The usable features that provide `name`, by name."""
    if config.raw("compose") is None:
        return []
    found = []
    for feature, source in compose.Sources.of(config).features.items():
        provides = source.data.get("provides")
        if isinstance(provides, list) and name in provides:
            found.append(feature)
    return sorted(found)


def proposed(config: UserConfig) -> dict[str, Any] | None:
    """The project's suggestions, as the settings file holds them: each
    feature mapped to the one feature that provides it, or null."""
    runtime = project_runtime(config)
    if not runtime:
        return None
    out = {key: value for key, value in runtime.items() if key != "features"}
    features = runtime.get("features")
    if isinstance(features, list) and features:
        mapped: dict[str, str | None] = {}
        for name in (str(f) for f in features):
            found = providers(config, name)
            mapped[name] = found[0] if len(found) == 1 else None
        out["features"] = mapped
    return out


def merge(text: str | None, config: UserConfig) -> str | None:
    """The settings file `text` with the suggestions of the project `config` read; None for no file."""
    return settings_file.with_suggested(text, proposed(config))
