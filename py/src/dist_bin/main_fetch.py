#SPDX:MIT
"""Fetch the dev environment's commits from the project clone into your repository, for review.

A Surf Scoter sub-command.

    scoter fetch [BRANCH ...] [--host HOST] [--vcs NAME] [--show]

Runs the VCS in your repository, never in the clone (FILE-1): for Git, each
branch comes back as `scoter/BRANCH`, without the clone's tags, and no Git
remote is made, so `git pull scoter` and `git push scoter` have nothing to
act on.  Nothing is merged: review what came back before you use it
(FILE-5).

The clone is the running environment's (the project's only one, or
`--host`).  With none running, it's the one the configuration in use names
(`project-state: paths: project-clone-dir`), which `scoter kill` keeps.
"""
import contextlib
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from surf_scoter_lib import (
    BAD_EXECUTION_ARGS_CODE,
    UserConfig,
    gen_parser,
    log,
    vcs_clone,
)
from surf_scoter_lib.err import SurfScoterErr
from surf_scoter_lib.pull import workdir
from surf_scoter_lib.vcs_source import Stage, find_source, stage_in_use


def run_fetch(
    config: UserConfig,
    *,
    branches: Sequence[str],
    host: str | None = None,
    vcs: str | None = None,
    show: bool = False,
    stage: Stage = stage_in_use,
) -> int:
    """Fetch `branches` from the clone, and show them if asked.

    With no branches, it's every branch, or for a VCS without branches (the
    file VCS), its `values: default-branch`.
    """
    for branch in branches:
        problem = vcs_clone.branch_name_problem(branch)
        if problem:
            log.error(f"Can't fetch {branch!a}: {problem}.")
            return 1
    with contextlib.ExitStack() as stack:

        def tmp() -> Path:
            return Path(stack.enter_context(
                tempfile.TemporaryDirectory(prefix="fetch-", dir=workdir.pull_root(config)),
            ))

        try:
            source = find_source(config, host, stage, tmp)
            if source is None:
                return 1
            section = vcs_clone.vcs_section(source.config, vcs)
            if section is None:
                log.error("The project has no version control system to fetch with.")
                return 1
            clone = Path(source.project_clone_dir)
            vcs_clone.check_real_dir(clone)
            if not clone.is_dir():
                log.error(f"There's no project clone at {clone}: `scoter run` makes it.")
                return 1
            default = vcs_clone.default_branch(source.config, section)
        except (OSError, SurfScoterErr) as err:
            log.error("Can't fetch", err=err)
            return 1
        if not branches and default:
            branches = [default]
        if show and not branches:
            log.error("--show needs the branches to show.")
            return 1
        for branch in branches or [None]:
            if not vcs_clone.fetch_changes(
                source.config, project_clone_dir=str(clone), project_dir=source.project_dir,
                branch=branch, vcs=section,
            ):
                return 1
        for branch in branches if show else ():
            if not vcs_clone.show_changes(source.config, project_dir=source.project_dir, branch=branch, vcs=section):
                return 1
    return 0


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    config, argv, parser = gen_parser(argv, (
        "Fetch the dev environment's commits from the project clone into your repository, for "
        "review.  For Git, each branch comes back as `scoter/BRANCH`, without the clone's tags; "
        "nothing is merged, and no Git remote is made."
    ))
    if not config:
        return BAD_EXECUTION_ARGS_CODE
    parser.add_argument(
        "branches", nargs="*", metavar="BRANCH",
        help="A branch the dev environment made, to fetch.  Without any, every branch is fetched.",
    )
    parser.add_argument(
        "--host", action="store", dest="host", default=None,
        help="Fetch from this environment's clone, rather than the project's running one.",
    )
    parser.add_argument(
        "--vcs", action="store", dest="vcs", default=None,
        help="Refuse unless the project uses this version control system (such as `git`).",
    )
    parser.add_argument(
        "--show", action="store_true", default=False,
        help="After fetching, show what each branch would bring (`show-fetch-changes`).",
    )
    args = parser.parse_args(argv)
    return run_fetch(config, branches=args.branches, host=args.host, vcs=args.vcs, show=args.show)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
