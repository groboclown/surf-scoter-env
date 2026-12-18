# File Access Attack Vectors

The weak points of [file access](files.md): how code in the development container could use the files it sees, or the files it leaves behind, against the host.  Contributors should treat changes to the code listed here as security-sensitive, and the red team can use each vector as a starting point.  See the [attack vector overview](attack-vectors.md) for how to read the severity and status labels.


## Attacker goals

* **Read host secrets:** keys and credentials in the home directory, environment files, the project's untracked files.
* **Run code on the host** through files the host acts on without asking: Git hooks and configuration, IDE settings, build scripts, shell start-up files.
* **Change the project** by slipping changes into the developer's real repository, and from there into the team's.


## Attack surface

| Input | Controlled by | Handled in |
| --- | --- | --- |
| Everything in the project clone, including `.git` | Code in the container | `_setup_project_clone` in [`main_run.py`](../../py/src/dist_bin/main_run.py); `rm` in [`fileutil.py`](../../py/src/dist_bin/surf_scoter_lib/fileutil.py); the VCS `runs` in [`setup.yaml`](../../dist-files/setup.yaml); `scoter kill --fetch` in [`main_kill.py`](../../py/src/dist_bin/main_kill.py); the developer's tools |
| The persistent store | Code in the container | The container tool; nothing on the host reads it |
| `container: mounts: project-clone` | The project, as pulled into your configuration | `parse_container` in [`project.rs`](../../rust/host/config/src/config/project.rs); `project_mount_problems` in [`config.rs`](../../rust/host/config/src/config.rs) |
| Object files hard-linked between the project and the clone | Code in the container | `git-vcs: runs: local-clone` in [`setup.yaml`](../../dist-files/setup.yaml) |
| Setup directory files | `scoter`, and any local account that can write them | `run_env_runner` in [`main_run.py`](../../py/src/dist_bin/main_run.py); `touch` in [`fileutil.py`](../../py/src/dist_bin/surf_scoter_lib/fileutil.py) |
| Changes brought back to the project | Code in the container, through the developer | The developer's review; for the file VCS, [`vcs_file.py`](../../py/src/dist_bin/vcs_file.py) and the `writer` in [`file_vcs/`](../../py/src/dist_bin/surf_scoter_lib/file_vcs/) |


## Summary

