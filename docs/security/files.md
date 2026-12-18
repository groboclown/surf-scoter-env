# File Access

The development container has to read and change your project's files; that's the point of it.  But your computer holds much more than the project, and Surf Scoter keeps the container's view of the file system small.  It treats everything the container writes as untrusted until you've reviewed it.

This document describes which files the container can see, how they get there, and how changes come back.  [File access attack vectors](files-attack-vectors.md) analyzes the risks and weak points.


## The directories

`scoter run` keeps a project's run files in a directory of their own, outside the project: by default `${scoter:state-dir}/projects/${scoter:project-id}` (such as `~/.config/surf-scoter.d/state/projects/client-3f9a0b1c2d4e`), readable only by you.  The `project-state` section of [`dist-files/setup.yaml`](../../dist-files/setup.yaml) sets the locations; [the system configuration file](../system-config-file.md) describes the project id, and the branch you can add for a clone per branch.  It has three subdirectories:

| Host directory | Contents | In the dev container | Who writes it |
| --- | --- | --- | --- |
| `project-clone` | A clone of your project, the directory itself | Read-write, at `mounts: project-clone` (default `/project`), or the project file's `container: mounts: project-clone` | The container |
| `setup` | SSH host key, `authorized_keys`, bridge command list | Read-only, at `mounts: setup` (default `/opt/surf-scoter-setup`) | `scoter` on the host |
| `resources` | Compose file (`docker-compose.json`), the universal configuration file | Not mounted | `scoter` on the host |

