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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from surf_scoter_lib import (
    BAD_EXECUTION_ARGS_CODE,
    UserConfig,
    gen_parser,
    generator,
    run_config,
    vcs_clone,
)
from surf_scoter_lib.active_env import ActiveEnvironmentSet
from surf_scoter_lib.err import SurfScoterErr
from surf_scoter_lib.pull import workdir
from surf_scoter_lib.running_env import choose_environment

# Stages the configuration in use into an empty, private directory: its SUC,
# and what it is; None when the project has none (`run_config.stage_in_use`).
Stage = Callable[[UserConfig, Path], tuple[UserConfig, str] | None]


def _stage(config: UserConfig, dest: Path) -> tuple[UserConfig, str] | None:
    return run_config.stage_in_use(config, dest, generate=generator.run)


@dataclass(frozen=True)
class Source:
    """The clone to fetch from, and the configuration that runs the VCS for it."""

    config: UserConfig
    project_clone_dir: str
    project_dir: str


def find_source(config: UserConfig, host: str | None, stage: Stage, tmp: Callable[[], Path]) -> Source | None:
    """The running environment's clone, or else the configuration in use's; None, having said why.

    `tmp` gives an empty, private directory to stage the configuration in,
    only when there's no environment.
    """
    envs = ActiveEnvironmentSet.read(config.require_path("scoter", "running-envs"))
    found = config.found_project()
    project = None if found is None or found.found_by == "start" else found.project_dir
    if host is None and project is not None and not envs.environs_for_project(str(project)):
        return _staged_source(config, str(project), stage, tmp)
    env = choose_environment(config, envs, host)
    if env is None:
        return None
    if not env.suc or not env.project_clone_dir:
        print(
            f"{env.host} is still being built by `scoter run`; fetch once it's running.",
            file=sys.stderr,
        )
        return None
    # The configuration it ran with, so the clone and the VCS are the run's (FILE-11).
    return Source(UserConfig(env.suc), env.project_clone_dir, env.project_dir)


def _staged_source(config: UserConfig, project: str, stage: Stage, tmp: Callable[[], Path]) -> Source | None:
    staged = stage(config, tmp())
    if staged is None:
        print(
            "No environment is running for this project, and it has no configuration to find "
            "its clone by: there's nothing to fetch.",
            file=sys.stderr,
        )
        return None
    staged_config, _ = staged
    clone = staged_config.require_path("project-state", "project-clone-dir")
    return Source(staged_config, str(clone), project)


def run_fetch(
    config: UserConfig,
    *,
    branches: Sequence[str],
    host: str | None = None,
    vcs: str | None = None,
    show: bool = False,
    stage: Stage = _stage,
) -> int:
    """Fetch `branches` (every branch, when empty) from the clone, and show them if asked."""
    for branch in branches:
        problem = vcs_clone.branch_name_problem(branch)
        if problem:
            print(f"Can't fetch {branch!a}: {problem}.", file=sys.stderr)
            return 1
    if show and not branches:
        print("--show needs the branches to show.", file=sys.stderr)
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
                print("The project has no version control system to fetch with.", file=sys.stderr)
                return 1
            clone = Path(source.project_clone_dir)
            vcs_clone.check_real_dir(clone)
            if not clone.is_dir():
                print(f"There's no project clone at {clone}: `scoter run` makes it.", file=sys.stderr)
                return 1
        except (OSError, SurfScoterErr) as err:
            print(f"Can't fetch: {err}", file=sys.stderr)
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
