# Unreleased

## Breaking changes

* `scoter pull` is now `scoter pull-project-config`, and `scoter push` is now `scoter write-project-config`, so the names `pull` and `push` don't read as Git commands.
* The interactive shell's `put` and `get` cmdlets are now `fs-put` and `fs-get`.  A setup file of your own that declares `put-cmdlet` or `get-cmdlet` keeps working under those names.

## Added

* `scoter fetch [BRANCH ...]` brings the dev environment's commits back from the project clone into your repository, for review: for Git, each branch as `scoter/BRANCH`, without the clone's tags, and with no Git remote.  It reads the running environment's clone, or, with none running, the one the configuration in use names.  `--show` shows what a fetched branch would bring.

## Changed

* `scoter kill --fetch BRANCH` fetches as `scoter fetch` does: into `scoter/BRANCH` rather than `FETCH_HEAD`.  It refuses a branch name that isn't plain (such as `main:main`) before it stops anything.

## Documentation

* Bringing changes back from the project clone no longer suggests adding it as a Git remote, and explains why that's unsafe.


# v0.10.0

Initial beta release of Surf Scoter.

At this point, the tool is feature complete "enough" for general testing.
