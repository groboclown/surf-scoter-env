#SPDX:MIT
"""Answer the pull's and the fetch's questions about a Git repository's committed files.

Usage: vcs_git_files.py GIT list-files ROOT REF PATH
       vcs_git_files.py GIT show-file ROOT COMMIT PATH
       vcs_git_files.py GIT file-status ROOT REF PATH FILES
       vcs_git_files.py GIT changed-files ROOT BASE TIP

The `git-vcs` setup section runs this as its `runs: list-files`,
`show-file`, `file-status` and `changed-files`, with GIT the setup's `git`.
ROOT is your repository (never the project clone), PATH a directory in it,
relative to ROOT, and FILES a copy of that directory's files.

* `list-files`: the files under PATH at REF, as JSON (`surf-scoter-vcs-files-1`):
  the commit REF is, and for each file (relative to PATH) its kind (`file`,
  `executable`, `symlink` or `submodule`), object id and size.
* `show-file`: the contents of PATH (a file) at COMMIT, a commit id
  `list-files` gave, so every file comes from the same commit.
* `file-status`: for each file in FILES, whether PATH holds the same file
  at REF, as JSON (`surf-scoter-vcs-file-status-1`): `committed`, `modified`
  (different contents or executable bit) or `untracked`, with the committed
  version's id.
* `changed-files`: what merging TIP into BASE would change, from where they
  part (their merge base), as JSON (`surf-scoter-vcs-changed-files-1`): the
  merge base (null when they share no history, and every file at TIP is
  new), TIP's commit, and for each file whether it's `added`, `modified` or
  `deleted`, with its kind before and after (null where there's none).

Git only reads the repository's objects here: `rev-parse`, `ls-tree`,
`cat-file`, `merge-base` and `diff-tree` (raw, without renames, external
diff programs or text conversion).  Nothing reads the working tree through
Git, which would run `core.fsmonitor` and the filters `.gitattributes`
names; `file-status` works out each file's blob id itself.  Paths go through `-z` and as single
arguments, and pathspecs are literal.
"""
import json
import os
import stat
import subprocess  # nosec: B404  # Runs the setup's git, as a list.
import sys
from collections.abc import Sequence

from surf_scoter_lib import log
from surf_scoter_lib.vcs_files import (
    CHANGES_SCHEMA,
    FILES_SCHEMA,
    OBJECT_ID,
    STATUS_SCHEMA,
    Change,
    Kind,
    Status,
    git_blob_id,
)

TIMEOUT_SECONDS = 60
_KINDS = {"100644": Kind.FILE, "100755": Kind.EXECUTABLE, "120000": Kind.SYMLINK, "160000": Kind.SUBMODULE}
USAGE = """\
Usage: vcs_git_files.py GIT list-files ROOT REF PATH
       vcs_git_files.py GIT show-file ROOT COMMIT PATH
       vcs_git_files.py GIT file-status ROOT REF PATH FILES
       vcs_git_files.py GIT changed-files ROOT BASE TIP"""


class HandlerErr(Exception):
    """The question can't be answered."""


