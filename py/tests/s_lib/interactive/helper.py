#SPDX:MIT
"""What the interactive shell's tests share: a configuration with cmdlets, and environment records."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from surf_scoter_lib.active_env import ActiveEnvironmentSet, EnvironmentDesc
from surf_scoter_lib.user_config import UserConfig

# Records its arguments in the file named by RECORD, and exits with EXIT (0 by default).
RECORDER = (
    "import json, os, sys; "
    "open(os.environ['RECORD'], 'a').write(json.dumps(sys.argv[1:]) + '\\n'); "
    "sys.exit(int(os.environ.get('EXIT', '0')))"
)
# A sub-command script, for `values: sub-command: echo`: records its arguments,
# and that its configuration file is there.
SUB_COMMAND = (
    "import json, os, sys\n"
    "open(os.environ['RECORD'], 'a').write(json.dumps(\n"
    "    ['sub', os.path.isfile(sys.argv[1]), *sys.argv[2:]]) + '\\n')\n"
)
HOST = "scoter-proj-0123456789ab"


class InteractiveCase(unittest.TestCase):
    """A scratch state directory, project and distribution `bin` directory."""

    def setUp(self) -> None:
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        self.tmp = Path(os.path.realpath(directory))
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.project = self.tmp / "proj"
        self.project.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "main_echo.py").write_text(SUB_COMMAND, encoding="utf-8")
        self.record = self.tmp / "record"
        os.environ["RECORD"] = str(self.record)
        self.addCleanup(os.environ.pop, "RECORD", None)
        self.addCleanup(os.environ.pop, "EXIT", None)

    def recorder(self, *args: str) -> list[str]:
        """A `runs` command that records `args`, filled in."""
        return [sys.executable, "-c", RECORDER, *args]

    def suc(self, cmdlets: dict[str, dict[str, Any]] | None = None, *, project: bool = True) -> dict[str, Any]:
        """The configuration, with each of `cmdlets` as its `NAME-cmdlet` section."""
        resolved: dict[str, Any] = {
            "scoter": {"paths": {
                "state-dir": str(self.state),
                "running-envs": str(self.state / "running-env.json"),
                "running-envs-lock": str(self.state / "running-env.json.lock"),
            }},
            "python": {"runs": {"sub-command": [sys.executable, "{x:script}"]}},
            "docker": {"runs": {"inspect-container": self.recorder("inspect", "{x:name}")}},
        }
        for name, section in (cmdlets or {}).items():
            resolved[f"{name}-cmdlet"] = section
        return {
            "found-project": {
                "project-dir": str(self.project), "vcs-root": None, "vcs": None,
                "project-branch": None, "found-by": "files" if project else "start",
            },
            "active-config-locations": {"distribution-bin-dir": str(self.bin), "project-id": "proj-0123456789ab"},
            "resolved": resolved,
        }

    def config(self, cmdlets: dict[str, dict[str, Any]] | None = None, *, project: bool = True) -> UserConfig:
        """The configuration, as a `UserConfig`."""
        return UserConfig(self.suc(cmdlets, project=project))

    def start_env(self, suffix: str = "", *, reserved: bool = False) -> EnvironmentDesc:
        """Record the project's environment, as `scoter run` does (or only its reservation)."""
        host = HOST + suffix
        resources = self.tmp / "resources"
        env = EnvironmentDesc(
            host=host,
            dev_env_name="" if reserved else host,
            firewall_router_name="" if reserved else f"{host}-fr",
            network_gateway_name="" if reserved else f"{host}-ng",
            project_dir=str(self.project),
            resources_dir="" if reserved else str(resources),
            project_clone_dir="" if reserved else str(self.tmp / "clone"),
            setup_dir="",
            compose_file="" if reserved else str(resources / "docker-compose.json"),
            dev_env_ssh_port="2222", dev_env_ssh_user="me", created_at="2026-12-06T00:00:00",
            suc={} if reserved else self.suc(), pid=1,
        )
        with ActiveEnvironmentSet.locked(self.state / "running-env.json", self.state / "running-env.json.lock") as envs:
            envs.environs[env.host] = env
        return env

    def ran(self) -> list[list[Any]]:
        """What the recorders recorded, in order."""
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]
