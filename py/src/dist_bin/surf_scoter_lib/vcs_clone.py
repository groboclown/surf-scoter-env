#SPDX:MIT
"""Moving commits between your repository and the project clone.

The project clone is the container's: everything in it, its `.git`
directory included, was writable from inside the dev container.  So nothing
here runs the VCS with the clone as its repository or working directory,
which would read the clone's configuration and run its hooks (FILE-1).

* Your commits go to the clone as a bundle (`refresh_bundle`), written by
  the VCS in your repository into the setup directory, which the container
  mounts read-only; Git in the container fetches from it.
  `fetch_in_container` has Git in a running dev container fetch it, run
  as the container's user: Git in the container is on the container's side
  already.
* The clone's commits come back by a fetch run in your repository
  (`fetch_changes`), which only reads the clone's objects.  For a branch,
  the VCS then lists what merging it would change (`runs: changed-files`),
  and the files a review tends to miss are pointed out (`fetch_review`).
"""
import os
import re
from pathlib import Path
from subprocess import SubprocessError  # nosec B404  # We know the security implications

from . import compose, defaults, fetch_review, fileutil, log, review, vcs_files
from .err import ConfigErr, SurfScoterErr
from .user_config import Capture, OnError, UserConfig

# The project's bundle: only read, by the container's user, whatever id it has.
MODE_BUNDLE_FILE = 0o644

# A branch name, as a fetch and its review take one.  It goes into a VCS
# command line, and into a refspec for Git, so it's held to what every VCS
# allows of a plain branch name: no `:`, `+`, `*`, `^`, `~`, `?`, `[`, `\`,
# space or control character, which a refspec or revision would read as
# more than a name.
BRANCH_CHARS = re.compile(r"[A-Za-z0-9._/-]+")
MAX_BRANCH_CHARS = 255

# The VCS's command, in the dev container, that fetches your commits from the
# bundle into the clone (`value-lists: container-fetch`), run there with
# `docker: runs: exec-as`.
CONTAINER_FETCH_LIST = "container-fetch"
# How long it may take: the clone's configuration is the container's, so a
# hook there could make it wait for good.
CONTAINER_FETCH_TIMEOUT_SECONDS = 300
# A container's name, or its user's, as `docker exec` takes one.
CONTAINER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def check_real_dir(path: Path) -> None:
    """Refuse `path` if it's there and isn't a real directory: a symlink, or a file."""
    if os.path.lexists(path) and (os.path.islink(path) or not path.is_dir()):
        raise ConfigErr(f"{path}: not a directory (or a symlink); remove it, and run again")


def vcs_section(config: UserConfig, expected: str | None = None) -> str | None:
    """The project's VCS section, or None when it has no VCS.

    With `expected`, a VCS name such as `git`, it's an error for the project
    to have no VCS, or another one: a command named for one VCS (`git-fetch`)
    never quietly does something else.
    """
    section = config.get_vcs_section()
    if expected is None:
        return section
    if section is None:
        raise ConfigErr(f"the project has no version control system, not {expected}")
    if section != config.get_vcs_section_for(expected):
        raise ConfigErr(f"the project's version control system is {config.project_str('vcs')}, not {expected}")
    return section


def branch_name_problem(name: str) -> str | None:
    """Why `name` can't be a branch to fetch, or None if it can be."""
    if not name:
        return "a branch name can't be empty"
    if len(name) > MAX_BRANCH_CHARS:
        return f"a branch name can't be longer than {MAX_BRANCH_CHARS} characters"
    if not BRANCH_CHARS.fullmatch(name):
        return "a branch name can only have letters, digits, `.`, `_`, `-` and `/`"
    if name.startswith("-"):
        return "a branch name can't start with `-`"
    if ".." in name:
        return "a branch name can't hold `..`"
    for part in name.split("/"):
        if not part:
            return "a branch name can't start or end with `/`, or hold `//`"
        if part.startswith(".") or part.endswith(".lock"):
            return "no part of a branch name can start with `.`, or end with `.lock`"
    if name.endswith("."):
        return "a branch name can't end with `.`"
    return None


