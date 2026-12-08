#SPDX:MIT
"""Show, check and change what the dev environment's compose file is made from.

A Surf Scoter sub-command.

`scoter run` assembles the compose file from the installation's frame, the
variant your setup chooses for each role (`dev-env: role-variants`), and
features, with your settings file's values.  This shows what it would
assemble, and its risks.  In a project with a configuration, it's that
configuration's (the unlocked copy, while it's unlocked), with its settings
file; elsewhere, your setup's alone.

  show [--full] [--output FILE]  the variants chosen, the findings, and with
                                 `--full` the whole document
  list                           every variant and feature found
  check [--policy-mode MODE]     the policy check alone; exits 1 if it refuses
  copy ROLE/NAME                 copy a variant (or `features/NAME`) into your
                                 own compose directory to change, keeping the
                                 original beside it as NAME.yaml.base
  diff ROLE/NAME                 how your copy, and the file it shadows, each
                                 changed since you copied it
  merge                          write the project's suggestions into your
                                 settings file again, through the review, as
                                 `scoter review` does (while it's unlocked,
                                 `scoter lock` does it)
"""
import argparse
import difflib
import json
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from surf_scoter_lib import BAD_EXECUTION_ARGS_CODE, UserConfig, compose, gen_parser, generator, log, review, run_config
from surf_scoter_lib import settings_file as settings
from surf_scoter_lib.err import ConfigErr, SurfScoterErr
from surf_scoter_lib.pull import lifecycle, porcelain, workdir

EXTENSION = ".yaml"
BASE_SUFFIX = ".base"
FEATURES_DIR = "features"
# A role's, a variant's or a feature's name, as the generator checks it.
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{1,63}")


def _print_findings(findings: Sequence[compose.Finding], accepted: set[str]) -> None:
    if not findings:
        log.required("Findings: none")
        return
    log.required("Findings:")
    for finding in sorted(findings, key=lambda f: -f.level):
        note = " (accepted)" if finding.risk in accepted and finding.level < compose.BLOCKED else ""
        log.required(f"  * {finding}{note}")


