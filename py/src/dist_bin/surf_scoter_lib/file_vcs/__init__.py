#SPDX:MIT
"""The `file` VCS: a project without version control, cloned, fetched and merged as plain files.

The project clone is the container's, so nothing here runs in it or
follows a link out of it (FILE-1, FILE-3).  The pieces:

* `fsdir`: a directory handle that never follows a symlink, through
  directory file descriptors where the platform has them.
* `walk`: reading a tree of files (the clone, the project) as data.
* `ignore`: what the clone never gets: the guarded denylist and the
  project's ignore file.
* `manifest`: snapshots of a tree, and the private store of a fetch's files.
* `workspace`: a merge's plan and its directories.
* `writer`: the only code that writes your project.
* `difftext`: showing changes, escaped for the terminal.
"""
