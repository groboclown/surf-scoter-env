#SPDX:MIT
"""The `file` VCS: a project without version control, cloned, fetched and merged as plain files.

Usage: vcs_file.py clone PROJECT CLONE STATE [OPTION ...]
       vcs_file.py fetch PROJECT CLONE STATE LABEL [OPTION ...]
       vcs_file.py changed-files PROJECT STATE LABEL [OPTION ...]
       vcs_file.py show PROJECT STATE LABEL [OPTION ...]
       vcs_file.py merge-setup PROJECT STATE LABEL [--delete] [OPTION ...]
       vcs_file.py merge-commit PROJECT STATE LABEL [--dry-run] [OPTION ...]
       vcs_file.py merge-abort STATE LABEL
       vcs_file.py tool-two-way WORKSPACE
       vcs_file.py tool-interactive WORKSPACE

The `file-vcs` setup section runs these as its `runs`.  PROJECT is your
project, CLONE the project clone, STATE the file VCS's private state
directory (`project-state: paths: vcs-state-dir`), LABEL the name a fetch
is kept under (a branch name, for the other VCSs), WORKSPACE a merge's
workspace (`merge-setup` prints it).

Options:
    --ignore-file NAME      the project's ignore file, at its top (`.scoterignore`)
    --max-file-bytes N      the largest file read (larger ones are skipped)
    --max-total-bytes N     the most read in all
    --max-files N           the most files read
    --own PATH              a directory of the tools' own, never copied when it's inside PROJECT
    --exclude PATTERN ... [--]
                            the denylist: every word after it, up to `--` or the end, is a pattern

Nothing here runs a program in the clone, or follows a symlink out of it:
the clone is read as data (FILE-1, FILE-3).  `changed-files` prints a
`surf-scoter-vcs-changed-files-1` report; `merge-setup` prints its plan on
standard error, and on standard output the workspace's directories, for
the merge tool (`surf-scoter-file-vcs-merge-setup-1`).
"""
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from surf_scoter_lib import log, review, vcs_clone
from surf_scoter_lib.err import SurfScoterErr
from surf_scoter_lib.file_vcs import merge, ops
from surf_scoter_lib.file_vcs.manifest import Store
from surf_scoter_lib.file_vcs.walk import Limits

USAGE = __doc__.split("\n\n")[1]

# Each action: its positional arguments, and the flags it takes.
ACTIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "clone": (("project", "clone", "state"), ()),
    "fetch": (("project", "clone", "state", "label"), ()),
    "changed-files": (("project", "state", "label"), ()),
    "show": (("project", "state", "label"), ()),
    "merge-setup": (("project", "state", "label"), ("--delete",)),
    "merge-commit": (("project", "state", "label"), ("--dry-run",)),
    "merge-abort": (("state", "label"), ()),
    "tool-two-way": (("workspace",), ()),
    "tool-interactive": (("workspace",), ()),
}
VALUE_OPTIONS = ("--ignore-file", "--max-file-bytes", "--max-total-bytes", "--max-files")


class UsageErr(Exception):
    """The command line isn't one this takes."""


@dataclass
class Args:
    """A parsed command line."""

    action: str
    positional: dict[str, str]
    flags: set[str] = field(default_factory=set)
    values: dict[str, str] = field(default_factory=dict)
    exclude: list[str] = field(default_factory=list)
    own: list[Path] = field(default_factory=list)

    def path(self, name: str) -> Path:
        """A positional argument, as an absolute path."""
        path = Path(self.positional[name])
        if not path.is_absolute():
            raise UsageErr(f"{name.upper()} must be an absolute path")
        return path

    def limits(self) -> Limits:
        """The limits, from the options, or the defaults."""
        found = Limits()
        try:
            return Limits(
                int(self.values.get("--max-file-bytes", found.max_file_bytes)),
                int(self.values.get("--max-total-bytes", found.max_total_bytes)),
                int(self.values.get("--max-files", found.max_files)),
            )
        except ValueError as err:
            raise UsageErr(f"a limit isn't a number: {err}") from err


