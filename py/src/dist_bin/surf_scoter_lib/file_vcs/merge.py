#SPDX:MIT
"""The `file` VCS's merge, in stages: setup, a merge tool, and commit.

A merge always starts from a fetched snapshot (`scoter fetch LABEL`), never
from the clone itself, so what you reviewed is what's merged.

* `setup`: compare your project with the snapshot, plan each path that
  differs (`plan_merge`), and fill the workspace (`workspace`).  This is a
  two-way merge: there's no record of what the clone started from, so a
  path that differs is either the container's change or yours, and the
  plan, the dry run and `replaced/` are there for you to tell.
* a merge tool: makes the workspace's `result/` what your project should
  become.  `two_way` takes every incoming file; `interactive` asks for
  each; any other program can be used in their place.
* `commit`: writes your project from `result/`, only for the planned paths,
  each through the `writer`, then removes the workspace.

What the merge never does: make or change a symlink, write a path the
exclusions leave out or the ignore file, delete a file unless asked, write
anything but a file's contents and its executable bit.
"""
import datetime
import hashlib
import os
import stat
from collections.abc import Callable
from pathlib import Path

from .. import argutil, fetch_review, fileutil, log
from ..vcs_files import Kind
from . import difftext, fsdir, workspace
from .ignore import Exclusions
from .manifest import Manifest, Store, label_file_name
from .ops import FileVcsErr, Options, _scan, differs, kept, load_fetched
from .walk import Walk, walk
from .workspace import Action, Plan, Planned
from .writer import ProjectWriter, WriteErr

SYMLINK_REASON = "a symlink: the file VCS never makes or changes one; do it yourself if it's wanted"


def _clash(rel: str, mine: Manifest, fetched: Manifest) -> str | None:
    """Why adding `rel` can't work: a file and a directory, or a name that differs only in case."""
    parts = rel.split("/")
    for i in range(1, len(parts)):
        if "/".join(parts[:i]) in mine.files:
            return "a file in your project is where it needs a directory"
    prefix = rel + "/"
    if any(other.startswith(prefix) for other in mine.files):
        return "a directory in your project is in its place"
    lower = rel.lower()
    for other in (*mine.files, *fetched.files):
        if other != rel and other.lower() == lower:
            return f"its name differs from {fetch_review.shown_path(other)} only in case"
    return None


def plan_merge(label: str, mine: Manifest, fetched: Manifest, exclusions: Exclusions, delete: bool) -> Plan:
    """The plan for each path where your project and the snapshot differ."""
    paths: dict[str, Planned] = {}
    for rel in sorted(set(mine.files) | set(fetched.files)):
        old, new = mine.files.get(rel), fetched.files.get(rel)
        if not differs(old, new):
            continue
        current = None if old is None else old.sha256
        incoming = None if new is None else new.sha256
        kind = None if new is None else new.kind
        was = None if old is None else old.kind

        def planned(action: Action, reason: str | None = None) -> Planned:
            return Planned(action, reason, current, incoming, kind, was)  # noqa: B023  # Used at once.

        protected = exclusions.is_protected(rel)
        if protected:
            paths[rel] = planned(Action.REFUSED, protected)
        elif Kind.SYMLINK in (kind, was):
            paths[rel] = planned(Action.REFUSED, SYMLINK_REASON)
        elif old is None:
            clash = _clash(rel, mine, fetched)
            paths[rel] = planned(Action.REFUSED, clash) if clash else planned(Action.ADD)
        elif new is None:
            paths[rel] = planned(Action.DELETE) if delete else planned(
                Action.KEPT, "only in your project (`--delete` deletes it)",
            )
        else:
            paths[rel] = planned(Action.MODIFY)
    return Plan(label, fetched.id, delete, paths)


def plan_lines(plan: Plan) -> list[str]:
    """The plan, a line for each path."""
    if not plan.paths:
        return [f"Your project already matches {plan.label}: nothing to merge."]
    lines = [f"Merging {plan.label} into your project:"]
    for rel, p in sorted(plan.paths.items()):
        note = " (executable)" if p.kind == Kind.EXECUTABLE and p.action in (Action.ADD, Action.MODIFY) else ""
        reason = f": {p.reason}" if p.reason else ""
        lines.append(f"  {p.action:<8} {fetch_review.shown_path(rel)}{note}{reason}")
    return lines


# ---------------------------------------------------------------------
# The workspace's files


def _put(top: Path, rel: str, data: bytes, mode: int) -> None:
    """Write `data` at `top/rel`, a private directory, replacing what's there."""
    with fsdir.open_root(top) as root:
        parent, name = fsdir.open_parent(root, rel, create=True)
        with parent:
            if parent.lstat(name) is not None:
                parent.unlink(name)
            parent.create(name, data, mode, exact=True)


