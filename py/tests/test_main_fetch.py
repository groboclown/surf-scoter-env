#SPDX:MIT
"""Test the main_fetch script."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import main_fetch
from surf_scoter_lib.active_env import ActiveEnvironmentSet, EnvironmentDesc
from surf_scoter_lib.user_config import UserConfig

# Records its working directory and arguments in the file named by RECORD,
# and exits with EXIT (0 by default).
RECORDER = (
    "import json, os, sys; "
    "open(os.environ['RECORD'], 'a').write(json.dumps([os.getcwd(), *sys.argv[1:]]) + '\\n'); "
    "sys.exit(int(os.environ.get('EXIT', '0')))"
)
# A `changed-files` report: a new symlink, and a plain file, for the branch
# named after the separator; exits with CHANGED_EXIT (0 by default).
CHANGED = (
    "import json, os, sys; "
    "sys.stdout.write(json.dumps({'$schema': 'surf-scoter-vcs-changed-files-1', "
    "'base': 'a' * 40, 'commit': 'b' * 40, 'files': {"
    "sys.argv[1] + '/link': {'change': 'added', 'kind': 'symlink', 'was': None}, "
    "'src/x.c': {'change': 'modified', 'kind': 'file', 'was': 'file'}}})); "
    "sys.exit(int(os.environ.get('CHANGED_EXIT', '0')))"
)


class FetchTest(unittest.TestCase):
    """Fetching from a running environment's clone, or the configuration in use's."""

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
        self.clone = self.tmp / "projects" / "proj-0123456789ab" / "project-clone"
        self.clone.mkdir(parents=True)
        self.record = self.tmp / "record"
        os.environ["RECORD"] = str(self.record)
        self.addCleanup(os.environ.pop, "RECORD", None)
        self.addCleanup(os.environ.pop, "EXIT", None)
        self.addCleanup(os.environ.pop, "CHANGED_EXIT", None)
        self.staged: list[Path] = []

    def scoter_paths(self) -> dict:
        return {"paths": {
            "state-dir": str(self.state),
            "running-envs": str(self.state / "running-env.json"),
            "running-envs-lock": str(self.state / "running-env.json.lock"),
        }}

    def found(self, *, project: bool = True) -> dict:
        """The SUC `scoter` gives the sub-command: the project found, unparsed."""
        return {
            "found-project": {
                "project-dir": str(self.project), "vcs-root": None, "vcs": None,
                "project-branch": None, "found-by": "files" if project else "start",
            },
            "resolved": {"scoter": self.scoter_paths()},
        }

    def run_suc(self, *, vcs: str | None = "git", clone: Path | None = None, changed: bool = True) -> dict:
        """A run's SUC: the project's VCS, its repository, and where its clone is."""
        recorder = [sys.executable, "-c", RECORDER]
        runs = {
            "fetch-changes-into": [*recorder, "fetch", "{x:project-clone-dir}", "{x:branch}"],
            "fetch-all-changes-into": [*recorder, "fetch-all", "{x:project-clone-dir}"],
            "show-fetch-changes": [*recorder, "show", "{x:branch}"],
        }
        if changed:
            runs["changed-files"] = [sys.executable, "-c", CHANGED, "scoter/{x:branch}"]
        return {
            "current-project-setup": {"vcs": vcs} if vcs else {},
            "active-config-locations": {"vcs-root": str(self.repo), "project-dir": str(self.project)},
            "resolved": {
                "scoter": self.scoter_paths(),
                "project-state": {"paths": {"project-clone-dir": str(clone or self.clone)}},
                "git-vcs": {"runs": runs, "values": {"fetched-hint": "  Git: `git log -p HEAD..scoter/{x:branch}`.\n"}},
                "file-vcs": {"runs": {}},
                "verification": {"value-lists": {"fetch-review-paths": ["*.c"]}},
            },
        }

    def start(self, suffix: str = "a", *, reserved: bool = False, changed: bool = True) -> EnvironmentDesc:
        """Record a running environment, as `scoter run` does (or only its reservation)."""
        env = EnvironmentDesc(
            host=f"dev-me-2222-{suffix}",
            dev_env_name="dev", firewall_router_name="fr", network_gateway_name="ng",
            project_dir=str(self.project), resources_dir="",
            project_clone_dir="" if reserved else str(self.clone), setup_dir="",
            compose_file="", dev_env_ssh_port="2222", dev_env_ssh_user="me",
            created_at="2026-12-07T00:00:00", suc={} if reserved else self.run_suc(changed=changed), pid=1,
        )
        with ActiveEnvironmentSet.locked(self.state / "running-env.json", self.state / "running-env.json.lock") as envs:
            envs.environs[env.host] = env
        return env

    def fetch(
        self, *branches: str, host: str | None = None, vcs: str | None = None, show: bool = False,
        project: bool = True, staged: dict | None = None,
    ) -> tuple[int, str]:
        def stage(_config: UserConfig, dest: Path) -> tuple[UserConfig, str] | None:
            self.staged.append(dest)
            self.assertTrue(dest.is_dir())
            return None if staged is None else (UserConfig(staged), "`default`, in use")

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main_fetch.run_fetch(
                UserConfig(self.found(project=project)), branches=branches, host=host, vcs=vcs,
                show=show, stage=stage,
            )
        return code, out.getvalue()

    def ran(self) -> list[list[str]]:
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text().splitlines()]

    def test_from_the_running_environment(self) -> None:
        """Each branch, in the repository, from the run's clone; nothing is staged."""
        self.start()
        code, text = self.fetch("feature", "fix/1")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.ran(), [
            [str(self.repo), "fetch", str(self.clone), "feature"],
            [str(self.repo), "fetch", str(self.clone), "fix/1"],
        ])
        self.assertIn("Fetched.  Review them before you merge them: `scoter fetch --show fix/1`.", text)
        # The VCS's own instructions, for the branch.
        self.assertIn("\nGit: `git log -p HEAD..scoter/fix/1`.\n", text)
        self.assertEqual(self.staged, [])

    def test_report(self) -> None:
        """Each branch fetched by name has its riskier changes pointed out, from the run's configuration."""
        self.start()
        code, text = self.fetch("feature")
        self.assertEqual(code, 0, text)
        self.assertIn("feature changes 2 files.", text)
        self.assertIn("added     scoter/feature/link  (a symlink)", text)
        self.assertIn("modified  src/x.c  (matches `*.c`)", text)
        # Every branch: no report, and how to get one.
        code, text = self.fetch()
        self.assertEqual(code, 0, text)
        self.assertNotIn("Look closely", text)
        self.assertIn("Fetch a branch by name", text)
        self.assertIn("Git: `git log -p HEAD..scoter/BRANCH`.", text)

    def test_no_hint(self) -> None:
        """A VCS without `fetched-hint` gives only the tools' own message."""
        env = self.start()
        del env.suc["resolved"]["git-vcs"]["values"]
        with ActiveEnvironmentSet.locked(self.state / "running-env.json", self.state / "running-env.json.lock") as envs:
            envs.environs[env.host] = env
        code, text = self.fetch("feature")
        self.assertEqual(code, 0, text)
        self.assertIn("`scoter fetch --show feature`.", text)
        self.assertNotIn("Git:", text)

    def test_report_unavailable(self) -> None:
        """A VCS without `changed-files`, or one that fails, says so; the fetch stands."""
        self.start(changed=False)
        code, text = self.fetch("feature")
        self.assertEqual(code, 0, text)
        self.assertIn("has no `runs: changed-files`", text)
        self.assertIn("read them all", text)
        self.start("b")
        os.environ["CHANGED_EXIT"] = "1"
        code, text = self.fetch("feature", host="dev-me-2222-b")
        self.assertEqual(code, 0, text)
        self.assertIn("Couldn't list the files feature changes", text)

    def test_every_branch(self) -> None:
        """Without a branch, every branch."""
        self.start()
        code, text = self.fetch()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.ran(), [[str(self.repo), "fetch-all", str(self.clone)]])

    def test_show(self) -> None:
        """--show shows each branch once they're all fetched; it needs branches."""
        self.start()
        code, text = self.fetch("a", "b", show=True)
        self.assertEqual(code, 0, text)
        self.assertEqual([r[1:] for r in self.ran()], [
            ["fetch", str(self.clone), "a"], ["fetch", str(self.clone), "b"], ["show", "a"], ["show", "b"],
        ])
        code, text = self.fetch(show=True)
        self.assertEqual(code, 1)
        self.assertIn("--show needs", text)

    def test_bad_branch(self) -> None:
        """A name a refspec or command line would read as more is refused before anything runs."""
        self.start()
        for branch in ("main:main", "+x", "-x", "a..b", "feat*"):
            with self.subTest(branch=branch):
                code, text = self.fetch("ok", branch)
                self.assertEqual(code, 1)
                self.assertIn("Can't fetch", text)
                self.assertEqual(self.ran(), [])

    def test_failed_fetch(self) -> None:
        """A fetch that fails stops the rest."""
        self.start()
        os.environ["EXIT"] = "1"
        code, text = self.fetch("a", "b")
        self.assertEqual(code, 1)
        self.assertIn("Couldn't fetch", text)
        self.assertEqual(len(self.ran()), 1)

    def test_vcs_pinned(self) -> None:
        """--vcs refuses a project with another VCS, or none, before fetching."""
        env = self.start()
        self.assertEqual(self.fetch("a", vcs="git")[0], 0)
        self.record.unlink()
        env.suc["current-project-setup"] = {"vcs": "file"}
        with ActiveEnvironmentSet.locked(self.state / "running-env.json", self.state / "running-env.json.lock") as envs:
            envs.environs[env.host] = env
        code, text = self.fetch("a", vcs="git")
        self.assertEqual(code, 1)
        self.assertIn("is file, not git", text)
        # Without --vcs, a VCS that can't fetch says so.
        code, text = self.fetch("a")
        self.assertEqual(code, 1)
        self.assertIn("has no `runs: fetch-changes-into`", text)
        self.assertEqual(self.ran(), [])

    def test_reserved(self) -> None:
        """An environment still being built has no clone to fetch from yet."""
        self.start(reserved=True)
        code, text = self.fetch("a")
        self.assertEqual(code, 1)
        self.assertIn("still being built", text)

    def test_host(self) -> None:
        """--host picks one of several; without it, several is an error."""
        self.start("a")
        self.start("b")
        code, text = self.fetch("x")
        self.assertEqual(code, 1)
        self.assertIn("More than one environment", text)
        code, text = self.fetch("x", host="dev-me-2222-b")
        self.assertEqual(code, 0, text)
        code, text = self.fetch("x", host="dev-me-2222-c")
        self.assertEqual(code, 1)
        self.assertIn("No environment `dev-me-2222-c`", text)

    def test_no_environment(self) -> None:
        """With none running, the configuration in use names the clone, staged in a temporary directory."""
        code, text = self.fetch("a", staged=self.run_suc())
        self.assertEqual(code, 0, text)
        self.assertEqual(self.ran(), [[str(self.repo), "fetch", str(self.clone), "a"]])
        self.assertEqual(len(self.staged), 1)
        self.assertFalse(self.staged[0].exists())

    def test_no_environment_nothing_to_fetch(self) -> None:
        """No configuration, no clone yet, or a clone that's a symlink: nothing runs."""
        code, text = self.fetch("a")
        self.assertEqual(code, 1)
        self.assertIn("nothing to fetch", text)
        code, text = self.fetch("a", staged=self.run_suc(clone=self.tmp / "missing"))
        self.assertEqual(code, 1)
        self.assertIn("`scoter run` makes it", text)
        if os.name == "posix":
            link = self.tmp / "link"
            os.symlink(self.clone, link)
            code, text = self.fetch("a", staged=self.run_suc(clone=link))
            self.assertEqual(code, 1)
            self.assertIn("symlink", text)
        self.assertEqual(self.ran(), [])

    def test_no_project(self) -> None:
        """Outside a project, it needs --host."""
        code, text = self.fetch("a", project=False)
        self.assertEqual(code, 1)
        self.assertIn("give the environment with --host", text)


if __name__ == "__main__":
    unittest.main()
