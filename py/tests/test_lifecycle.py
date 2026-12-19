#SPDX:MIT
"""Test `scoter unlock`, `lock`, `switch`, `review` and `init` (`pull.lifecycle`), with the real generator."""
import json
import os
import tempfile
import unittest
from pathlib import Path

import main_compose
from surf_scoter_lib import compose, generator, jdata, run_config, settings_file
from surf_scoter_lib.pull import analyze, lifecycle, porcelain, reviewer, unlocked, workdir
from surf_scoter_lib.user_config import UserConfig
from surf_scoter_lib.verified import configs, store

from .dist_helper import HAVE_GENERATOR, NEEDS_GENERATOR
from .log_capture import capture_log
from .test_main_pull_project_config import PROJECT_FILE, PullBase

ONLY_LS = PROJECT_FILE.replace('  - {command: sh, args: ["-c", {any: {}}]}\n', "")


class LifecycleBase(PullBase):
    """A project, its unlocked directory, and a reviewer that decides as told."""

    def setUp(self) -> None:
        super().setUp()
        (self.files / "project.yaml").write_text(ONLY_LS, encoding="utf-8")
        self.unlocked_base = self.tmp / "unlocked"
        self.real_project = os.path.realpath(self.project)
        self.env_id = store.environment_id(Path(self.real_project))
        self.root = self.unlocked_base / self.env_id
        self.lines: list[str] = []
        self.seen_sessions: list[reviewer.Session] = []
        # The phases run as sub-commands, which find programs on this `PATH`.
        original = os.environ.get("PATH", "")
        os.environ["PATH"] = self.path_env + os.pathsep + original
        self.addCleanup(os.environ.__setitem__, "PATH", original)

    def config(self, found_by: str = "files") -> UserConfig:
        config = super().config()
        suc = config.raw()
        suc["found-project"]["found-by"] = found_by  # type: ignore[index]
        pull = suc["resolved"].setdefault("pull", {})  # type: ignore[union-attr]
        pull.setdefault("paths", {})["unlocked-dir"] = str(self.unlocked_base)  # type: ignore[union-attr]
        return config

    def decide(self, decision: str) -> object:
        def review_with(config: UserConfig, workdir_id: str, session_path: Path) -> int:
            session = reviewer.read_session(session_path)
            self.seen_sessions.append(session)
            if decision == reviewer.APPROVE:
                report = analyze.analyze(config, workdir_id, generate=generator.run, path_env=self.path_env)
                session.result, session.analysis = decision, jdata.req_str(report, "id")
            else:
                session.result = decision
            reviewer.write_session(session_path, session)
            return 0
        return review_with

    def pull(self) -> None:
        code = porcelain.pull(
            self.config(), porcelain.Options(working_tree=True), say=self.lines.append,
            review_with=self.decide(reviewer.APPROVE),  # type: ignore[arg-type]
        )
        self.assertEqual(code, 0, self.lines)

    def link(self) -> configs.Link | None:
        return configs.load_link(store.VerifiedStore.open(self.verified), self.real_project, self.env_id)

    def names(self) -> dict[str, str]:
        verified = store.VerifiedStore.open(self.verified)
        link = self.link()
        removing = set(link.removing) if link else set()
        return {c.name: c.id for c in configs.list_configs(verified, self.env_id) if c.id not in removing}

    def lock(self, decision: str = reviewer.APPROVE, keep: Path | None = None, name: str | None = None) -> int:
        return lifecycle.lock(
            self.config(), porcelain.Options(name=name), keep=keep, say=self.lines.append,
            review_with=self.decide(decision),  # type: ignore[arg-type]
        )