def _remove(top: Path, rel: str) -> None:
    """Remove `top/rel`, if it's there."""
    with fsdir.open_root(top) as root:
        try:
            parent, name = fsdir.open_parent(root, rel)
        except (fsdir.FsDirErr, OSError):
            return
        with parent:
            if parent.lstat(name) is not None:
                fsdir.remove_tree(parent, name)


def _read(top: Path, rel: str) -> tuple[bytes, int] | None:
    """`top/rel`'s contents and mode; None when it isn't a regular file there."""
    with fsdir.open_root(top) as root:
        try:
            parent, name = fsdir.open_parent(root, rel)
        except (fsdir.FsDirErr, OSError):
            return None
        with parent:
            st = parent.lstat(name)
            if st is None or not stat.S_ISREG(st.st_mode):
                return None
            data, opened = parent.read(name, max(st.st_size, 0) + 1024 * 1024)
            return data, opened.st_mode


def _dirs(ws: Path) -> dict[str, Path]:
    return {name: ws / name for name in workspace.DIRS}


# ---------------------------------------------------------------------
# Setup


def setup(project: Path, store: Store, label: str, opts: Options, delete: bool) -> tuple[Plan, Path]:
    """Plan the merge and fill its workspace; the plan and the workspace."""
    ws = store.workspace(label)
    if os.path.lexists(ws):
        raise FileVcsErr(
            f"a merge of {label} is already in progress ({ws}): `scoter merge --continue {label}` "
            f"commits it, `scoter merge --abort {label}` throws it away",
        )
    fetched = kept(load_fetched(store, label), opts)
    mine = Manifest(_scan(project, opts))
    plan = plan_merge(label, mine, fetched, opts.exclusions, delete)
    fileutil.private_dir(store.root, [Store.MERGE, label_file_name(label)])
    try:
        for name in workspace.DIRS:
            fileutil.private_dir(ws, [name])
        dirs = _dirs(ws)
        reader = ProjectWriter(project, opts.exclusions, ws)
        for rel, p in plan.acted().items():
            if p.current is not None:
                found = reader.read(rel)
                if found is None or _sha(found[0]) != p.current:
                    raise FileVcsErr(f"{rel}: changed in your project while the merge was set up; try again")
                exe = bool(found[1] & stat.S_IXUSR)
                _put(dirs[workspace.CURRENT], rel, found[0], 0o500 if exe else 0o400)
                _put(dirs[workspace.RESULT], rel, found[0], 0o700 if exe else 0o600)
            if p.incoming is not None:
                entry = fetched.files[rel]
                exe = entry.kind == Kind.EXECUTABLE
                _put(dirs[workspace.INCOMING], rel, store.get(entry), 0o700 if exe else 0o600)
        workspace.save_plan(ws, plan)
    except BaseException:
        remove(store, label)
        raise
    return plan, ws


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def remove(store: Store, label: str) -> bool:
    """Throw away the label's merge workspace; whether there was one."""
    ws = store.workspace(label)
    if not os.path.lexists(ws):
        return False
    with fsdir.open_root(ws.parent) as parent:
        fsdir.remove_tree(parent, ws.name)
    return True


def setup_report(ws: Path) -> dict[str, str]:
    """What the merge tool is told: the workspace, its plan, and its directories."""
    return {
        "$schema": "surf-scoter-file-vcs-merge-setup-1",
        "workspace": str(ws), "plan": str(ws / workspace.PLAN_FILE),
        **{name: str(path) for name, path in _dirs(ws).items()},
    }


# ---------------------------------------------------------------------
# Merge tools


def _take(dirs: dict[str, Path], rel: str, p: Planned) -> None:
    """Make `result/` hold the incoming side of `rel`."""
    if p.action == Action.DELETE:
        _remove(dirs[workspace.RESULT], rel)
        return
    found = _read(dirs[workspace.INCOMING], rel)
    if found is None:
        raise FileVcsErr(f"{rel}: missing from incoming/")
    _put(dirs[workspace.RESULT], rel, found[0], 0o700 if found[1] & stat.S_IXUSR else 0o600)


def two_way(ws: Path) -> int:
    """The default merge tool: take every incoming change."""
    plan = workspace.load_plan(ws)
    dirs = _dirs(ws)
    for rel, p in sorted(plan.acted().items()):
        _take(dirs, rel, p)
    return 0


