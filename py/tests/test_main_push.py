#SPDX:MIT
"""Test the main_push script: your commits, bundled, and fetched in the dev container."""
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

import main_push
from surf_scoter_lib import log
from surf_scoter_lib.active_env import ActiveEnvironmentSet, EnvironmentDesc
from surf_scoter_lib.user_config import UserConfig

from .log_capture import capture_log

# Records its working directory and arguments in the file named by RECORD.
# `bundle FILE` writes FILE (unless NO_FILE is set); `exec ...` prints OUTPUT
# (Python string syntax), as the container's Git would.  Exits with EXIT
# (0 by default) for `exec`, BUNDLE_EXIT for `bundle`.
RECORDER = (
    "import json, os, sys; "
    "open(os.environ['RECORD'], 'a').write(json.dumps([os.getcwd(), *sys.argv[1:]]) + '\\n'); "
    "args = sys.argv[1:]; "
    "bundle = args[:1] == ['bundle']; "
    "_ = bundle and not os.environ.get('NO_FILE') and open(args[1], 'w').write('bundle'); "
    "_ = not bundle and sys.stderr.write(eval(os.environ.get('OUTPUT', \"''\"))); "
    "sys.exit(int(os.environ.get('BUNDLE_EXIT' if bundle else 'EXIT', '0')))"
)


