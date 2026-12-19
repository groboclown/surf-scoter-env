#!/usr/bin/env python3
#SPDX:MIT
"""Push the Surf Scoter version in `version.txt` into the files that copy it.

`version.txt` is the one source of the version.  The files that can read it
(the Makefile, the release workflow) do; the ones that can't (Cargo manifests
and lock files, which take only a literal version, and `py/pyproject.toml`)
hold a copy, which this script writes.

Usage:
    update-version.py VERSION     Set version.txt to VERSION, then update the copies.
    update-version.py             Update the copies from the current version.txt.
    update-version.py --check     Change nothing; exit 1 when a copy differs.
    update-version.py --dry-run   Report what would change, but change nothing.

Standard library only, as the rest of the Python sources.
"""
import argparse
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

VERSION_FILE = "version.txt"

# MAJOR.MINOR.PATCH with an optional pre-release, such as `0.11.0-dev`: a
# semver that Cargo accepts.
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")

# The manifests holding the version as a literal: (path, TOML table).
MANIFESTS = (
    ("rust/host/Cargo.toml", "workspace.package"),
    ("rust/container/Cargo.toml", "workspace.package"),
    ("rust/container/comm/Cargo.toml", "package"),
    ("containers/network-gateway-envoy/secrets/filter/Cargo.toml", "package"),
    ("containers/network-gateway-envoy/secrets/inject/Cargo.toml", "package"),
    ("py/pyproject.toml", "project"),
)

# The Cargo lock files.  Each package without a `source` is a local (path)
# crate, which are all Surf Scoter's, and takes the version.
LOCKS = (
    "rust/host/Cargo.lock",
    "rust/container/Cargo.lock",
    "containers/network-gateway-envoy/secrets/Cargo.lock",
)

HEADER_RE = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")
VERSION_LINE_RE = re.compile(r'^(\s*version\s*=\s*")([^"]*)(".*)$')
SOURCE_LINE_RE = re.compile(r"^\s*source\s*=")


class VersionError(Exception):
    """A file isn't laid out as this script expects, or a version is bad."""


@dataclass
class Change:
    """One version value in a file: where it is, what it was."""

    path: str
    where: str
    old: str


@dataclass
class FileUpdate:
    """A file's new contents, and the version values that change in it."""

    path: str
    text: str
    changes: list[Change]


def validate_version(version: str) -> str:
    """Return the version, or raise VersionError when it isn't MAJOR.MINOR.PATCH[-PRE]."""
    if not VERSION_RE.match(version):
        raise VersionError(
            f"{version!r} isn't a version: expected MAJOR.MINOR.PATCH, such as 1.2.3 or 1.2.3-dev"
        )
    return version


def read_version(root: Path) -> str:
    """Read and check the version in version.txt."""
    return validate_version((root / VERSION_FILE).read_text(encoding="utf-8").strip())


def update_manifest(path: str, text: str, table: str, version: str) -> FileUpdate:
    """Set `version` in the TOML table `table` of the manifest's text."""
    lines = text.splitlines(keepends=True)
    current = None
    found_table = False
    for i, line in enumerate(lines):
        header = HEADER_RE.match(line)
        if header:
            current = header.group(1).replace(" ", "")
            found_table = found_table or current == table
            continue
        if current != table:
            continue
        match = VERSION_LINE_RE.match(line)
        if match:
            old = match.group(2)
            changes = []
            if old != version:
                lines[i] = match.group(1) + version + match.group(3)
                if line.endswith("\n") and not lines[i].endswith("\n"):
                    lines[i] += "\n"
                changes.append(Change(path, f"[{table}]", old))
            new_text = "".join(lines)
            _confirm_manifest(path, new_text, table, version)
            return FileUpdate(path, new_text, changes)
    if not found_table:
        raise VersionError(f"{path}: no [{table}] table")
    raise VersionError(f'{path}: no `version = "..."` in [{table}]')