def interactive(ws: Path, ask: Callable[[str], str] = log.ask, is_tty: Callable[[], bool] | None = None) -> int:
    """A merge tool that asks, for each path, whether to take the incoming change."""
    tty = is_tty() if is_tty is not None else argutil.can_ask()
    if not tty:
        log.error("The interactive merge tool needs a terminal to ask on.")
        return 2
    plan = workspace.load_plan(ws)
    dirs = _dirs(ws)
    for rel, p in sorted(plan.acted().items()):
        while True:
            try:
                answer = ask(f"{p.action} {fetch_review.shown_path(rel)}: [t]ake it, [k]eep yours, [d]iff, [q]uit? (k) ")
            except (EOFError, KeyboardInterrupt):
                answer = "q"
            answer = answer.strip().lower()[:1] or "k"
            if answer == "t":
                _take(dirs, rel, p)
                break
            if answer == "k":
                break
            if answer == "q":
                log.info("Stopped; the workspace is kept.")
                return 1
            if answer == "d":
                old = _read(dirs[workspace.CURRENT], rel)
                new = _read(dirs[workspace.INCOMING], rel)
                for line in difftext.diff(
                    rel, None if old is None else old[0], p.was, None if new is None else new[0], p.kind,
                    "yours", plan.label,
                ):
                    log.out(line)
    return 0


# ---------------------------------------------------------------------
# Commit


def _result(ws: Path, opts: Options) -> tuple[dict[str, tuple[bytes, bool]], Walk]:
    """`result/`'s regular files, and what was skipped; its symlinks are refused."""
    record = Walk()
    found: dict[str, tuple[bytes, bool]] = {}
    with fsdir.open_root(ws / workspace.RESULT) as top:
        for item in walk(top, None, opts.limits, record):
            if item.kind == Kind.SYMLINK:
                record.skip(item.rel, "a symlink; never merged")
            else:
                found[item.rel] = (item.data, item.kind == Kind.EXECUTABLE)
    return found, record


def commit(project: Path, store: Store, label: str, opts: Options, *, dry_run: bool = False) -> int:
    """Write your project from the workspace's `result/`; 0 when every planned path went as planned.

    The workspace is removed after a commit with nothing refused; otherwise
    it's kept, so nothing in `result/` is lost.
    """
    ws = store.workspace(label)
    if not os.path.lexists(ws):
        raise FileVcsErr(f"no merge of {label} is in progress: `scoter merge {label}` starts one")
    plan = workspace.load_plan(ws)
    result, record = _result(ws, opts)
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    replaced = store.root / Store.REPLACED / f"{stamp}-{label_file_name(label)}"
    writer = ProjectWriter(project, opts.exclusions, replaced)
    acted = plan.acted()
    problems = 0
    for rel, why in sorted(record.skipped.items()):
        log.warning(f"  ignored  {fetch_review.shown_path(rel)}: in result/, {why}")
    for rel in sorted(set(result) - set(acted)):
        log.warning(f"  ignored  {fetch_review.shown_path(rel)}: in result/, but not a path the plan merges")
    for rel, p in sorted(acted.items()):
        try:
            done = _commit_one(writer, rel, p, result.get(rel), dry_run)
        except (WriteErr, fsdir.FsDirErr, OSError) as err:
            log.error(f"  refused  {fetch_review.shown_path(rel)}: {err}")
            problems += 1
            continue
        if done:
            log.info(f"  {'would ' if dry_run else ''}{done:<8} {fetch_review.shown_path(rel)}")
    if dry_run:
        return 1 if problems else 0
    if writer.saved:
        log.info(f"Your files it replaced or deleted are kept in {replaced}.")
    if problems:
        log.error(f"{problems} path(s) weren't merged; the workspace is kept: {ws}")
        return 1
    remove(store, label)
    log.info(f"Merged {label}.")
    return 0


def _commit_one(writer: ProjectWriter, rel: str, p: Planned, got: tuple[bytes, bool] | None, dry_run: bool) -> str:
    """Bring the project's `rel` in line with `result/`; what was done ("" for nothing)."""
    if got is None:
        if p.current is None:
            return ""
        if p.action != Action.DELETE:
            raise WriteErr("missing from result/, but only a planned deletion deletes a file")
        if not dry_run:
            writer.delete(rel, p.current)
        return "delete"
    data, exe = got
    now = writer.current(rel)
    if now is not None and now[0] == _sha(data) and bool(now[1] & stat.S_IXUSR) == exe:
        return ""
    if (now[0] if now else None) != p.current:
        raise WriteErr("changed in your project since the merge was set up")
    if not dry_run:
        writer.write(rel, data, exe, p.current)
    return "write"