class PushTest(unittest.TestCase):
    """Pushing to the project's running environment."""

    def setUp(self) -> None:
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        self.tmp = Path(os.path.realpath(directory))
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.project = self.tmp / "proj"
        self.project.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.setup = self.tmp / "setup"
        self.setup.mkdir()
        self.record = self.tmp / "record"
        os.environ["RECORD"] = str(self.record)
        for name in ("RECORD", "EXIT", "BUNDLE_EXIT", "NO_FILE", "OUTPUT"):
            self.addCleanup(os.environ.pop, name, None)

    def scoter_paths(self) -> dict:
        return {"paths": {
            "state-dir": str(self.state),
            "running-envs": str(self.state / "running-env.json"),
            "running-envs-lock": str(self.state / "running-env.json.lock"),
        }}

    def found(self) -> dict:
        return {
            "found-project": {
                "project-dir": str(self.project), "vcs-root": None, "vcs": None,
                "project-branch": None, "found-by": "files",
            },
            "resolved": {"scoter": self.scoter_paths()},
        }

    def run_suc(self, *, vcs: str = "git", mount: str = "/project", container_fetch: bool = True) -> dict:
        recorder = [sys.executable, "-c", RECORDER]
        git: dict = {
            "runs": {"refresh-bundle": [*recorder, "bundle", "{x:bundle}"]},
            "values": {"pushed-hint": "Git: merge origin/{x:branch}.", "bundled-hint": "Git: git fetch origin."},
        }
        if container_fetch:
            git["value-lists"] = {"container-fetch": ["git", "fetch", "origin"]}
        return {
            "current-project-setup": {"vcs": vcs},
            "active-config-locations": {"vcs-root": str(self.repo), "project-dir": str(self.project)},
            "resolved": {
                "scoter": self.scoter_paths(),
                "git-vcs": git,
                "file-vcs": {"runs": {}},
                "docker": {"runs": {"exec-as": [*recorder, "exec", "-u", "{x:user}", "-w", "{x:dir}", "{x:container}"]}},
            },
            # The dev container's `dev-env.yaml`, as the generator read it.
            "dev-container": {"mounts": {"project-clone": mount}},
        }

    def start(self, suffix: str = "a", *, reserved: bool = False, suc: dict | None = None) -> EnvironmentDesc:
        env = EnvironmentDesc(
            host=f"dev-me-2222-{suffix}",
            dev_env_name=f"scoter-proj-{suffix}", firewall_router_name="fr", network_gateway_name="ng",
            project_dir=str(self.project), resources_dir="", project_clone_dir="" if reserved else str(self.tmp),
            setup_dir="" if reserved else str(self.setup), compose_file="", dev_env_ssh_port="2222",
            dev_env_ssh_user="ubuntu", created_at="2026-12-07T00:00:00",
            suc={} if reserved else (suc or self.run_suc()), pid=1,
        )
        with ActiveEnvironmentSet.locked(self.state / "running-env.json", self.state / "running-env.json.lock") as envs:
            envs.environs[env.host] = env
        return env

    def push(self, *, host: str | None = None, vcs: str | None = None, bundle_only: bool = False) -> tuple[int, str]:
        with capture_log(log.VERBOSE) as (out, err):
            code = main_push.run_push(UserConfig(self.found()), host=host, vcs=vcs, bundle_only=bundle_only)
        return code, out.getvalue() + err.getvalue()

    def ran(self) -> list[list[str]]:
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text().splitlines()]

    def test_push(self) -> None:
        """The bundle is made in your repository, then the container's clone fetches it, as its user."""
        self.start()
        code, text = self.push()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.ran(), [
            [str(self.repo), "bundle", str(self.setup / "project.bundle.tmp")],
            [os.getcwd(), "exec", "-u", "ubuntu", "-w", "/project", "scoter-proj-a", "git", "fetch", "origin"],
        ])
        bundle = self.setup / "project.bundle"
        self.assertEqual(bundle.read_text(), "bundle")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(bundle.stat().st_mode), 0o644)
        self.assertIn("Pushed.", text)
        # The VCS's own instructions; a push names no branch.
        self.assertIn("Git: merge origin/BRANCH.", text)
        self.assertNotIn("git fetch origin.", text)

    def test_container_output_is_cleaned(self) -> None:
        """What the container prints can't drive your terminal."""
        self.start()
        os.environ["OUTPUT"] = repr("   abc..def  main -> origin/main\n\x1b]0;owned\x07\x1b[31mred\n")
        code, text = self.push()
        self.assertEqual(code, 0, text)
        self.assertIn("main -> origin/main", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x07", text)

    def test_bundle_only(self) -> None:
        """--bundle-only runs nothing in the container."""
        self.start()
        code, text = self.push(bundle_only=True)
        self.assertEqual(code, 0, text)
        self.assertEqual([r[1] for r in self.ran()], ["bundle"])
        self.assertIn("Git: git fetch origin.", text)

    def test_no_container_fetch(self) -> None:
        """A VCS without a container fetch only bundles, and says so."""
        self.start(suc=self.run_suc(container_fetch=False))
        code, text = self.push()
        self.assertEqual(code, 0, text)
        self.assertEqual([r[1] for r in self.ran()], ["bundle"])
        self.assertIn("no `value-lists: container-fetch`", text)
        self.assertIn("Git: git fetch origin.", text)

    def test_failures(self) -> None:
        """A bundle that fails stops before the container; a container fetch that fails is an error."""
        self.start()
        os.environ["BUNDLE_EXIT"] = "1"
        code, text = self.push()
        self.assertEqual(code, 1)
        self.assertIn("Couldn't bundle", text)
        self.assertEqual([r[1] for r in self.ran()], ["bundle"])
        os.environ.pop("BUNDLE_EXIT")
        self.record.unlink()
        os.environ["EXIT"] = "128"
        code, text = self.push()
        self.assertEqual(code, 1)
        self.assertIn("Couldn't fetch in the container (exit 128)", text)
        self.assertIn("Git: git fetch origin.", text)

    def test_no_hint(self) -> None:
        """A VCS without hints gives only the tools' own messages."""
        suc = self.run_suc()
        del suc["resolved"]["git-vcs"]["values"]
        self.start(suc=suc)
        code, text = self.push()
        self.assertEqual(code, 0, text)
        self.assertIn("merge or rebase them there.", text)
        self.assertNotIn("Git:", text)

    def test_refused(self) -> None:
        """No push to an environment being built, a pinned VCS that differs, one that can't bundle, or a bad mount."""
        self.start(reserved=True)
        code, text = self.push()
        self.assertEqual(code, 1)
        self.assertIn("still being built", text)
        cases = (
            ({"suc": self.run_suc(vcs="file")}, {"vcs": "git"}, "is file, not git"),
            ({"suc": self.run_suc(vcs="file")}, {}, "has no `runs: refresh-bundle`"),
            ({"suc": self.run_suc(mount="/project/../etc")}, {}, "isn't a plain path"),
        )
        for i, (start, push, said) in enumerate(cases):
            with self.subTest(said=said):
                env = self.start(f"x{i}", **start)
                code, text = self.push(host=env.host, **push)
                self.assertEqual(code, 1)
                self.assertIn(said, text)
        self.assertNotIn("exec", [r[1] for r in self.ran()])

    def test_setup_dir_gone(self) -> None:
        """The run's setup directory must still be a real directory."""
        self.start()
        shutil.rmtree(self.setup)
        code, text = self.push()
        self.assertEqual(code, 1)
        self.assertIn("is gone", text)
        if os.name == "posix":
            os.symlink(self.tmp, self.setup)
            code, text = self.push()
            self.assertEqual(code, 1)
            self.assertIn("symlink", text)
        self.assertEqual(self.ran(), [])


if __name__ == "__main__":
    unittest.main()
