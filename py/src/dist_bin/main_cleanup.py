#SPDX:MIT
"""Remove what runs, pulls and deleted projects left behind.

A Surf Scoter sub-command.

The routine sweep, safe to run at any time: it keeps your setup, your ssh
key, and anything a running environment or a project still there uses.
To undo `scoter user-setup` instead, see `scoter user-cleanup`.

Finds what Surf Scoter left behind that nothing else removes, lists it,
and removes it once you say so: environments whose `scoter run` is gone
(stopped as `scoter kill` does), a run's state no record uses, the
configurations of projects whose directory is gone, and the verified
store's leftovers.  With `--project-state`, the project state directories
(each project's clone, settings and resources) no running environment uses;
with `--persistent-stores`, the persistent store volumes none uses; with
`--images`, the images it built that none uses; `--all` is all three.
Those are listed with the project each is for, where that's known, and
whether its directory is gone.
A project whose directory is gone, but which has an unlocked copy, keeps
its configurations unless `--force` throws the copy, and its edits, away:
`scoter lock` can't run for it.
The ssh config entries of environments that aren't running go as `ssh:
values: config-cleanup` says: with `ask`, they're asked about on their own,
even with `--force`.  See docs/cleaning-up.md.
"""
import datetime
import enum
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import main_kill
from surf_scoter_lib import (
    BAD_EXECUTION_ARGS_CODE,
    UserConfig,
    argutil,
    cleanup,
    gen_parser,
    log,
    review,
    run_config,
    ssh_hosts,
)
from surf_scoter_lib.active_env import EnvironmentDesc
from surf_scoter_lib.err import SurfScoterErr
from surf_scoter_lib.pull import unlocked
from surf_scoter_lib.verified import remove as config_remove
from surf_scoter_lib.verified import store

PROMPT = "Remove these? [y/N]: "
SSH_PROMPT = "Remove these ssh config entries? [y/N]: "


class Extras(enum.Flag):
    """What else the cleanup looks for, besides what nothing else removes."""

    NONE = 0
    # The project state directories no running environment uses (`--project-state`).
    PROJECT_STATE = enum.auto()
    # The persistent store volumes no running environment uses (`--persistent-stores`).
    PERSISTENT_STORES = enum.auto()
    # The images no running environment uses (`--images`).
    IMAGES = enum.auto()
    # All of them (`--all`).
    ALL = PROJECT_STATE | PERSISTENT_STORES | IMAGES


class Confirm(enum.Enum):
    """Whether the cleanup removes what it finds."""

    # Remove it when the user says so.
    ASK = "ask"
    # Only list it (`--dry-run`).
    DRY_RUN = "dry-run"
    # Remove it without asking (`--force`), with the unlocked copies of
    # projects whose directory is gone; the ssh entries are still asked about.
    FORCE = "force"


@dataclass
class Found:
    """What the cleanup found."""

    stale: list[EnvironmentDesc] = field(default_factory=list)
    state: list[Path] = field(default_factory=list)
    gone: list[config_remove.Environment] = field(default_factory=list)
    # Projects whose directory is gone, kept for their unlocked copy (without `--force`).
    gone_kept: list[config_remove.Environment] = field(default_factory=list)
    # The gone projects with an unlocked copy, by environment id; with
    # `discard_unlocked`, it's thrown away with their configurations.
    unlocked: set[str] = field(default_factory=set)
    discard_unlocked: bool = False
    # Whose each project state directory and persistent store is (by its
    # path or name): the project's directory, where it's known.
    owners: dict[str, str] = field(default_factory=dict)
    leftovers: cleanup.StoreLeftovers = field(default_factory=cleanup.StoreLeftovers)
    project_state: list[Path] = field(default_factory=list)
    persistent_stores: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    verified_store: store.VerifiedStore | None = None
    # The ssh config's entries for environments that aren't running, and
    # `ssh: values: config-cleanup`; with `no`, only how many there are.
    ssh: list[str] = field(default_factory=list)
    ssh_mode: str = ssh_hosts.CLEANUP_ASK
    ssh_kept: int = 0
    ssh_problem: str | None = None

    def others(self) -> bool:
        """Whether there's anything but ssh entries."""
        return bool(
            self.stale or self.state or self.gone or self.leftovers or self.project_state
            or self.persistent_stores or self.images
        )

    def __bool__(self) -> bool:
        return self.others() or bool(self.ssh)


