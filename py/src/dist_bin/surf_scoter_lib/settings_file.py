#SPDX:MIT
"""The settings file: your own settings for one configuration's dev environment.

    roles: {gateway: envoy}        # the variant for a role, in place of the setup's
    cpus: 8                        # the `dev` service, within the `dev` variant's rules
    mem-limit: 12g
    features: [gpu-nvidia]
    accepted-risks: [devices]
    declined: [read-only-root]     # project suggestions you refuse
    # ---- The project's suggestions: ... ----
    suggested: {"cpus": 4}         # the project's suggestions; the tools write it

It sits beside the configuration's `files/` and its host file
(`settings.yaml`), never among them, and is never pushed to the project.
It's kept with the configuration in the store, so it moves with `scoter
switch`, and it's changed only through `scoter unlock` and `scoter lock`;
a pull keeps the configuration in use's.

These scripts never parse it: it's text to them, kept exactly as you wrote
it, comments and all.  The generator reads it (`gen-scoter-uc
--settings-file`), checks it, and puts it in the universal configuration
file's `settings-file`, with its `roles` already in effect; `contents`
reads the rest from there, for `compose.assemble`.

Below the marker line (`MARKER`) are the project's suggestions (its project
file's `container: runtime`), which `suggestions.merge` writes again at each
pull, lock and review, as one JSON value: JSON is YAML too, and the tools
read the block back themselves (`suggested_in`), to show what changed.  Your
own values, above it, win; `declined` refuses a suggestion, by its item
(`SuggestionItem.key`).
"""
import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import fileutil
from .err import ConfigErr
from .user_config import UserConfig

FILE_NAME = "settings.yaml"
# As the generator allows.
MAX_FILE_BYTES = 64 * 1024
UNIVERSAL_KEY = "settings-file"
SUGGESTED_KEY = "suggested"
DECLINED_KEY = "declined"

# The line the suggestions follow; everything from it on is the tools'.
MARKER = "# ---- The project's suggestions: scoter writes this part again at each pull, lock and review ----"
MARKER_NOTE = """\
# Your own values, above, win; `declined: [ITEM]` refuses a suggestion, such as
# `cpus`, `environment:NAME`, `tmpfs:/path` or `features:NAME`.  A suggested
# feature is null when no single feature provides it: add the one you want to
# your own `features`."""
# The suggestions' values, each one item.
SCALAR_KEYS = ("cpus", "mem-limit", "pids-limit", "shm-size", "read-only-root")

# What `scoter unlock` writes when the configuration has no settings file yet.
STARTER = """\
# Your own settings for this configuration's dev environment.  They're never
# pushed to the project.  Every key may be left out; see "The settings file"
# in docs/contributors/user-owned-project-files.md.
#
# The variant for a role, in place of your setup's `dev-env: role-variants`:
# roles:
#   gateway: envoy
#
# The `dev` service, within the `dev` variant's rules (`scoter compose show`):
# cpus: 8
# mem-limit: 12g           # `mem_limit` and `memswap_limit`
# pids-limit: 8192
# shm-size: 2g
# read-only-root: true
# environment:
#   JAVA_TOOL_OPTIONS: "-Xmx8g"
# tmpfs:
#   - {path: /scratch, size: 1g}
#
# Features (`scoter compose list`) added to the `dev` service:
# features: [gpu-nvidia]
#
# Risks (as `scoter compose check` names them) this configuration's runs accept:
# accepted-risks: [devices]
#
# The project's suggestions (below the marker line, when it makes some) you refuse:
# declined: [read-only-root, "environment:JAVA_TOOL_OPTIONS", "features:gpu"]
"""


def read(path: Path) -> str | None:
    """The settings file at `path`, as text; None when there isn't one.

    Never read through a symlink, and refused over the size limit or when it
    isn't UTF-8.  Its contents are only checked by the generator.
    """
    try:
        fd = os.open(path, os.O_RDONLY | fileutil.O_NOFOLLOW | fileutil.O_BINARY)
    except FileNotFoundError:
        return None
    except OSError as err:
        raise ConfigErr(f"{path}: can't be read; it may be a symlink ({err})") from err
    with os.fdopen(fd, "rb") as inp:
        data = inp.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ConfigErr(f"{path}: larger than the {MAX_FILE_BYTES} bytes allowed")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise ConfigErr(f"{path}: isn't UTF-8 text ({err})") from err


def write(directory: Path, text: str) -> Path:
    """Write the settings file into `directory` (as `settings.yaml`), private to the user."""
    data = text.encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise ConfigErr(f"{FILE_NAME}: larger than the {MAX_FILE_BYTES} bytes allowed")
    return fileutil.write_private(directory, [FILE_NAME], data)


def digest(text: str | None) -> str:
    """A hash of the settings file's text, or of there being none."""
    if text is None:
        return "none"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def generator_args(path: Path) -> list[str]:
    """The generator's arguments for the settings file at `path`: none when there isn't one."""
    return ["--settings-file", str(path)] if os.path.lexists(path) else []


