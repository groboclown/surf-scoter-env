#SPDX:MIT
"""Merge what `scoter fetch` brought back from the dev environment into your project.

A Surf Scoter sub-command.

    scoter merge [BRANCH] [--host HOST] [--vcs NAME]
                 [--tool NAME] [--delete] [--dry-run] [--no-commit]
    scoter merge [BRANCH] --continue [--dry-run]
    scoter merge [BRANCH] --abort

It merges only what was fetched, never the live clone: fetch first, and
again for the container's newer work.

A VCS that merges in stages (`runs: merge-setup`; the file VCS) runs:

1. `merge-setup`: plans the merge, prints the plan, and fills a private
   workspace, whose directories it reports on standard output
   (`surf-scoter-file-vcs-merge-setup-1`).  `--dry-run` stops here, and
   throws the workspace away.
2. `merge-tool-NAME` (`--tool`, or `values: merge-tool`): makes the
   workspace's `result/` what your project should become.  `none` runs no
   tool.  A tool that fails, `none`, and `--no-commit` stop here, keeping the
   workspace for `--continue` or `--abort`.
3. `merge-commit`: writes your project from `result/`, the only stage that
   does.

Any other VCS runs its one `merge-changes` (for Git, `git merge --no-commit
--no-ff scoter/BRANCH`), and takes none of the stages' options.
"""
import contextlib
import json
import re
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from subprocess import SubprocessError  # nosec B404  # We know the security implications

from surf_scoter_lib import (
    BAD_EXECUTION_ARGS_CODE,
    UserConfig,
    gen_parser,
    log,
    vcs_clone,
)
from surf_scoter_lib.err import SurfScoterErr
from surf_scoter_lib.pull import workdir
from surf_scoter_lib.user_config import Capture, OnError
from surf_scoter_lib.vcs_source import Source, Stage, find_source, stage_in_use

SETUP_RUN = "merge-setup"
COMMIT_RUN = "merge-commit"
ABORT_RUN = "merge-abort"
ONE_STEP_RUN = "merge-changes"
TOOL_PREFIX = "merge-tool-"
TOOL_VALUE = "merge-tool"
DEFAULT_TOOL = "two-way"
NO_TOOL = "none"
TOOL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
SETUP_SCHEMA = "surf-scoter-file-vcs-merge-setup-1"
WORKSPACE_KEYS = ("workspace", "plan", "current", "incoming", "result", "base")
MAX_SETUP_REPORT_BYTES = 64 * 1024


@dataclass(frozen=True)
class Request:
    """What was asked for."""

    branch: str | None = None
    host: str | None = None
    vcs: str | None = None
    tool: str | None = None
    delete: bool = False
    dry_run: bool = False
    no_commit: bool = False
    cont: bool = False
    abort: bool = False


def _problem(req: Request) -> str | None:
    """Why the options can't go together; None when they can."""
    if req.cont and req.abort:
        return "--continue and --abort can't go together"
    if req.cont or req.abort:
        extra = [
            name for name, on in (("--tool", req.tool is not None), ("--delete", req.delete),
                                  ("--no-commit", req.no_commit), ("--dry-run", req.dry_run and req.abort))
            if on
        ]
        if extra:
            return f"{', '.join(extra)} can't go with {'--continue' if req.cont else '--abort'}"
    if req.tool is not None and not TOOL_NAME.fullmatch(req.tool):
        return f"{req.tool!a} isn't a merge tool's name"
    return None


class Merge:
    """One merge: the source, its VCS section, the branch, and where it runs."""

    def __init__(self, source: Source, section: str, branch: str) -> None:
        self.config = source.config
        self.section = section
        self.branch = branch
        self.root = Path(self.config.active_location("vcs-root") or source.project_dir)

    def run(self, run: str, *, capture: Capture = Capture.NONE, extra: Sequence[str] = (),
            cwd: Path | None = None, template: dict[str, str] | None = None) -> tuple[int, bytes]:
        """Run the section's `run`; its exit code, and what it printed when captured."""
        try:
            res = self.config.run_command(
                self.section, run, cwd=cwd or self.root, on_error=OnError.RETURN, capture=capture,
                template=template or {"root": str(self.root), "branch": self.branch}, extra_args=extra,
            )
        except (OSError, SubprocessError, SurfScoterErr) as err:
            log.error(f"Couldn't run `{self.section}: runs: {run}`", err=err)
            return 1, b""
        return res.returncode, res.stdout or b""

    def stopped(self, why: str, workspace: str) -> None:
        """Say the merge stopped with its workspace kept, and how to go on."""
        log.notice(f"{why}  The merge's workspace is kept: {workspace}")
        log.notice(
            f"`scoter merge {self.branch} --continue` commits what's in its result/; "
            f"`scoter merge {self.branch} --abort` throws it away.",
        )


