#SPDX:MIT
"""Test the vcs_clone module: the clone's checks, the bundle, and fetching back."""
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from surf_scoter_lib import vcs_clone
from surf_scoter_lib.err import ConfigErr
from surf_scoter_lib.user_config import UserConfig

from ..log_capture import capture_log

# Records its working directory and arguments in the file named by RECORD,
# writes the file after `bundle` (unless NO_FILE is set), and exits with EXIT.
RECORDER = (
    "import json, os, sys; "
    "open(os.environ['RECORD'], 'a').write(json.dumps([os.getcwd(), *sys.argv[1:]]) + '\\n'); "
    "args = sys.argv[1:]; "
    "_ = args[:1] == ['bundle'] and not os.environ.get('NO_FILE') and open(args[1], 'w').write('bundle'); "
    "sys.exit(int(os.environ.get('EXIT', '0')))"
)


class BranchNameTest(unittest.TestCase):
    """Which names a fetch takes as a branch."""

    def test_good(self) -> None:
        """Plain names, with folders."""
        for name in ("main", "feature/x", "fix-1.2_b", "a/b/c", "v1.0"):
            with self.subTest(name=name):
                self.assertIsNone(vcs_clone.branch_name_problem(name))

    def test_bad(self) -> None:
        """Anything a refspec, a revision or a command line would read as more than a name."""
        for name in (
            "", "main:main", "+main", "feat*", "a b", "-x", "--upload-pack=x", "a..b", "/a", "a/",
            "a//b", ".hidden", "a/.b", "x.lock", "a/x.lock/b", "a.", "a^", "a~1", "a@{1}", "a\\b",
            "é", "a\nb", "x" * 256,
        ):
            with self.subTest(name=name):
                self.assertIsNotNone(vcs_clone.branch_name_problem(name))


def _config(vcs: str | None, sections: dict | None = None) -> UserConfig:
    return UserConfig({
        "current-project-setup": {"vcs": vcs} if vcs else {},
        "resolved": sections if sections is not None else {"git-vcs": {}, "file-vcs": {}},
    })


class VcsSectionTest(unittest.TestCase):
    """The project's VCS section, pinned or not."""

    def test_unpinned(self) -> None:
        """Without an expected VCS, whatever the project has, or none."""
        self.assertEqual(vcs_clone.vcs_section(_config("git")), "git-vcs")
        self.assertEqual(vcs_clone.vcs_section(_config("file")), "file-vcs")
        self.assertIsNone(vcs_clone.vcs_section(_config(None)))

    def test_pinned(self) -> None:
        """With an expected VCS, only that one."""
        self.assertEqual(vcs_clone.vcs_section(_config("git"), "git"), "git-vcs")
        with self.assertRaisesRegex(ConfigErr, "is file, not git"):
            vcs_clone.vcs_section(_config("file"), "git")
        with self.assertRaisesRegex(ConfigErr, "no version control system, not git"):
            vcs_clone.vcs_section(_config(None), "git")
        # A VCS the setup doesn't have.
        with self.assertRaisesRegex(ConfigErr, "not supported"):
            vcs_clone.vcs_section(_config("git"), "hg")


class DefaultBranchTest(unittest.TestCase):
    """The label a VCS without branches uses."""

    def test_default_branch(self) -> None:
        """None when unset; the value when it's a plain branch name; an error otherwise."""
        self.assertIsNone(vcs_clone.default_branch(_config("git"), "git-vcs"))
        config = _config("file", {"file-vcs": {"values": {"default-branch": "clone"}}})
        self.assertEqual("clone", vcs_clone.default_branch(config, "file-vcs"))
        config = _config("file", {"file-vcs": {"values": {"default-branch": "a..b"}}})
        with self.assertRaises(ConfigErr):
            vcs_clone.default_branch(config, "file-vcs")


class TempTest(unittest.TestCase):
    """A temporary directory, and a recorder for the commands run."""

    def setUp(self) -> None:
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        self.tmp = Path(os.path.realpath(directory))
        self.record = self.tmp / "record"
        for name in ("RECORD", "EXIT", "NO_FILE"):
            self.addCleanup(os.environ.pop, name, None)
        os.environ["RECORD"] = str(self.record)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.clone = self.tmp / "clone"
        self.clone.mkdir()

    def config(self, runs: dict[str, list[str]]) -> UserConfig:
        return UserConfig({
            "current-project-setup": {"vcs": "git"},
            "active-config-locations": {"vcs-root": str(self.repo), "project-dir": str(self.repo)},
            "resolved": {"git-vcs": {"runs": runs}},
        })

    def ran(self) -> list[list[str]]:
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text().splitlines()]


