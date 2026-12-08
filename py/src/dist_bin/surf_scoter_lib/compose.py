#SPDX:MIT
"""Assemble the dev environment's compose file.

The universal configuration file's `compose` holds the sources, as the
generator found and read them: the installation's frame, the variant chosen
for each role (`dev-env: role-variants`), and the features on the search
path.  This puts them together, checking every layer against the rules of the
layer below it:

  * the frame's `compose` is the skeleton, with its `options` merged in;
  * each role's variant changes its service as the frame's `roles: ROLE`
    rules allow, and its own `rules` (which must be within the frame's) say
    what may change on top of it;
  * features change the `dev` service as the `dev` variant's rules allow;
  * so do the configuration's settings file's values (`settings_service`),
    after its features, which it can name too.

A change on a path whose rule carries a risk is a `Finding`.  So is a frame
that no longer keeps the containers apart (`frame_check`), as the frame can
be edited.  `check_policy` decides, by the policy mode, whether to run.

The document keeps its `${run:NAME}` values until `render` fills them in,
once the run knows them; every other `$` is written as `$$`, so compose
reads it as text.
"""
import json
import math
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import argutil, log, settings_file
from .err import ConfigErr
from .user_config import UserConfig

SECTION = "dev-env"
ROLES_KEY = "role-variants"
DEV_ROLE = "dev"

# The policy modes (`dev-env: values: policy-mode`, `--policy-mode`).
MODE_WARN = "warn"
MODE_PROMPT = "prompt"
MODE_STOP = "stop"
POLICY_MODES = (MODE_WARN, MODE_PROMPT, MODE_STOP)
DEFAULT_POLICY_MODE = MODE_PROMPT

# Risk levels, read like CVSS scores.
NO_RISK = 0.0
BLOCKED = 10.0
# A frame that no longer keeps the containers apart.
FRAME_CHECK_LEVEL = 9.5
FRAME_CHECK_ID = "frame-isolation"

# The values `scoter run` fills in.
RUN_NAMES = frozenset({
    "firewall-image", "firewall-name",
    "gateway-image", "gateway-name",
    "gateway-config-host", "gateway-config-container",
    "gateway-ca-host", "gateway-ca-cert-host",
    "dev-image", "container-name",
    "project-clone-host", "project-clone-container",
    "settings-host", "settings-container",
    "persistent-store-container", "persistent-store-volume",
    "sshd-port-env", "sshd-port",
    "secret-names",
})
RUN_TOKEN = re.compile(r"\$\{run:([^}]*)\}")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# An environment variable's name, as the generator checks it.
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A container path, as the generator checks it (`container_path_problem`).
CONTAINER_PATH = re.compile(r"(/[A-Za-z0-9._-]+)+")
MAX_CONTAINER_PATH = 255
# A size: a number with an optional unit (`64m`, `1.5g`, `512kb`).
SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*([bkmgt]?)b?", re.IGNORECASE)
SIZE_UNITS = {"": 1, "b": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}

# The runtime's socket: a mount of it is the runtime itself.
RUNTIME_SOCKETS = ("docker.sock", "podman.sock", "containerd.sock")


def is_container_path(path: str) -> bool:
    """Whether `path` is a plain absolute container path, without `.` or `..` parts."""
    return (
        len(path) <= MAX_CONTAINER_PATH
        and bool(CONTAINER_PATH.fullmatch(path))
        and not any(part in (".", "..") for part in path.split("/"))
    )


def is_env_name(name: str) -> bool:
    """Whether `name` is an environment variable's name."""
    return bool(ENV_NAME.fullmatch(name))


class ComposeErr(ConfigErr):
    """The compose sources can't be put together."""


# ---------------------------------------------------------------------
# Findings


@dataclass(frozen=True)
class Finding:
    """A risky change, or a frame that no longer keeps the containers apart."""

    risk: str
    level: float
    # `ROLE: dotted.path`, or what the frame check found.
    where: str
    # Who made the change: `frame`, `variant ROLE/NAME`, `feature NAME`.
    layer: str
    detail: str = ""

    def __str__(self) -> str:
        detail = f": {self.detail}" if self.detail else ""
        return f"[{self.level:.1f} {self.risk}] {self.where} ({self.layer}){detail}"


# ---------------------------------------------------------------------
# Value kinds


