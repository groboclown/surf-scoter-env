#SPDX:MIT
"""Give a running dev environment your newer commits, without restarting it.

A Surf Scoter sub-command.

    scoter push [--host HOST] [--vcs NAME] [--bundle-only]

Not a `git push`: pushing into the clone would run the clone's hooks and
configuration on your computer (FILE-1).  Instead, as `scoter run` does when
it starts, the VCS bundles your branches in your repository, into the run's
setup directory, which the dev container mounts read-only; then the VCS in
the dev container fetches the bundle into the clone (for Git, its `origin/*`
branches).  The clone's working tree isn't touched: merge or rebase in the
container.
"""
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from surf_scoter_lib import BAD_EXECUTION_ARGS_CODE, UserConfig, gen_parser, log, vcs_clone
from surf_scoter_lib.active_env import ActiveEnvironmentSet
from surf_scoter_lib.err import SurfScoterErr
from surf_scoter_lib.running_env import choose_environment


def run_push(config: UserConfig, *, host: str | None = None, vcs: str | None = None, bundle_only: bool = False) -> int:
    """Bundle your branches for the running environment, and have its clone fetch them."""
    try:
        envs = ActiveEnvironmentSet.read(config.require_path("scoter", "running-envs"))
    except (OSError, SurfScoterErr) as err:
        log.error("Can't push", err=err)
        return 1
    env = choose_environment(config, envs, host)
    if env is None:
        return 1
    if not env.suc or not env.setup_dir:
        log.error(f"{env.host} is still being built by `scoter run`, which gives it your commits as it starts.")
        return 1
    # The configuration it ran with: its repository, VCS and container.
    recorded = UserConfig(env.suc)
    try:
        section = vcs_clone.vcs_section(recorded, vcs)
        if section is None:
            log.error("The project has no version control system to push with.")
            return 1
        if not recorded.has_run(section, "refresh-bundle"):
            log.error(f"Can't push: `{section}` has no `runs: refresh-bundle`, so it can't bundle your commits.")
            return 1
        setup_dir = Path(env.setup_dir)
        vcs_clone.check_real_dir(setup_dir)
        if not setup_dir.is_dir():
            log.error(f"Can't push: {env.host}'s setup directory {setup_dir} is gone.")
            return 1
        log.detail(f"Bundling your branches for {env.host}...")
        if not vcs_clone.refresh_bundle(recorded, section, setup_dir):
            return 1
        if bundle_only:
            log.info("Repo bundled.  Fetch them in the dev container's clone from the bundle yourself.")
            _hint(recorded, section, vcs_clone.BUNDLED_HINT)
            return 0
        fetched = vcs_clone.fetch_in_container(
            recorded, section, container=env.dev_env_name, user=env.dev_env_ssh_user,
        )
    except (OSError, SurfScoterErr) as err:
        log.error("Can't push", err=err)
        return 1
    if fetched is None:
        log.info(
            f"Bundled.  `{section}` has no `value-lists: container-fetch`; you must fetch them in the dev "
            "container's clone from the bundle yourself."
        )
        _hint(recorded, section, vcs_clone.BUNDLED_HINT)
        return 0
    if not fetched:
        log.error("Your branches are bundled; fetch them in the dev container's clone from the bundle.")
        _hint(recorded, section, vcs_clone.BUNDLED_HINT, log.error)
        return 1
    log.info("Pushed.  The dev container's clone has your commits, beside its own; merge or rebase them there.")
    _hint(recorded, section, vcs_clone.PUSHED_HINT)
    return 0


def _hint(config: UserConfig, vcs: str, key: str, emit: Callable[[str], None] = log.info) -> None:
    """Show the VCS's instructions `key`, if it gives any, with `emit` (`log.info` by default)."""
    hint = vcs_clone.vcs_hint(config, vcs, key)
    if hint:
        emit(hint)


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    config, argv, parser = gen_parser(argv, (
        "Give a running dev environment your newer commits: bundle your branches in your "
        "repository, and have the dev container fetch them into its clone.  Never a `git push` "
        "into the clone, which would run its hooks on your computer."
    ))
    if not config:
        return BAD_EXECUTION_ARGS_CODE
    parser.add_argument(
        "--host", action="store", dest="host", default=None,
        help="Push to this environment, rather than the project's running one.",
    )
    parser.add_argument(
        "--vcs", action="store", dest="vcs", default=None,
        help="Refuse unless the project uses this version control system (such as `git`).",
    )
    parser.add_argument(
        "--bundle-only", action="store_true", dest="bundle_only", default=False,
        help="Only bundle your branches; fetch them in the dev container yourself.",
    )
    args = parser.parse_args(argv)
    return run_push(config, host=args.host, vcs=args.vcs, bundle_only=args.bundle_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