| ID | Vector | Severity | Status |
| --- | --- | --- | --- |
| [FILE-1](#file-1-scoter-run-runs-git-inside-the-project-clone) | `scoter run` runs Git inside the project clone | Critical | Closed |
| [FILE-2](#file-2-object-files-shared-with-the-project-repository) | Object files shared with the project repository | High | Mitigated |
| [FILE-3](#file-3-the-file-vcs-merge) | The `file` VCS merge | High | Mitigated |
| [FILE-4](#file-4-host-tools-acting-on-the-project-clone) | Host tools acting on the project clone | High | By design |
| [FILE-5](#file-5-changes-brought-back-to-the-project) | Changes brought back to the project | High | By design |
| [FILE-6](#file-6-the-project-clone-and-setup-separation) | The project clone and setup separation | High | Mitigated |
| [FILE-7](#file-7-world-writable-setup-files) | World-writable setup files | Medium | Open |
| [FILE-8](#file-8-everything-readable-in-the-container-is-exposed) | Everything readable in the container is exposed | Medium | By design |
| [FILE-9](#file-9-the-project-state-inside-the-project-directory) | The project state inside the project directory | Low | Mitigated by default |
| [FILE-10](#file-10-the-clones-path-through-container-symlinks) | The clone's path through container symlinks | High | Closed |
| [FILE-11](#file-11-kill---fetch-fetches-from-the-wrong-directory) | `kill --fetch` fetches from the wrong directory | Low | Closed |

Related vectors elsewhere: crafted mount points ([DEV-2](dev-container-attack-vectors.md#dev-2-mount-points-are-written-into-the-compose-file)), what the persistent store keeps between sessions ([DEV-16](dev-container-attack-vectors.md#dev-16-the-persistent-store-outlives-the-session)), and permission bits left on the clone's files ([DEV-4](dev-container-attack-vectors.md#dev-4-host-ids-under-rootful-docker), [DEV-7](dev-container-attack-vectors.md#dev-7-setuid-files-that-run-as-the-developer), [DEV-10](dev-container-attack-vectors.md#dev-10-loosened-permissions-on-the-clones-files)).


## Vectors

### FILE-1: `scoter run` runs Git inside the project clone

**Severity:** Critical.  **Status:** Closed.
**Where:** `_setup_project_clone` and `_point_clone_at_bundle` in [`main_run.py`](../../py/src/dist_bin/main_run.py); `refresh_bundle` and `fetch_in_container` in [`vcs_clone.py`](../../py/src/dist_bin/surf_scoter_lib/vcs_clone.py), for `scoter run` and `scoter push` ([`main_push.py`](../../py/src/dist_bin/main_push.py)); `git-vcs: runs: refresh-bundle` and `set-clone-origin` in [`setup.yaml`](../../dist-files/setup.yaml); the fetch in the distribution's [`entrypoint.sh`](../../containers/dev-env/entrypoint.sh).

When the project clone already existed, `scoter run` refreshed it by running `git fetch --all` on the host, with the clone as its working directory.  Git read the clone's `.git/config` and hooks, which an earlier container session could have rewritten.  A remote's `uploadpack` or `sshCommand` setting, or a `reference-transaction` hook, ran a program on the host.  Project verification didn't help: the clone isn't part of what's reviewed.

**Pushing into the clone isn't a fix.**  `git push` to a local path starts `git receive-pack` *in the clone*, on the host, which reads the clone's configuration and runs its hooks (`pre-receive`, `update`, `post-receive`, `post-update`, `reference-transaction`, `proc-receive`, `push-to-checkout`), wherever the clone's `core.hooksPath` says.  The pushing side can't turn that off: for the local transport, Git removes `GIT_CONFIG_PARAMETERS` before starting receive-pack, so `git -c core.hooksPath=... push` doesn't reach it (confirmed with Git 2.56: a planted `reference-transaction` hook ran).  A `--receive-pack` wrapper that sets `core.hooksPath` stops the hooks, but not the rest of the configuration: `receive.denyCurrentBranch=updateInstead` checks out files through the clone's smudge filters and `core.fsmonitor`, and `receive.autogc` runs `git gc` there.

**What replaced it.**  The host never runs Git in the clone.  Each run, `refresh-bundle` runs `git bundle create --branches --tags` in your repository (`vcs-root`), and writes `project.bundle` into the read-only setup directory.  After a fresh clone, `set-clone-origin` points its `origin` at the bundle's path in the container, editing only the new clone's configuration file with `git config --file`, before the container has ever seen it.  Git *in the container* fetches `origin`; the distribution's dev container does so as it starts, which updates the remote-tracking branches, as `git fetch --all` did.  The clone's hooks and configuration now only ever run inside the container.

**Red team:** from the container, plant hooks, `core.hooksPath`, `core.fsmonitor` and smudge filters in the clone's `.git`, then run `scoter run` (with and without `--clean-project-clone`), `scoter push`, `scoter fetch` (with and without a branch, and with the environment stopped) and `scoter kill --fetch`, and check that nothing runs on the host.  Integration test `03-run-and-kill` does this.  Look for any other command the tools run with the clone as its repository or working directory, in every VCS section.

**When changing this code:** never run a VCS command with the clone as its working directory or repository, including pushing into it.  Give the clone data (a bundle, a read-only mount) and let the VCS in the container fetch it.  Bring changes back only by reading the clone from your repository (`fetch-changes-into`, `fetch-all-changes-into`), and inspect them there (`changed-files`, `show-fetch-changes`), never in the clone.

### FILE-2: Object files shared with the project repository

**Severity:** High.  **Status:** Mitigated, for clones created after the fix.
**Where:** `git-vcs: runs: local-clone` in [`setup.yaml`](../../dist-files/setup.yaml); the clone in `_setup_project_clone` in [`main_run.py`](../../py/src/dist_bin/main_run.py).

By default, `git clone` of a local path hard-links the object files when it can, and the clone sits on the same file system as the project.  The project and the clone then share each object file's inode, owned by the developer.  With `keep-id`, the container runs as that owner, so it can make an object file writable and replace its contents.  The developer's real repository then returns the attacker's content under the original, already-reviewed hash.

This was confirmed with loose objects: after the clone's copy of a blob was rewritten, `git show` in the source repository printed the new content.  A fresh checkout, a branch switch, `git archive` or a new local clone in the project would use it, without any review.  Only `git fsck` reported the mismatch.  Pushing would likely fail, because the receiving side recomputes object hashes.  Packed objects haven't been tested.

Both clones now use `--no-local`, which makes Git copy the objects through its normal transport, so the clone shares no files with the project.  A user setup file that overrides `local-clone` without the flag brings the vector back.

**Red team:** in a new clone, look for any file whose link count is above one (`find .git -links +1`), or any other way the clone shares storage with the project.  Check user setup files and other VCS implementations for clones without the flag.

**When changing this code:** keep `--no-local`, and see the [VCS checklist](files.md#adding-a-vcs-implementation) before adding a new way to create the clone.

### FILE-3: The `file` VCS merge

**Severity:** High, for projects that use it.  **Status:** Mitigated; the developer's review of what a merge brings is the remaining control, as for FILE-5.
**Where:** [`vcs_file.py`](../../py/src/dist_bin/vcs_file.py), the handler `file-vcs: runs` in [`setup.yaml`](../../dist-files/setup.yaml) run; the library it uses, [`file_vcs/`](../../py/src/dist_bin/surf_scoter_lib/file_vcs/) (`fsdir`, `walk`, `ignore`, `ops`, `merge`, `writer`); [`main_merge.py`](../../py/src/dist_bin/main_merge.py), which runs the merge's stages.

The `file` VCS used to be three commands.  `local-clone` copied the whole project with `cp -R`, untracked and ignored files and secrets included.  `show-fetch-changes` ran `diff -R`, which follows symlinks to host files.  `merge-changes` copied the whole clone over the project with `cp -R`, with no review step, following symlinks: a symlink planted in one session, followed by a directory of the same name in the next, could make the copy write outside the project.

**What replaced it.**  The file VCS now keeps to the same rules as Git's ([files.md](files.md#adding-a-vcs-implementation)):

* **The clone gets only what you share.**  `local-clone` copies each file anew (nothing is linked), leaving out a guarded denylist (`file-vcs: value-lists: clone-exclude`: VCS directories, `.env` files, keys and credential directories), what the project's `.scoterignore` names, the tools' own state, and symlinks that lead out of the project.
* **The clone is read as data.**  `scoter fetch` copies the clone's files into a private state directory (`project-state: paths: vcs-state-dir`), never mounted, as a labelled snapshot.  It walks the clone through directory file descriptors, never following a symlink: a directory the container swaps for a symlink while it's read is refused, not followed.  Symlinks are kept as their target's text; special files, unusual names and files over the limits are skipped and listed.
* **What you review is what's merged.**  `scoter fetch --show` and the `changed-files` report read the snapshot, and so does `scoter merge`, never the live clone.  The diff is escaped for the terminal.
* **Only one stage writes the project.**  `scoter merge` runs `merge-setup` (plans each path that differs, prints the plan, and fills a private workspace), a merge tool (which only makes the workspace's `result/` right), and `merge-commit`.  The commit stage treats `result/` as untrusted: it takes only the paths the plan merges, refuses symlinks there, and writes each file by going down from the project's top one directory at a time, refusing a symlinked directory or anything but a regular file in the target's place.  A file you changed since setup is refused, and every file it replaces or deletes is kept under `replaced/`.
* **What a merge never does:** make or change a symlink; write the ignore file, a VCS directory or anything the exclusions leave out, so a merge can't change what the next clone shares; delete a file without `--delete`; carry anything but the contents and the executable bit.  The setuid, setgid and sticky bits never come back, and there's no setting to bring them: a project that needs them should give the developer a script to run after merging.

It's a two-way merge: there's no record of what the clone started from, so a file that differs is either the container's change or yours.  The printed plan, `--dry-run`, `--no-commit` and `replaced/` are there for you to tell them apart.  Everything a merge brings is still code the container wrote, as in FILE-5.

**Red team:**

* Plant a symlink to a directory outside the project in the clone, fetch and merge; then replace it with a directory of the same name holding a file, and fetch and merge again.  Nothing may be written outside the project.  Do the same with the symlink in the *project* (`sub -> /elsewhere`) and the directory in the clone.
* Plant a symlink to a host secret in the clone, and check `scoter fetch --show` shows the link's target text, never the secret.
* Swap a clone directory for a symlink while `scoter fetch` reads it.
* Check that `.env` and the other denylisted files never reach the clone, and that a merge can't change `.scoterignore` to let more in next time.
* Leave symlinks, special files and paths outside the plan in the workspace's `result/`, and check `merge-commit` writes none of them.

**When changing this code:** keep the clone read only through `fsdir`, never by path, and never follow a symlink in it.  Merge only from a fetched snapshot.  Keep `merge-commit`, through the `writer`, the only code that writes the project, and keep it checking every path against the plan and the exclusions.  Never let a merge write what decides what the clone gets (the ignore file, and anything the exclusions leave out), and never carry permission bits beyond the executable bit.  A new merge stage (a three-way setup, say) must keep the workspace's layout, and leave writing the project to the commit stage.

### FILE-4: Host tools acting on the project clone

**Severity:** High.  **Status:** By design; the developer must not use host tools there.
**Where:** the developer's tools; the guidance in [Don't run git or your IDE on the project clone from your host](../patterns-lockdown.md#dont-run-git-or-your-ide-on-the-project-clone-from-your-host).

Many tools read configuration from the directory they run in: Git (hooks, `core.fsmonitor`), IDEs (`.vscode/tasks.json`, `.idea` run configurations, recommended extensions), environment managers (`.envrc`, `.mise.toml`, `.tool-versions`), and build tools (`Makefile`, `package.json` py/src/dist_bin).  Opening or running any of them in the project clone on the host runs the container's code there.  The same goes for a pull's working directory and your unlocked copy, which hold the project's files: seeding copies tool configuration only inside container directories (where it's build input), and says to open the working directory in the IDE's restricted mode.

**Red team:** plant each kind of file in the clone and see which tools act on it when a developer browses the project's state directory on the host.

**When changing this code:** keep the clone somewhere host tools are unlikely to visit (see FILE-9).

### FILE-5: Changes brought back to the project

**Severity:** High.  **Status:** By design; the developer's review is the control, and `scoter fetch BRANCH` points out the changes below.
**Where:** the [recommended return path](files.md#bringing-changes-back); the report in [`fetch_review.py`](../../py/src/dist_bin/surf_scoter_lib/fetch_review.py), from the VCS's `changed-files` ([`vcs_git_files.py`](../../py/src/dist_bin/vcs_git_files.py) for Git) and `verification: value-lists: fetch-review-paths`.

`git fetch` from the project clone runs nothing, but what it brings is code the container wrote.  Changes that are easy to miss in review:

* build and test scripts, CI workflows, package manifests with install hooks;
* anything in `.surf-scoter.d/` (the project file, and the dev containers' `Dockerfile`, `dev-env.yaml` and build files, and its `egress` rules).  These no longer change what the next environment may do: a run uses only your configuration, and a change to the project's files reaches it only through `scoter pull-project-config`'s review, which shows every change since your last pull in full.  What's left is the review's own gaps ([VER-3](verification-attack-vectors.md#ver-3-the-review-doesnt-show-everything-it-accepts), [VER-27](verification-attack-vectors.md#ver-27-approval-cant-prove-a-person-reviewed)), and the developer committing such a change without looking;
* `.vscode/`, `.idea/` and other settings tools act on when they open a folder;
* symlinks, which point at host files once checked out on the host;
* `.gitmodules` entries pointing at attacker-controlled repositories.
* when the project is Surf Scoter itself, its own scripts, `setup.yaml`, containers and host programs, which run on the host if the tools run from that checkout (see [Working on Surf Scoter With Surf Scoter](../../CONTRIBUTING.md#working-on-surf-scoter-with-surf-scoter)).

**Red team:** get a change from each category through a realistic review.

For each branch it names, `scoter fetch` (and `scoter kill --fetch`) lists the changed files a merge would bring that fall in these categories: symlinks, submodules, executables, names with control or non-ASCII characters (shown escaped), and paths matching `fetch-review-paths` (build and CI files, package manifests, editor settings, `.surf-scoter.d`, `.gitattributes` and `.gitmodules`).  It's a pointer: a file it doesn't list can still do harm (a source file the build compiles, a test the test runner runs), and it doesn't stop a merge.  `scoter fetch` with no branch fetches every branch, and lists nothing.  The list is a [guarded setting](settings.md) against removals, so a setup that drops an entry is reported.

**When changing this code:** keep `changed-files` reading only objects, never the working tree (the fetched `.gitattributes` could name a filter or a text conversion), and keep its report showing every changed file.  Add to `fetch-review-paths` as new kinds of file that act on their own appear.

### FILE-6: The project clone and setup separation

**Severity:** High.  **Status:** Mitigated.
**Where:** `_setup_project_clone` and `run_env_runner` in [`main_run.py`](../../py/src/dist_bin/main_run.py); the mounts in [`frame.yaml`](../../dist-files/defaults/frame.yaml).

The project clone is a `git clone`, so it gets no untracked files, ignored files, hooks or local configuration from the project.  The setup directory is mounted read-only.  The gateway's allowed hosts and the bridge commands come from your configuration in the verified store, never from the project or the clone, and the dev container is built from a staged copy of that configuration.  The persistent store is a container volume, so it brings nothing from the host either.  Nothing else from the host is mounted.

**Red team:** look for anything from the host that reaches the container: project files, environment, mounts added through settings, and anything that shares storage with the project, as in FILE-2.

**When changing this code:** any new mount, any new file in the setup directory, and any change to how the clone or the persistent store is created needs this vector rechecked.

### FILE-7: World-writable setup files

**Severity:** Medium (shared computers).  **Status:** Open.
**Where:** `run_env_runner` in [`main_run.py`](../../py/src/dist_bin/main_run.py), which calls `touch(..., 0o666)`.

`scoter run` sets `authorized_keys` and the SSH host private key to mode `0666` (`MODE_SETTINGS_FILE` in `main_run.py`).  Another local account could read the host key, or add a key to `authorized_keys` before the container starts.  (The allowed domain list it used to create with mode `0666` is gone: the gateway's configuration is made from the egress rules on each run, mode `0644`, in the resources directory.)

**Red team:** as another local account, change each file between `scoter run` writing it and the container reading it, and for the allowlist, between runs.

**When changing this code:** write setup files with the narrowest mode that the container's id mapping allows, and recreate them on every run.

### FILE-8: Everything readable in the container is exposed

**Severity:** Medium.  **Status:** By design.
**Where:** the project clone, and the persistent store.

Isolation limits where data can go, not what the container can read.  Committed secrets, the full Git history, every local branch and tag (the clone's bundle holds them all, though a fresh clone only checks out one), anything the `file` VCS copied (all but what its exclusions leave out), and anything an earlier session left in the persistent store are available to the code running there.

**Red team:** search the clone, its history and the persistent store for credentials.

### FILE-9: The project state inside the project directory

**Severity:** Low.  **Status:** Mitigated by default.
**Where:** `project-state: paths` in [`setup.yaml`](../../dist-files/setup.yaml).

The project's run files used to be under the project directory (`.dev-env/`), so host tools that walk the project tree (search indexers, test runners, language servers, backup tools) could find them too.  Their default is now outside the project: `${scoter:state-dir}/projects/${scoter:project-id}`.  A setup that moves them back inside the project has the risk again; `scoter run` then adds the directories to the project's ignore file (`ignore-file`), but other tools have their own rules.

**Red team:** with the project state configured inside the project, list the host tools that descend into it from the project directory, and what each reads there.

**When changing this code:** the default `state-dir` is in your home directory, often on the same file system as the project, so the clone still needs `--no-local` (FILE-2).

### FILE-10: The clone's path through container symlinks

**Severity:** High.  **Status:** Closed.
**Where:** `_setup_project_clone` in [`main_run.py`](../../py/src/dist_bin/main_run.py); `check_real_dir` in [`vcs_clone.py`](../../py/src/dist_bin/surf_scoter_lib/vcs_clone.py); `project-state: paths` in [`setup.yaml`](../../dist-files/setup.yaml); the project clone mount in [`frame.yaml`](../../dist-files/defaults/frame.yaml).

The project file's old `container: workspace-subdir` put the clone in a sub-directory of the directory mounted in the container, beside the container's home directory, and the host joined the sub-path to it.  The container could replace a directory on that path with a symlink between sessions, so the next `scoter run` cloned into, ran Git in, or (with `--clean-workspace`) deleted a directory of the container's choosing, such as `~/bin` or `~/.ssh`.

Now the clone is the mounted directory itself (`project-state: paths: project-clone-dir`), so nothing the container can write lies on the host's path to it.  The project can only choose where the clone appears *inside* the container (`container: mounts: project-clone`); that's a container path, and the host never builds a path from it.  `scoter run` also checks that the clone directory isn't a symlink, or anything but a directory, before it clones, fetches or removes it.  The container's own files moved to the persistent store, a container volume.

**Red team:** look for any other host path built below a directory the container can write, and for a way to make `project-clone-dir` a symlink between runs.

**When changing this code:** keep every host path the tools act on free of container-writable parts.  Never join a project-supplied value to a host directory the container can write.

### FILE-11: `kill --fetch` fetches from the wrong directory

**Severity:** Low.  **Status:** Closed.
**Where:** `project_clone_dir` in the environment record written by [`main_run.py`](../../py/src/dist_bin/main_run.py); the fetch in [`main_kill.py`](../../py/src/dist_bin/main_kill.py) and [`main_fetch.py`](../../py/src/dist_bin/main_fetch.py), through `fetch_changes` in [`vcs_clone.py`](../../py/src/dist_bin/surf_scoter_lib/vcs_clone.py).

With the old `workspace-subdir`, the environment record kept the mounted directory, not the clone below it, so `scoter kill --fetch` fetched from the container's home directory, or whatever repository the container made there.  The record now keeps the clone's directory, which is the mounted directory itself, and that's what the fetch reads.

`scoter fetch` reads the same record, with the configuration the run used.  With no environment running, it reads `project-state: paths: project-clone-dir` from the configuration in use, staged into a temporary directory, and refuses a clone that's a symlink.

**Red team:** check that `scoter kill --fetch` and `scoter fetch` read from the clone `scoter run` made, and, with no environment running, from the one the configuration in use names, not one a project setting could redirect.


## Sensitive code

* [`py/src/dist_bin/main_run.py`](../../py/src/dist_bin/main_run.py): creating and refreshing the clone, the persistent store, and the setup directory.
* [`py/src/dist_bin/main_kill.py`](../../py/src/dist_bin/main_kill.py): fetching from the clone, and removing the clone and the persistent store.
* [`dist-files/setup.yaml`](../../dist-files/setup.yaml): the `git-vcs` and `file-vcs` commands, and the `project-state` locations.
* [`py/src/dist_bin/vcs_file.py`](../../py/src/dist_bin/vcs_file.py) and [`py/src/dist_bin/surf_scoter_lib/file_vcs/`](../../py/src/dist_bin/surf_scoter_lib/file_vcs/): the file VCS, which reads the clone and writes your project.
* [`py/src/dist_bin/main_merge.py`](../../py/src/dist_bin/main_merge.py): the merge's stages.
* [`py/src/dist_bin/surf_scoter_lib/fileutil.py`](../../py/src/dist_bin/surf_scoter_lib/fileutil.py): file modes, and removal.
* The `volumes` of [`dist-files/defaults/frame.yaml`](../../dist-files/defaults/frame.yaml) (and the variants beside it).
