#SPDX:MIT
"""Choosing a running dev environment, and waiting for its container.

The sub-commands that act on a running environment (`scoter kill`,
`scoter netlog`, `scoter gateway-post-start`, `scoter interactive`) pick it
the same way: the one `--host` names, or the project's only one.
"""
import json
import subprocess  # nosec: B404  # Only through the setup's own `docker` commands.
import sys
import time
from collections.abc import Iterable

from . import jdata
from .active_env import ActiveEnvironmentSet, EnvironmentDesc
from .user_config import Capture, Echo, OnError, UserConfig

# How often to ask whether the container runs, while waiting for it.
CONTAINER_POLL_SECONDS = 1.0
# `docker inspect`'s exit code for a container that isn't there (yet).
EXIT_CONTAINER_NOT_FOUND = 125


def choose_environment(
    config: UserConfig, envs: ActiveEnvironmentSet, host: str | None,
) -> EnvironmentDesc | None:
    """The environment `host`, or the project's only one; None, having said why."""
    if host:
        env = envs.get_environ_by_host(host)
        if env is None:
            print(f"No environment `{host}` is running.", file=sys.stderr)
            list_environments(envs.environs.values())
        return env
    found = config.found_project()
    project = None if found is None or found.found_by == "start" else found.project_dir
    if project is None:
        print("There's no project here: give the environment with --host.", file=sys.stderr)
        list_environments(envs.environs.values())
        return None
    found = envs.environs_for_project(str(project))
    if len(found) == 1:
        return found[0]
    if not found:
        print("No environment is running for this project.", file=sys.stderr)
        list_environments(envs.environs.values())
    else:
        print("More than one environment is running for this project: give one with --host.", file=sys.stderr)
        list_environments(found)
    return None


def list_environments(envs: Iterable[EnvironmentDesc]) -> None:
    """List the environments on standard error, if there are any."""
    listed = list(envs)
    if listed:
        print("Running environments:", file=sys.stderr)
    for env in listed:
        what = "running" if env.suc else "reserved"
        print(f"  {env.host}  {what}  {env.project_dir or '-'}  since {env.created_at}", file=sys.stderr)


def wait_for_container(
    config: UserConfig, host: str, timeout_sec: float, *, echo: Echo = Echo.SHOW,
) -> bool:
    """Wait for the container `host` to run; False if it didn't in `timeout_sec`, or exited.

    With `Echo.QUIET`, it doesn't say what it runs, or the container's state
    each time it asks.
    """
    end_at = time.time() + timeout_sec
    while time.time() < end_at:
        # Sleep at the start, because this should be called while the
        # containers are starting.
        time.sleep(CONTAINER_POLL_SECONDS)
        res = config.run_command(
            "docker", "inspect-container",
            capture=Capture.BOTH,
            template={"name": host},
            echo=echo,
            on_error=OnError.RETURN,
        )
        if res.returncode == EXIT_CONTAINER_NOT_FOUND:
            # Not found.
            continue
        if res.returncode != 0:
            raise subprocess.CalledProcessError(
                returncode=res.returncode,
                cmd=res.args,
                output=res.stdout,
                stderr=res.stderr,
            )

        try:
            data: jdata.JsonData = json.loads(res.stdout)
            if isinstance(data, list) and data:
                data = data[0]
            if not isinstance(data, dict):
                raise TypeError(f"unexpected JSON result: {res.stdout.decode('utf-8')}")
            state = data.get("State")
            if echo == Echo.SHOW:
                print(f"host image state: {state}")
            if not isinstance(state, dict):
                # Assume not good state.
                continue
            if state.get("Running", False):
                return True
            if state.get("Status") == "exited":
                print(f"Host process exited quickly (exit code {state.get('ExitCode')})")
                print("=========== Log Start")
                config.run_command(
                    "docker", "image-logs",
                    capture=Capture.NONE,
                    on_error=OnError.RETURN,
                    echo=echo,
                    template={"name": host},
                )
                print("=========== Log End")
                return False
        except (json.JSONDecodeError, ValueError, TypeError):
            pass
    return False
