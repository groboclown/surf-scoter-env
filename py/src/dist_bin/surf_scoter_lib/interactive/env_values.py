#SPDX:MIT
"""The built-in `{x:NAME}` values a cmdlet's commands can use.

Most come from the running environment's record (`active_env`), looked up
only when a command needs one, so the shell can start before the
environment does.  `scoter run` records its environment in two steps: a
reservation as it starts, with only the host, its ssh port and user, and the
project directory, and then, once it has built everything, the whole record.
A value the reservation doesn't have yet is an error until then.
"""
import sys
import time
from collections.abc import Callable, Iterable

from ..active_env import ActiveEnvironmentSet, EnvironmentDesc
from ..err import SurfScoterErr
from ..running_env import choose_environment, wait_for_container
from ..user_config import Echo, UserConfig

# The session's own values, always there.
UNIVERSAL = "universal"
# A background job's, only for its `runs: kill`.
PID = "pid"
JOB_ID = "job-id"
KILL_ONLY = frozenset((PID, JOB_ID))

# How often `wait-env` reads the running environments while it waits for the record.
WAIT_POLL_SECONDS = 1.0


def _project_id(env: EnvironmentDesc) -> str:
    found = env.suc.get("active-config-locations")
    value = found.get("project-id") if isinstance(found, dict) else None
    return value if isinstance(value, str) else ""


# The values from the environment's record.
FROM_ENV: dict[str, Callable[[EnvironmentDesc], str]] = {
    "container-host": lambda env: env.host,
    "ssh-port": lambda env: env.dev_env_ssh_port,
    "ssh-user": lambda env: env.dev_env_ssh_user,
    "project-dir": lambda env: env.project_dir,
    "container": lambda env: env.dev_env_name,
    "firewall-container": lambda env: env.firewall_router_name,
    "gateway-container": lambda env: env.network_gateway_name,
    "project-clone-dir": lambda env: env.project_clone_dir,
    "resources-dir": lambda env: env.resources_dir,
    "compose-file": lambda env: env.compose_file,
    "project-id": _project_id,
}

# Every built-in name: none can be a cmdlet's argument.
RESERVED = frozenset(FROM_ENV) | {UNIVERSAL} | KILL_ONLY


class EnvValueErr(SurfScoterErr):
    """A built-in value that can't be had (yet); an empty message has been said already."""


def env_values(config: UserConfig, host: str | None, names: Iterable[str]) -> dict[str, str]:
    """The environment's values for `names` (those of them from its record).

    Raises `EnvValueErr` when there's no environment to take them from, or
    it doesn't have one yet.
    """
    wanted = sorted(n for n in set(names) if n in FROM_ENV)
    if not wanted:
        return {}
    file = config.require_path("scoter", "running-envs")
    env = choose_environment(config, ActiveEnvironmentSet.read(file), host)
    if env is None:
        raise EnvValueErr("")
    ret: dict[str, str] = {}
    for name in wanted:
        value = FROM_ENV[name](env)
        if not value and not env.suc:
            raise EnvValueErr(
                f"`{{x:{name}}}`: {env.host} is still being built by `scoter run`; try again once "
                "it's running, or use `wait-env` first."
            )
        if not value:
            raise EnvValueErr(f"`{{x:{name}}}`: {env.host}'s record doesn't have it.")
        ret[name] = value
    return ret


def wait_env(config: UserConfig, host: str | None, timeout_sec: float) -> int:
    """Wait for the environment's whole record, then its container; an exit code.

    0 once the container runs; 1 when it doesn't in time, or the
    environment can't be chosen.  Ctrl-C (KeyboardInterrupt) is the
    caller's to handle.
    """
    end_at = time.time() + timeout_sec
    file = config.require_path("scoter", "running-envs")
    said = False
    while True:
        envs = ActiveEnvironmentSet.read(file)
        env, settled = _find_quietly(config, envs, host)
        if settled and env is None:
            return 1
        if env is not None and env.suc:
            break
        if not said:
            print("Waiting for the environment's `scoter run` to build it...")
            said = True
        if time.time() >= end_at:
            print("The environment didn't start in time.", file=sys.stderr)
            return 1
        time.sleep(WAIT_POLL_SECONDS)
    print(f"Waiting for {env.host}'s container to run...")
    if not wait_for_container(UserConfig(env.suc), env.dev_env_name, max(end_at - time.time(), 0.0),
                              echo=Echo.QUIET):
        print(f"{env.host}'s container didn't run in time.", file=sys.stderr)
        return 1
    print(f"{env.host} is running.")
    return 0


def _find_quietly(
    config: UserConfig, envs: ActiveEnvironmentSet, host: str | None,
) -> tuple[EnvironmentDesc | None, bool]:
    """The environment, if it's there yet, and whether waiting can't change the answer.

    It's quiet while there's nothing yet, which waiting can change; when
    there's no project, or more than one environment, `choose_environment`
    says why.
    """
    if host:
        return envs.get_environ_by_host(host), False
    found = config.found_project()
    if found is None or found.found_by == "start" or found.project_dir is None:
        return choose_environment(config, envs, host), True
    listed = envs.environs_for_project(str(found.project_dir))
    if len(listed) > 1:
        return choose_environment(config, envs, host), True
    return (listed[0] if listed else None), False