def _number(value: Any) -> float | None:
    """A number or size as a number (sizes in bytes); None if it's neither."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        found = SIZE.fullmatch(value.strip())
        if found:
            return float(found.group(1)) * SIZE_UNITS[found.group(2).lower()]
    return None


def _matches(name: str, pattern: str) -> bool:
    """Whether `name` is `pattern`, or starts with it when it ends in `*`."""
    if pattern.endswith("*"):
        return name.startswith(pattern[:-1])
    return name == pattern


class Kind:
    """What a value may be."""

    def problem(self, value: Any) -> str | None:
        """Why `value` isn't of this kind, if it isn't."""
        raise NotImplementedError

    def within(self, outer: "Kind") -> bool:
        """Whether every value of this kind is of `outer`."""
        raise NotImplementedError


@dataclass(frozen=True)
class AnyKind(Kind):
    """Any value."""

    def problem(self, value: Any) -> str | None:
        return None

    def within(self, outer: Kind) -> bool:
        return isinstance(outer, AnyKind)

    def __str__(self) -> str:
        return "any"


@dataclass(frozen=True)
class TextKind(Kind):
    """Any text (numbers are text, as compose reads them)."""

    def problem(self, value: Any) -> str | None:
        if isinstance(value, str) or (isinstance(value, (int, float)) and not isinstance(value, bool)):
            return None
        return "must be text"

    def within(self, outer: Kind) -> bool:
        return isinstance(outer, (AnyKind, TextKind))

    def __str__(self) -> str:
        return "text"


@dataclass(frozen=True)
class PathKind(Kind):
    """An absolute container path."""

    def problem(self, value: Any) -> str | None:
        if isinstance(value, str) and is_container_path(value):
            return None
        return "must be a plain absolute container path"

    def within(self, outer: Kind) -> bool:
        return isinstance(outer, (AnyKind, TextKind, PathKind))

    def __str__(self) -> str:
        return "path"


@dataclass(frozen=True)
class RangeKind(Kind):
    """A number or size from `low` to `high`, as written."""

    low: Any
    high: Any

    def bounds(self) -> tuple[float, float]:
        low, high = _number(self.low), _number(self.high)
        if low is None or high is None:
            raise ComposeErr(f"`range: [{self.low}, {self.high}]` isn't numbers or sizes")
        return low, high

    def problem(self, value: Any) -> str | None:
        number = _number(value)
        low, high = self.bounds()
        if number is None or not low <= number <= high:
            return f"must be from {self.low} to {self.high}"
        return None

    def within(self, outer: Kind) -> bool:
        if isinstance(outer, AnyKind):
            return True
        if isinstance(outer, RangeKind):
            low, high = self.bounds()
            outer_low, outer_high = outer.bounds()
            return outer_low <= low and high <= outer_high
        return False

    def __str__(self) -> str:
        return f"from {self.low} to {self.high}"


@dataclass(frozen=True)
class EnumKind(Kind):
    """One of a list."""

    values: tuple[Any, ...]

    def problem(self, value: Any) -> str | None:
        if any(value == v and type(value) is type(v) for v in self.values):
            return None
        return "must be one of " + ", ".join(json.dumps(v) for v in self.values)

    def within(self, outer: Kind) -> bool:
        return all(outer.problem(v) is None for v in self.values)

    def __str__(self) -> str:
        return "one of " + ", ".join(json.dumps(v) for v in self.values)


@dataclass(frozen=True)
class EnvironmentKind(Kind):
    """A map checked entry by entry, by name: blocked names, and a level for each name."""

    names: str
    values: Kind
    blocked: tuple[str, ...]
    # (level, pattern), in the order written.
    levels: tuple[tuple[float, str], ...]
    unlisted: float

    def name_problem(self, name: str) -> str | None:
        """Why `name` can't be an entry's name, if it can't."""
        if self.names == "env" and not is_env_name(name):
            return "isn't an environment variable's name"
        return None

    def level(self, name: str) -> float:
        """The risk level of an entry named `name`."""
        if any(_matches(name, p) for p in self.blocked):
            return BLOCKED
        found = [level for level, pattern in self.levels if _matches(name, pattern)]
        return max(found) if found else self.unlisted

    def entry_problem(self, name: str, value: Any) -> str | None:
        """Why `name: value` can't be an entry, if it can't."""
        problem = self.name_problem(name)
        if problem is not None:
            return problem
        if value is None:
            # Compose would copy it from the host's environment.
            return "must have a value"
        problem = self.values.problem(value)
        return f"value {problem}" if problem else None

    def problem(self, value: Any) -> str | None:
        if not isinstance(value, Mapping):
            return "must be a map of names to values"
        for name, item in value.items():
            problem = self.entry_problem(name, item)
            if problem:
                return f"`{name}` {problem}"
        return None

    def within(self, outer: Kind) -> bool:
        if isinstance(outer, AnyKind):
            return True
        if not isinstance(outer, EnvironmentKind):
            return False
        if outer.names == "env" and self.names != "env":
            return False
        if not self.values.within(outer.values):
            return False
        # Every name blocked stays blocked, and every level kept or raised.
        if not set(outer.blocked) <= set(self.blocked):
            return False
        patterns = {p for _, p in outer.levels} | {p for _, p in self.levels}
        if any(self.level(p.rstrip("*")) < outer.level(p.rstrip("*")) for p in patterns):
            return False
        return self.unlisted >= outer.unlisted

    def __str__(self) -> str:
        return "environment entries"


def parse_kind(value: Any, where: str) -> Kind:
    """A rule's value kind, as written."""
    simple = {"any": AnyKind(), "text": TextKind(), "path": PathKind()}
    if isinstance(value, str) and value in simple:
        return simple[value]
    if isinstance(value, Mapping) and len(value) == 1:
        ((name, spec),) = value.items()
        if name == "range":
            if (
                isinstance(spec, list) and len(spec) == 2
                and all(_number(v) is not None for v in spec)
                and _number(spec[0]) <= _number(spec[1])  # type: ignore[operator]
            ):
                return RangeKind(spec[0], spec[1])
            raise ComposeErr(f"{where}: `range` must be [MIN, MAX], numbers or sizes, MIN first")
        if name == "enum":
            if isinstance(spec, list) and spec and all(
                isinstance(v, (str, bool, int, float)) for v in spec
            ):
                return EnumKind(tuple(spec))
            raise ComposeErr(f"{where}: `enum` must be a list of single values")
        if name == "environment":
            return _parse_environment(spec, where)
    raise ComposeErr(
        f"{where}: a kind is `any`, `text`, `path`, `{{range: [MIN, MAX]}}`, "
        "`{enum: [...]}` or `{environment: {...}}`"
    )


def _level(value: Any, where: str) -> float:
    number = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            number = None
    if number is None or not NO_RISK <= number <= BLOCKED:
        raise ComposeErr(f"{where}: a risk level is from 0.0 (risk-free) to 10.0 (blocked)")
    return float(number)