def _git(git: str, root: str, *args: str, ok: tuple[int, ...] = (0,)) -> bytes:
    """Run Git in `root` with `args`; its output, when it exits with a code in `ok`."""
    # A project can set Git's variables as you enter its directory.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_LITERAL_PATHSPECS"] = "1"
    cmd = [
        git, "-C", root, "--no-pager", "--no-optional-locks",
        "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
        *args,
    ]
    try:
        res = subprocess.run(  # nosec: B603  # The setup's git, as a list.
            cmd, capture_output=True, check=False, shell=False,
            env=env, timeout=TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as err:
        raise HandlerErr(f"git couldn't run: {err}") from err
    if res.returncode not in ok:
        message = res.stderr.decode("utf-8", errors="replace").strip()
        raise HandlerErr(f"git {args[0]} failed: {message.encode('ascii', 'backslashreplace').decode()}")
    return res.stdout


def _commit(git: str, root: str, ref: str) -> str:
    """The commit `ref` names."""
    if not ref or ref.startswith("-"):
        raise HandlerErr(f"{ref!a} isn't a ref")
    out = _git(git, root, "rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}")
    commit = out.decode("ascii", errors="replace").strip()
    if not OBJECT_ID.fullmatch(commit):
        raise HandlerErr(f"{ref!a} isn't a commit")
    return commit


def _tree(git: str, root: str, commit: str, path: str) -> dict[str, tuple[Kind, str, int | None]]:
    """The files under `path` at `commit`: (kind, id, size), by path relative to `path`."""
    prefix = path.rstrip("/") + "/"
    out = _git(git, root, "ls-tree", "-r", "-z", "-l", "--full-tree", commit, "--", prefix)
    found: dict[str, tuple[Kind, str, int | None]] = {}
    for record in out.split(b"\0"):
        if not record:
            continue
        meta, _, name_bytes = record.partition(b"\t")
        mode, kind, object_id, size = meta.decode("ascii").split()
        name = os.fsdecode(name_bytes)
        if not name.startswith(prefix):
            continue
        rel = name[len(prefix):]
        if mode not in _KINDS or kind not in ("blob", "commit"):
            raise HandlerErr(f"{rel!a}: an entry Git calls {mode} {kind}")
        found[rel] = (_KINDS[mode], object_id, None if size == "-" else int(size))
    return found


def list_files(git: str, root: str, ref: str, path: str) -> dict:
    """`list-files`."""
    commit = _commit(git, root, ref)
    return {
        "$schema": FILES_SCHEMA,
        "commit": commit,
        "files": {
            rel: {"kind": kind, "id": object_id, "size": size}
            for rel, (kind, object_id, size) in sorted(_tree(git, root, commit, path).items())
        },
    }


def show_file(git: str, root: str, commit: str, path: str) -> bytes:
    """`show-file`: only from a commit id, so it's the commit `list-files` gave."""
    if not OBJECT_ID.fullmatch(commit):
        raise HandlerErr(f"{commit!a} isn't a commit id")
    return _git(git, root, "cat-file", "blob", f"{commit}:{path}")


def file_status(git: str, root: str, ref: str, path: str, files: str) -> dict:
    """`file-status`."""
    commit = _commit(git, root, ref)
    tree = _tree(git, root, commit, path)
    report: dict[str, dict] = {}
    for directory, dirs, names in os.walk(files):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(directory, name)
            rel = os.path.relpath(full, files).replace(os.sep, "/")
            fd = os.open(full, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as inp:
                st = os.fstat(inp.fileno())
                if not stat.S_ISREG(st.st_mode):
                    raise HandlerErr(f"{rel!a}: not a regular file")
                data = inp.read()
            kind = Kind.EXECUTABLE if st.st_mode & stat.S_IXUSR else Kind.FILE
            committed = tree.get(rel)
            if committed is None:
                report[rel] = {"status": Status.UNTRACKED, "id": None}
            elif committed[0] == kind and committed[1] == git_blob_id(data, commit):
                report[rel] = {"status": Status.COMMITTED, "id": committed[1]}
            else:
                report[rel] = {"status": Status.MODIFIED, "id": committed[1]}
    return {"$schema": STATUS_SCHEMA, "commit": commit, "files": report}


def _kind(mode: str, rel: str) -> Kind | None:
    """The kind a raw diff's mode names; None for no file."""
    if mode == "000000":
        return None
    if mode not in _KINDS:
        raise HandlerErr(f"{rel!a}: an entry Git calls {mode}")
    return _KINDS[mode]


def changed_files(git: str, root: str, base: str, tip: str) -> dict:
    """`changed-files`."""
    base_commit = _commit(git, root, base)
    tip_commit = _commit(git, root, tip)
    found = _git(git, root, "merge-base", base_commit, tip_commit, ok=(0, 1)).decode("ascii", "replace").strip()
    files: dict[str, dict] = {}
    if not found:
        # No shared history: everything at TIP is new.
        out = _git(git, root, "ls-tree", "-r", "-z", "--full-tree", tip_commit)
        for record in out.split(b"\0"):
            if not record:
                continue
            meta, _, name = record.partition(b"\t")
            rel = os.fsdecode(name)
            files[rel] = {"change": Change.ADDED, "kind": _kind(meta.decode("ascii").split()[0], rel), "was": None}
        return {"$schema": CHANGES_SCHEMA, "base": None, "commit": tip_commit, "files": files}
    if not OBJECT_ID.fullmatch(found):
        raise HandlerErr(f"{found!a} isn't a commit id")
    out = _git(
        git, root, "diff-tree", "-r", "-z", "--raw", "--no-abbrev", "--no-renames",
        "--no-ext-diff", "--no-textconv", found, tip_commit,
    )
    records = out.split(b"\0")
    # `:OLD NEW OLD_ID NEW_ID STATUS`, then the path.
    for meta, name in zip(records[0::2], records[1::2], strict=False):
        if not meta:
            continue
        rel = os.fsdecode(name)
        old_mode, new_mode, _, _, status = meta.decode("ascii").lstrip(":").split()
        change = {"A": Change.ADDED, "D": Change.DELETED, "M": Change.MODIFIED, "T": Change.MODIFIED}.get(status)
        if change is None:
            raise HandlerErr(f"{rel!a}: a change Git calls {status}")
        files[rel] = {"change": change, "kind": _kind(new_mode, rel), "was": _kind(old_mode, rel)}
    return {"$schema": CHANGES_SCHEMA, "base": found, "commit": tip_commit, "files": files}


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    args = list(argv[1:])
    counts = {"list-files": 5, "show-file": 5, "file-status": 6, "changed-files": 5}
    if len(args) < 2 or counts.get(args[1]) != len(args):
        log.error(USAGE)
        return 2
    git, action = args[0], args[1]
    try:
        if action == "show-file":
            sys.stdout.buffer.write(show_file(git, *args[2:]))
            return 0
        actions = {"list-files": list_files, "file-status": file_status, "changed-files": changed_files}
        report = actions[action](git, *args[2:])
    except (HandlerErr, OSError, ValueError) as err:
        log.error("vcs_git_files.py", err=err)
        return 1
    log.required(json.dumps(report, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