def _setup_report(data: bytes) -> dict[str, str] | None:
    """The workspace's directories, from `merge-setup`'s report; None, having said why, if it's no good."""
    try:
        value = json.loads(data[:MAX_SETUP_REPORT_BYTES].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        log.error("The merge's setup didn't report its workspace", err=err)
        return None
    if not isinstance(value, dict) or value.get("$schema") != SETUP_SCHEMA:
        log.error(f"The merge's setup didn't give a `{SETUP_SCHEMA}` report.")
        return None
    found = {key: value.get(key) for key in WORKSPACE_KEYS}
    if not all(isinstance(path, str) and Path(path).is_absolute() for path in found.values()):
        log.error("The merge's setup report doesn't name every workspace directory.")
        return None
    return {key: str(path) for key, path in found.items()}


def staged_merge(merge: Merge, req: Request) -> int:
    """Run the stages, as `req` asks."""
    if req.abort:
        return 0 if merge.run(ABORT_RUN)[0] == 0 else 1
    commit_extra = ["--dry-run"] if req.dry_run else []
    if req.cont:
        return 0 if merge.run(COMMIT_RUN, extra=commit_extra)[0] == 0 else 1
    tool = req.tool or merge.config.optional_value(merge.section, TOOL_VALUE) or DEFAULT_TOOL
    if tool != NO_TOOL and not (TOOL_NAME.fullmatch(tool) and merge.config.has_run(merge.section, TOOL_PREFIX + tool)):
        log.error(f"There's no merge tool {tool!a}: `{merge.section}` has no `runs: {TOOL_PREFIX}{tool}`.")
        return 1
    code, out = merge.run(SETUP_RUN, capture=Capture.STDOUT, extra=["--delete"] if req.delete else [])
    if code != 0:
        log.error("The merge couldn't be set up; your project is unchanged.")
        return 1
    dirs = _setup_report(out)
    if dirs is None:
        merge.run(ABORT_RUN)
        return 1
    if req.dry_run:
        merge.run(ABORT_RUN)
        log.notice("A dry run: nothing was written.")
        return 0
    if tool != NO_TOOL:
        code, _ = merge.run(TOOL_PREFIX + tool, cwd=Path(dirs["workspace"]), template=dirs)
        if code != 0:
            merge.stopped(f"The merge tool `{tool}` stopped (exit {code}); your project is unchanged.", dirs["workspace"])
            return 1
    if req.no_commit or tool == NO_TOOL:
        merge.stopped(f"Stopped before the commit; edit {dirs['result']} as you like.", dirs["workspace"])
        return 0
    return 0 if merge.run(COMMIT_RUN)[0] == 0 else 1


def run_merge(config: UserConfig, req: Request, *, stage: Stage = stage_in_use) -> int:
    """Merge the fetched branch, as `req` asks."""
    problem = _problem(req)
    if problem:
        log.error(f"Can't merge: {problem}.")
        return 1
    with contextlib.ExitStack() as stack:

        def tmp() -> Path:
            return Path(stack.enter_context(
                tempfile.TemporaryDirectory(prefix="merge-", dir=workdir.pull_root(config)),
            ))

        try:
            source = find_source(config, req.host, stage, tmp)
            if source is None:
                return 1
            section = vcs_clone.vcs_section(source.config, req.vcs)
            if section is None:
                log.error("The project has no version control system to merge with.")
                return 1
            branch = req.branch or vcs_clone.default_branch(source.config, section)
        except (OSError, SurfScoterErr) as err:
            log.error("Can't merge", err=err)
            return 1
        if branch is None:
            log.error("Name the branch to merge (`scoter merge BRANCH`), as `scoter fetch` brought it back.")
            return 1
        problem = vcs_clone.branch_name_problem(branch)
        if problem:
            log.error(f"Can't merge {branch!a}: {problem}.")
            return 1
        merge = Merge(source, section, branch)
        if source.config.has_run(section, SETUP_RUN):
            return staged_merge(merge, req)
        if req.tool or req.delete or req.dry_run or req.no_commit or req.cont or req.abort:
            log.error(
                f"`{section}` merges in one step: --tool, --delete, --dry-run, --no-commit, --continue "
                f"and --abort are for a VCS that merges in stages (the file VCS).",
            )
            return 1
        if not source.config.has_run(section, ONE_STEP_RUN):
            log.error(f"Can't merge: `{section}` has no `runs: {ONE_STEP_RUN}`.")
            return 1
        return 0 if merge.run(ONE_STEP_RUN, template={"branch": branch})[0] == 0 else 1


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    config, argv, parser = gen_parser(argv, (
        "Merge what `scoter fetch` brought back from the dev environment into your project.  "
        "For the file VCS, in stages: setup (which prints the plan), a merge tool, and the commit.  "
        "For Git, `git merge --no-commit --no-ff scoter/BRANCH`.  Never from the live clone: fetch first."
    ))
    if not config:
        return BAD_EXECUTION_ARGS_CODE
    parser.add_argument(
        "branch", nargs="?", metavar="BRANCH", default=None,
        help="The fetched branch to merge; for the file VCS, its `default-branch` (`clone`) without one.",
    )
    parser.add_argument("--host", default=None, help="Use this environment's configuration.")
    parser.add_argument("--vcs", default=None, help="Refuse unless the project uses this version control system.")
    parser.add_argument("--tool", default=None, help="The merge tool (`runs: merge-tool-NAME`), or `none`.")
    parser.add_argument("--delete", action="store_true", help="Delete files the fetched branch doesn't have.")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan, and write nothing.")
    parser.add_argument("--no-commit", action="store_true", help="Stop after the merge tool, before the commit.")
    parser.add_argument("--continue", dest="cont", action="store_true", help="Commit a merge stopped before.")
    parser.add_argument("--abort", action="store_true", help="Throw away a merge stopped before.")
    args = parser.parse_args(argv)
    return run_merge(config, Request(
        branch=args.branch, host=args.host, vcs=args.vcs, tool=args.tool, delete=args.delete,
        dry_run=args.dry_run, no_commit=args.no_commit, cont=args.cont, abort=args.abort,
    ))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
