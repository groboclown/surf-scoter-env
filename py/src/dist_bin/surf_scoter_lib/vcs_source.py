#SPDX:MIT
"""Which project clone `scoter fetch` and `scoter merge` work with, and the configuration that runs its VCS.

The clone is the running environment's (the project's only one, or
`--host`).  With none running, it's the one the configuration in use names
(`project-state: paths: project-clone-dir`), which `scoter kill` keeps.
"""
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import generator, log, run_config
from .active_env import ActiveEnvironmentSet
from .running_env import choose_environment
from .user_config import UserConfig

# Stages the configuration in use into an empty, private directory: its SUC,
# and what it is; None when the project has none (`run_config.stage_in_use`).
Stage = Callable[[UserConfig, Path], tuple[UserConfig, str] | None]


def stage_in_use(config: UserConfig, dest: Path) -> tuple[UserConfig, str] | None:
    """The configuration in use, staged into `dest`."""
    return run_config.stage_in_use(config, dest, generate=generator.run)


@dataclass(frozen=True)
class Source:
    """The clone to work with, and the configuration that runs the VCS for it."""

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
        log.error(
            f"{env.host} is still being built by `scoter run`; try again once it's running.",
        )
        return None
    # The configuration it ran with, so the clone and the VCS are the run's (FILE-11).
    return Source(UserConfig(env.suc), env.project_clone_dir, env.project_dir)


def _staged_source(config: UserConfig, project: str, stage: Stage, tmp: Callable[[], Path]) -> Source | None:
    staged = stage(config, tmp())
    if staged is None:
        log.error(
            "No environment is running for this project, and it has no configuration to find "
            "its clone by: there's nothing to fetch or merge.",
        )
        return None
    staged_config, _ = staged
    clone = staged_config.require_path("project-state", "project-clone-dir")
    return Source(staged_config, str(clone), project)
