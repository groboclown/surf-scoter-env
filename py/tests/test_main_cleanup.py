#SPDX:MIT
"""Test the main_cleanup script, and the cleanup library it uses."""
import datetime
import io
import json
import os
import shutil
import subprocess  # nosec: B404  # A process to outlive, for a stale record.
import sys
import unittest
from pathlib import Path

import main_cleanup
from surf_scoter_lib import cleanup, ssh_hosts
from surf_scoter_lib.active_env import ActiveEnvironmentSet, EnvironmentDesc
from surf_scoter_lib.user_config import UserConfig
from surf_scoter_lib.verified import remove, store

from .log_capture import capture_log
from .test_main_remove import POSIX, StoreTest

PREFIX = "local-surf-scoter/"


def dead_pid() -> int:
    """The number of a process that has ended."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])  # nosec: B603  # This interpreter, as a list.
    child.wait()
    return child.pid


class ProcessAliveTest(unittest.TestCase):
    """Test telling whether a run's process is still there."""

    @unittest.skipUnless(POSIX, "process checks")
    def test_alive_and_gone(self) -> None:
        """This process is; one that ended isn't; no process can't be told."""
        self.assertIs(cleanup.process_alive(os.getpid()), True)
        self.assertIs(cleanup.process_alive(dead_pid()), False)
        self.assertIsNone(cleanup.process_alive(0))