def _confirm_manifest(path: str, text: str, table: str, version: str) -> None:
    """Check that the edited text parses, and holds the version where expected."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise VersionError(f"{path}: not valid TOML after the edit: {err}") from err
    node = data
    for part in table.split("."):
        node = node.get(part, {})
    if node.get("version") != version:
        raise VersionError(f"{path}: [{table}] version isn't {version} after the edit")


def update_lock(path: str, text: str, version: str) -> FileUpdate:
    """Set the version of each local package (no `source`) in a Cargo lock file."""
    lines = text.splitlines(keepends=True)
    # Each [[package]] block: its start line, up to the next header.
    blocks = []
    for i, line in enumerate(lines):
        header = HEADER_RE.match(line)
        if header:
            if blocks and blocks[-1][1] is None:
                blocks[-1][1] = i
            if line.strip() == "[[package]]":
                blocks.append([i, None])
    if blocks and blocks[-1][1] is None:
        blocks[-1][1] = len(lines)

    changes = []
    local = 0
    for start, end in blocks:
        body = range(start + 1, end)
        if any(SOURCE_LINE_RE.match(lines[i]) for i in body):
            continue
        name = "?"
        version_at = None
        for i in body:
            name_match = re.match(r'^\s*name\s*=\s*"([^"]*)"', lines[i])
            if name_match:
                name = name_match.group(1)
            elif version_at is None and VERSION_LINE_RE.match(lines[i]):
                version_at = i
        if version_at is None:
            raise VersionError(f"{path}: local package {name} has no version")
        local += 1
        match = VERSION_LINE_RE.match(lines[version_at])
        old = match.group(2)
        if old != version:
            ending = "\n" if lines[version_at].endswith("\n") else ""
            lines[version_at] = match.group(1) + version + match.group(3).rstrip("\n") + ending
            changes.append(Change(path, f"package {name}", old))
    if local == 0:
        raise VersionError(f"{path}: no local packages (without a `source`)")

    new_text = "".join(lines)
    try:
        tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as err:
        raise VersionError(f"{path}: not valid TOML after the edit: {err}") from err
    return FileUpdate(path, new_text, changes)


def plan_updates(root: Path, version: str) -> list[FileUpdate]:
    """Work out every file's new contents, without writing anything."""
    updates = []
    old_version = (root / VERSION_FILE).read_text(encoding="utf-8")
    if old_version.strip() != version:
        updates.append(
            FileUpdate(VERSION_FILE, version, [Change(VERSION_FILE, "", old_version.strip())])
        )
    for path, table in MANIFESTS:
        text = (root / path).read_text(encoding="utf-8")
        updates.append(update_manifest(path, text, table, version))
    for path in LOCKS:
        text = (root / path).read_text(encoding="utf-8")
        updates.append(update_lock(path, text, version))
    return [update for update in updates if update.changes]


def report(updates: list[FileUpdate], version: str, out=sys.stdout) -> None:
    """Print one line for each version value that changes."""
    for update in updates:
        for change in update.changes:
            where = f" {change.where}" if change.where else ""
            print(f"{change.path}{where}: {change.old} -> {version}", file=out)


def run(root: Path, argv: list[str], out=sys.stdout, err=sys.stderr) -> int:
    """Run the command line `argv` on the source tree at `root`; return the exit code."""
    parser = argparse.ArgumentParser(
        prog="update-version.py",
        description="Push the version in version.txt into the files that copy it.",
    )
    parser.add_argument(
        "version", nargs="?", help="the new version (MAJOR.MINOR.PATCH[-PRE]); default: version.txt's"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="change nothing; exit 1 when a file differs from version.txt"
    )
    mode.add_argument("--dry-run", action="store_true", help="report what would change, but change nothing")
    args = parser.parse_args(argv)

    try:
        if args.check:
            if args.version is not None:
                parser.error("--check compares with version.txt; it takes no VERSION")
            version = read_version(root)
            updates = plan_updates(root, version)
            if updates:
                print(f"These differ from version.txt ({version}):", file=err)
                report(updates, version, err)
                print("Run build-scripts/update-version.py to update them.", file=err)
                return 1
            return 0

        version = validate_version(args.version) if args.version is not None else read_version(root)
        updates = plan_updates(root, version)
    except (VersionError, OSError) as error:
        print(f"update-version: {error}", file=err)
        return 2

    if not updates:
        print(f"Everything is already at {version}.", file=out)
        return 0
    report(updates, version, out)
    if args.dry_run:
        print("(dry run: nothing written)", file=out)
        return 0
    for update in updates:
        (root / update.path).write_text(update.text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(run(Path(__file__).resolve().parent.parent, sys.argv[1:]))