def contents(config: UserConfig) -> Mapping[str, Any]:
    """The settings the generator read (the universal file's `settings-file`); empty without one."""
    found = config.raw(UNIVERSAL_KEY)
    if not isinstance(found, Mapping):
        return {}
    data = found.get("contents")
    return data if isinstance(data, Mapping) else {}


def file_of(config: UserConfig) -> str | None:
    """The settings file the generator read; None without one."""
    found = config.raw(UNIVERSAL_KEY)
    file = found.get("file") if isinstance(found, Mapping) else None
    return file if isinstance(file, str) else None



def split(text: str) -> tuple[str, str | None]:
    """The settings file's own part, and the suggestions' part (from the marker on), if any."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.rstrip("\r\n") == MARKER:
            return "".join(lines[:i]), "".join(lines[i:])
    return text, None


def suggested_in(text: str | None) -> dict[str, Any] | None:
    """The suggestions the tools wrote into the settings file's `text`; None without them.

    Read back from the JSON the tools wrote, so a block edited by hand into
    something else is taken as none (the generator still checks it).
    """
    if text is None:
        return None
    _, block = split(text)
    if block is None:
        return None
    lines = [line for line in block.splitlines() if not line.lstrip().startswith("#")]
    body = "\n".join(lines).strip()
    prefix = f"{SUGGESTED_KEY}:"
    if not body.startswith(prefix):
        return None
    try:
        found = json.loads(body[len(prefix):])
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def with_suggested(text: str | None, suggested: Mapping[str, Any] | None) -> str | None:
    """The settings file's `text` with its suggestions replaced by `suggested`.

    None when that leaves nothing of yours and no suggestions; the starter
    stands in for your part when there was no file.
    """
    own = STARTER if text is None else split(text)[0]
    if text is not None and split(text)[1] is not None:
        # The blank line written before the marker.
        own = own.rstrip("\r\n") + "\n" if own.strip() else ""
    if not suggested:
        return None if own in ("", STARTER) else own
    if own:
        own = own.rstrip("\r\n") + "\n\n"
    body = json.dumps(suggested, indent=2, ensure_ascii=True).splitlines()
    # Indented, so the mapping's later lines are within the key's.
    block = "\n".join([f"{SUGGESTED_KEY}: {body[0]}", *(f"  {line}" for line in body[1:])])
    return f"{own}{MARKER}\n{MARKER_NOTE}\n{block}\n"


@dataclass(frozen=True)
class SuggestionItem:
    """One of the project's suggestions."""

    # What `declined` names it by: `cpus`, `environment:NAME`, `tmpfs:/path`, `features:NAME`.
    key: str
    # The settings file key it's under.
    kind: str
    # The variable's name, the tmpfs path or the feature's provided name; None for a scalar.
    name: str | None
    # The value; a tmpfs's size; the feature file chosen, or None.
    value: Any

    def settings(self) -> dict[str, Any]:
        """As settings file values."""
        if self.kind == "environment":
            return {"environment": {self.name: self.value}}
        if self.kind == "tmpfs":
            return {"tmpfs": [{"path": self.name, "size": self.value}]}
        if self.kind == "features":
            return {"features": [] if self.value is None else [self.value]}
        return {self.kind: self.value}

    def yours(self, own: Mapping[str, Any]) -> bool:
        """Whether your own settings `own` set this item already (a feature is checked by the caller)."""
        if self.kind in SCALAR_KEYS:
            return self.kind in own
        if self.kind == "environment":
            env = own.get("environment")
            return isinstance(env, Mapping) and self.name in env
        if self.kind == "tmpfs":
            tmpfs = own.get("tmpfs")
            return isinstance(tmpfs, list) and any(
                isinstance(t, Mapping) and t.get("path") == self.name for t in tmpfs
            )
        return False


def suggestion_items(suggested: Any) -> list[SuggestionItem]:
    """The suggestions in `suggested` (the settings file's, or a project's
    `container: runtime` with its features mapped), one per item."""
    if not isinstance(suggested, Mapping):
        return []
    items: list[SuggestionItem] = []
    for key in SCALAR_KEYS:
        if key in suggested:
            items.append(SuggestionItem(key, key, None, suggested[key]))
    env = suggested.get("environment")
    if isinstance(env, Mapping):
        items.extend(SuggestionItem(f"environment:{n}", "environment", str(n), v) for n, v in env.items())
    tmpfs = suggested.get("tmpfs")
    if isinstance(tmpfs, list):
        items.extend(
            SuggestionItem(f"tmpfs:{t['path']}", "tmpfs", str(t["path"]), t.get("size"))
            for t in tmpfs if isinstance(t, Mapping) and isinstance(t.get("path"), str)
        )
    features = suggested.get("features")
    if isinstance(features, Mapping):
        items.extend(
            SuggestionItem(f"features:{n}", "features", str(n), None if f is None else str(f))
            for n, f in features.items()
        )
    return items


def declined(settings: Mapping[str, Any]) -> set[str]:
    """The items your settings `settings` decline."""
    found = settings.get(DECLINED_KEY)
    return {str(d) for d in found} if isinstance(found, list) else set()