@unittest.skipUnless(POSIX, "owner and mode checks, and process checks")
class CleanupTest(StoreTest):
    """Finding and removing what's left behind."""

    def setUp(self) -> None:
        super().setUp()
        self.state = self.tmp / "state"
        self.state.mkdir(mode=0o700)
        self.docker_log = self.tmp / "docker.log"
        self.images = ["local-surf-scoter/scoter-me-2000-a:latest", f"{PREFIX}firewall-router:latest",
                       f"{PREFIX}scoter-me-2000-z:latest", "<none>:<none>"]
        self.docker = self.tmp / "docker"
        self.docker.write_text(
            "#!/bin/sh\n"
            f"echo \"$@\" >> '{self.docker_log}'\n"
            f"[ \"$1\" = list ] && cat '{self.tmp / 'images'}'\n"
            f"[ \"$1\" = volumes ] && cat '{self.tmp / 'volumes'}'\n"
            "exit 0\n",
            encoding="utf-8",
        )
        os.chmod(self.docker, 0o700)
        (self.tmp / "images").write_text("\n".join(self.images) + "\n", encoding="utf-8")
        self.volumes = ["scoter-used-store", "scoter-unused-store", "someone-elses",
                        f"scoter-{store.environment_id(self.project)}-store"]
        (self.tmp / "volumes").write_text("\n".join(self.volumes) + "\n", encoding="utf-8")
        self.ssh = self.tmp / "ssh"
        self.ssh.mkdir(mode=0o700)
        (self.ssh / "key").write_text("", encoding="utf-8")
        (self.ssh / "config").write_text("", encoding="utf-8")
        self.ssh_mode = "ask"

    def config(self, project: Path | None = None, *, outside: bool = False) -> UserConfig:
        """The store test's, with the run's state and images."""
        suc = super().config(project, outside=outside).raw()
        assert isinstance(suc, dict)  # nosec: B101  # narrowing for the type checker
        resolved = suc["resolved"]
        assert isinstance(resolved, dict)  # nosec: B101  # narrowing for the type checker
        resolved["scoter"]["paths"] = {  # type: ignore[index]
            "state-dir": str(self.state),
            "running-envs": str(self.state / "running-env.json"),
            "running-envs-lock": str(self.state / "running-env.lock"),
        }
        resolved["scoter"]["values"]["backup-file-extension"] = ".backup"  # type: ignore[index]
        resolved["ssh"] = {
            "paths": {"key-file": str(self.ssh / "key"), "config-file": str(self.ssh / "config")},
            "values": {"host-prefix": "scoter-", "config-cleanup": self.ssh_mode},
            "runs": {
                "remove-known-host": [str(self.docker), "forget", "{x:host}"],
                "proxy-command": [str(self.docker), "exec", "%h", "{x:port}"],
            },
        }
        resolved["dev-env"] = {"values": {
            "dev-env-image-prefix": PREFIX,
            "firewall-router-image": f"{PREFIX}firewall-router",
            "network-gateway-image": f"{PREFIX}network-gateway-squid",
        }}
        exe = str(self.docker)
        resolved["docker"] = {"runs": {
            "list-images": [exe, "list", "{x:pattern}"],
            "remove-image": [exe, "rm", "{x:name}"],
            "prune-images": [exe, "prune"],
            "list-volumes": [exe, "volumes", "{x:prefix}"],
            "remove-volume": [exe, "volume-rm", "{x:name}"],
        }}
        resolved["project-state"] = {"values": {
            "persistent-store-prefix": "scoter-",
            "persistent-store-volume": "scoter-unused-store",
        }}
        return UserConfig(suc)

    def record_run(self, suffix: str, pid: int, suc: dict | None = None, **fields: str) -> EnvironmentDesc:
        """Record a run as `scoter-me-2000-SUFFIX`: a reservation, unless it's given its files."""
        values = {
            "dev_env_name": "", "firewall_router_name": "", "network_gateway_name": "",
            "project_dir": "", "resources_dir": "", "project_clone_dir": "", "setup_dir": "",
            "compose_file": "", **fields,
        }
        env = EnvironmentDesc(
            host=f"scoter-me-2000-{suffix}",
            dev_env_ssh_port="2000", dev_env_ssh_user="me",
            created_at="2026-10-21T10:00:00", suc=suc or {}, pid=pid, **values,
        )
        with ActiveEnvironmentSet.locked(self.state / "running-env.json", self.state / "running-env.lock") as envs:
            envs.environs[env.host] = env
        return env

    def hosts(self) -> list[str]:
        envs = ActiveEnvironmentSet.read(self.state / "running-env.json")
        return sorted(env.host for env in envs.environs.values())

    def run_cleanup(self, **options: object) -> tuple[int, str]:
        with capture_log() as (out, err):
            # Outside any project, as `scoter cleanup` runs.
            code = main_cleanup.run_cleanup(self.config(outside=True), **options)  # type: ignore[arg-type]
        return code, out.getvalue() + err.getvalue()

    def test_nothing(self) -> None:
        """Nothing left behind: said so."""
        self.assertEqual(self.run_cleanup(confirm=main_cleanup.Confirm.FORCE), (0, "Nothing to clean up.\n"))

    def test_stale_runs_and_state(self) -> None:
        """A record whose run is gone, and state no record uses, go; a running one's stay."""
        self.record_run("a", os.getpid())
        self.record_run("b", dead_pid())
        (self.state / "environments" / "scoter-me-2000-a").mkdir(parents=True)
        (self.state / "environments" / "scoter-me-2000-q").mkdir()
        old = self.state / "exempt-old"
        old.mkdir()
        hours_ago = (datetime.datetime.now() - datetime.timedelta(hours=2)).timestamp()
        os.utime(old, (hours_ago, hours_ago))
        (self.state / "exempt-new").mkdir()
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.DRY_RUN)
        self.assertEqual(code, 0)
        self.assertIn("scoter-me-2000-b  reserved", out)
        self.assertIn(str(self.state / "environments" / "scoter-me-2000-q"), out)
        self.assertIn(str(old), out)
        self.assertNotIn("exempt-new", out)
        self.assertIn("Nothing was removed (--dry-run).", out)
        self.assertEqual(self.hosts(), ["scoter-me-2000-a", "scoter-me-2000-b"])
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE)
        self.assertEqual(code, 0, out)
        self.assertIn("Stopped scoter-me-2000-b.", out)
        self.assertEqual(self.hosts(), ["scoter-me-2000-a"])
        self.assertEqual(os.listdir(self.state / "environments"), ["scoter-me-2000-a"])
        self.assertFalse(old.exists())
        self.assertTrue((self.state / "exempt-new").exists())

    def test_gone_project(self) -> None:
        """A project whose directory is gone: its configurations are removed; another's stay."""
        kept = self.configure("a: 1\n")
        other = self.new_project("other")
        self.configure("b: 1\n", project=other)
        shutil.rmtree(other)
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE)
        self.assertEqual(code, 0, out)
        self.assertIn(f"{other}  (1 configuration)", out)
        self.assertIn(f"Removed 1 configuration of {other}.", out)
        verified_store = store.VerifiedStore.open(self.verified)
        self.assertEqual(verified_store.index(), {str(self.project): store.environment_id(self.project)})
        self.assertEqual(self.remaining(), [kept.id])

    def test_gone_unlocked(self) -> None:
        """A gone project with an unlocked copy is kept, not an error; `Confirm.FORCE` throws the copy away."""
        other = self.new_project("other")
        theirs = self.configure("b: 1\n", project=other)
        copy = self.unlock(theirs, project=other)
        shutil.rmtree(other)
        code, out = self.run_cleanup(ask=lambda _: "y")
        self.assertEqual(code, 0, out)
        self.assertIn("Nothing to clean up.", out)
        self.assertIn("kept for their unlocked copy (give --force to throw its edits away):", out)
        self.assertIn(f"{other}  (1 configuration)", out)
        self.assertEqual(self.remaining(other), [theirs.id])
        self.assertTrue(copy.exists())
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.DRY_RUN)
        self.assertIn("kept for their unlocked copy", out)
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE)
        self.assertEqual(code, 0, out)
        self.assertIn(f"{other}  (1 configuration)  (and its unlocked copy; its edits are lost)", out)
        self.assertIn(f"Removed 1 configuration of {other}.", out)
        self.assertIn(f"Threw away the unlocked copy of {other}.", out)
        self.assertFalse(copy.exists())
        self.assertEqual(store.VerifiedStore.open(self.verified).index(), {})

    def test_owners(self) -> None:
        """Project state and persistent stores say whose they are, from markers and the index, and if it's gone."""
        root = self.state / "projects"
        self.configure("a: 1\n")
        mine = store.environment_id(self.project)
        other = self.new_project("other")
        gone_id = store.environment_id(other)
        shutil.rmtree(other)
        for name in (mine, gone_id, "bad-marker", "copied", "unknown"):
            (root / name / "project-clone").mkdir(parents=True)
        cleanup.write_project_marker(root / gone_id, str(other), gone_id)
        (root / "bad-marker" / cleanup.PROJECT_MARKER).write_text("{not json", encoding="utf-8")
        cleanup.write_project_marker(root / "copied", str(other), gone_id)
        marker = json.loads((root / gone_id / cleanup.PROJECT_MARKER).read_text(encoding="utf-8"))
        self.assertEqual(marker["project-dir"], str(other))
        (self.tmp / "volumes").write_text(
            "\n".join([*self.volumes, f"scoter-{gone_id}-store"]) + "\n", encoding="utf-8",
        )
        code, out = self.run_cleanup(
            confirm=main_cleanup.Confirm.DRY_RUN,
            extras=main_cleanup.Extras.PROJECT_STATE | main_cleanup.Extras.PERSISTENT_STORES,
        )
        self.assertEqual(code, 0, out)
        lines = out.splitlines()

        def line(start: str) -> str:
            found = [each for each in lines if each.startswith("  " + start)]
            self.assertEqual(len(found), 1, (start, out))
            return found[0]
        self.assertTrue(line(str(root / gone_id)).endswith(f"for {other}  (the directory is gone)"))
        self.assertTrue(line(str(root / mine)).endswith(f"for {self.project}"))
        for name in ("bad-marker", "copied", "unknown"):
            self.assertTrue(line(str(root / name)).endswith(" bytes)"), name)
        self.assertEqual(line(f"scoter-{gone_id}-store"), f"  scoter-{gone_id}-store  for {other}  (the directory is gone)")
        self.assertEqual(line(f"scoter-{mine}-store"), f"  scoter-{mine}-store  for {self.project}")
        self.assertEqual(line("scoter-unused-store"), "  scoter-unused-store")

    def test_marker_limits(self) -> None:
        """A marker that's too big, a symlink, or of another schema, names nothing."""
        root = self.state / "projects" / "proj-0123456789ab"
        root.mkdir(parents=True)
        marker = root / cleanup.PROJECT_MARKER
        self.assertIsNone(cleanup.read_project_marker(root))
        cleanup.write_project_marker(root, "/somewhere", root.name)
        self.assertEqual(cleanup.read_project_marker(root), "/somewhere")
        marker.write_text(json.dumps({"schema": "other", "project-dir": "/x", "project-id": root.name}), encoding="utf-8")
        self.assertIsNone(cleanup.read_project_marker(root))
        marker.write_text(" " * (cleanup.MAX_PROJECT_MARKER_BYTES + 1), encoding="utf-8")
        self.assertIsNone(cleanup.read_project_marker(root))
        elsewhere = self.tmp / "elsewhere.json"
        cleanup.write_project_marker(self.tmp, "/x", root.name)
        os.rename(self.tmp / cleanup.PROJECT_MARKER, elsewhere)
        marker.unlink()
        marker.symlink_to(elsewhere)
        self.assertIsNone(cleanup.read_project_marker(root))
        self.assertIsNone(cleanup.persistent_store_project_id("scoter-", "scoter-store"))
        self.assertIsNone(cleanup.persistent_store_project_id("scoter-", "scoter-x-cache"))
        self.assertEqual(cleanup.persistent_store_project_id("scoter-", "scoter-a-1-store"), "a-1")

    def test_main_flags(self) -> None:
        """`--all` is every extra; `--force` removes without asking, unlocked copies too."""
        parsed: dict[str, object] = {}

        def run_cleanup(config: UserConfig, **kwargs: object) -> int:
            parsed.update(kwargs)
            return 0
        original = main_cleanup.run_cleanup
        main_cleanup.run_cleanup = run_cleanup  # type: ignore[assignment]
        self.addCleanup(setattr, main_cleanup, "run_cleanup", original)
        universal = self.tmp / "suc.json"
        universal.write_text(json.dumps(self.config().raw()), encoding="utf-8")
        main_cleanup.main(["main_cleanup.py", str(universal), "cleanup", "--all", "--force"])
        self.assertEqual(parsed, {"extras": main_cleanup.Extras.ALL, "confirm": main_cleanup.Confirm.FORCE})
        main_cleanup.main(["main_cleanup.py", str(universal), "cleanup", "--images", "--dry-run"])
        self.assertEqual(parsed, {"extras": main_cleanup.Extras.IMAGES, "confirm": main_cleanup.Confirm.DRY_RUN})
        self.assertEqual(
            main_cleanup.Extras.ALL,
            main_cleanup.Extras.PROJECT_STATE | main_cleanup.Extras.PERSISTENT_STORES | main_cleanup.Extras.IMAGES,
        )

    def test_store_leftovers(self) -> None:
        """What nothing names goes: directories, what acceptances left, blobs, temporary files; the rest stays."""
        kept = self.configure("a: 1\n")
        verified_store = store.VerifiedStore.open(self.verified)
        env_id = store.environment_id(self.project)
        with verified_store.locked():
            verified_store.write_bytes(env_id, "acceptances", "old", "accepted.json", data=b"{}")
            verified_store.write_bytes(env_id, "environment.json", data=b"{}")
            verified_store.write_bytes("gone-0123456789ab", "environment.json", data=b"{}")
            verified_store.put_blob(b"nobody uses this")
        (self.verified / ".tmp-left").write_bytes(b"x")
        found = cleanup.find_store_leftovers(verified_store)
        self.assertEqual(found.environments, ["gone-0123456789ab"])
        self.assertEqual(sorted(found.legacy), [(env_id, "acceptances"), (env_id, "environment.json")])
        self.assertEqual((found.unused_blobs, found.temp_files), (1, 1))
        code, out = self.run_cleanup(ask=lambda _: "y")
        self.assertEqual(code, 0, out)
        self.assertIn("1 copied file no configuration uses", out)
        self.assertFalse(cleanup.find_store_leftovers(verified_store))
        self.assertEqual(self.remaining(), [kept.id])

    def test_retired(self) -> None:
        """A configuration removed while a run used it goes once nothing runs it (VER-40)."""
        kept = self.configure("a: 1\n", "kept")
        other = self.new_project("other")
        theirs = self.configure("b: 1\n", project=other)
        verified_store = store.VerifiedStore.open(self.verified)
        env = remove.Environment(verified_store, str(other), store.environment_id(other))
        remove.remove(env, [theirs.id], {theirs.id})
        self.assertEqual(self.remaining(other), [theirs.id])
        self.assertEqual(cleanup.remove_retired(verified_store, {theirs.id}), 0)
        self.assertEqual(cleanup.remove_retired(verified_store, ()), 1)
        self.assertEqual(self.remaining(other), [])
        # With nothing left, that project is forgotten; this one isn't touched.
        self.assertEqual(verified_store.index(), {str(self.project): store.environment_id(self.project)})
        self.assertEqual(self.remaining(), [kept.id])

    def test_asked(self) -> None:
        """Anything but yes, and without a terminal, nothing goes."""
        self.record_run("b", dead_pid())
        self.assertIn("Nothing was removed.", self.run_cleanup(ask=lambda _: "n")[1])
        stdin = sys.stdin
        sys.stdin = io.StringIO()
        try:
            out = self.run_cleanup()[1]
        finally:
            sys.stdin = stdin
        self.assertIn("give --force", out)
        self.assertEqual(self.hosts(), ["scoter-me-2000-b"])

    def test_project_state(self) -> None:
        """Only with `Extras.PROJECT_STATE`: those no running environment uses, or is starting with."""
        root = self.state / "projects"
        for name in ("unused", "used", store.environment_id(self.project)):
            (root / name / "project-clone").mkdir(parents=True)
        self.record_run("a", os.getpid(), project_clone_dir=str(root / "used" / "project-clone"))
        self.record_run("c", os.getpid(), project_dir=str(self.project))
        self.assertEqual(self.run_cleanup(confirm=main_cleanup.Confirm.FORCE)[1], "Nothing to clean up.\n")
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE, extras=main_cleanup.Extras.PROJECT_STATE)
        self.assertEqual(code, 0, out)
        self.assertIn(f"Removed {root / 'unused'}.", out)
        self.assertEqual(sorted(os.listdir(root)), sorted(["used", store.environment_id(self.project)]))

    def test_images(self) -> None:
        """Only with `Extras.IMAGES`: those no running environment uses, then the dangling layers."""
        self.record_run("a", os.getpid())
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE, extras=main_cleanup.Extras.IMAGES)
        self.assertEqual(code, 0, out)
        self.assertIn(f"Removed {PREFIX}scoter-me-2000-z:latest.", out)
        log = self.docker_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(log, [
            f"list {PREFIX}*", f"rm {PREFIX}scoter-me-2000-z:latest", "prune",
        ])

    def test_persistent_stores(self) -> None:
        """Only with `Extras.PERSISTENT_STORES`: those with the prefix no run uses, or is starting with."""
        used_suc = {"resolved": {"project-state": {"values": {"persistent-store-volume": "scoter-used-store"}}}}
        self.record_run("a", os.getpid(), suc=used_suc)
        self.record_run("c", os.getpid(), project_dir=str(self.project))
        self.assertEqual(self.run_cleanup(confirm=main_cleanup.Confirm.FORCE)[1], "Nothing to clean up.\n")
        code, out = self.run_cleanup(
            confirm=main_cleanup.Confirm.FORCE, extras=main_cleanup.Extras.PERSISTENT_STORES,
        )
        self.assertEqual(code, 0, out)
        self.assertIn("Persistent stores no running environment uses:\n  scoter-unused-store\n", out)
        self.assertIn("Removed scoter-unused-store.", out)
        log = self.docker_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(log, ["volumes scoter-", "volume-rm scoter-unused-store"])

    def ssh_config(self) -> str:
        return (self.ssh / "config").read_text(encoding="utf-8")

    def write_ssh_hosts(self) -> None:
        """A block of the user's, and the tools' blocks for a running and a stopped environment."""
        (self.ssh / "config").write_text("Host scoter-mine\n  User me\n\n", encoding="utf-8")
        for host in ("scoter-me-2000-a", "scoter-me-2000-z"):
            ssh_hosts.write_host(self.config(), host, "me", "2000")
        self.record_run("a", os.getpid())

    def test_ssh_ask(self) -> None:
        """`ask`: the stopped environment's entry is asked about on its own, even with `Confirm.FORCE`."""
        self.write_ssh_hosts()
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE, ask=lambda prompt: "n")
        self.assertEqual(code, 0, out)
        self.assertIn("SSH config entries for environments that aren't running:\n  scoter-me-2000-z\n", out)
        self.assertIn("The ssh config entries were kept.", out)
        self.assertIn("Host scoter-me-2000-z", self.ssh_config())
        asked: list[str] = []
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE, ask=lambda prompt: asked.append(prompt) or "y")
        self.assertEqual(asked, [main_cleanup.SSH_PROMPT])
        self.assertIn("Removed the ssh entries for scoter-me-2000-z.", out)
        config = self.ssh_config()
        self.assertNotIn("Host scoter-me-2000-z", config)
        self.assertIn("Host scoter-me-2000-a", config)
        self.assertIn("Host scoter-mine\n  User me\n", config)
        self.assertIn("forget scoter-me-2000-z", self.docker_log.read_text(encoding="utf-8"))

    def test_ssh_auto_and_no(self) -> None:
        """`auto`: removed with the rest; `no`: only counted."""
        self.write_ssh_hosts()
        self.ssh_mode = "no"
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE)
        self.assertIn("Your ssh config has 1 entry for environments that aren't running", out)
        self.assertIn("Host scoter-me-2000-z", self.ssh_config())
        self.ssh_mode = "auto"
        code, out = self.run_cleanup(confirm=main_cleanup.Confirm.FORCE)
        self.assertEqual(code, 0, out)
        self.assertIn("Removed the ssh entries for scoter-me-2000-z.", out)
        self.assertNotIn("Host scoter-me-2000-z", self.ssh_config())
