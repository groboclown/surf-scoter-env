#SPDX:MIT
"""The `file` VCS's clone, fetch, change report and diff.

* `clone`: copy your project into a new clone, leaving out what the
  exclusions name, and symlinks that lead out of the project.
* `fetch`: copy the clone's files, as data, into the private store, as a
  label's snapshot: what a review shows and a merge uses.
* `changed_files`: what merging a fetched snapshot would change, for the
  FILE-5 report (`surf-scoter-vcs-changed-files-1`).
* `show`: those changes as escaped unified diffs.

The exclusions always come from your project (its ignore file), never from
the clone.
"""
import os
import posixpath
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .. import fetch_review, jdata, log
from ..err import SurfScoterErr
from ..vcs_files import CHANGES_SCHEMA, Change, Kind
from . import difftext, fsdir, ignore
from .manifest import Entry, Manifest, Store, entry_for
from .walk import Item, Limits, Walk, walk


class FileVcsErr(SurfScoterErr):
    """The file VCS can't do what was asked."""


@dataclass(frozen=True)
class Options:
    """What every action needs: the exclusions and the limits."""

    exclusions: ignore.Exclusions
    limits: Limits = field(default_factory=Limits)


def own_paths(project: Path, *dirs: Path) -> list[str]:
    """Those of `dirs` inside `project`, as paths from its top: the tools' own, never copied."""
    top = Path(os.path.realpath(project))
    found = []
    for directory in dirs:
        real = Path(os.path.realpath(directory))
        if real != top and real.is_relative_to(top):
            found.append(real.relative_to(top).as_posix())
    return found


def read_ignore_file(project: Path, name: str) -> str | None:
    """The project's ignore file's text; None when it has none.  It must be a regular UTF-8 file."""
    if not name:
        return None
    with fsdir.open_root(project) as top:
        st = top.lstat(name)
        if st is None:
            return None
        if not stat.S_ISREG(st.st_mode):
            raise FileVcsErr(f"{project / name}: the ignore file must be a regular file, not a symlink")
        try:
            data, _ = top.read(name, ignore.MAX_IGNORE_FILE_BYTES)
            return data.decode("utf-8")
        except (fsdir.FsDirErr, UnicodeDecodeError) as err:
            raise FileVcsErr(f"{project / name}: can't be read as text ({err})") from err


def options(
    project: Path, denylist: Iterable[str], ignore_file: str, limits: Limits, own: Iterable[Path] = (),
) -> Options:
    """The options for `project`, reading its ignore file; its problems are reported."""
    text = read_ignore_file(project, ignore_file)
    exclusions = ignore.load(denylist, ignore_file, text, own_paths(project, *own))
    for problem in exclusions.rules.problems:
        log.warning(f"{ignore_file}: {problem}")
    return Options(exclusions, limits)


def report_skipped(record: Walk, what: str) -> None:
    """Say what a walk of `what` skipped, other than what's left out on purpose."""
    shown = {rel: why for rel, why in record.skipped.items() if not why.startswith("left out by")}
    if shown:
        log.warning(f"Skipped in {what}:")
        for rel, why in sorted(shown.items()):
            log.warning(f"  {fetch_review.shown_path(rel)}: {why}")


# ---------------------------------------------------------------------
# Clone


def link_stays_inside(rel: str, target: str) -> bool:
    """Whether the symlink `rel` -> `target` is relative, and stays inside the tree it's in."""
    if not target or target.startswith("/") or "\\" in target or "\0" in target or ":" in target:
        return False
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
    return joined != ".." and not joined.startswith("../") and not joined.startswith("/")


def clone(project: Path, clone_dir: Path, opts: Options) -> Walk:
    """Copy `project` into the new directory `clone_dir`; what was skipped.

    Nothing is linked between them: each file is written anew, 0644 or
    0755.  A symlink is copied only if it stays inside the project.  On
    failure, the half-made clone is removed.
    """
    if os.path.lexists(clone_dir):
        raise FileVcsErr(f"{clone_dir}: already there; the clone is made only into a new directory")
    os.mkdir(clone_dir, 0o755)
    record = Walk()
    try:
        with fsdir.open_root(project) as src, fsdir.open_root(clone_dir) as dst:
            for item in walk(src, opts.exclusions, opts.limits, record):
                _copy_into(dst, item, record)
    except BaseException:
        with fsdir.open_root(clone_dir.parent) as parent:
            fsdir.remove_tree(parent, clone_dir.name)
        raise
    return record


