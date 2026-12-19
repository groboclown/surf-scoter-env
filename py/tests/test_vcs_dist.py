#SPDX:MIT
"""Test the distribution's `git-vcs` fetch and push settings, as the generator reads its setup."""
import unittest

from surf_scoter_lib import fetch_review, vcs_clone
from surf_scoter_lib.user_config import UserConfig

from .dist_helper import HAVE_GENERATOR, NEEDS_GENERATOR, DistTest


@unittest.skipUnless(HAVE_GENERATOR, NEEDS_GENERATOR)
class DistVcsTest(DistTest):
    """The hints, `changed-files` and the review paths, from `dist-files/setup.yaml`."""

    def test_git(self) -> None:
        config = UserConfig(self.generate("--distribution-dir", str(self.dist)))

        # Each hint comes through the generator as written, with the branch filled in.
        for key in (vcs_clone.FETCHED_HINT, vcs_clone.PUSHED_HINT, vcs_clone.BUNDLED_HINT):
            with self.subTest(hint=key):
                hint = vcs_clone.vcs_hint(config, "git-vcs", key, "feature")
                self.assertIsNotNone(hint)
                assert hint is not None  # nosec: B101  # For the type checker.
                self.assertTrue(hint.startswith("For Git"), hint)
                self.assertNotIn("{x:", hint)
                self.assertNotIn("\n", hint)
        fetched = vcs_clone.vcs_hint(config, "git-vcs", vcs_clone.FETCHED_HINT, "feature")
        self.assertIn("git merge --no-commit --no-ff scoter/feature", fetched or "")
        self.assertIn("scoter merge feature", vcs_clone.vcs_hint(config, "file-vcs", vcs_clone.FETCHED_HINT, "feature") or "")

        # `changed-files` runs the distribution's handler on the fetched branch's ref.
        argv = config.require_run("git-vcs", vcs_clone.CHANGED_FILES_RUN, {"root": "/repo", "branch": "feature"})
        self.assertEqual(argv[-4:], ["changed-files", "/repo", "HEAD", "refs/remotes/scoter/feature"])
        self.assertIn(str(self.dist / "bin" / "vcs_git_files.py"), argv)

        self.assertIn(".surf-scoter.d", fetch_review.review_paths(config))
        self.assertIn(".scoterignore", fetch_review.review_paths(config))

    def test_file(self) -> None:
        """The file VCS's commands run its handler, with the denylist last and closed by `--`."""
        config = UserConfig(self.project_suc())
        for run, values in (
            ("local-clone", {"project-clone-dir": "/clone"}),
            ("fetch-changes-into", {"project-clone-dir": "/clone", "branch": "clone"}),
            ("changed-files", {"root": "/repo", "branch": "clone"}),
            ("show-fetch-changes", {"branch": "clone"}),
            ("merge-setup", {"root": "/repo", "branch": "clone"}),
            ("merge-commit", {"root": "/repo", "branch": "clone"}),
        ):
            with self.subTest(run=run):
                argv = config.require_run("file-vcs", run, values)
                self.assertIn(str(self.dist / "bin" / "vcs_file.py"), argv)
                self.assertEqual("--", argv[-1])
                denylist = argv[argv.index("--exclude") + 1:-1]
                self.assertIn(".git", denylist)
                self.assertIn(".env", denylist)
                self.assertEqual(".scoterignore", argv[argv.index("--ignore-file") + 1])
        self.assertEqual("clone", config.optional_value("file-vcs", "default-branch"))
        self.assertEqual("two-way", config.optional_value("file-vcs", "merge-tool"))
        argv = config.require_run("file-vcs", "merge-tool-two-way", {"workspace": "/ws"})
        self.assertEqual(["tool-two-way", "/ws"], argv[-2:])


if __name__ == "__main__":
    unittest.main()