def refresh_bundle(config: UserConfig, vcs: str, setup_dir: Path) -> bool:
    """Write the VCS's bundle of your branches into the setup directory; whether it did.

    False, quietly, when the VCS makes no bundle (no `runs: refresh-bundle`);
    False, having said why, when it couldn't make one.  It runs in your
    repository (`vcs-root`), never in the clone.  The file is written beside
    the old one and renamed over it, readable by the container's user under
    any id mapping.  The setup directory is mounted whole, so a container
    already running sees the new file.
    """
    if not config.has_run(vcs, "refresh-bundle"):
        return False
    bundle = setup_dir / defaults.PROJECT_BUNDLE_FILE_NAME
    temp = setup_dir / (defaults.PROJECT_BUNDLE_FILE_NAME + ".tmp")
    fileutil.rm(temp)
    res = config.run_command(
        vcs, "refresh-bundle", on_error=OnError.RETURN, capture=Capture.NONE,
        cwd=config.active_location("vcs-root") or config.active_location("project-dir"),
        template={"bundle": str(temp)},
    )
    if res.returncode != 0 or not temp.is_file():
        log.error(
            "Couldn't bundle your project's branches (an empty repository has none); "
            "the project's clone won't get your newer commits this run.",
        )
        fileutil.rm(temp)
        return False
    os.chmod(temp, MODE_BUNDLE_FILE)
    os.replace(temp, bundle)
    return True


# The VCS commands that fetch from the clone: one branch, or every one.
FETCH_ONE_RUN = "fetch-changes-into"
FETCH_ALL_RUN = "fetch-all-changes-into"
SHOW_RUN = "show-fetch-changes"
CHANGED_FILES_RUN = "changed-files"

# The VCS's own instructions, added to the tools' messages (`values:`):
# after a fetch, how to review and merge what came back; after a push, how
# to use your commits in the dev container; and when a push only bundled
# them, how to fetch the bundle there.  `{x:branch}` is the branch (or
# `BRANCH`).
FETCHED_HINT = "fetched-hint"
# For a VCS without branches (the file VCS): the label a fetch or merge uses
# when no branch is named, rather than every branch (`values:`).
DEFAULT_BRANCH = "default-branch"
PUSHED_HINT = "pushed-hint"
BUNDLED_HINT = "bundled-hint"
HINT_BRANCH = "{x:branch}"


def fetch_changes(
    config: UserConfig,
    *,
    project_clone_dir: str,
    project_dir: str,
    branch: str | None,
    vcs: str | None = None,
) -> bool:
    """Fetch the project clone's `branch`, or every branch, into the project; False, having said why, if it can't be.

    It runs the VCS's `fetch-changes-into` (`fetch-all-changes-into` for
    every branch) in your repository (`vcs-root`, or else the project
    directory), which only reads the clone's objects.  `vcs` is the VCS
    section, when the caller has chosen it; otherwise the project's.
    """
    if branch is not None:
        problem = branch_name_problem(branch)
        if problem:
            log.error(f"Can't fetch {branch!a}: {problem}.")
            return False
    try:
        section = vcs or config.get_vcs_section()
    except SurfScoterErr as err:
        log.error("Can't fetch", err=err)
        return False
    if section is None or not project_clone_dir or not project_dir:
        log.error("Can't fetch: the project has no version control system, or no clone.")
        return False
    if branch is None:
        try:
            branch = default_branch(config, section)
        except ConfigErr as err:
            log.error("Can't fetch", err=err)
            return False
    run = FETCH_ALL_RUN if branch is None else FETCH_ONE_RUN
    if not config.has_run(section, run):
        log.error(f"Can't fetch: `{section}` has no `runs: {run}`, so it can't fetch from the clone.")
        return False
    root = config.active_location("vcs-root") or Path(project_dir)
    log.info(f"Fetching {branch or 'every branch'} from the project clone into {root}...")
    try:
        res = config.run_command(
            section, run, cwd=Path(root), on_error=OnError.RETURN, capture=Capture.NONE,
            template={"project-clone-dir": project_clone_dir, "branch": branch or ""},
        )
    except (OSError, SubprocessError, SurfScoterErr) as err:
        log.error("Couldn't fetch", err=err)
        return False
    if res.returncode != 0:
        log.error("Couldn't fetch the project clone's changes.")
        return False
    if branch is not None:
        report_changes(config, section, Path(root), branch)
    log.info(f"Fetched.  Review them before you merge them: `scoter fetch --show {branch or 'BRANCH'}`.")
    hint = vcs_hint(config, section, FETCHED_HINT, branch)
    if hint:
        log.info(hint)
    if branch is None:
        log.info("Fetch a branch by name (`scoter fetch BRANCH`) to have its riskier changes pointed out.")
    return True