def _copy_into(dst: fsdir.Dir, item: Item, record: Walk) -> None:
    if item.kind == Kind.SYMLINK:
        assert item.target is not None  # nosec: B101  # A symlink item has its target.
        if not link_stays_inside(item.rel, item.target):
            record.skip(item.rel, "a symlink that leads out of the project, skipped")
            return
    parent, name = fsdir.open_parent(dst, item.rel, create=True)
    with parent:
        if item.kind == Kind.SYMLINK:
            parent.symlink(item.target or "", name)
        else:
            parent.create(name, item.data, 0o755 if item.kind == Kind.EXECUTABLE else 0o644, exact=True)


# ---------------------------------------------------------------------
# Fetch


def fetch(clone_dir: Path, store: Store, label: str, opts: Options) -> tuple[Manifest, Walk, list[str]]:
    """Copy the clone's files into the store as `label`'s snapshot.

    The manifest, what was skipped, and the files that had the setuid,
    setgid or sticky bit (which is dropped).
    """
    record = Walk()
    special: list[str] = []
    files: dict[str, Entry] = {}
    with store.locked():
        with fsdir.open_root(clone_dir) as top:
            for item in walk(top, opts.exclusions, opts.limits, record):
                store.put(item.data)
                files[item.rel] = entry_for(item)
                if item.special_bits:
                    special.append(item.rel)
        manifest = Manifest(files)
        store.save_fetched(label, manifest)
        store.gc()
    return manifest, record, special


def load_fetched(store: Store, label: str) -> Manifest:
    """The label's snapshot; an error saying to fetch it when there's none."""
    found = store.load_fetched(label)
    if found is None:
        raise FileVcsErr(f"nothing fetched as {label}: run `scoter fetch {label}` first")
    return found


def kept(manifest: Manifest, opts: Options) -> Manifest:
    """`manifest`, less what the exclusions now leave out (the ignore file can change after a fetch)."""
    return Manifest({
        rel: e for rel, e in manifest.files.items() if not opts.exclusions.excluded(rel, False)
    })


def differs(old: Entry | None, new: Entry | None) -> bool:
    """Whether two entries for a path differ, in contents or kind."""
    if old is None or new is None:
        return old is not new
    return (old.kind, old.sha256) != (new.kind, new.sha256)


# ---------------------------------------------------------------------
# What changed


def changed_files(project: Path, store: Store, label: str, opts: Options) -> jdata.DictJsonData:
    """The `changed-files` report: your project's manifest as the base, the snapshot as the commit."""
    fetched = kept(load_fetched(store, label), opts)
    mine = Manifest(_scan(project, opts))
    files: dict[str, jdata.JsonData] = {}
    for rel in sorted(set(mine.files) | set(fetched.files)):
        old, new = mine.files.get(rel), fetched.files.get(rel)
        if not differs(old, new):
            continue
        change = Change.ADDED if old is None else Change.DELETED if new is None else Change.MODIFIED
        files[rel] = {
            "change": str(change),
            "kind": None if new is None else str(new.kind),
            "was": None if old is None else str(old.kind),
        }
    return {"$schema": CHANGES_SCHEMA, "base": mine.id, "commit": fetched.id, "files": files}


def _scan(project: Path, opts: Options, keep: dict[str, Item] | None = None, wanted: Manifest | None = None) -> dict[str, Entry]:
    """Your project's entries; with `keep`, the items that differ from `wanted` go in it."""
    files: dict[str, Entry] = {}
    with fsdir.open_root(project) as top:
        for item in walk(top, opts.exclusions, opts.limits, Walk()):
            entry = entry_for(item)
            files[item.rel] = entry
            if keep is not None and wanted is not None and differs(entry, wanted.files.get(item.rel)):
                keep[item.rel] = item
    return files


def show(project: Path, store: Store, label: str, opts: Options) -> list[str]:
    """The escaped diffs, from your project to the snapshot, for each path that differs."""
    fetched = kept(load_fetched(store, label), opts)
    mine_items: dict[str, Item] = {}
    mine = _scan(project, opts, mine_items, fetched)
    lines: list[str] = []
    for rel in sorted(set(mine) | set(fetched.files)):
        old, new = mine.get(rel), fetched.files.get(rel)
        if not differs(old, new):
            continue
        old_item = mine_items.get(rel)
        lines.extend(difftext.diff(
            rel,
            None if old_item is None else old_item.data, None if old is None else old.kind,
            None if new is None else store.get(new), None if new is None else new.kind,
            "yours", label,
        ))
    return lines
