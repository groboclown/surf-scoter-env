
## Added

* `scoter merge [BRANCH]` merges what `scoter fetch` brought back.  For Git, it runs `git merge --no-commit --no-ff scoter/BRANCH`.  For the file VCS, it works in stages: setup (which prints the plan), a merge tool, and the commit, with `--dry-run`, `--no-commit`, `--continue`, `--abort`, `--delete` and `--tool NAME`.  Your own merge tool is a `file-vcs: runs: merge-tool-NAME`.  The interactive shell has `merge` and `git-merge` cmdlets.

## Changed

* The `file` VCS is rewritten, mitigating [FILE-3](docs/security/files-attack-vectors.md#file-3-the-file-vcs-merge).  It no longer copies the project and the clone with `cp -R`.  The clone leaves out a guarded denylist (VCS directories, `.env` files, keys) and what the project's new `.scoterignore` names.  `scoter fetch` copies the clone's files, as data and without following symlinks, into a private snapshot (`project-state: paths: vcs-state-dir`), with the review report; `scoter merge` merges that snapshot, never the live clone, never makes symlinks, and never carries the setuid, setgid or sticky bit.  A clone the old `file` VCS made can still be fetched from, but it may hold the secrets `cp -R` copied: once you've fetched and merged its work, run with `--clean-project-clone` to replace it.
