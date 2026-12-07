# Unreleased

## Breaking changes

* `scoter pull` is now `scoter pull-project-config`, and `scoter push` is now `scoter write-project-config`, so the names `pull` and `push` don't read as Git commands.
* The interactive shell's `put` and `get` cmdlets are now `fs-put` and `fs-get`.  A setup file of your own that declares `put-cmdlet` or `get-cmdlet` keeps working under those names.

## Added

* `scoter fetch [BRANCH ...]` brings the dev environment's commits back from the project clone into your repository, for review: for Git, each branch as `scoter/BRANCH`, without the clone's tags, and with no Git remote.  It reads the running environment's clone, or, with none running, the one the configuration in use names.  `--show` shows what a fetched branch would bring.
* `scoter push` gives a running dev environment your newer commits, without restarting it: your branches are bundled in your repository, and Git in the dev container fetches the bundle into the clone's `origin/*` branches.  It's never a `git push` into the clone, which would run the clone's hooks on your computer.  `--bundle-only` leaves the fetch to you.
* `scoter fetch BRANCH` and `scoter kill --fetch BRANCH` point out the changes in a fetched branch that need a closer look before you merge: symlinks, submodules, executables, unusual names, and paths in the new `verification: value-lists: fetch-review-paths` (build and CI files, package manifests, editor settings and others).  The VCS lists the changed files through a new `runs: changed-files`.
* Each VCS section can give its own instructions for these messages, in `values: fetched-hint`, `pushed-hint` and `bundled-hint`; the distribution's `git-vcs` gives Git's.
* The interactive shell has `push` and `fetch` cmdlets for these, and `git-put` and `git-fetch`, which refuse a project that doesn't use Git.

## Changed

* `scoter kill --fetch BRANCH` fetches as `scoter fetch` does: into `scoter/BRANCH` rather than `FETCH_HEAD`.  It refuses a branch name that isn't plain (such as `main:main`) before it stops anything.

## Documentation

* Bringing changes back from the project clone no longer suggests adding it as a Git remote, and explains why that's unsafe.


# v0.10.0

Initial beta release of Surf Scoter.

At this point, the tool is feature complete "enough" for general testing.