def parse(argv: Sequence[str]) -> Args:
    """The command line, checked."""
    if not argv or argv[0] not in ACTIONS:
        raise UsageErr("no action, or one this doesn't know")
    action, rest = argv[0], list(argv[1:])
    names, flags = ACTIONS[action]
    exclude: list[str] = []
    if "--exclude" in rest:
        at = rest.index("--exclude")
        end = rest.index("--", at) if "--" in rest[at:] else len(rest)
        exclude = rest[at + 1:end]
        rest = rest[:at] + rest[end + 1:]
    positional: list[str] = []
    args = Args(action, {}, exclude=exclude)
    while rest:
        word = rest.pop(0)
        if word in flags:
            args.flags.add(word)
        elif word == "--own" and rest:
            args.own.append(Path(rest.pop(0)))
        elif word in VALUE_OPTIONS and rest:
            args.values[word] = rest.pop(0)
        elif word.startswith("-"):
            raise UsageErr(f"{word!a}: not an option `{action}` takes")
        else:
            positional.append(word)
    if len(positional) != len(names):
        raise UsageErr(f"`{action}` takes {len(names)} arguments")
    args.positional = dict(zip(names, positional, strict=True))
    label = args.positional.get("label")
    if label is not None:
        problem = vcs_clone.branch_name_problem(label)
        if problem:
            raise UsageErr(f"{label!a} can't be a label: {problem}")
    return args


def _options(args: Args, *own: Path) -> ops.Options:
    return ops.options(
        args.path("project"), args.exclude, args.values.get("--ignore-file", ""), args.limits(), [*own, *args.own],
    )


def run(args: Args) -> int:
    """Do what `args` asks; the exit code."""
    action = args.action
    if action.startswith("tool-"):
        workspace = args.path("workspace")
        return merge.two_way(workspace) if action == "tool-two-way" else merge.interactive(workspace)
    store_dir = args.path("state")
    if action == "merge-abort":
        removed = merge.remove(Store(store_dir), args.positional["label"])
        log.info("Threw away the merge in progress." if removed else "There was no merge in progress.")
        return 0
    if action == "clone":
        clone_dir = args.path("clone")
        record = ops.clone(args.path("project"), clone_dir, _options(args, clone_dir, store_dir))
        ops.report_skipped(record, "your project")
        return 0
    store = Store(store_dir)
    label = args.positional["label"]
    if action == "fetch":
        clone_dir = args.path("clone")
        found, record, special = ops.fetch(clone_dir, store, label, _options(args, clone_dir, store_dir))
        ops.report_skipped(record, "the clone")
        if special:
            log.warning("These had the setuid, setgid or sticky bit, which a merge never carries:")
            for rel in special:
                log.warning(f"  {rel}")
        log.info(f"Kept {len(found.files)} files from the clone as {label}, in {store_dir}.")
        return 0
    opts = _options(args, store_dir)
    project = args.path("project")
    if action == "changed-files":
        log.required(json.dumps(ops.changed_files(project, store, label, opts), sort_keys=True, ensure_ascii=True))
        return 0
    if action == "show":
        for line in ops.show(project, store, label, opts):
            log.required(line)
        return 0
    if action == "merge-setup":
        plan, workspace = merge.setup(project, store, label, opts, "--delete" in args.flags)
        for line in merge.plan_lines(plan):
            log.notice(line)
        log.required(json.dumps(merge.setup_report(workspace), sort_keys=True, ensure_ascii=True))
        return 0
    return merge.commit(project, store, label, opts, dry_run="--dry-run" in args.flags)


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    try:
        args = parse(argv[1:])
    except UsageErr as err:
        log.error(f"vcs_file.py: {err}\n{USAGE}")
        return 2
    try:
        return run(args)
    except (SurfScoterErr, UsageErr, OSError) as err:
        log.error("vcs_file.py", err=err, describe=review.clean_err)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
