#SPDX:MIT
"""A merge workspace: the plan, and the directories the merge stages share.

`scoter merge` runs three stages, each a setup `runs` command, around one
private directory (`Store.workspace(LABEL)`):

    plan.json   what setup found: for each path that differs, what to do
    current/    your project's copy of each path to change or delete (read-only)
    incoming/   the fetched copy of each path to add or change
    result/     what the project should become, for the planned paths;
                setup starts it as a copy of current/, the merge tool changes it
    base/       empty for the two-way merge; a three-way setup would fill it

The merge tool only has to make `result/` right; the commit stage writes
your project from it, checking every path against the plan.  A tool can be
anything: what it leaves in `result/` is read as untrusted data.
"""
import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .. import jdata
from ..vcs_files import Kind
from ..verified import snapshot
from . import fsdir
from .manifest import KINDS, SHA256, ManifestErr

PLAN_SCHEMA = "surf-scoter-file-vcs-merge-plan-1"
PLAN_FILE = "plan.json"
CURRENT = "current"
INCOMING = "incoming"
RESULT = "result"
BASE = "base"
DIRS = (CURRENT, INCOMING, RESULT, BASE)
MAX_PLAN_BYTES = 64 * 1024 * 1024


class Action(StrEnum):
    """What the merge does with a path."""

    ADD = "add"
    MODIFY = "modify"
    DELETE = "delete"
    # Only in your project, and no `--delete`: left as it is.
    KEPT = "kept"
    # Never merged, with the reason.
    REFUSED = "refused"


# The actions that stage files and that the commit acts on.
ACTED = (Action.ADD, Action.MODIFY, Action.DELETE)


@dataclass(frozen=True)
class Planned:
    """A path that differs: what to do, why when it's refused, and both sides' hash and kind."""

    action: Action
    reason: str | None
    current: str | None
    incoming: str | None
    kind: Kind | None
    was: Kind | None

    def to_json(self) -> jdata.DictJsonData:
        """As JSON data."""
        return {
            "action": str(self.action), "reason": self.reason, "current": self.current,
            "incoming": self.incoming,
            "kind": None if self.kind is None else str(self.kind),
            "was": None if self.was is None else str(self.was),
        }

    @staticmethod
    def from_json(data: jdata.JsonData, where: str) -> "Planned":
        """Checked JSON data."""
        keys = {"action", "reason", "current", "incoming", "kind", "was"}
        if not isinstance(data, dict) or set(data) != keys:
            raise ManifestErr(f"{where}: must have exactly {sorted(keys)}")
        if data["action"] not in set(Action):
            raise ManifestErr(f"{where}: `action` must be one of {sorted(Action)}")
        for key in ("current", "incoming"):
            value = data[key]
            if value is not None and (not isinstance(value, str) or len(value) != 64 or not SHA256.fullmatch(value)):
                raise ManifestErr(f"{where}: `{key}` isn't a SHA-256, or null")
        for key in ("kind", "was"):
            if data[key] is not None and data[key] not in KINDS:
                raise ManifestErr(f"{where}: `{key}` must be one of {sorted(KINDS)}, or null")
        if data["reason"] is not None and not isinstance(data["reason"], str):
            raise ManifestErr(f"{where}: `reason` isn't text")
        return Planned(
            Action(data["action"]), data["reason"], data["current"], data["incoming"],
            None if data["kind"] is None else Kind(data["kind"]),
            None if data["was"] is None else Kind(data["was"]),
        )


@dataclass(frozen=True)
class Plan:
    """A merge's plan: the label, the fetch it came from, whether deletions were asked for, and each path."""

    label: str
    fetched: str
    delete: bool
    paths: dict[str, Planned]

    def to_json(self) -> jdata.DictJsonData:
        """As JSON data."""
        return {
            "$schema": PLAN_SCHEMA, "label": self.label, "fetched": self.fetched, "delete": self.delete,
            "paths": {rel: p.to_json() for rel, p in sorted(self.paths.items())},
        }

    @staticmethod
    def from_json(data: jdata.JsonData, where: str) -> "Plan":
        """Checked JSON data."""
        keys = {"$schema", "label", "fetched", "delete", "paths"}
        if not isinstance(data, dict) or data.get("$schema") != PLAN_SCHEMA or set(data) != keys:
            raise ManifestErr(f"{where}: not a `{PLAN_SCHEMA}` plan")
        label, fetched, delete, paths = data["label"], data["fetched"], data["delete"], data["paths"]
        if not isinstance(label, str) or not isinstance(fetched, str) or not isinstance(delete, bool):
            raise ManifestErr(f"{where}: `label`, `fetched` or `delete` is the wrong type")
        if not isinstance(paths, dict):
            raise ManifestErr(f"{where}: `paths` isn't a mapping")
        found: dict[str, Planned] = {}
        for rel, value in paths.items():
            try:
                snapshot.check_name(rel)
                snapshot.check_relative(rel)
            except snapshot.SnapshotErr as err:
                raise ManifestErr(f"{where}: {err}") from err
            found[rel] = Planned.from_json(value, f"{where}: {rel}")
        return Plan(label, fetched, delete, found)

    def acted(self) -> dict[str, Planned]:
        """The paths the merge acts on."""
        return {rel: p for rel, p in self.paths.items() if p.action in ACTED}


def save_plan(workspace: Path, plan: Plan) -> None:
    """Write the plan into the workspace."""
    with fsdir.open_root(workspace) as top:
        top.create(PLAN_FILE, json.dumps(plan.to_json(), sort_keys=True, indent=1).encode("ascii"), 0o600, exact=True)


def load_plan(workspace: Path) -> Plan:
    """The workspace's plan, checked."""
    with fsdir.open_root(workspace) as top:
        try:
            data, _ = top.read(PLAN_FILE, MAX_PLAN_BYTES)
        except (fsdir.FsDirErr, OSError) as err:
            raise ManifestErr(f"{workspace}: no plan to read ({err})") from err
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ManifestErr(f"{workspace / PLAN_FILE}: not JSON ({err})") from err
    return Plan.from_json(value, str(workspace / PLAN_FILE))
