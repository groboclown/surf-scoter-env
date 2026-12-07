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
        self.assertIsNone(vcs_clone.vcs_hint(config, "file-vcs", vcs_clone.FETCHED_HINT))

        # `changed-files` runs the distribution's handler on the fetched branch's ref.
        argv = config.require_run("git-vcs", vcs_clone.CHANGED_FILES_RUN, {"root": "/repo", "branch": "feature"})
        self.assertEqual(argv[-4:], ["changed-files", "/repo", "HEAD", "refs/remotes/scoter/feature"])
        self.assertIn(str(self.dist / "bin" / "vcs_git_files.py"), argv)

        self.assertIn(".surf-scoter.d", fetch_review.review_paths(config))


if __name__ == "__main__":
    unittest.main()