def find(
    config: UserConfig, now: datetime.datetime, *, extras: Extras, discard_unlocked: bool = False,
) -> Found:
    """Everything there is to clean up; it's only read.

    With `discard_unlocked`, a gone project's unlocked copy goes with its
    configurations; without, that project is kept.
    """
    runs = cleanup.find_runs(config)
    found = Found(
        stale=runs.stale, state=cleanup.find_orphaned_state(config, now), discard_unlocked=discard_unlocked,
    )
    found.verified_store = config_remove.open_store(config)
    if found.verified_store is not None:
        for env in cleanup.find_gone_projects(found.verified_store):
            if cleanup.has_unlocked(env):
                found.unlocked.add(env.env_id)
                if not discard_unlocked:
                    found.gone_kept.append(env)
                    continue
            found.gone.append(env)
        found.leftovers = cleanup.find_store_leftovers(found.verified_store)
    # The stale runs go first, so what they used is free.
    if Extras.PROJECT_STATE in extras:
        found.project_state = cleanup.find_project_state(config, runs.running)
    if Extras.PERSISTENT_STORES in extras:
        found.persistent_stores = cleanup.find_persistent_stores(config, runs.running)
    if found.project_state or found.persistent_stores:
        dirs = cleanup.project_dirs(config, found.verified_store)
        for path in found.project_state:
            if path.name in dirs:
                found.owners[str(path)] = dirs[path.name]
        prefix = cleanup.persistent_store_prefix(config) if found.persistent_stores else ""
        for name in found.persistent_stores:
            project_id = cleanup.persistent_store_project_id(prefix, name)
            if project_id is not None and project_id in dirs:
                found.owners[name] = dirs[project_id]
    if Extras.IMAGES in extras:
        found.images = cleanup.find_images(config, runs.running)
    found.ssh_mode = ssh_hosts.cleanup_mode(config)
    try:
        hosts = ssh_hosts.leftover_hosts(config, [env.host for env in runs.running])
    except SurfScoterErr as err:
        found.ssh_problem = str(err)
        hosts = []
    if found.ssh_mode == ssh_hosts.CLEANUP_NO:
        found.ssh_kept = len(hosts)
    else:
        found.ssh = hosts
    return found


def show(found: Found, say: Callable[[str], None] = log.info) -> None:
    """List what was found, by kind, with `say`."""
    def section(title: str, lines: Sequence[str]) -> None:
        if lines:
            say(f"{title}:")
            for line in lines:
                say("  " + review.clean(line))

    section("Environments whose `scoter run` is gone (stopped as `scoter kill` does; their project state kept)", [
        f"{env.host}  {'running' if env.suc else 'reserved'}  {env.project_dir or '-'}  since {env.created_at}"
        for env in found.stale
    ])
    section("A run's files no environment uses", [
        f"{path}  ({cleanup.dir_size(path)} bytes)" for path in found.state
    ])
    def owner(item: str) -> str:
        project_dir = found.owners.get(item)
        if project_dir is None:
            return ""
        return f"  for {project_dir}" + ("" if os.path.isdir(project_dir) else "  (the directory is gone)")

    def configurations(env: config_remove.Environment) -> str:
        count = len(env.configs())
        return f"{env.project_dir}  ({count} configuration{'s' if count != 1 else ''})"

    section("Configurations of projects whose directory is gone", [
        configurations(env) + ("  (and its unlocked copy; its edits are lost)" if env.env_id in found.unlocked else "")
        for env in found.gone
    ])
    section(
        "Configurations of projects whose directory is gone, kept for their unlocked copy "
        "(give --force to throw its edits away)",
        [configurations(env) for env in found.gone_kept],
    )
    section(
        f"The verified store's leftovers ({found.leftovers.size} bytes)" if found.leftovers else "",
        found.leftovers.describe(),
    )
    section("Project state no running environment uses (anything in its clone not fetched back is lost)", [
        f"{path}  ({cleanup.dir_size(path)} bytes){owner(str(path))}" for path in found.project_state
    ])
    section("Persistent stores no running environment uses", [
        name + owner(name) for name in found.persistent_stores
    ])
    section("Images no running environment uses", found.images)
    section(
        "SSH config entries for environments that aren't running"
        + (" (asked about on their own)" if found.ssh_mode == ssh_hosts.CLEANUP_ASK and found.others() else ""),
        found.ssh,
    )
    if found.ssh_kept:
        say(
            f"Your ssh config has {found.ssh_kept} entr{'ies' if found.ssh_kept != 1 else 'y'} for "
            "environments that aren't running, kept as `ssh: values: config-cleanup: no` says."
        )
    if found.ssh_problem:
        say(f"Your ssh config wasn't looked at: {review.clean(found.ssh_problem)}")