def default_branch(config: UserConfig, vcs: str) -> str | None:
    """The VCS's `values: default-branch`, which must be a plain branch name; None when it has none."""
    found = config.optional_value(vcs, DEFAULT_BRANCH)
    if not found:
        return None
    problem = branch_name_problem(found)
    if problem:
        raise ConfigErr(f"`{vcs}: values: {DEFAULT_BRANCH}` {found!a}: {problem}")
    return found


def vcs_hint(config: UserConfig, vcs: str, key: str, branch: str | None = None) -> str | None:
    """The VCS's instructions `key` (`values:`), with `{x:branch}` filled in; None when it gives none.

    `branch` must already be a plain branch name (`branch_name_problem`);
    without one, it's `BRANCH`.
    """
    hint = config.optional_value(vcs, key)
    if not hint or not hint.strip():
        return None
    return hint.strip().replace(HINT_BRANCH, branch or "BRANCH")


def report_changes(config: UserConfig, vcs: str, root: Path, branch: str) -> bool:
    """Print what merging the fetched `branch` would change that needs a close look; whether it could.

    Runs the VCS's `changed-files` in your repository (`root`).  A VCS
    without it, or one that fails, is said so: the report is a pointer, so
    the fetch stands either way (FILE-5).
    """
    if not config.has_run(vcs, CHANGED_FILES_RUN):
        log.info(f"`{vcs}` has no `runs: {CHANGED_FILES_RUN}`, so the riskier changes can't be pointed out: read them all.")
        return False
    try:
        changes = vcs_files.changed_files(config, vcs, root, branch)
    except (OSError, SurfScoterErr) as err:
        log.error(f"Couldn't list the files {branch} changes, so read them all", err=err)
        return False
    for line in fetch_review.report(changes, fetch_review.review_paths(config), branch):
        log.info(line)
    return True


def show_changes(config: UserConfig, *, project_dir: str, branch: str, vcs: str) -> bool:
    """Show what the fetched `branch` would bring, with the VCS's `show-fetch-changes`; False if it couldn't."""
    problem = branch_name_problem(branch)
    if problem:
        log.error(f"Can't show {branch!a}: {problem}.")
        return False
    if not config.has_run(vcs, SHOW_RUN):
        log.error(f"Can't show the changes: `{vcs}` has no `runs: {SHOW_RUN}`.")
        return False
    root = config.active_location("vcs-root") or Path(project_dir)
    try:
        res = config.run_command(
            vcs, SHOW_RUN, cwd=Path(root), on_error=OnError.RETURN, capture=Capture.NONE,
            template={"branch": branch},
        )
    except (OSError, SubprocessError, SurfScoterErr) as err:
        log.error("Couldn't show the changes", err=err)
        return False
    return res.returncode == 0


def fetch_in_container(config: UserConfig, vcs: str, *, container: str, user: str) -> bool | None:
    """Have the dev container's clone fetch the bundle; whether it did, or None when the VCS can't.

    Runs the VCS's `value-lists: container-fetch` in the running
    `container`, as `user`, in the clone's mount point there (`dev-container:
    mounts: project-clone`), through `docker: runs: exec-as`.  It only
    updates the clone's remote-tracking branches (`origin/*` for Git), never
    its working tree.  What it prints is the container's, so it's cleaned
    before it's shown.
    """
    command = config.value_list(vcs, CONTAINER_FETCH_LIST)
    if not command:
        return None
    mount = config.dev_container_mounts().get("project-clone")
    if mount is None or not compose.is_container_path(mount):
        log.error(f"Can't fetch in the container: its `mounts: project-clone` isn't a plain path: {mount!a}")
        return False
    for what, name in (("container", container), ("user", user)):
        if not CONTAINER_NAME.fullmatch(name):
            log.error(f"Can't fetch in the container: its {what} {name!a} isn't a plain name.")
            return False
    log.info(f"Fetching your commits into the clone in {container}...")
    try:
        res = config.run_command(
            "docker", "exec-as", on_error=OnError.RETURN, capture=Capture.BOTH,
            template={"container": container, "user": user, "dir": mount},
            extra_args=command, timeout=CONTAINER_FETCH_TIMEOUT_SECONDS,
        )
    except (OSError, SubprocessError, SurfScoterErr) as err:
        log.error("Couldn't fetch in the container", err=err)
        return False
    for stream in (res.stdout, res.stderr):
        for line in (stream or b"").decode("utf-8", "replace").splitlines():
            if line.strip():
                log.detail(f"  {review.clean(line)}")
    if res.returncode != 0:
        log.error(f"Couldn't fetch in the container (exit {res.returncode}).")
        return False
    return True