def show(config: UserConfig, args: argparse.Namespace) -> int:
    """The variants chosen, where each came from, the findings, and the document."""
    sources = compose.Sources.of(config)
    assembly = compose.assemble(config, args.features)
    log.required(f"Frame: {sources.frame.file}")
    own = settings.file_of(config)
    roles = settings.contents(config).get("roles") or {}
    if own:
        log.required(f"Settings file: {own}")
    log.required("Role variants (dev-env: role-variants" + (", and your settings file's roles" if roles else "") + "):")
    for role, variant in sorted(sources.variants.items()):
        notes = []
        if variant.shadows:
            notes.append(f"shadows {variant.shadows}")
        if variant.stale:
            notes.append("stale: `scoter compose diff` shows how")
        if role in roles:
            notes.insert(0, "your settings file's")
        extra = f"  ({'; '.join(notes)})" if notes else ""
        log.required(f"  {role}: {variant.name}  {variant.file}{extra}")
    if assembly.features:
        log.required("Features: " + ", ".join(assembly.features))
    if assembly.suggestions:
        log.required("The project's suggestions (`scoter compose merge` merges them again):")
        for suggestion in assembly.suggestions:
            log.required(f"  * {review.clean(str(suggestion))}")
    for warning in assembly.warnings:
        log.warning(f"Warning: {warning}")
    _print_findings(assembly.findings, compose.accepted_risks(config))
    text = json.dumps(assembly.document, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        log.info(f"Wrote the compose document, with its `${{run:NAME}}` values, to {args.output}")
    elif args.full:
        log.required("Compose document (`scoter run` fills in the `${run:NAME}` values):")
        log.required_raw(text)
    return 0


def list_sources(config: UserConfig, _args: argparse.Namespace) -> int:
    """Every variant and feature on the search path."""
    sources = compose.Sources.of(config)
    chosen = {role: v.name for role, v in sources.variants.items()}
    log.required("Searched: " + ", ".join(sources.search))

    def line(entry: Mapping[str, Any], mark: str) -> str:
        notes = []
        if entry.get("description"):
            notes.append(str(entry["description"]))
        if entry.get("shadows"):
            notes.append("your copy" + (", stale" if entry.get("stale") else ""))
        if entry.get("problem"):
            notes.append(f"UNUSABLE: {entry['problem']}")
        return f"  {mark} {entry.get('name')}  {entry.get('file')}" + (
            f"\n      {' | '.join(notes)}" if notes else ""
        )

    variants = sources.available.get("variants") or {}
    for role in sorted(variants):
        log.required(f"{role}:")
        for entry in variants[role]:
            log.required(line(entry, "*" if chosen.get(role) == entry.get("name") else " "))
    log.required("features:")
    for entry in sources.available.get("features") or []:
        log.required(line(entry, " "))
    log.required("(* chosen by `dev-env: role-variants`)")
    return 0


def check(config: UserConfig, args: argparse.Namespace) -> int:
    """The policy check alone."""
    assembly = compose.assemble(config, args.features)
    for warning in assembly.warnings:
        log.warning(f"Warning: {warning}")
    mode = compose.policy_mode(config, args.policy_mode)
    if compose.check_policy(assembly.findings, mode, compose.accepted_risks(config)):
        log.info("The compose file passes the policy check.")
        return 0
    return 1


def _relative(spec: str, config: UserConfig) -> str:
    """`ROLE/NAME` or `features/NAME`, checked, as the file's path in a search directory."""
    sources = compose.Sources.of(config)
    roles = set((sources.frame.data.get("compose") or {}).get("services") or {})
    kind, _, name = spec.partition("/")
    if kind not in roles | {FEATURES_DIR} or not NAME.fullmatch(name) or name.endswith(BASE_SUFFIX):
        raise ConfigErr(
            f"Name a variant as ROLE/NAME (ROLE one of {', '.join(sorted(roles))}) "
            f"or a feature as {FEATURES_DIR}/NAME, not {spec!r}"
        )
    return f"{kind}/{name}{EXTENSION}"


def _search(config: UserConfig) -> list[Path]:
    search = [Path(d) for d in compose.Sources.of(config).search]
    if not search:
        raise ConfigErr("`dev-env: path-lists: compose-search` lists no directories")
    return search


def copy(config: UserConfig, args: argparse.Namespace) -> int:
    """Copy a file into the first search directory, with its original beside it."""
    rel = _relative(args.name, config)
    search = _search(config)
    target = search[0] / rel
    if target.exists():
        log.error(f"{target} is already there; `scoter compose diff {args.name}` compares it.")
        return 1
    source = next((d / rel for d in search[1:] if (d / rel).is_file()), None)
    if source is None:
        log.error(f"No {rel} to copy in {', '.join(str(d) for d in search[1:])}")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    shutil.copyfile(source, Path(str(target) + BASE_SUFFIX))
    log.info(f"Copied {source} to {target}; change it there.  It's used in place of the original from now on.")
    return 0


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines(keepends=True) if path.is_file() else []


def diff(config: UserConfig, args: argparse.Namespace) -> int:
    """Your copy's changes, and the shadowed file's, since the copy was made."""
    rel = _relative(args.name, config)
    search = _search(config)
    mine = next((d / rel for d in search if (d / rel).is_file()), None)
    if mine is None:
        log.error(f"No {rel} in {', '.join(str(d) for d in search)}")
        return 1
    index = next(i for i, d in enumerate(search) if (d / rel) == mine)
    shadowed = next((d / rel for d in search[index + 1:] if (d / rel).is_file()), None)
    base = Path(str(mine) + BASE_SUFFIX)
    if not base.is_file():
        log.error(f"{mine} has no {base.name}: it's your own, not a copy.")
        return 1
    theirs = _lines(shadowed) if shadowed else []
    log.required(f"Changed in {shadowed or 'the original (now gone)'} since you copied it:")
    log.required_lines_raw(difflib.unified_diff(_lines(base), theirs, str(base), str(shadowed or "(gone)")))
    log.required(f"\nYour changes in {mine}:")
    log.required_lines_raw(difflib.unified_diff(_lines(base), _lines(mine), str(base), str(mine)))
    if theirs == _lines(base):
        log.required("\nThe original hasn't changed since you copied it.")
    else:
        log.required(f"\nOnce your copy has the changes you want, copy {shadowed} over {base.name} to mark it current.")
    return 0


def merge(config: UserConfig, _args: argparse.Namespace) -> int:
    """The project's suggestions merged into your settings file again, through the review."""
    return lifecycle.review_in_use(config, porcelain.Options())


ACTIONS = {"show": show, "list": list_sources, "check": check, "copy": copy, "diff": diff, "merge": merge}


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    config, argv, parser = gen_parser(
        argv, "Show, check and change what the dev environment's compose file is made from.",
    )
    if not config:
        return BAD_EXECUTION_ARGS_CODE
    parser.add_argument("action", nargs="?", default="show", choices=sorted(ACTIONS))
    parser.add_argument("name", nargs="?", help="For copy and diff: ROLE/NAME, or features/NAME.")
    parser.add_argument("--full", action="store_true", help="show: print the whole compose document.")
    parser.add_argument("--output", help="show: write the compose document to this file.")
    parser.add_argument(
        "--feature", action="append", dest="features", default=[],
        help="show, check: add this feature to the dev container (repeatable).",
    )
    parser.add_argument(
        "--policy-mode", choices=compose.POLICY_MODES, dest="policy_mode", default=None,
        help="check: `warn`, `prompt` or `stop`, in place of `dev-env: values: policy-mode`.",
    )
    args = parser.parse_args(argv)
    if args.action in ("copy", "diff") and not args.name:
        parser.error(f"{args.action} needs ROLE/NAME")
    try:
        if args.action in ("show", "check"):
            with tempfile.TemporaryDirectory(prefix="compose-", dir=workdir.pull_root(config)) as tmp:
                staged = run_config.stage_in_use(config, Path(tmp), generate=generator.run)
                if staged is not None:
                    config, what = staged
                    log.info(f"Configuration: {what}")
                return ACTIONS[args.action](config, args)
        return ACTIONS[args.action](config, args)
    except (ConfigErr, SurfScoterErr) as err:
        log.error(err=err)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