def remove(config: UserConfig, found: Found, now: datetime.datetime) -> int:
    """Remove what was found, as it still is; 0 when all of it went."""
    failed = False

    def step(what: str, call: Callable[[], None]) -> None:
        nonlocal failed
        try:
            call()
        except (OSError, SurfScoterErr) as err:
            log.error(f"Couldn't remove {what}", err=err, describe=review.clean_err)
            failed = True

    for env in found.stale:
        def stop(env: EnvironmentDesc = env) -> None:
            nonlocal failed
            # Only if it's still stale: its run may have been started again meanwhile.
            # Its ssh entries are asked about with the others, below.
            if cleanup.is_stale(config, env.host) and main_kill.run_kill(
                config, host=env.host, fetch_branch=None,
                ssh=main_kill.SshEntries.KEEP,
            ) != 0:
                failed = True
        step(env.host, stop)
    step("the run's files", lambda: _say_removed(cleanup.remove_orphaned_state(config, found.state, now)))
    for gone in found.gone:
        def remove_gone(env: config_remove.Environment = gone) -> None:
            nonlocal failed
            removed = cleanup.remove_gone_project(
                env, run_config.running_config_ids(config), discard_unlocked=found.discard_unlocked,
            )
            count = len(removed.ids)
            log.info(f"Removed {count} configuration{'s' if count != 1 else ''} of {env.project_dir}.")
            if removed.unlocked_discarded:
                if unlocked.discard(config, env.env_id, env.project_dir):
                    log.info(f"Threw away the unlocked copy of {env.project_dir}.")
                else:
                    failed = True
        step(gone.project_dir, remove_gone)
    if found.verified_store is not None:
        verified_store = found.verified_store

        def retired() -> None:
            count = cleanup.remove_retired(verified_store, run_config.running_config_ids(config))
            if count:
                log.info(f"Removed {count} configuration{'s' if count != 1 else ''} removed or replaced while a run used it.")
        step("the configurations no run uses any more", retired)

        def leftovers() -> None:
            # Again after the removing, which can leave none.
            if cleanup.find_store_leftovers(verified_store):
                removed = cleanup.remove_store_leftovers(verified_store)
                for line in removed.describe():
                    log.info(f"Removed {line}.")
        step("the verified store's leftovers", leftovers)
    if found.project_state:
        step("the project state", lambda: _say_removed(cleanup.remove_project_state(config, found.project_state)))
    if found.persistent_stores:
        def stores() -> None:
            for name in cleanup.remove_persistent_stores(config, found.persistent_stores):
                log.info(f"Removed {name}.")
        step("the persistent stores", stores)
    if found.images:
        def images() -> None:
            for name in cleanup.remove_images(config, found.images):
                log.info(f"Removed {name}.")
        step("the images", images)
    if found.ssh and found.ssh_mode == ssh_hosts.CLEANUP_AUTO:
        step("the ssh config entries", lambda: _say_ssh_removed(config, found.ssh))
    return 1 if failed else 0


def _say_ssh_removed(config: UserConfig, hosts: Sequence[str]) -> None:
    for host in ssh_hosts.remove_hosts(config, hosts):
        log.info(f"Removed the ssh entries for {host}.")


