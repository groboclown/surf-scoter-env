#SPDX:MIT
"""Test the main_merge script, with a recorded VCS, and end to end with the file VCS's handler."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import main_fetch
import main_merge
from surf_scoter_lib.user_config import UserConfig

from .log_capture import capture_log

HANDLER = str(Path(__file__).resolve().parent.parent / "src" / "dist_bin" / "vcs_file.py")

# Records its working directory and arguments in RECORD; for `merge-setup`,
# prints a setup report for WORKSPACE.  Exits with the code in EXIT_<word>
# for its first argument (0 by default).
RECORDER = (
    "import json, os, sys; "
    "open(os.environ['RECORD'], 'a').write(json.dumps([os.getcwd(), *sys.argv[1:]]) + '\\n'); "
    "ws = os.environ.get('WORKSPACE', '/ws'); "
    "_ = sys.argv[1] == 'merge-setup' and sys.stdout.write(os.environ.get('REPORT') or json.dumps({"
    "'$schema': 'surf-scoter-file-vcs-merge-setup-1', 'workspace': ws, 'plan': os.path.join(ws, 'plan.json'), "
    "**{d: os.path.join(ws, d) for d in ('current', 'incoming', 'result', 'base')}})); "
    "sys.exit(int(os.environ.get('EXIT_' + sys.argv[1].replace('-', '_'), '0')))"
)


class MergeCase(unittest.TestCase):
    """A project, and the configuration in use, staged as the tools stage it."""

    def setUp(self) -> None:
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        self.tmp = Path(os.path.realpath(directory))
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.project = self.tmp / "proj"
        self.project.mkdir()
        self.clone = self.tmp / "projects" / "proj" / "project-clone"
        self.vcs_state = self.tmp / "projects" / "proj" / "vcs"
        self.record = self.tmp / "record"
        for name in ("RECORD", "WORKSPACE", "REPORT", *(f"EXIT_{w}" for w in (
            "merge_setup", "merge_commit", "merge_abort", "merge_tool_two_way", "merge_changes",
        ))):
            self.addCleanup(os.environ.pop, name, None)
        os.environ["RECORD"] = str(self.record)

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

    def suc(self, vcs: str, sections: dict) -> dict:
        return {
            "current-project-setup": {"vcs": vcs},
            "active-config-locations": {"project-dir": str(self.project)},
            "resolved": {
                "scoter": self.scoter_paths(),
                "project-state": {"paths": {"project-clone-dir": str(self.clone)}},
                "verification": {"value-lists": {"fetch-review-paths": ["Makefile"]}},
                "git-vcs": {}, "file-vcs": {},
                **sections,
            },
        }

    def merge(self, suc: dict, **req: object) -> tuple[int, str]:
        def stage(_config: UserConfig, _dest: Path) -> tuple[UserConfig, str]:
            return UserConfig(suc), "`default`, in use"

        with capture_log() as (out, err):
            code = main_merge.run_merge(UserConfig(self.found()), main_merge.Request(**req), stage=stage)  # type: ignore[arg-type]
        return code, out.getvalue() + err.getvalue()

    def ran(self) -> list[list[str]]:
        if not self.record.exists():
            return []
        return [json.loads(line)[1:] for line in self.record.read_text().splitlines()]


class RecordedMergeTest(MergeCase):
    """The stages, in order, with a recorded VCS."""

    def setUp(self) -> None:
        super().setUp()
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        os.environ["WORKSPACE"] = str(self.ws)

    def staged_suc(self, tool: str | None = None) -> dict:
        rec = [sys.executable, "-c", RECORDER]
        runs = {
            "merge-setup": [*rec, "merge-setup", "{x:root}", "{x:branch}"],
            "merge-commit": [*rec, "merge-commit", "{x:root}", "{x:branch}"],
            "merge-abort": [*rec, "merge-abort", "{x:branch}"],
            "merge-tool-two-way": [*rec, "merge-tool-two-way", "{x:result}", "{x:incoming}"],
        }
        values = {"default-branch": "clone", **({"merge-tool": tool} if tool else {})}
        return self.suc("file", {"file-vcs": {"runs": runs, "values": values}})

    def test_stages(self) -> None:
        """Setup, the tool (given the workspace's directories), then commit."""
        code, _ = self.merge(self.staged_suc())
        self.assertEqual(0, code)
        self.assertEqual([
            ["merge-setup", str(self.project), "clone"],
            ["merge-tool-two-way", str(self.ws / "result"), str(self.ws / "incoming")],
            ["merge-commit", str(self.project), "clone"],
        ], self.ran())

    def test_options_reach_the_stages(self) -> None:
        """`--delete` goes to setup, `--dry-run` to commit on `--continue`."""
        self.merge(self.staged_suc(), branch="feature", delete=True)
        self.assertEqual(["merge-setup", str(self.project), "feature", "--delete"], self.ran()[0])
        self.record.unlink()
        self.merge(self.staged_suc(), cont=True, dry_run=True)
        self.assertEqual([["merge-commit", str(self.project), "clone", "--dry-run"]], self.ran())
        self.record.unlink()
        self.merge(self.staged_suc(), abort=True)
        self.assertEqual([["merge-abort", "clone"]], self.ran())

    def test_dry_run_throws_the_workspace_away(self) -> None:
        """A dry run sets up, then aborts."""
        code, text = self.merge(self.staged_suc(), dry_run=True)
        self.assertEqual(0, code)
        self.assertEqual(["merge-setup", "merge-abort"], [r[0] for r in self.ran()])
        self.assertIn("nothing was written", text)

    def test_no_commit_and_none(self) -> None:
        """`--no-commit` and the `none` tool stop before the commit, keeping the workspace."""
        code, text = self.merge(self.staged_suc(), no_commit=True)
        self.assertEqual((0, ["merge-setup", "merge-tool-two-way"]), (code, [r[0] for r in self.ran()]))
        self.assertIn("--continue", text)
        self.record.unlink()
        code, _ = self.merge(self.staged_suc(tool="none"))
        self.assertEqual((0, ["merge-setup"]), (code, [r[0] for r in self.ran()]))

    def test_failures_stop(self) -> None:
        """A failed setup, or tool, stops the merge; a bad report aborts it."""
        os.environ["EXIT_merge_setup"] = "1"
        self.assertEqual(1, self.merge(self.staged_suc())[0])
        self.assertEqual(["merge-setup"], [r[0] for r in self.ran()])
        del os.environ["EXIT_merge_setup"]
        self.record.unlink()
        os.environ["EXIT_merge_tool_two_way"] = "3"
        code, text = self.merge(self.staged_suc())
        self.assertEqual(1, code)
        self.assertIn("exit 3", text)
        self.assertEqual(["merge-setup", "merge-tool-two-way"], [r[0] for r in self.ran()])
        del os.environ["EXIT_merge_tool_two_way"]
        for report in ("not json", json.dumps({"$schema": "x"}), json.dumps({
            "$schema": main_merge.SETUP_SCHEMA, "workspace": "relative",
        })):
            with self.subTest(report=report):
                self.record.unlink()
                os.environ["REPORT"] = report
                self.assertEqual(1, self.merge(self.staged_suc())[0])
                self.assertEqual(["merge-setup", "merge-abort"], [r[0] for r in self.ran()])

    def test_refusals(self) -> None:
        """Options that don't go together, and tools that aren't there."""
        for req in (
            {"cont": True, "abort": True}, {"cont": True, "tool": "x"}, {"abort": True, "dry_run": True},
            {"tool": "../x"}, {"tool": "meld"}, {"branch": "a..b"},
        ):
            with self.subTest(req=req):
                self.assertEqual(1, self.merge(self.staged_suc(), **req)[0])
        self.assertEqual([], self.ran())

    def test_one_step_vcs(self) -> None:
        """Git merges in one step, and refuses the stages' options."""
        rec = [sys.executable, "-c", RECORDER]
        suc = self.suc("git", {"git-vcs": {"runs": {"merge-changes": [*rec, "merge-changes", "scoter/{x:branch}"]}}})
        self.assertEqual(0, self.merge(suc, branch="feature")[0])
        self.assertEqual([["merge-changes", "scoter/feature"]], self.ran())
        for req in ({"branch": "feature", "dry_run": True}, {"branch": "feature", "tool": "two-way"}, {}):
            with self.subTest(req=req):
                self.assertEqual(1, self.merge(suc, **req)[0])
        self.assertEqual(1, self.merge(self.suc("git", {"git-vcs": {}}), branch="x")[0])
        self.assertEqual(1, self.merge(self.suc("git", {"git-vcs": {}}), branch="x", vcs="file")[0])


class FileVcsEndToEndTest(MergeCase):
    """`scoter fetch` and `scoter merge`, with the real handler on real files."""

    def setUp(self) -> None:
        super().setUp()
        handler = [sys.executable, HANDLER]
        opts = [
            "--ignore-file", ".scoterignore", "--own", str(self.clone.parent),
            "--exclude", ".git", ".env", "--",
        ]
        state = str(self.vcs_state)
        runs = {
            "local-clone": [*handler, "clone", str(self.project), "{x:project-clone-dir}", state, *opts],
            "fetch-changes-into": [*handler, "fetch", str(self.project), "{x:project-clone-dir}", state, "{x:branch}", *opts],
            "changed-files": [*handler, "changed-files", "{x:root}", state, "{x:branch}", *opts],
            "show-fetch-changes": [*handler, "show", str(self.project), state, "{x:branch}", *opts],
            "merge-setup": [*handler, "merge-setup", "{x:root}", state, "{x:branch}", *opts],
            "merge-commit": [*handler, "merge-commit", "{x:root}", state, "{x:branch}", *opts],
            "merge-abort": [*handler, "merge-abort", state, "{x:branch}"],
            "merge-tool-two-way": [*handler, "tool-two-way", "{x:workspace}"],
        }
        self.file_suc = self.suc("file", {"file-vcs": {
            "runs": runs, "values": {"default-branch": "clone", "merge-tool": "two-way"},
        }})
        (self.project / "edit.txt").write_text("one\n")
        (self.project / ".env").write_text("SECRET=1")
        self.clone.parent.mkdir(parents=True)
        config = UserConfig(self.file_suc)
        config.run_command("file-vcs", "local-clone", template={"project-clone-dir": str(self.clone)})

    def fetch(self, *branches: str, show: bool = False) -> tuple[int, str]:
        def stage(_config: UserConfig, _dest: Path) -> tuple[UserConfig, str]:
            return UserConfig(self.file_suc), "`default`, in use"

        with capture_log() as (out, err):
            code = main_fetch.run_fetch(UserConfig(self.found()), branches=branches, show=show, stage=stage)
        return code, out.getvalue() + err.getvalue()

    def test_fetch_then_merge(self) -> None:
        """The clone's changes come back only after a fetch, and a merge brings them in."""
        self.assertFalse((self.clone / ".env").exists())
        (self.clone / "edit.txt").write_text("two\n")
        (self.clone / "Makefile").write_text("all:\n")
        os.symlink("/etc/passwd", self.clone / "link")

        self.assertEqual(1, self.merge(self.file_suc)[0])
        self.assertEqual("one\n", (self.project / "edit.txt").read_text())

        code, text = self.fetch(show=True)
        self.assertEqual(0, code, text)
        self.assertIn("matches `Makefile`", text)

        code, text = self.merge(self.file_suc, dry_run=True)
        self.assertEqual(0, code, text)
        self.assertEqual("one\n", (self.project / "edit.txt").read_text())

        code, text = self.merge(self.file_suc)
        self.assertEqual(0, code, text)
        self.assertEqual("two\n", (self.project / "edit.txt").read_text())
        self.assertEqual("all:\n", (self.project / "Makefile").read_text())
        self.assertFalse(os.path.lexists(self.project / "link"))
        self.assertEqual("SECRET=1", (self.project / ".env").read_text())


if __name__ == "__main__":
    unittest.main()