@unittest.skipUnless(HAVE_GENERATOR, NEEDS_GENERATOR)
class LifecycleTest(LifecycleBase):
    """The configuration's states."""

    def test_unlock_edit_lock(self) -> None:
        """Unlock, edit, lock: a new configuration in place of the one unlocked from, the copy removed."""
        self.pull()
        before = self.link()
        assert before is not None  # nosec: B101  # narrowing for the type checker
        root = lifecycle.unlock(self.config())
        self.assertEqual(root, self.root)
        link = self.link()
        assert link is not None and link.unlocked is not None  # nosec: B101  # narrowing
        self.assertEqual((link.in_use, link.unlocked.from_id), (None, before.in_use))
        self.assertTrue((root / "host.json").is_file())
        with self.assertRaisesRegex(unlocked.UnlockedErr, "already unlocked"):
            lifecycle.unlock(self.config())
        (root / "files" / "env" / "Dockerfile").write_text("FROM scratch\nRUN edited\n", encoding="utf-8")
        # A pull while unlocked would drop the edits.
        self.assertEqual(self.lock(reviewer.DENY), 1)
        self.assertIsNotNone(self.link().unlocked)  # type: ignore[union-attr]
        self.assertEqual(self.lock(), 0, self.lines)
        link = self.link()
        assert link is not None  # nosec: B101  # narrowing
        self.assertIsNone(link.unlocked)
        self.assertNotEqual(link.in_use, before.in_use)
        # The one unlocked from is retired; the timers weren't reset by the lock.
        self.assertEqual(set(self.names()), {"default"})
        self.assertEqual(link.last_reviewed, before.last_reviewed)
        self.assertFalse(root.exists())

    def test_lock_under_another_name(self) -> None:
        """Locked under another name, it's stored beside the one unlocked from, which stays as it was."""
        self.pull()
        before = self.link()
        assert before is not None  # nosec: B101  # narrowing for the type checker
        root = lifecycle.unlock(self.config())
        (root / "files" / "env" / "Dockerfile").write_text("FROM scratch\nRUN edited\n", encoding="utf-8")
        self.assertEqual(self.lock(name="experiment"), 0, self.lines)
        link = self.link()
        assert link is not None  # nosec: B101  # narrowing
        self.assertIsNone(link.unlocked)
        self.assertEqual(self.names(), {"default": before.in_use, "experiment": link.in_use})
        self.assertEqual(link.last_reviewed, before.last_reviewed)
        self.assertFalse(root.exists())
        # A name another configuration has is refused before the review, and the copy stays unlocked.
        lifecycle.unlock(self.config())
        reviews = len(self.seen_sessions)
        self.assertEqual(self.lock(name="default"), 1)
        self.assertIn("already a configuration named `default`", self.lines[-1])
        self.assertEqual(len(self.seen_sessions), reviews)
        self.assertIsNotNone(self.link().unlocked)  # type: ignore[union-attr]
        # Its own name replaces it, as a lock without one does.
        self.assertEqual(self.lock(name="experiment"), 0, self.lines)
        self.assertEqual(set(self.names()), {"default", "experiment"})
        self.assertNotEqual(self.names()["experiment"], link.in_use)

    def in_use(self) -> configs.LockedConfig:
        link = self.link()
        assert link is not None and link.in_use is not None  # nosec: B101  # narrowing
        found = configs.load_config(store.VerifiedStore.open(self.verified), self.env_id, link.in_use)
        assert found is not None  # nosec: B101  # narrowing
        return found

    def run_config(self) -> UserConfig:
        """The SUC a run makes, from the configuration in use or the unlocked copy."""
        dest = Path(tempfile.mkdtemp(dir=self.tmp))
        os.chmod(dest, 0o700)
        return run_config.prepare(self.config(), dest, generate=generator.run, path_env=self.path_env).config

    def test_settings_follow_the_configuration(self) -> None:
        """The settings file: a starter when unlocked, stored by the lock, kept by a pull, used by the run."""
        self.pull()
        root = lifecycle.unlock(self.config())
        path = root / settings_file.FILE_NAME
        self.assertEqual(path.read_text(encoding="utf-8"), settings_file.STARTER)
        # The starter, untouched, is no settings at all.
        self.assertEqual(self.lock(), 0, self.lines)
        self.assertIsNone(self.in_use().settings_file)
        self.assertIsNone(self.run_config().raw("settings-file"))

        lifecycle.unlock(self.config())
        text = "# mine\nroles: {gateway: envoy}\ncpus: 2\naccepted-risks: [environment]\n"
        path.write_text(text, encoding="utf-8")
        # The unlocked copy's run uses them, before they're reviewed.
        self.assertEqual(settings_file.contents(self.run_config())["cpus"], 2)
        self.assertEqual(self.lock(), 0, self.lines)
        self.assertEqual(self.in_use().settings_file, text)

        run = self.run_config()
        self.assertEqual(settings_file.contents(run)["cpus"], 2)
        # The roles choose the variant, whose settings follow.
        self.assertEqual(run.raw("resolved", "dev-env", "role-variants", "gateway"), "envoy")
        self.assertEqual(run.optional_value("dev-env", "network-gateway-name"), "envoy")
        assembly = compose.assemble(run)
        self.assertEqual(assembly.variants["gateway"], "envoy")
        self.assertEqual(assembly.document["services"]["dev"]["cpus"], 2)
        self.assertIn("environment", compose.accepted_risks(run))
        # `scoter compose` shows the configuration in use, with its settings.
        suc = self.tmp / "compose-suc.json"
        suc.write_text(json.dumps(self.config().raw()), encoding="utf-8")
        with capture_log() as (out, err):
            self.assertEqual(main_compose.main(["main_compose.py", str(suc), "compose", "show", "--full"]), 0)
        shown = out.getvalue() + err.getvalue()
        self.assertIn("Configuration: `default`, in use", shown)
        self.assertIn("Settings file: ", shown)
        self.assertIn("  gateway: envoy  ", shown)
        self.assertIn("your settings file's", shown)
        self.assertIn('"cpus": 2', shown)
        # A switch checks them as a run would.
        self.assertEqual(
            lifecycle.switch(self.config(), "default", generate=generator.run, path_env=self.path_env).settings_file,
            text,
        )

        # A pull of the project keeps them: they're yours.
        (self.files / "env" / "Dockerfile").write_text("FROM scratch\nRUN pulled\n", encoding="utf-8")
        self.pull()
        self.assertEqual(self.in_use().settings_file, text)

        # Unlocked again: yours, not the starter.  A setting outside the
        # `dev` variant's rules, or one the generator refuses, isn't approved.
        lifecycle.unlock(self.config())
        self.assertEqual(path.read_text(encoding="utf-8"), text)
        for bad in ("cpus: 512\n", "cpu: 2\n", "roles: {gateway: nope}\n"):
            path.write_text(bad, encoding="utf-8")
            with self.subTest(bad=bad), self.assertRaises(workdir.PullErr):
                self.lock()
        # A revert names the settings file among what it throws away.
        answers = iter([""])
        self.assertEqual(lifecycle.revert(
            self.config(), ask=lambda _: next(answers), ask_context=self.lines.append, say=self.lines.append,
        ), 1)
        self.assertIn("  settings.yaml (beside the files)", self.lines)
        self.assertEqual(lifecycle.revert(self.config(), yes=True, say=self.lines.append), 0)
        self.assertEqual(self.in_use().settings_file, text)

    def test_suggestions_follow_the_project_file(self) -> None:
        """The project's suggestions: merged by the pull, the lock and the review; yours win."""
        def suggest(path: Path, runtime: str) -> None:
            path.write_text(ONLY_LS.replace(
                "  dev-container-path: ./env\n", f"  dev-container-path: ./env\n  runtime: {runtime}\n",
            ), encoding="utf-8")
        suggest(self.files / "project.yaml", "{cpus: 3}")
        self.pull()
        self.assertEqual(settings_file.suggested_in(self.in_use().settings_file), {"cpus": 3})
        self.assertEqual(compose.assemble(self.run_config()).document["services"]["dev"]["cpus"], 3)

        # Unlocked: the suggestions come along; yours, above them, win, and
        # the lock writes them again from the unlocked project file.
        root = lifecycle.unlock(self.config())
        path = root / settings_file.FILE_NAME
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(settings_file.STARTER))
        with capture_log() as (out, err):
            self.assertEqual(main_compose.main(["main_compose.py", self.suc(), "compose", "merge"]), 1)
        self.assertIn("reviewed by `scoter lock`", out.getvalue() + err.getvalue())
        path.write_text("cpus: 2\n" + settings_file.split(text)[1], encoding="utf-8")  # type: ignore[operator]
        suggest(root / unlocked.FILES_DIR / "project.yaml", "{cpus: 5, shm-size: 1g}")
        self.assertEqual(self.lock(), 0, self.lines)
        kept = self.in_use().settings_file or ""
        self.assertTrue(kept.startswith("cpus: 2\n\n" + settings_file.MARKER))
        self.assertEqual(settings_file.suggested_in(kept), {"cpus": 5, "shm-size": "1g"})
        dev = compose.assemble(self.run_config()).document["services"]["dev"]
        self.assertEqual((dev["cpus"], dev["shm_size"]), (2, "1g"))

        # The review merges them again: here, nothing changed.
        code = lifecycle.review_in_use(
            self.config(), porcelain.Options(), say=self.lines.append,
            review_with=self.decide(reviewer.APPROVE),  # type: ignore[arg-type]
        )
        self.assertEqual(code, 0, self.lines)
        self.assertEqual(self.in_use().settings_file, kept)

    def suc(self) -> str:
        suc = self.tmp / "compose-suc.json"
        suc.write_text(json.dumps(self.config().raw()), encoding="utf-8")
        return str(suc)

    def test_revert_and_keep(self) -> None:
        """--revert asks before throwing edits away, goes back, and --keep renames the copy."""
        self.pull()
        in_use = self.link().in_use  # type: ignore[union-attr]
        root = lifecycle.unlock(self.config())
        (root / "files" / "env" / "Dockerfile").write_text("FROM scratch\nRUN edited\n", encoding="utf-8")
        answers = iter([""])
        self.assertEqual(lifecycle.revert(
            self.config(), ask=lambda _: next(answers), ask_context=self.lines.append, say=self.lines.append,
        ), 1)
        self.assertIn("  env/Dockerfile", self.lines)
        self.assertIsNotNone(self.link().unlocked)  # type: ignore[union-attr]
        for bad in (self.project / "kept", self.state / "kept", self.unlocked_base / "kept"):
            with self.subTest(bad=bad), self.assertRaisesRegex(unlocked.UnlockedErr, "is inside"):
                lifecycle.revert(self.config(), keep=bad, yes=True)
        kept = self.tmp / "kept"
        self.assertEqual(lifecycle.revert(self.config(), keep=kept, yes=True, say=self.lines.append), 0)
        link = self.link()
        assert link is not None  # nosec: B101  # narrowing
        self.assertEqual((link.in_use, link.unlocked), (in_use, None))
        self.assertFalse(root.exists())
        self.assertEqual((kept / "files" / "env" / "Dockerfile").read_text(encoding="utf-8"), "FROM scratch\nRUN edited\n")

    def test_stale_unlocked_dir(self) -> None:
        """Unlock refuses while the unlocked directory holds files, unless --replace (VER-36)."""
        self.pull()
        self.root.mkdir(parents=True)
        (self.root / "left.txt").write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(unlocked.UnlockedErr, "already holds files"):
            lifecycle.unlock(self.config())
        lifecycle.unlock(self.config(), replace=True)
        backups = [p.name for p in self.unlocked_base.iterdir() if ".backup-" in p.name]
        self.assertEqual(len(backups), 1)

    def test_unlocked_dir_location(self) -> None:
        """The unlocked directory can't be in the project or the tools' own places (VER-37)."""
        self.pull()
        for inside in (self.project / "unlocked", self.state / "unlocked", self.verified / "unlocked"):
            config = self.config()
            config.raw()["resolved"]["pull"]["paths"]["unlocked-dir"] = str(inside)  # type: ignore[index]
            with self.subTest(inside=inside), self.assertRaisesRegex(unlocked.UnlockedErr, "is inside"):
                lifecycle.unlock(config)

    def test_switch(self) -> None:
        """`switch` switches by name, after the checks a run makes."""
        self.pull()
        first = self.link().in_use  # type: ignore[union-attr]
        (self.files / "env" / "Dockerfile").write_text("FROM scratch\nRUN two\n", encoding="utf-8")
        self.pull()
        self.assertEqual(lifecycle.switch(self.config(), "default.previous", generate=generator.run, path_env=self.path_env).id, first)
        self.assertEqual(self.link().in_use, first)  # type: ignore[union-attr]
        with self.assertRaisesRegex(unlocked.UnlockedErr, "no configuration 'nope'"):
            lifecycle.switch(self.config(), "nope", generate=generator.run)
        os.unlink(self.bin / "ls")
        with self.assertRaisesRegex(run_config.RunRefused, "isn't an executable"):
            lifecycle.switch(self.config(), "default", generate=generator.run, path_env=self.path_env)

    def test_review(self) -> None:
        """`review` starts from the last review's findings, and resets the timers."""
        self.pull()
        before = self.link()
        assert before is not None  # nosec: B101  # narrowing
        self.assertTrue(before.reviewed_findings)
        code = lifecycle.review_in_use(
            self.config(), porcelain.Options(), say=self.lines.append,
            review_with=self.decide(reviewer.APPROVE),  # type: ignore[arg-type]
        )
        self.assertEqual(code, 0, self.lines)
        self.assertEqual(self.seen_sessions[-1].known_findings, before.reviewed_findings)
        after = self.link()
        assert after is not None and after.last_reviewed is not None and before.last_reviewed is not None  # nosec: B101
        self.assertNotEqual(after.in_use, before.in_use)
        self.assertGreaterEqual(after.last_reviewed, before.last_reviewed)
        self.assertEqual(set(self.names()), {"default"})

    def test_init(self) -> None:
        """`init` refuses a project with files; without, it unlocks a template, and lock stores it."""
        self.assertEqual(lifecycle.init(self.config(), say=self.lines.append), 1)
        self.assertIn("already has", self.lines[-1])
        os.rename(self.files, self.tmp / "moved")
        os.symlink(self.tmp / "nowhere", self.files)
        self.assertEqual(lifecycle.init(self.config("start"), say=self.lines.append), 1)
        os.unlink(self.files)
        self.assertEqual(lifecycle.init(self.config("start"), say=self.lines.append), 0, self.lines)
        self.assertTrue((self.root / "files" / "dev-container" / "Dockerfile").is_file())
        self.assertFalse(os.path.lexists(self.files))
        link = self.link()
        assert link is not None and link.unlocked is not None  # nosec: B101  # narrowing
        self.assertEqual((link.unlocked.template, link.unlocked.from_id), ("default", None))
        # Found by its link from now on; `--revert` leaves it unconfigured.
        self.assertEqual(lifecycle.revert(self.config("link"), yes=True, say=self.lines.append), 0)
        self.assertIsNone(self.link())
        self.assertEqual(store.VerifiedStore.open(self.verified).index(), {})
        with self.assertRaisesRegex(unlocked.UnlockedErr, "no template 'nope'"):
            lifecycle.unlock(self.config("start"), template="nope")