def _ask(ask: Callable[[str], str] | None, prompt: str, without: str) -> bool:
    """Whether the user says yes; without a terminal to ask at (and no `ask`), no, saying `without`."""
    if ask is None:
        if not argutil.can_ask():
            log.info(without)
            return False
        ask = log.ask
    try:
        answer = ask(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    return answer in ("y", "yes")


def _say_removed(paths: Sequence[Path]) -> None:
    for path in paths:
        log.info(f"Removed {path}.")


def run_cleanup(
    config: UserConfig,
    *,
    extras: Extras = Extras.NONE,
    confirm: Confirm = Confirm.ASK,
    ask: Callable[[str], str] | None = None,
    ask_context: Callable[[str], None] = log.ask_context,
) -> int:
    """List what there is to clean up, then remove it: with `Confirm.FORCE`, or when the user says so.

    When it will ask, the list goes with `ask_context`, beside the question.
    """
    now = datetime.datetime.now(datetime.UTC)
    try:
        found = find(config, now, extras=extras, discard_unlocked=confirm == Confirm.FORCE)
    except (OSError, SurfScoterErr) as err:
        log.error("Couldn't look for what to clean up", err=err, describe=review.clean_err)
        return 1
    if not found:
        log.info("Nothing to clean up.")
        # What it didn't look at, or keeps.
        show(found)
        return 0
    removing = found.others() or (found.ssh and found.ssh_mode == ssh_hosts.CLEANUP_AUTO)
    asking = confirm != Confirm.DRY_RUN and (ask is not None or argutil.can_ask()) and (
        (confirm == Confirm.ASK and removing) or (found.ssh and found.ssh_mode == ssh_hosts.CLEANUP_ASK)
    )
    show(found, ask_context if asking else log.info)
    if confirm == Confirm.DRY_RUN:
        log.notice("Nothing was removed (--dry-run).")
        return 0
    code = 0
    if removing:
        if confirm == Confirm.FORCE or _ask(ask, PROMPT, "Nothing was removed: give --force to remove these without being asked."):
            code = remove(config, found, now)
        else:
            log.info("Nothing was removed.")
            return 0
    if found.ssh and found.ssh_mode == ssh_hosts.CLEANUP_ASK:
        # `ask` is the user's say over their ssh config: `--force` doesn't answer for them.
        if _ask(ask, SSH_PROMPT, "The ssh config entries were kept: there's no terminal to ask at."):
            try:
                _say_ssh_removed(config, found.ssh)
            except (OSError, SurfScoterErr) as err:
                log.error("Couldn't remove the ssh config entries", err=err, describe=review.clean_err)
                code = 1
        else:
            log.info("The ssh config entries were kept.")
    return code


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    config, argv, parser = gen_parser(argv, (
        "Remove what runs, pulls and deleted projects left behind.  It finds what nothing "
        "else removes, lists it, and removes it once you say so: environments whose run is "
        "gone, a run's files no environment uses, the configurations of projects whose "
        "directory is gone, configurations removed or replaced while a run used them, and "
        "the verified store's leftovers.  Safe to run at any time: your setup, your ssh key, "
        "and anything a running environment or a project still there uses are kept.  "
        "A project whose directory is gone keeps its configurations while it has an unlocked "
        "copy, unless --force throws the copy away.  "
        "`scoter user-cleanup` is the one that undoes `scoter user-setup`."
    ))
    if not config:
        return BAD_EXECUTION_ARGS_CODE
    parser.add_argument(
        "--project-state",
        action="store_true",
        dest="project_state",
        help=(
            "Also remove the project state directories (each project's clone, settings and "
            "resources) no running environment uses.  Anything in a clone not fetched back "
            "into its project is lost."
        ),
    )
    parser.add_argument(
        "--persistent-stores",
        action="store_true",
        dest="persistent_stores",
        help="Also remove the dev containers' persistent stores no running environment uses.",
    )
    parser.add_argument(
        "--images",
        action="store_true",
        help="Also remove the images Surf Scoter built that no running environment uses.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        dest="everything",
        help="All of the above: the same as --project-state --persistent-stores --images.",
    )
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument(
        "--dry-run", action="store_true", dest="dry_run", help="Only list what would be removed.",
    )
    choice.add_argument(
        "--force", action="store_true",
        help=(
            "Remove what's found without asking; and throw away the unlocked copies of projects "
            "whose directory is gone, with their edits, so their configurations go too."
        ),
    )
    args = parser.parse_args(argv)
    extras = Extras.ALL if args.everything else Extras.NONE
    if args.project_state:
        extras |= Extras.PROJECT_STATE
    if args.persistent_stores:
        extras |= Extras.PERSISTENT_STORES
    if args.images:
        extras |= Extras.IMAGES
    confirm = Confirm.ASK
    if args.dry_run:
        confirm = Confirm.DRY_RUN
    elif args.force:
        confirm = Confirm.FORCE
    return run_cleanup(config, extras=extras, confirm=confirm)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