The dev container also gets its *persistent store*: a container volume, not a host directory, mounted read-write at `mounts: persistent-store` (default `/persistent-store`) and kept between runs (see [below](#the-persistent-store)).  The gateway container mounts its configuration (`resources/gateway-config`, made from the egress rules), read-only; the dev container doesn't get it.  Nothing else from your host is mounted.  In particular, the dev container never gets your home directory, your SSH keys, your cloud credential files, or the container runtime's socket.

Every mount is written in the compose file's long form, from values `scoter` checks: the mount points from `dev-env.yaml` and the project file must be plain container paths, so none can add a mount option or anything else to the compose file ([DEV-2](dev-container-attack-vectors.md#dev-2-mount-points-are-written-into-the-compose-file)).

### The project clone is a clone, not your project

The container works on a separate copy.  With `vcs: git`, `scoter run` makes it with `git clone` of your project directory, so the clone holds your committed history but none of your untracked files, ignored files, or your `.git` directory's hooks and local configuration.  The clone uses `--no-local`, so Git copies the objects rather than hard-linking them, and the clone shares no files with your project.  The container's changes land in the clone, and your own project directory stays untouched until you choose to bring changes back.

The clone is the `project-clone` directory itself, mounted whole.  Nothing the container can write lies on the path from your home directory to it, so the container can't redirect where `scoter` clones, fetches or deletes ([FILE-10](files-attack-vectors.md#file-10-the-clones-path-through-container-symlinks)).  `scoter run` also refuses a `project-clone` that's a symlink, or isn't a directory.

`scoter run` never runs Git in the clone, which would read its configuration and run its hooks, which the container controls ([FILE-1](files-attack-vectors.md#file-1-scoter-run-runs-git-inside-the-project-clone)).  Instead, each run bundles your repository's branches and tags into `project.bundle` in the read-only setup directory (`refresh-bundle`), unless given `--no-project-fetch`.  A fresh clone's `origin` points at that bundle's path in the container (`set-clone-origin`), and Git in the container fetches it: the distribution's dev container does as it starts, updating the `origin/*` branches but never the working tree.  `--clean-project-clone` (or `--clean-project`) removes it and starts from a fresh clone.

With no `vcs`, `scoter` creates an empty clone directory.  With `vcs: file`, for a project without version control, `scoter run` copies the project's files into the clone, each written anew, leaving out a guarded denylist (`file-vcs: value-lists: clone-exclude`: VCS directories, `.env` files, keys and credential directories), what the project's `.scoterignore` names, and symlinks that lead out of the project (see [Merging with the file VCS](#merging-with-the-file-vcs)).  Everything else in the project directory, untracked or not, goes into the container.

### Ownership

The dev container runs as the image's user (the unprivileged `ubuntu` in the base image), with every capability dropped and `no-new-privileges` set, so it can't gain root's powers, or change the ownership of the files it writes.  With Podman, the compose file's `userns_mode: keep-id` maps the container user to your host user, so the clone's files stay owned by you on the host.

### The setup directory

The setup directory carries what the container needs to start and nothing more.  Because it's read-only in the container, code there can't change its own SSH authorization or the list of bridge commands.  The gateway's allowed hosts and the bridge commands come from your configuration, kept in your verified store (see [project verification](verification.md)), so a change the container makes to its own copy of the project file has no effect until you bring that change back into your project, commit it, and pull it again.

### The persistent store

The persistent store holds the container's own files between runs: its IDE server, caches, shell history.  It's a volume in the container tool, named `scoter-PROJECT-ID-store` by default (`project-state: values: persistent-store-volume`), not a directory on your host, so:

* **Host commands can't reach it.**  The host bridge maps only paths inside the project clone to the host ([BRIDGE-6](host-bridge-attack-vectors.md#bridge-6-path-mapping-and-resolution)); a path in the persistent store has no host directory to map to, and is refused.  A host command that needs a file must be given one in the project clone.
* **Host tools don't come across it.**  It isn't on a path you, your IDE or a search indexer would browse, and no VCS command copies it back into your project.
* **It's still on your disk**, inside the container tool's storage, so it doesn't change what permission bits on its files can do there ([DEV-4](dev-container-attack-vectors.md#dev-4-host-ids-under-rootful-docker), [DEV-11](dev-container-attack-vectors.md#dev-11-subordinate-ids-under-rootless-runtimes)).

What goes in it is up to the dev container.  The distribution's `dev-env` container keeps only the home directory entries listed in `/etc/scoter/persistent-store.txt` there, and takes everything else in its home directory, and its SSH server's configuration and keys, fresh from the image on each start.  A project's own container can keep anything there ([DEV-16](dev-container-attack-vectors.md#dev-16-the-persistent-store-outlives-the-session)).

`--clean-persistent-store`, on `scoter run` or `scoter kill`, removes it.


## Bringing changes back

Everything in the project clone was writable by the container, including its `.git` directory, so Surf Scoter's recommended pattern never runs anything inside the clone on the host.  The pattern, also described in [Don't run git or your IDE on the project clone from your host](../patterns-lockdown.md#dont-run-git-or-your-ide-on-the-project-clone-from-your-host), runs Git *in your own repository* and only reads objects from the clone.  `scoter fetch [BRANCH ...]` does it for you, from the running environment's clone or, with none running, the one `scoter kill` kept; `scoter kill --fetch BRANCH` does it for one branch as the environment stops.  By hand, name the clone's path on each fetch, rather than adding it as a remote:

```sh
cd ~/src/my-project
# Every branch the container made, as scoter/BRANCH, without its tags.
git fetch --no-tags --no-recurse-submodules \
    ~/.config/surf-scoter.d/state/projects/my-project-3f9a0b1c2d4e/project-clone \
    '+refs/heads/*:refs/remotes/scoter/*'
git log -p HEAD..scoter/my-branch
```

Git runs in your repository, with your configuration and your hooks.  The clone's side is served by `git upload-pack`, which Git designs to be safe in an untrusted repository: it doesn't run the clone's hooks or the programs its configuration names.  `--no-recurse-submodules` keeps a `.gitmodules` in the fetched commits from sending your Git to other repositories.  `--no-tags` keeps the clone's tags out of your repository: Git reads `refs/tags/NAME` before `refs/heads/NAME`, so a tag the container names after one of your branches would stand in for that branch in `git log`, `git diff` and `git merge`.  Fetching carries only file contents and the executable bit, not ownership, group or other permission bits.

Only ever fetch from the clone.  **Never push into it**: a push runs the clone's hooks on your host ([FILE-1](files-attack-vectors.md#file-1-scoter-run-runs-git-inside-the-project-clone)).  To give a running environment your newer commits, `scoter push` bundles them in your repository, into the run's setup directory, and runs Git *in the dev container* to fetch the bundle (`docker: runs: exec-as` with `git-vcs: value-lists: container-fetch`); what that prints is the container's, and is cleaned of control characters before it's shown.

**Don't make the clone a Git remote** (`git remote add scoter PATH`).  A remote turns the push above into an ordinary `git push scoter`, makes an unreviewed `git pull scoter BRANCH` one command away, and fetches the clone's tags unless `remote.scoter.tagOpt` is `--no-tags`.  Naming the path on each fetch gives the same `scoter/BRANCH` refs for review, and `git push scoter` and `git pull scoter` then fail, as there's no remote by that name.

Review what arrives as untrusted code before merging.  For each branch you name, `scoter fetch BRANCH` (and `scoter kill --fetch BRANCH`) lists what merging it would change that needs a closer look: symlinks, submodules, executables, names with control or non-ASCII characters, and paths in `verification: value-lists: fetch-review-paths`.  The list is a pointer, not a check: it doesn't stop a merge, and every change still needs reading.  Pay particular attention to:

* build and test scripts, CI workflows, and package manifests with install hooks;
* `.surf-scoter.d/` and `.surf-scoter/` (they change what the *next* environment may do; see [the host bridge](host-bridge.md) and [network](network.md));
* `.vscode/`, `.idea/`, `.editorconfig`, and other files your tools act on when they open a folder;
* symlinks, which can point at files outside the project once they're on your host.

Your IDE connects to the container over SSH, rather than opening the clone's folder on the host.


## Merging with the file VCS

A project with `vcs: file` has no commits, so the file VCS copies files.  It keeps to the same rules as Git's: nothing runs in the clone, the clone is only read as data, and your project is written only after you've seen what's coming ([FILE-3](files-attack-vectors.md#file-3-the-file-vcs-merge)).

**What the clone gets.**  Every file in your project, but for:

* the denylist, `file-vcs: value-lists: clone-exclude`: VCS directories (`.git`, `.hg`, `.svn` and others), `.env` files, keys (`*.pem`, `*.key`, `id_rsa*` ...) and credential directories (`.ssh`, `.aws`, `.gnupg` ...).  Its patterns are those of `fetch-review-paths`: one without a `/` matches any part of a path, and case is ignored.  It's guarded against removals, so a setup that drops an entry is reported.  A per-project way to loosen it, in your own configuration rather than the project, is planned;
* what the project's `.scoterignore` names (`values: ignore-file`), a subset of `.gitignore`: `name` anywhere, `dir/` for a directory only, `/top` or `a/b` anchored at the top, `*`, `?`, `[...]` and `**`, case ignored.  It can only leave more out: `!` isn't supported.  It's read from your project, never the clone;
* the tools' own state, when it's inside the project;
* a symlink that's absolute, or leads out of the project.

**Bringing work back is two steps,** always:

1. `scoter fetch` (or `scoter fetch LABEL`) copies the clone's files, as data, into the file VCS's private state directory (`project-state: paths: vcs-state-dir`), as a snapshot named `clone` (or `LABEL`).  It lists what the merge would change that needs a close look, as for Git, and what it skipped (special files, unusual names, files over the limits).  `scoter fetch --show` shows the changes as a diff, escaped for the terminal.  Fetch again to pick up the container's newer work.
2. `scoter merge` (or `scoter merge LABEL`) merges that snapshot, never the live clone, in three stages:
    * **setup** compares your project with the snapshot, prints the plan (`add`, `modify`, `delete`, `kept`, `refused`, for each path that differs), and fills a private workspace: `current/` (yours), `incoming/` (the snapshot's) and `result/` (a copy of `current/` to start);
    * **a merge tool** makes `result/` what your project should become.  `two-way`, the default (`values: merge-tool`), takes every incoming change; `interactive` asks about each; `--tool none` stops for you to edit `result/` by hand;
    * **commit** writes your project from `result/`, and is the only stage that does.

    `--dry-run` prints the plan and writes nothing; `--no-commit` stops after the tool.  `scoter merge --continue` then commits what's in `result/`, and `scoter merge --abort` throws the workspace away.

**It's a two-way merge.**  There's no record of what the clone started from, so a file that differs is either the container's change or yours, and taking the incoming copy overwrites an edit you made on your host since.  Read the plan, or use `--dry-run`, `--tool interactive` or `--no-commit`.  The commit refuses a file you changed after setup, and keeps every file it replaces or deletes in the state directory's `replaced/`.

**What a merge never does:**

* make or change a symlink (a symlink in the snapshot is `refused`; make it yourself if you want it);
* write `.scoterignore`, a VCS directory, or anything the exclusions leave out, so a merge can't change what the next clone gets;
* delete a file, unless you give `--delete`;
* carry permission bits beyond the executable bit.  A replaced file keeps its own read and write bits; a new one gets your umask's.  The setuid, setgid and sticky bits, ownership and group are never carried, and there's no setting to carry them.  A project that needs them (system tools, say) should give its developers a script to run after a merge, which they can read before they run it.

**Your own merge tool.**  Add `runs: merge-tool-NAME` to the `file-vcs` section of your setup, and use it with `scoter merge --tool NAME` (or set `values: merge-tool`).  It runs with the workspace as its working directory, given `{x:workspace}`, `{x:plan}`, `{x:current}`, `{x:incoming}`, `{x:result}` and `{x:base}`, and only has to leave `result/` as it should be; for Meld's directory comparison, `merge-tool-meld: [meld, '{x:result}', '{x:incoming}']`.  Exiting with anything but 0 stops the merge, keeping the workspace.  The commit stage checks whatever it leaves.  Remember that `incoming/` holds what the container wrote: don't open it in an IDE that acts on a folder's settings ([FILE-4](files-attack-vectors.md#file-4-host-tools-acting-on-the-project-clone)).

The file VCS can't give a running clone your newer files, as `scoter push` does for Git: fetch and merge its work, then run with `--clean-project-clone` for a fresh clone.


## Adding a VCS implementation

A project's `vcs` value picks a `NAME-vcs` section of the [system configuration](../system-config-file.md), whose `runs` create the project clone, refresh it, show its changes and bring them back.  Those commands run on your host with your privileges, and most of them handle the container's files, so a new implementation is security-sensitive.  The [`git-vcs` and `file-vcs` sections](../../dist-files/setup.yaml) are the examples: `git-vcs` for a VCS that reads the clone with its own tools, `file-vcs` (with [`vcs_file.py`](../../py/src/dist_bin/vcs_file.py)) for one that has to read it as files ([FILE-3](files-attack-vectors.md#file-3-the-file-vcs-merge)).

### Creating the clone (`local-clone`)

* **Copy only committed content.**  Untracked and ignored files often hold secrets, such as `.env` files and local credentials.
* **Copy, never share.**  No hard links, symlinks or bind mounts between the project and the clone.  The container owns the clone's files, so anything shared can be changed in your project too.  Copy-on-write clones (reflinks) are fine, since a write breaks the sharing.  This is what `--no-local` does for Git ([FILE-2](files-attack-vectors.md#file-2-object-files-shared-with-the-project-repository)).
* **Leave the project's local settings behind.**  Hooks, local configuration and enabled extensions belong to your copy of the repository, not to the container's.

### Refreshing the clone (`refresh-bundle`, `set-clone-origin`)

* **Never run the VCS tool inside the clone, or push into it.**  A tool run with the clone as its working directory or repository reads the clone's configuration, hooks and extensions, which the container controls; so does the receiving side of a push ([FILE-1](files-attack-vectors.md#file-1-scoter-run-runs-git-inside-the-project-clone)).
* **Hand the clone data, and let the VCS in the container fetch it.**  `refresh-bundle` runs in your repository and writes `{x:bundle}`, which `scoter` renames into the setup directory; `set-clone-origin` runs once, on a fresh clone, from the setup directory, and may only edit the clone's configuration as a file (`git config --file`), pointing it at `{x:origin}`, the bundle's container path.  Both are optional: a VCS without them leaves the clone as it was made.
* **Clone into `{x:project-clone-dir}` itself.**  It's the directory that's mounted; `scoter` has checked it isn't a symlink.  Don't build paths below it, which the container could redirect.

### Showing and bringing back changes (`fetch-changes-into`, `fetch-all-changes-into`, `changed-files`, `show-fetch-changes`, `merge-changes`)

`scoter fetch` runs `fetch-changes-into` once for each branch named (`{x:branch}`, which `scoter` checks is a plain branch name: letters, digits, `.`, `_`, `-` and `/`), or `fetch-all-changes-into` for every branch, both with `{x:project-clone-dir}`.  After each named branch, it runs `changed-files` (`{x:root}`, `{x:branch}`), whose report (`surf-scoter-vcs-changed-files-1`) lists what merging the fetched branch would change: for each file, `added`, `modified` or `deleted`, with its kind before and after, from where the branch parted from yours.  `--show` then runs `show-fetch-changes` for each branch.  All of them run in your repository.

* **Run from the project, and read the clone as data.**  The tool must not load the clone's configuration, hooks or extensions while reading from it.  Check this for each tool: Git's `upload-pack` is designed for it, but other systems may load a repository's settings whenever they open it.  Mercurial, for example, reads a repository's `.hg/hgrc`, which can enable hooks and extensions.
* **Don't follow symlinks** out of the clone while showing or copying changes, and don't create symlinks in the project that point outside it.
* **Refuse special files:** devices, sockets and named pipes.
* **Carry only contents and the executable bit.**  Ownership, group, setuid and setgid bits, and other permissions from the clone mustn't reach the project.
* **Never overwrite the project without review.**  Bring changes into a branch, or another place you can inspect, before they become active.
* **Read only objects for `changed-files`**, as for the pull's reports below: no working tree, external diff programs or text conversion, which the fetched commits' `.gitattributes` could name.  Report every changed file, links and submodules as such, and its name as it is: `scoter` shows an unusual name escaped, and points it out.
* **Keep what comes back apart from your own names.**  Git's commands fetch into `refs/remotes/scoter/`, and leave the clone's tags behind (`--no-tags`): Git reads a tag before a branch of the same name.

`scoter merge` runs `merge-changes` (`{x:branch}`) in your repository, for a VCS that merges in one step.  A VCS that merges in stages, as the file VCS does, gives `merge-setup`, `merge-commit` and `merge-abort` (`{x:root}`, `{x:branch}`; `--delete` and `--dry-run` follow the command's own arguments) and one or more `merge-tool-NAME`.  `merge-setup` prints its plan on standard error, and on standard output a `surf-scoter-file-vcs-merge-setup-1` report naming the workspace's directories (`workspace`, `plan`, `current`, `incoming`, `result`, `base`), which the tool is given as `{x:...}` values.

* **Merge only what was fetched,** never the live clone: what you reviewed is then what's merged.
* **Write the project in one stage,** the commit, and treat what a merge tool left as untrusted: only the paths the plan merges, no symlinks, nothing through a symlinked directory, and nothing you changed since setup.
* **Never write what decides what the clone gets,** such as the ignore file, so a merge can't widen the next clone.

### Reporting committed files (`list-files`, `show-file`, `file-status`)

The pull asks these what the project's files are at a commit, and whether the files it copied are committed (see [user-owned project files](../contributors/user-owned-project-files.md#vcs-reports)).  What they print decides what the developer is told is committed.

* **Run in your repository, never the clone** ([FILE-1](files-attack-vectors.md#file-1-scoter-run-runs-git-inside-the-project-clone)).  `{x:root}` is `${scoter:vcs-root}`.
* **Never read the working tree through the VCS.**  Status and diff commands run hooks, file system monitors and content filters the repository's configuration or attributes name (Git's `core.fsmonitor`, and the clean filters `.gitattributes` names).  Read only committed objects, and work out a working file's committed-ness yourself: Git's handler hashes each copied file as a blob and compares it with `git ls-tree -z`.
* **One commit for everything.**  `list-files` resolves the ref once and reports the commit; `show-file` takes that commit id, not a ref that could move between calls.
* **Separate names with NUL** where the VCS offers it (`-z`): file names can contain newlines.  Pass paths as single arguments, as literal pathspecs.
* **Report links and submodules as such,** never their targets' contents: the pull refuses them, as it refuses links on disk.
* **Keep the output to the schema.**  `scoter` limits each command's output, checks the report, and refuses odd paths ([VER-30](../contributors/user-owned-project-files.md#ver-30-the-vcs-handlers-output)), but a handler that gets these right fails clearly rather than being refused.
* **Drop the VCS's environment variables** (`value-lists: drop-env`), which a project can set as you enter its directory.

### General

* **Give instructions for your VCS** in `values: fetched-hint`, `pushed-hint` and `bundled-hint`, which the tools add to their messages after `scoter fetch`, `scoter push`, and a push that only bundled; `{x:branch}` is the branch.  Point people at reviewing before merging, and at merging without committing where the VCS can.
* **Give `values: default-branch`** if your VCS has no branches: `scoter fetch` and `scoter merge` use it when no branch is named.
* **Set `ignore-file`,** so that, if you keep the project state inside the project, the project's own VCS ignores those directories rather than committing or scanning them.  `scoter run` adds them to it only when they're inside the project.
* **Treat `{x:...}` values as untrusted text.**  Pass them as single arguments in `runs` templates; never build shell command lines from them.
* **Recheck the [file access attack vectors](files-attack-vectors.md)** against the new implementation, and add any new risk it brings as a vector there.