def _patterns(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise ComposeErr(f"{where}: must be a list of names")
    return tuple(value)


def _parse_environment(spec: Any, where: str) -> EnvironmentKind:
    if not isinstance(spec, Mapping):
        raise ComposeErr(f"{where}: `environment` must be a mapping")
    unknown = set(spec) - {"names", "values", "blocked", "risk", "unlisted"}
    if unknown:
        raise ComposeErr(f"{where}: `environment` has unknown keys: {', '.join(sorted(unknown))}")
    names = spec.get("names", "env")
    if names not in ("env", "text"):
        raise ComposeErr(f"{where}: `names` is `env` or `text`")
    levels: list[tuple[float, str]] = []
    risk = spec.get("risk") or {}
    if not isinstance(risk, Mapping):
        raise ComposeErr(f"{where}: `risk` maps levels to lists of names")
    for level, patterns in risk.items():
        levels.extend(
            (_level(level, f"{where}.risk"), p) for p in _patterns(patterns, f"{where}.risk.{level}")
        )
    return EnvironmentKind(
        names=names,
        values=parse_kind(spec.get("values", "text"), f"{where}.values"),
        blocked=_patterns(spec.get("blocked") or [], f"{where}.blocked"),
        levels=tuple(levels),
        unlisted=_level(spec.get("unlisted", NO_RISK), f"{where}.unlisted"),
    )


# ---------------------------------------------------------------------
# Rules


@dataclass(frozen=True)
class Rule:
    """What may be done at one path."""

    set: Kind | None = None
    add: Kind | None = None
    drop: Kind | None = None
    risk: str | None = None
    level: float = NO_RISK

    def within(self, outer: "Rule") -> str | None:
        """Why this rule grants more than `outer`, if it does."""
        for name in ("set", "add", "drop"):
            mine, theirs = getattr(self, name), getattr(outer, name)
            if mine is None:
                continue
            if theirs is None:
                return f"`{name}` isn't allowed there"
            if not mine.within(theirs):
                return f"`{name}: {mine}` is wider than `{theirs}`"
        # A rule without a risk of its own keeps the outer one's (`under`).
        if self.risk is not None and self.level < outer.level:
            return f"its risk level {self.level} is below {outer.level}"
        return None

    def under(self, outer: "Rule") -> "Rule":
        """This rule, with `outer`'s risk where it's higher."""
        if outer.level <= self.level:
            return self
        return Rule(self.set, self.add, self.drop, self.risk or outer.risk, outer.level)


RuleSet = dict[str, Rule]


def parse_rules(value: Any, where: str) -> RuleSet:
    """A rule set, as written: dotted paths to their permissions."""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ComposeErr(f"{where}: must map dotted paths to rules")
    rules: RuleSet = {}
    for path, spec in value.items():
        at = f"{where}.{path}"
        if not path or any(not part for part in path.split(".")):
            raise ComposeErr(f"{at}: isn't a dotted path")
        if not isinstance(spec, Mapping) or not spec:
            raise ComposeErr(f"{at}: must have `set`, `add` or `drop`")
        unknown = set(spec) - {"set", "add", "drop", "risk"}
        if unknown:
            raise ComposeErr(f"{at}: unknown keys: {', '.join(sorted(unknown))}")
        kinds = {
            name: parse_kind(spec[name], f"{at}.{name}") if name in spec else None
            for name in ("set", "add", "drop")
        }
        if not any(kinds.values()):
            raise ComposeErr(f"{at}: must have `set`, `add` or `drop`")
        risk, level = None, NO_RISK
        if "risk" in spec:
            spec_risk = spec["risk"]
            if not isinstance(spec_risk, Mapping) or set(spec_risk) - {"id", "level"}:
                raise ComposeErr(f"{at}.risk: must be {{id: NAME, level: 0.0-10.0}}")
            risk = spec_risk.get("id")
            if not isinstance(risk, str) or not risk:
                raise ComposeErr(f"{at}.risk.id: must be a name")
            level = _level(spec_risk.get("level"), f"{at}.risk.level")
        rules[path] = Rule(kinds["set"], kinds["add"], kinds["drop"], risk, level)
    return rules


def narrowing_problems(inner: RuleSet, outer: RuleSet, where: str) -> list[str]:
    """Where `inner` grants more than `outer`."""
    problems = []
    for path, rule in inner.items():
        if path not in outer:
            problems.append(f"{where}.{path}: the frame doesn't allow changes there")
            continue
        problem = rule.within(outer[path])
        if problem:
            problems.append(f"{where}.{path}: {problem}")
    return problems


# ---------------------------------------------------------------------
# Merging


def normalize(service: Any) -> Any:
    """A service with its `environment` as a map, and `tmpfs` as a list."""
    if not isinstance(service, dict):
        return service
    service = dict(service)
    env = service.get("environment")
    if isinstance(env, list):
        mapped: dict[str, Any] = {}
        for item in env:
            name, eq, value = str(item).partition("=")
            mapped[name] = value if eq else None
        service["environment"] = mapped
    if isinstance(service.get("tmpfs"), str):
        service["tmpfs"] = [service["tmpfs"]]
    return service


def identity(path: str, item: Any) -> tuple[str, str]:
    """What makes a list item the same item: a mount's target, or its value."""
    last = path.rsplit(".", 1)[-1]
    if isinstance(item, Mapping) and isinstance(item.get("target"), str):
        return ("target", item["target"])
    if isinstance(item, str) and last == "tmpfs":
        return ("target", item.split(":", 1)[0])
    if isinstance(item, str) and last == "volumes":
        parts = item.split(":")
        return ("target", parts[1] if len(parts) > 1 else parts[0])
    if isinstance(item, str):
        return ("value", item)
    return ("value", json.dumps(item, sort_keys=True))


def deep_merge(base: Any, layer: Any, path: str = "") -> Any:
    """`layer` merged onto `base`, unchecked: maps by key, lists by item identity."""
    if isinstance(base, dict) and isinstance(layer, Mapping):
        merged = dict(base)
        for key, value in layer.items():
            at = f"{path}.{key}" if path else key
            merged[key] = deep_merge(merged[key], value, at) if key in merged else value
        return merged
    if isinstance(base, list) and isinstance(layer, list):
        merged_list = list(base)
        for item in layer:
            ident = identity(path, item)
            index = next((i for i, v in enumerate(merged_list) if identity(path, v) == ident), None)
            if index is None:
                merged_list.append(item)
            else:
                merged_list[index] = item
        return merged_list
    return layer


@dataclass
class Layer:
    """One layer's changes to a service: who makes them, and under which rules."""

    name: str
    role: str
    rules: RuleSet
    # Whose rules they are, for messages.
    rules_from: str
    # A feature's own level, applied to every value it changes.
    level: float = NO_RISK
    risk: str | None = None
    findings: list[Finding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def refuse(self, path: str, why: str) -> None:
        self.errors.append(f"{self.name}: `{self.role}: {path}` {why}")

    def changed(self, path: str, rule: Rule, detail: str = "", level: float = NO_RISK) -> None:
        """Record a change at `path`, as a finding if it's risky."""
        level = max(level, rule.level, self.level)
        if level <= NO_RISK:
            return
        risk = rule.risk or self.risk or path
        self.findings.append(Finding(risk, level, f"{self.role}: {path}", self.name, detail))

    def check(self, kind: Kind | None, permission: str, path: str, value: Any) -> bool:
        """Whether `value` may be `permission`ed at `path`; recorded if not."""
        if kind is None:
            self.refuse(path, f"can't be changed that way (`{permission}`) by {self.rules_from}")
            return False
        problem = kind.problem(value)
        if problem:
            self.refuse(path, f"{problem} ({self.rules_from})")
            return False
        return True


def _rule_below(rules: RuleSet, path: str) -> bool:
    prefix = f"{path}."
    return any(p.startswith(prefix) for p in rules)


def apply_service(service: dict[str, Any], content: Any, layer: Layer, path: str = "") -> dict[str, Any]:
    """`content` merged onto `service`, each change checked against `layer`'s rules."""
    if not isinstance(content, Mapping):
        layer.refuse(path or ".", "must be a mapping")
        return service
    merged = dict(service)
    for key, value in content.items():
        at = f"{path}.{key}" if path else key
        current = merged.get(key)
        if value == current:
            continue
        rule = layer.rules.get(at)
        if rule is not None:
            merged[key] = _apply_rule(current, value, rule, layer, at)
        elif _rule_below(layer.rules, at) and isinstance(value, Mapping):
            base = current if isinstance(current, dict) else {}
            merged[key] = apply_service(base, value, layer, at)
        else:
            layer.refuse(at, f"isn't allowed by {layer.rules_from}")
    return merged


def _apply_rule(current: Any, value: Any, rule: Rule, layer: Layer, path: str) -> Any:
    if isinstance(value, list) and rule.add is not None and isinstance(current, (list, type(None))):
        merged = list(current or [])
        for item in value:
            ident = identity(path, item)
            index = next((i for i, v in enumerate(merged) if identity(path, v) == ident), None)
            if index is None:
                if layer.check(rule.add, "add", path, item):
                    merged.append(item)
                    layer.changed(path, rule, f"adds {_shown(item)}")
            elif merged[index] != item and layer.check(rule.set, "set", path, item):
                merged[index] = item
                layer.changed(path, rule, f"changes {_shown(item)}")
        return merged
    if isinstance(value, Mapping) and rule.add is not None and isinstance(current, (dict, type(None))):
        merged_map = dict(current or {})
        for name, item in value.items():
            if name in merged_map and merged_map[name] == item:
                continue
            permission, kind = ("set", rule.set) if name in merged_map else ("add", rule.add)
            if isinstance(rule.add, EnvironmentKind):
                # An environment's entries are checked by name, under its levels.
                env = kind if isinstance(kind, EnvironmentKind) else None
                if env is None:
                    layer.check(None, permission, f"{path}.{name}", item)
                    continue
                problem = env.entry_problem(name, item)
                if problem:
                    layer.refuse(f"{path}.{name}", f"{problem} ({layer.rules_from})")
                    continue
                merged_map[name] = item
                layer.changed(path, rule, f"sets `{name}`", env.level(name))
            elif layer.check(kind, permission, f"{path}.{name}", item):
                merged_map[name] = item
                layer.changed(path, rule, f"sets `{name}`")
        return merged_map
    if layer.check(rule.set, "set", path, value):
        layer.changed(path, rule, f"sets {_shown(value)}")
        return value
    return current


def apply_drops(service: dict[str, Any], drops: Any, layer: Layer) -> dict[str, Any]:
    """`drops` (dotted paths to the items to remove, or null for the whole value) taken out of `service`."""
    if drops is None:
        return service
    if not isinstance(drops, Mapping):
        layer.refuse("drop", "must map dotted paths to what's removed")
        return service
    service = dict(service)
    for path, items in drops.items():
        rule = layer.rules.get(path)
        parent, _, key = path.rpartition(".")
        holder = _holder(service, parent)
        if holder is None or key not in holder:
            continue
        if rule is None or rule.drop is None:
            layer.refuse(path, f"can't be removed (`drop`) by {layer.rules_from}")
            continue
        if items is None:
            if layer.check(rule.drop, "drop", path, holder[key]):
                del holder[key]
                layer.changed(path, rule, "removes it")
            continue
        if not isinstance(items, list):
            layer.refuse(path, "`drop` must list what's removed, or be null for the whole value")
            continue
        current = holder[key]
        for item in items:
            if not layer.check(rule.drop, "drop", path, item):
                continue
            if isinstance(current, dict):
                current.pop(item, None)
            elif isinstance(current, list):
                ident = identity(path, item)
                current[:] = [v for v in current if identity(path, v) != ident and v != item]
            layer.changed(path, rule, f"removes {_shown(item)}")
    return service


def _holder(service: dict[str, Any], parent: str) -> dict[str, Any] | None:
    """The map at `parent` in `service`, copied so it can change; None if it isn't there."""
    holder = service
    for part in parent.split(".") if parent else []:
        child = holder.get(part)
        if not isinstance(child, dict):
            return None
        holder[part] = dict(child)
        holder = holder[part]
    for key, value in list(holder.items()):
        if isinstance(value, (list, dict)):
            holder[key] = type(value)(value)
    return holder


def _shown(value: Any) -> str:
    text = json.dumps(value, sort_keys=True) if not isinstance(value, str) else value
    return f"`{text}`" if len(text) <= 80 else f"`{text[:77]}...`"


def _has_path(service: Mapping[str, Any], path: str) -> bool:
    current: Any = service
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return False
        current = current[part]
    return True


# ---------------------------------------------------------------------
# The sources


@dataclass(frozen=True)
class Source:
    """One source file, as the generator found it."""

    name: str
    file: str
    data: Mapping[str, Any]
    shadows: str | None = None
    base: str | None = None
    stale: bool = False

    @staticmethod
    def of(value: Any) -> "Source":
        if not isinstance(value, Mapping) or not isinstance(value.get("data"), Mapping):
            raise ComposeErr("The universal configuration file's `compose` isn't as the generator writes it")
        return Source(
            name=str(value.get("name")), file=str(value.get("file")), data=value["data"],
            shadows=value.get("shadows"), base=value.get("base"), stale=bool(value.get("stale")),
        )


@dataclass
class Sources:
    """The compose sources in the universal configuration file."""

    frame: Source
    variants: dict[str, Source]
    features: dict[str, Source]
    search: list[str]
    available: Mapping[str, Any]

    @staticmethod
    def of(config: UserConfig) -> "Sources":
        found = config.raw("compose")
        if not isinstance(found, Mapping):
            raise ComposeErr(
                f"The setup chooses no compose variants (`{SECTION}: {ROLES_KEY}`), so there's "
                "nothing to assemble the compose file from."
            )
        variants = found.get("variants") or {}
        features = found.get("features") or {}
        return Sources(
            frame=Source.of(found.get("frame")),
            variants={role: Source.of(v) for role, v in variants.items()},
            features={name: Source.of(f) for name, f in features.items()},
            search=[str(d) for d in found.get("search") or []],
            available=found.get("available") or {},
        )

    def stale(self) -> list[Source]:
        """The chosen variants and the features whose copy is behind what it shadows."""
        return [s for s in [*self.variants.values(), *self.features.values()] if s.stale]


# What became of a project suggestion (the settings file's `suggested`).
APPLIED = "applied"
YOURS = "yours"
DECLINED = "declined"
UNMAPPED = "unmapped"
REFUSED = "refused"


@dataclass(frozen=True)
class Suggestion:
    """One project suggestion, and what became of it."""

    item: str
    value: Any
    status: str
    detail: str = ""

    def __str__(self) -> str:
        text = f"{self.item} = {_shown(self.value)}: {self.status}"
        return f"{text} ({self.detail})" if self.detail else text


@dataclass
class Assembly:
    """An assembled compose document, with `${run:NAME}` values still in it."""

    document: dict[str, Any]
    findings: list[Finding]
    variants: dict[str, str]
    features: list[str]
    warnings: list[str]
    # The rules features and settings change the `dev` service under.
    dev_rules: RuleSet
    suggestions: list[Suggestion] = field(default_factory=list)


def _options(frame: Mapping[str, Any], config: UserConfig) -> list[tuple[str, str, Any]]:
    """The frame's options chosen by the setup: (option, choice, content)."""
    options = frame.get("options") or {}
    if not isinstance(options, Mapping):
        raise ComposeErr("The frame's `options` must map each option to its choices")
    chosen = []
    for option, choices in options.items():
        if not isinstance(choices, Mapping) or not choices:
            raise ComposeErr(f"The frame's `options.{option}` must map each choice to compose content")
        value = config.optional_value(SECTION, option)
        if value not in choices:
            raise ComposeErr(
                f"Set `{SECTION}: values: {option}` to one of {', '.join(sorted(choices))} "
                f"(it's {value!r}), for the frame's `options.{option}`"
            )
        chosen.append((option, value, choices[value]))
    return chosen


# The settings file's values, as the `dev` service's keys.
SETTINGS_KEYS = {
    "cpus": ("cpus",),
    "mem-limit": ("mem_limit", "memswap_limit"),
    "pids-limit": ("pids_limit",),
    "shm-size": ("shm_size",),
}


def _size_text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def settings_service(settings: Mapping[str, Any]) -> dict[str, Any]:
    """The settings file's values (as the generator checked them) as `dev` service content."""
    service: dict[str, Any] = {}
    for key, targets in SETTINGS_KEYS.items():
        if key in settings:
            for target in targets:
                service[target] = settings[key]
    if settings.get("read-only-root") is True:
        service["read_only"] = True
    environment = settings.get("environment")
    if isinstance(environment, Mapping) and environment:
        service["environment"] = dict(environment)
    tmpfs = settings.get("tmpfs")
    if isinstance(tmpfs, list) and tmpfs:
        service["tmpfs"] = [
            f"{item['path']}:size={_size_text(item['size'])}"
            for item in tmpfs if isinstance(item, Mapping) and "path" in item and "size" in item
        ]
    return service


def settings_features(config: UserConfig, features: Sequence[str] = ()) -> list[str]:
    """The settings file's features, then `features`, each once."""
    named = settings_file.contents(config).get("features")
    chosen = [str(f) for f in named] if isinstance(named, list) else []
    return chosen + [f for f in features if f not in chosen]


def _feature_layer(name: str, feature: Source, dev_rules: RuleSet, label: str) -> Layer:
    level = feature.data.get("risk-level")
    return Layer(
        name=label, role=DEV_ROLE, rules=dev_rules,
        rules_from=f"the `{DEV_ROLE}` variant's rules",
        level=_level(level, f"{feature.file}: risk-level") if level is not None else NO_RISK,
        risk=f"feature:{name}",
    )


def _provided(sources: Sources, features: Sequence[str]) -> set[str]:
    """The names `features` provide, and their own."""
    names = set(features)
    for name in features:
        feature = sources.features.get(name)
        provides = feature.data.get("provides") if feature is not None else None
        if isinstance(provides, list):
            names.update(str(p) for p in provides)
    return names


def apply_suggestions(
    service: dict[str, Any], settings: Mapping[str, Any], sources: Sources, features: Sequence[str],
    dev_rules: RuleSet, findings: list[Finding],
) -> tuple[dict[str, Any], list[Suggestion], list[str]]:
    """The settings file's suggestions applied to the `dev` service, each on its own.

    A suggestion your own settings set, or `declined` names, isn't applied;
    one outside the variant's rules is refused, and the rest still apply.
    Returns the service, what became of each suggestion, and the features applied.
    """
    own = {k: v for k, v in settings.items() if k != settings_file.SUGGESTED_KEY}
    declined = settings_file.declined(settings)
    provided = _provided(sources, features)
    out: list[Suggestion] = []
    applied: list[str] = []
    for item in settings_file.suggestion_items(settings.get(settings_file.SUGGESTED_KEY)):
        shown = item.settings()
        value = item.value if item.kind != "features" else item.name
        if item.key in declined:
            out.append(Suggestion(item.key, value, DECLINED))
            continue
        if item.kind == "features":
            if item.name in provided or item.value in provided:
                out.append(Suggestion(item.key, value, YOURS, "a feature you chose provides it"))
                continue
            if item.value is None:
                out.append(Suggestion(item.key, value, UNMAPPED, "no single feature provides it"))
                continue
            feature = sources.features.get(item.value)
            if feature is None or (feature.data.get("applies-to") or DEV_ROLE) != DEV_ROLE:
                out.append(Suggestion(item.key, value, REFUSED, f"no feature `{item.value}` for `{DEV_ROLE}`"))
                continue
            layer = _feature_layer(item.value, feature, dev_rules, f"suggested feature {item.value}")
            changed = apply_drops(json.loads(json.dumps(service)), feature.data.get("drop"), layer)
            changed = apply_service(changed, normalize(feature.data.get("service") or {}), layer)
            detail = f"with `{item.value}`"
        else:
            if item.yours(own):
                out.append(Suggestion(item.key, value, YOURS, "your own settings set it"))
                continue
            layer = Layer(
                name=f"suggested {item.key}", role=DEV_ROLE, rules=dev_rules,
                rules_from=f"the `{DEV_ROLE}` variant's rules",
            )
            changed = apply_service(json.loads(json.dumps(service)), normalize(settings_service(shown)), layer)
            detail = ""
        if layer.errors:
            prefix = f"{layer.name}: "
            out.append(Suggestion(
                item.key, value, REFUSED, "; ".join(e.removeprefix(prefix) for e in layer.errors),
            ))
            continue
        service = changed
        findings.extend(layer.findings)
        out.append(Suggestion(item.key, value, APPLIED, detail))
        if item.kind == "features" and item.value is not None:
            applied.append(item.value)
    return service, out, applied


def assemble(config: UserConfig, features: Sequence[str] = ()) -> Assembly:
    """The compose document the setup chooses, with the settings file's, and `features`, added to `dev`."""
    sources = Sources.of(config)
    settings = settings_file.contents(config)
    features = settings_features(config, features)
    frame = sources.frame.data
    if not isinstance(frame.get("compose"), Mapping):
        raise ComposeErr(f"The frame ({sources.frame.file}) has no `compose`")
    document: dict[str, Any] = json.loads(json.dumps(frame["compose"]))
    for _, _, content in _options(frame, config):
        document = deep_merge(document, content)
    services = document.get("services")
    if not isinstance(services, dict):
        raise ComposeErr(f"The frame's `compose.services` ({sources.frame.file}) must be a mapping")

    errors: list[str] = []
    findings: list[Finding] = []
    role_rules = frame.get("roles") or {}
    requires = frame.get("requires") or {}
    if not isinstance(role_rules, Mapping) or not isinstance(requires, Mapping):
        raise ComposeErr(f"The frame's `roles` and `requires` ({sources.frame.file}) must be mappings")
    dev_rules: RuleSet = {}
    for role in services:
        variant = sources.variants.get(role)
        if variant is None:
            errors.append(f"No variant is chosen for the `{role}` role (`{SECTION}: {ROLES_KEY}: {role}`)")
            continue
        frame_rules = parse_rules(role_rules.get(role), f"frame roles.{role}")
        own_rules = parse_rules(variant.data.get("rules"), f"{variant.file}: rules")
        errors.extend(narrowing_problems(own_rules, frame_rules, f"{variant.file}: rules"))
        layer = Layer(
            name=f"variant {role}/{variant.name}", role=role, rules=frame_rules,
            rules_from=f"the frame's `roles: {role}`",
        )
        service = normalize(services[role] or {})
        service = apply_drops(service, variant.data.get("drop"), layer)
        service = apply_service(service, normalize(variant.data.get("service") or {}), layer)
        for needed in requires.get(role) or []:
            if not _has_path(service, needed):
                layer.errors.append(f"{layer.name}: the frame needs the `{role}` service to have `{needed}`")
        services[role] = service
        errors.extend(layer.errors)
        findings.extend(layer.findings)
        if role == DEV_ROLE:
            dev_rules = {
                path: rule.under(frame_rules[path]) for path, rule in own_rules.items() if path in frame_rules
            }

    for name in features:
        feature = sources.features.get(name)
        if feature is None:
            errors.append(f"No feature `{name}` (`scoter compose list` lists them)")
            continue
        role = feature.data.get("applies-to") or DEV_ROLE
        if role != DEV_ROLE:
            errors.append(f"The feature `{name}` applies to `{role}`; features apply only to `{DEV_ROLE}`")
            continue
        layer = _feature_layer(name, feature, dev_rules, f"feature {name}")
        service = apply_drops(services[DEV_ROLE], feature.data.get("drop"), layer)
        services[DEV_ROLE] = apply_service(service, normalize(feature.data.get("service") or {}), layer)
        errors.extend(layer.errors)
        findings.extend(layer.findings)

    # The project's suggestions, then your own values over them.
    suggestions: list[Suggestion] = []
    if DEV_ROLE in services and DEV_ROLE in sources.variants:
        services[DEV_ROLE], suggestions, applied = apply_suggestions(
            services[DEV_ROLE], settings, sources, features, dev_rules, findings,
        )
        features = [*features, *(f for f in applied if f not in features)]

    content = settings_service(settings)
    if content and DEV_ROLE in services and DEV_ROLE in sources.variants:
        where = settings_file.file_of(config) or settings_file.FILE_NAME
        layer = Layer(
            name=f"settings {where}", role=DEV_ROLE, rules=dev_rules,
            rules_from=f"the `{DEV_ROLE}` variant's rules",
        )
        services[DEV_ROLE] = apply_service(services[DEV_ROLE], normalize(content), layer)
        errors.extend(layer.errors)
        findings.extend(layer.findings)

    if errors:
        raise ComposeErr("The compose file can't be assembled:\n" + "\n".join(f"  * {e}" for e in errors))
    findings.extend(frame_check(document))
    warnings = [
        f"Your copy {s.file} is behind {s.shadows or 'the file it was copied from'}, "
        f"which changed since you copied it: `scoter compose diff` shows how."
        for s in sources.stale()
        if s in sources.variants.values() or s.name in features
    ]
    return Assembly(
        document=document,
        findings=findings,
        variants={role: v.name for role, v in sources.variants.items()},
        features=list(features),
        warnings=warnings,
        dev_rules=dev_rules,
        suggestions=suggestions,
    )


# ---------------------------------------------------------------------
# The frame check


def frame_check(document: Mapping[str, Any]) -> list[Finding]:
    """What, in the assembled document, no longer keeps the containers apart."""
    found: list[str] = []
    services = document.get("services") or {}
    networks = document.get("networks") or {}
    isolated = networks.get("isolated") if isinstance(networks, Mapping) else None
    if not (isinstance(isolated, Mapping) and isolated.get("internal") is True):
        found.append("the `isolated` network isn't `internal: true`")
    dev = services.get(DEV_ROLE) if isinstance(services, Mapping) else None
    if not isinstance(dev, Mapping):
        found.append("there's no `dev` service")
    else:
        dev_networks = dev.get("networks")
        names = list(dev_networks) if isinstance(dev_networks, (list, Mapping)) else []
        if names != ["isolated"]:
            found.append("the `dev` service isn't on the `isolated` network alone")
    gateway = services.get("gateway") if isinstance(services, Mapping) else None
    if not isinstance(gateway, Mapping) or gateway.get("network_mode") != "service:firewall":
        found.append("the `gateway` service doesn't use the firewall's network (`service:firewall`)")
    for name, service in (services.items() if isinstance(services, Mapping) else []):
        found.extend(f"`{name}`: {p}" for p in _service_problems(name, service))
    return [Finding(FRAME_CHECK_ID, FRAME_CHECK_LEVEL, problem, "frame") for problem in found]


def _service_problems(name: str, service: Any) -> list[str]:
    if not isinstance(service, Mapping):
        return ["isn't a mapping"]
    problems = []
    if "ALL" not in (service.get("cap_drop") or []):
        problems.append("doesn't drop every capability (`cap_drop: [ALL]`)")
    options = [str(o).replace(" ", "") for o in service.get("security_opt") or []]
    if not any(o in ("no-new-privileges:true", "no-new-privileges") for o in options):
        problems.append("lacks `security_opt: no-new-privileges:true`")
    if service.get("ports"):
        problems.append("publishes ports")
    if service.get("privileged"):
        problems.append("is privileged")
    for key in ("pid", "ipc", "uts", "userns_mode", "cgroup", "network_mode"):
        if service.get(key) == "host":
            problems.append(f"shares the host's namespace (`{key}: host`)")
    mode = service.get("network_mode")
    if mode is not None and not (name == "gateway" and mode == "service:firewall"):
        problems.append(f"sets `network_mode: {mode}`")
    for volume in service.get("volumes") or []:
        source = volume.get("source") if isinstance(volume, Mapping) else str(volume).split(":", 1)[0]
        if isinstance(source, str) and any(source.endswith(s) for s in RUNTIME_SOCKETS):
            problems.append(f"mounts the container runtime's socket ({source})")
    return problems


# ---------------------------------------------------------------------
# Rendering


def render(document: Any, values: Mapping[str, str]) -> Any:
    """`document` with each `${run:NAME}` filled in, and every other `$` written as `$$`."""
    unknown = set(values) - RUN_NAMES
    if unknown:
        raise ComposeErr(f"Not run values: {', '.join(sorted(unknown))}")
    for name, value in values.items():
        # JSON would hold it, but no path or name the run makes has one (DEV-2).
        if CONTROL.search(value):
            raise ComposeErr(f"The run value `{name}` has a control character: {value!r}")

    def text(value: str) -> str:
        parts = []
        last = 0
        for match in RUN_TOKEN.finditer(value):
            name = match.group(1)
            if name not in RUN_NAMES:
                raise ComposeErr(f"`${{run:{name}}}` isn't a value `scoter run` fills in")
            if name not in values:
                raise ComposeErr(f"No value for `${{run:{name}}}`")
            parts.append(value[last:match.start()].replace("$", "$$"))
            parts.append(values[name].replace("$", "$$"))
            last = match.end()
        parts.append(value[last:].replace("$", "$$"))
        return "".join(parts)

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return text(value)
        if isinstance(value, Mapping):
            return {text(k): walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value

    return walk(document)


def write(document: Any, path: Path) -> None:
    """Write the rendered document as JSON, which compose reads as YAML."""
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def own_files(config: UserConfig) -> list[str]:
    """Each chosen variant, and each feature, that isn't the distribution's own: yours, or a copy you changed.

    They set the containers' defences and (for the gateway) the programs it
    runs, as the guarded settings do, so `scoter user-setup` reports them.
    """
    found = config.raw("compose")
    if not isinstance(found, Mapping):
        return []
    sources = Sources.of(config)
    report = []
    for kind, entries in (("variant", sources.variants), ("feature", sources.features)):
        for key, source in sorted(entries.items()):
            label = f"{key}/{source.name}" if kind == "variant" else key
            if source.base is not None:
                if Path(source.base).read_bytes() == Path(source.file).read_bytes():
                    continue
                report.append(f"the {kind} {label} is your changed copy ({source.file})")
            elif source.shadows is not None or not _in_distribution(config, source.file):
                report.append(f"the {kind} {label} is your own ({source.file})")
    return report


def _in_distribution(config: UserConfig, file: str) -> bool:
    # As the generator wrote them: the search path is made from the
    # distribution directory, and its parts may be symlinks.
    dist = config.active_location("distribution-dir")
    return dist is not None and Path(os.path.normpath(file)).is_relative_to(os.path.normpath(dist))


# ---------------------------------------------------------------------
# Policy


def policy_mode(config: UserConfig, given: str | None = None) -> str:
    """The policy mode: `given` (`--policy-mode`), or the setup's."""
    mode = given or config.optional_value(SECTION, "policy-mode") or DEFAULT_POLICY_MODE
    if mode not in POLICY_MODES:
        raise ConfigErr(f"The policy mode is one of {', '.join(POLICY_MODES)}, not {mode!r}")
    return mode


def accepted_risks(config: UserConfig) -> set[str]:
    """The risks accepted: everywhere (`dev-env: value-lists: accepted-risks`), and by the settings file."""
    accepted = set(config.value_list(SECTION, "accepted-risks"))
    own = settings_file.contents(config).get("accepted-risks")
    if isinstance(own, list):
        accepted.update(str(risk) for risk in own)
    return accepted


def check_policy(
    findings: Sequence[Finding],
    mode: str,
    accepted: set[str],
    *,
    ask: Callable[[str], str] = log.ask,
    can_ask: Callable[[], bool] = argutil.can_ask,
    ask_context: Callable[[str], None] = log.ask_context,
) -> bool:
    """Whether to go on, given the findings: a blocked one never; the rest as `mode` says."""
    refused = [f for f in findings if f.level >= BLOCKED]
    if refused:
        log.error("These are never allowed, so the environment won't start:")
        for finding in refused:
            log.error(f"  * {finding}")
        return False
    open_findings = sorted(
        (f for f in findings if f.risk not in accepted and f.level > NO_RISK),
        key=lambda f: -f.level,
    )
    if not open_findings:
        return True
    lines = "\n".join(f"  * {f}" for f in open_findings)
    if mode == MODE_WARN:
        log.warning(f"The dev environment's compose file takes these risks:\n{lines}")
        return True
    if mode == MODE_STOP:
        log.error(
            f"The dev environment's compose file takes these risks, so it won't start "
            f"(`{SECTION}: values: policy-mode` is `stop`):\n{lines}",
        )
        return False
    if not can_ask():
        log.error(f"The dev environment's compose file takes these risks:\n{lines}")
        log.error("There's no terminal to ask whether to go on, so it won't start.")
        return False
    ask_context(f"The dev environment's compose file takes these risks:\n{lines}")
    answer = ask("Start it anyway? [y/N] ").strip().lower()
    return answer in ("y", "yes")
