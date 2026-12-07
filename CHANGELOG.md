# Unreleased

## Breaking changes

* `scoter pull` is now `scoter pull-project-config`, and `scoter push` is now `scoter write-project-config`, so the names `pull` and `push` don't read as Git commands.
* The interactive shell's `put` and `get` cmdlets are now `fs-put` and `fs-get`.  A setup file of your own that declares `put-cmdlet` or `get-cmdlet` keeps working under those names.

## Documentation

* Bringing changes back from the project clone no longer suggests adding it as a Git remote, and explains why that's unsafe.


# v0.10.0

Initial beta release of Surf Scoter.

At this point, the tool is feature complete "enough" for general testing.