class CheckRealDirTest(TempTest):
    """The clone's directory must be a real one, or not there yet."""

    def test_check(self) -> None:
        """A directory, or nothing, passes; a file or a symlink doesn't."""
        vcs_clone.check_real_dir(self.clone)
        vcs_clone.check_real_dir(self.tmp / "missing")
        (self.tmp / "file").write_text("", encoding="utf-8")
        with self.assertRaises(ConfigErr):
            vcs_clone.check_real_dir(self.tmp / "file")
        if hasattr(os, "symlink") and os.name == "posix":
            os.symlink(self.clone, self.tmp / "link")
            with self.assertRaises(ConfigErr):
                vcs_clone.check_real_dir(self.tmp / "link")


class RefreshBundleTest(TempTest):
    """The bundle, made in your repository."""

    def setUp(self) -> None:
        super().setUp()
        self.setup = self.tmp / "setup"
        self.setup.mkdir()
        self.runs = {"refresh-bundle": [sys.executable, "-c", RECORDER, "bundle", "{x:bundle}"]}

    def refresh(self, runs: dict[str, list[str]]) -> tuple[bool, str]:
        with capture_log() as (_, err):
            done = vcs_clone.refresh_bundle(self.config(runs), "git-vcs", self.setup)
        return done, err.getvalue()

    def test_written(self) -> None:
        """Written beside the bundle in the repository, then renamed over it, readable by all."""
        done, _ = self.refresh(self.runs)
        self.assertTrue(done)
        self.assertEqual(self.ran(), [[str(self.repo), "bundle", str(self.setup / "project.bundle.tmp")]])
        bundle = self.setup / "project.bundle"
        self.assertEqual(bundle.read_text(), "bundle")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(bundle.stat().st_mode), vcs_clone.MODE_BUNDLE_FILE)
        self.assertFalse((self.setup / "project.bundle.tmp").exists())

    def test_no_bundle(self) -> None:
        """A VCS without one makes none, quietly; a failed one says so, and leaves the old bundle."""
        self.assertEqual(self.refresh({}), (False, ""))
        (self.setup / "project.bundle").write_text("old", encoding="utf-8")
        for name in ("EXIT", "NO_FILE"):
            with self.subTest(name=name):
                os.environ[name] = "1"
                self.addCleanup(os.environ.pop, name, None)
                done, said = self.refresh(self.runs)
                os.environ.pop(name)
                self.assertFalse(done)
                self.assertIn("Couldn't bundle", said)
                self.assertEqual((self.setup / "project.bundle").read_text(), "old")
                self.assertFalse((self.setup / "project.bundle.tmp").exists())


class FetchChangesTest(TempTest):
    """Fetching from the clone, in your repository."""

    def fetch(self, config: UserConfig, branch: str = "feature", clone: str | None = None) -> tuple[bool, str]:
        with capture_log() as (out, err):
            done = vcs_clone.fetch_changes(
                config, project_clone_dir=str(self.clone) if clone is None else clone,
                project_dir=str(self.repo), branch=branch,
            )
        return done, out.getvalue() + err.getvalue()

    def test_fetch(self) -> None:
        """It runs in the repository, naming the clone and the branch."""
        runs = {"fetch-changes-into": [sys.executable, "-c", RECORDER, "fetch", "{x:project-clone-dir}", "{x:branch}"]}
        done, said = self.fetch(self.config(runs))
        self.assertTrue(done, said)
        self.assertEqual(self.ran(), [[str(self.repo), "fetch", str(self.clone), "feature"]])
        os.environ["EXIT"] = "1"
        done, said = self.fetch(self.config(runs))
        self.assertFalse(done)
        self.assertIn("Couldn't fetch the project clone's changes.", said)

    def test_cant(self) -> None:
        """No VCS, or no clone: nothing runs."""
        config = UserConfig({"current-project-setup": {}, "resolved": {"git-vcs": {}}})
        self.assertEqual(self.fetch(config)[0], False)
        self.assertEqual(self.fetch(self.config({}), clone="")[0], False)
        self.assertEqual(self.ran(), [])


if __name__ == "__main__":
    unittest.main()
