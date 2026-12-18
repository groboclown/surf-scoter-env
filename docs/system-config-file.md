# Scoter System Configuration File

Scoter allows you to set specific configurations for your particular computer in the system configuration files.


## Where to find the system configuration files

The `scoter` tool reads from these two places, in order:

1. Your "user home" setup file, which it checks, in order:
    * `$SURF_SCOTER_HOME/setup.yaml` (if the `SURF_SCOTER_HOME` environment variable is set)
    * `$XDG_CONFIG_HOME/surf-scoter.setup.yaml` (defaults the `XDG_CONFIG_HOME` environment variable to `~/.config`)
    * `$XDG_CONFIG_HOME/surf-scoter.d/setup.yaml`
2. The Surf Scoter distribution directory's `setup.yaml` file.
    * This is wherever the `scoter` script figures out where it sits on your drive.
    * Or you can pass the `--distribution-dir` argument with the location in case `scoter` has trouble finding it.
    * Or if the user configuration includes the `scoter` path `distribution-dir`.  See the [format details](#format) section below for details on this.

Note that `scoter` will never read a setup file from a project.  A setup file declares which programs to run, what a project may or may not do, and changes how the containers are put together.  Because a project can come from anyone, allowing a project to declare a setup opens a gigantic security hole.  Therefore, `scoter` will error out if it finds that any of the above paths exist within a project directory.

You can use a `.yml` extension instead of `.yaml`, if you prefer a three-letter extension or less typing.  However, if you have both (say, `setup.yaml` and `setup.yml`) in a directory, `scoter` will refuse to load either and report an error.

## Format

Each top-level key is a *section*.  A section holds a mapping for each kind of value, all optional:

```yaml
docker:
    programs:
        exec: /usr/sbin/podman
    runs:
        build: ${exec} build -t {x:tag} -f {x:dockerfile} {x:dir}
    path-lists:
        compose:
            - ./.scoter/compose
            - ${scoter:user-dir}/compose
    values:
        retries: 3
ssh:
    paths:
        home: ~/.ssh
        config-file: ${ssh:home}/config
        key-file: ${home}/scoter-dev-container
git-vcs:
    value-lists:
        drop-env:
            - GIT_*
```

* `paths`: file locations (see [File Locations](#file-locations)).  These expand `~/` to your home directory.
* `programs`: executables, found on the `PATH` or absolute file name (see [Programs](#programs)).
* `runs`: command patterns (see [Defining Executables](#defining-executables)).  You can specify this as a single bit of text or as a list (one entry per argument).
* `path-lists`: lists of file locations (see [Defining Path Lists](#defining-path-lists)).
* `value-lists`: lists of plain text (see [Value Lists](#value-lists)).
* `values`: plain values (see [Plain Values](#plain-values)).
* `host-commands`: plays an important part in locking down the commands a project may run on your computer (see [Host Command Checks](#host-command-checks)).

Each key in a section has exactly one kind of value.  Setting the same key in two of the mappings (say, `paths: retries` and `values: retries`) is an error.

The distribution's file holds the defaults.  While your user file can change the values for those, you can't change that named *type*.  Using the above example, you can set the value for `docker: values: retries`, but you can't set `docker: runs: retries`.

### References

Inside the values, you can refer to any other key with the `${[section:]key}` format.  In the example above, `${ssh:home}` is the `ssh` section's `home` path, so `config-file` becomes `~/.ssh/config` (with `~` expanded to your home directory).  In the same way, the `key-file` key assumes the `${home}` reference refers to its own section, which expands into `~/.ssh/scoter-dev-container`.

The text put into the reference depends on the referenced type:

* `paths`, `programs` and `values` are text, and can be used anywhere.  A `null` value can't be used.  A reference to a program gives the absolute path to the program found (see [Programs](#programs)).
* `runs`, `path-lists` and `value-lists` are lists.  You can reference another list within a list
A reference that is a whole argument of a `runs` command, or a whole entry of a `path-lists` or `value-lists` list, puts the list's items in its place; for example, `${exec} ${common-args} build`, or a list entry `${docker:compose}`.  Anywhere else, a reference to a list is an error.
* `host-commands` checks can't be referenced at all.  Doing so causes an error.
* If you reference something that doesn't exist, that turns into an error.

There exists no way to insert an environment variables from the file other than `~/` home directory replacement.  That exists as a security precaution (you know what you're getting).

If you want to insert a `${` value exactly as-is into the text, without trying to make a reference, use `$${`; `scoter` will replace that with the text you want.  Note that a bare `$` is fine, and `$$` will remain `$$`.  Let's say you have the `ssh: paths: home` value set to `/opt/ssh`, and you want to set the value `ssh: values: help`:

* `Look in ${ssh:home} for details` -> `Look in /opt/ssh for details`
* `Look in ${home} for details` -> `Look in /opt/ssh for details`
* `Did you try setting $HOME?` -> `Did you try setting $HOME?`
* `Did you try setting $$HOME?` -> `Did you try setting $$HOME?`
* `Did you try setting $${HOME}?` -> `Did you try setting ${HOME}?`
* `Did you try setting ${HOME}?` -> error; no such value `ssh: *: HOME`, and `scoter` doesn't replace these with environment variables.

### What's With the `{x:something}`?

Separate from the [references](#references), a command can on-the-fly insert a value for an argument through a simple templating mechanism, the `{x:something}` format.

For example, the `docker: runs: build` line above contains:

```
${exec} build -t {x:tag} -f {x:dockerfile} {x:dir}
```

Here, the reference placement will turn the `${exec}` into the location of the docker executable (from `docker: programs: exec`).  But the tool also needs to provide the tag for the constructed image, the location of the Dockerfile, and the directory in which it should run.  For that, the tool replaces `{x:tag}`, `{x:dockerfile}`, and `{x:dir}` (respectively) with the corresponding value.  If the tool doesn't provide one of those, then it goes into the called program without modification.  The exception is a cmdlet's commands (see [Interactive cmdlets](#interactive-cmdlets)), where a `{x:NAME}` without a value is an error.

Why the `x:` prefix?  It seems like it won't collide with other CLI tools.

### Yaml Format Fun

YAML tags (such as `!include`) aren't supported, and the tools report them as errors.  When the files have problems, the tools report all the problems they find, rather than just the first.

Currently, the files can store at most 2 MB each.

## Sections

Surf Scoter has some sections that provide defaults that you may want to tweak:

* `project-state` - where a project's run keeps its clone of the project, and the name of its dev container's persistent store.  This allows a full separation of container files versus your computer's files, so that you *explicitly* bring over files that you've authorized.
* `dev-env` - how to run your development environment: the variant chosen for each of its containers (the firewall, the gateway and the dev container, whose variant sets its resource limits), and what a run does about the risks its compose file takes.

Surf Scoter expects some sections to exist in order to operate:

* `ssh` - basic SSH configuration details.  You may need to adjust these if you use a different SSH toolchain.
* `docker` - how to work with a container service on your computer.
* `python` - how to run Python scripts.
* [`*-vcs:`](#version-control-roots) - defines how to work with a version control system, like Git or Subversion.
* [`*-cmdlet:`](#interactive-cmdlets) - a command for `scoter interactive`, such as `listen` to forward a port into the dev container.
* `verification` - security measures for finding problems with projects or system configuration files.  Be careful when modifying this, as it will change your security profile.  Also, see [how this checks project files](#project-file-and-egress-host-checks).

Additionally, the [`scoter` section](#the-scoter-section) has very special rules around it.

### The `scoter:` section

The `scoter` section has the unique trait where the tool fills in the `paths` that say where the configuration came from, and two `values` about the project, so you can refer to them from other places.  These are the same values as the universal configuration file's `active-config-locations` (see [The Universal Configuration File](contributors/universal-configuration-file.md)):

* `project-config` - the project configuration file: `values: project-file-name` in `config-dir`.  Not set without a project.
* `config-dir` - the directory the project file and the project's container directories are read from: the project directory's `values: project-files-dir` (below), unless the program that runs the generator gives a copy of those files instead (`gen-scoter-uc --config-dir`).  A container the project names is looked for here first, without it being in `dev-containers-search`.  Not set without a project.
* `project-dir` - the project directory, where `./` locations start (see [File Locations](#file-locations)): the directory holding the project files directory.  `scoter` finds it (see [Version control roots](#version-control-roots)) and gives it to `gen-scoter-uc --project-dir`.  Not set without a project.
* `vcs-root` - the root of the repository holding the project.  The `scoter` tool finds it (see [Version control roots](#version-control-roots)) and gives it to `gen-scoter-uc --vcs-root`; it must hold the project directory.  Not set without a project, or when the project isn't in a repository.  Setup files can't be read from inside it.
* `dev-container-path` - the project's dev container directory, with its `Dockerfile` and `dev-env.yaml`.  Not set without a project configuration file.  The tool finds it using `path-lists: dev-containers-search` (see below), so that list can't refer to it.
* `project-clone-dir` - the project's clone, mounted (writable) in the launched dev container at its `mounts: project-clone` (or the project file's `container: mounts: project-clone`; see [the development container](project-configuration-file.md#the-development-container)).  The program that launches the container gives it (`gen-scoter-uc --project-clone-dir`).  Not set without that.
* `dev-container-settings-dir` - the settings directory, holding the runtime configuration files, mounted read-only in the launched dev container.  Like `project-clone-dir`, the launching program gives it (`gen-scoter-uc --dev-container-settings-dir`).
* `user-setup-file` - the user's setup file that the tool found, as described [above](#where-to-find-the-system-configuration-files).  If the tool didn't find a user setup file, this isn't set.
* `user-dir` - the directory the user's setup file was found in: `$SURF_SCOTER_HOME`, or `~/.config/surf-scoter.d`.  It isn't set when the file was found as `~/.config/surf-scoter.setup.{yaml,yml}` (that file isn't in a directory of its own), or when no user setup file was found.
* `distribution-dir` - the Surf Scoter distribution directory, as described [above](#where-to-find-the-system-configuration-files): `--distribution-dir`, or else the highest priority setup file's `distribution-dir`.  Not set without either.
* `distribution-bin-dir` - the distribution's programs: `${scoter:distribution-dir}/bin`.  A program working with the universal configuration file may change it there, and a later `gen-scoter-uc --universal` keeps the change while the distribution directory stays the same.  Not set without a distribution directory.
* `cwd` - the directory the tool was run in.
* `project-id` (a value, not a path) - the project's id: the project directory's name (lower-cased, with anything but letters, digits and `-` made `-`, at most 32 characters) and the first 12 hex digits of the SHA-256 of its canonical path, such as `client-3f9a0b1c2d4e`.  The same project directory always gets the same id; another clone gets another.  It names the project's directory in the verified store, the default project state directory (`project-state: paths: project-state-dir`), and the default persistent store (`project-state: values: persistent-store-volume`).  Not set without a project.
* `project-branch` (a value) - the branch checked out, from the project's VCS section's `runs: current-branch` (below), which `scoter` runs and gives to `gen-scoter-uc --project-branch`.  The project chooses its branch names, so it's made safe as one path part: only letters, digits, `.`, `_` and `-` are kept, each run of anything else made one `-` (`feature/x` becomes `feature-x`), `.` and `-` trimmed from the ends, and at most 64 characters.  Not set without a project, outside a repository, or when the VCS can't tell; a path that refers to it then has no value.  `--universal` carries it over while the project stays the same.

### Interactive cmdlets

`scoter interactive` (see [the interactive shell](interactive.md)) runs the commands your setup declares, each a section named `NAME-cmdlet` for the command `NAME`.  A cmdlet whose name is one of the shell's built-in commands (`help`, `exit`, `list-vars`, `ifz`, `ifn`, `list-jobs`, `kill`, `wait-env`) is skipped, as is one with a problem, and the shell says why as it starts.  The distribution's setup has these:

* `listen` forwards a port into the dev container, as a background job: `listen 9091 9090`.
* `run` runs `scoter run` as a background job, so the same session can forward ports to the environment it starts, and tear it all down at once.
* `kill-env` runs `scoter kill`.  It isn't named `kill`, which stops one of the session's jobs.
* `fs-put` and `fs-get` copy a file into, or out of, the dev container (`docker: runs: put-file` and `pull-file`).  The `fs-` keeps them apart from the commands that move commits.
* `netlog-bg` runs `scoter netlog` as a background job.
* `push` and `fetch` run `scoter push` and `scoter fetch`, with the words typed; `git-put` and `git-fetch` run them with `--vcs git` first, so they refuse a project that doesn't use Git.  None adds a `--host`, so `fetch` still works from the clone a stopped environment left.

A cmdlet runs one of two kinds of command:

* `runs: exec`: a command on this computer.  Its `{x:NAME}` values come from the arguments typed and from the built-in values below.  `value-lists: arguments` names its positional arguments, in order; `NAME=VALUE` gives any of its values by name, in any order.  For the distribution's `listen`, `listen 9091 9090` and `listen host-port=9091 container-port=9090` are the same.  To give a positional argument that has an `=`, start it with `=` (`=a=b` is `a=b`), or quote it (`'a=b'`).
* `values: sub-command`: a Surf Scoter sub-command, such as `run`, which runs with the session's universal configuration file.  It's given `runs: args` (if the cmdlet has it, with `{x:NAME}` built-in values filled in), then the words typed, as they are: `run --policy-mode warn`.

Its other settings:

* `values: mode`: `foreground` (the default), which the shell waits for, with the terminal; or `background`, a job, whose output the shell passes on with its job id (`[2] ...`).
* `values: stop-signal`: how `kill`, and the end of the session, stop it as a job: `TERM` (the default), `INT`, `HUP` or `KILL`, sent to the job and everything it started.  `scoter run` tears its environment down on `INT`.
* `values: stop-timeout-seconds`: how long a job is given to end once it's told to stop, before it's killed: 5 by default.
* `runs: kill`: a command that stops it as a job, in place of the signal, given `{x:pid}` (its process id), `{x:job-id}`, and its other values.
* `values: description`: its line in `help`'s list.  `values: help`: what `help NAME` shows.  As in any value, write `$${` for a `${` (see [References](#references)).

The built-in values can't be given as arguments.  `{x:universal}` is the session's universal configuration file.  The rest come from the running environment's record: the one `scoter interactive --host` names, or else the project's only one.  They're read when a command needs one, so a session can start before its environment does:

| Value | What it is | Set while `scoter run` builds it? |
|---|---|---|
| `{x:container-host}` | the environment's `Host` in the SSH configuration, and its dev container's name | yes |
| `{x:ssh-port}`, `{x:ssh-user}` | the dev container's sshd port and user | yes |
| `{x:project-dir}` | the project directory | yes |
| `{x:project-id}` | the project's id, `${scoter:project-id}` | no |
| `{x:container}`, `{x:firewall-container}`, `{x:gateway-container}` | the containers' names | no |
| `{x:project-clone-dir}`, `{x:resources-dir}`, `{x:compose-file}` | the run's project clone, resources directory and compose file | no |

`scoter run` records its environment in two steps.  As it starts, it reserves the environment's name and SSH port, which `scoter kill` lists as "reserved".  Then, once it has built the images, the clone and the run's files, which can take minutes, it records the whole environment and starts its containers.  Until then, a command that needs a value it doesn't have yet isn't run, and says so.  `wait-env` waits for the whole record, and then for the dev container to run.

### Version control roots

The `scoter` tool finds the repository holding your project with the setup's VCS sections (`NAME-vcs`).  A section that can find its root has a `runs: find-root` command: given `{x:start}`, it prints the root of the repository holding it, or nothing when it isn't in one.  It should find the root from the repository's files alone; running the VCS itself (such as `git rev-parse --show-toplevel`) reads the repository's configuration, which the project controls.  The distribution has two scripts for this, in its `bin` directory, each given the name of the file or directory that marks a checkout:

* `vcs_root_nearest.py MARKER START`: the nearest directory, at or above `START`, holding `MARKER`.  For `.git` (a directory, or a file in a Git worktree or submodule), `.hg` or `.svn`.
* `vcs_root_outermost.py MARKER START`: the highest directory of the unbroken run, from the nearest one up, holding `MARKER`.  For a VCS that keeps a directory in every directory of a checkout, such as CVS with its `CVS` directories.

Both stop below your home directory (so a home directory kept in a repository doesn't count) and at a file system boundary, and use no environment variables (such as `GIT_DIR`).  The `git-vcs` section runs the first with `.git`, using the `python` section's interpreter.

`scoter` runs every VCS section's `find-root` from where the search starts: the current directory, or `--project-dir`.  The nearest root wins, so a Git submodule, with its own `.git` file, is its own repository when you run the tool inside it; above it, you're in the owning repository.

The project directory is then looked for in the search's start, and each directory above it up to the repository root, never above it: a project planted above the repository isn't found.  Outside any repository, only the start is searched.  A project directory is one holding `values: project-files-dir`, with `values: project-file-name` in it.  A project whose `vcs` has a `find-root` must be in a repository of that VCS; one without (such as `file`) can be anywhere.

A VCS section can also have a `runs: current-branch`: given `{x:root}`, the repository's root, it prints the branch checked out, or nothing when it can't tell.  `scoter` gives it to the generator as `${scoter:project-branch}`.  Like `find-root`, it should read the repository's files rather than run the VCS.  The distribution's `vcs_git_branch.py ROOT` does this for Git: it reads `.git/HEAD` (following a `.git` file's `gitdir:`, for worktrees and submodules), and prints the branch, or `detached at COMMIT`.

A VCS section can also answer the pull's questions about the project's committed files.  Each runs in your repository (`{x:root}`, never the project clone), with `{x:path}` a directory or file in it, relative to the root; each `{x:...}` must be a whole argument.

* `runs: list-files`, given `{x:ref}`: prints the files under `{x:path}` at that ref, and the commit it is, as JSON (`surf-scoter-vcs-files-1`): `{"commit": ID, "files": {PATH: {"kind": "file" | "executable" | "symlink" | "submodule", "id": ID, "size": BYTES}}}`, with paths relative to `{x:path}`.
* `runs: show-file`, given `{x:commit}` (an id `list-files` gave): prints the file `{x:path}`'s contents at that commit.
* `runs: file-status`, given `{x:ref}` and `{x:files}`, a copy of `{x:path}`'s files: prints, for each file in the copy, whether it's as committed (`surf-scoter-vcs-file-status-1`): `{"commit": ID, "files": {PATH: {"status": "committed" | "modified" | "untracked" | "ignored" | "unknown", "id": ID or null}}}`.

`scoter` treats what they print as untrusted: it limits how much it reads, checks it against the schema, and refuses paths that could lead outside the directory or hold control or non-ASCII characters.  A VCS without `file-status` reports every file as `unknown`; one without `list-files` and `show-file` can only be pulled from the working tree.  The distribution's `vcs_git_files.py GIT ACTION ...` answers all three for Git, running only `rev-parse`, `ls-tree -z` and `cat-file`, which read the repository's objects, never the working tree; see [the VCS checklist](security/files.md#reporting-committed-files-list-files-show-file-file-status).

All of the paths are absolute.

`distribution-dir` is the only one of these that you can set in a setup file.  The tool needs the others to find the configuration, so changing them afterwards would be a lie.  Setting one is an error (such as `scoter.paths.user-dir: is set by the tool; remove it`).

A run doesn't always have all of these: `project-dir` isn't set without a project, for example.  Referring to one that isn't set (say, `${scoter:user-dir}` when your setup file is `~/.config/surf-scoter.setup.yaml`) isn't an error, so one setup file can serve runs with and without a project:

* A `path-lists` entry that needs it is left out, as a `./` entry is without a project.  So `compose: ['${scoter:project-dir}/compose', '${scoter:distribution-dir}/compose']` is just the distribution's directory when there's no project.
* Any other value that needs it has no value (`null`), like a value that needs a program that isn't there.  The tool using that value reports the problem, if it needs it.

A misspelled location, such as `${scoter:project-dirr}`, is still an error.

When the tool doesn't look for setup files (`gen-scoter-uc --no-setup-search`), `user-setup-file` and `user-dir` aren't set, unless they come from an earlier run's universal configuration file (`--universal`).  A `--universal` file also brings along its `project-config`, `project-dir`, `project-clone-dir`, `dev-container-settings-dir` and `distribution-dir`, unless this run gives others.

The rest of the `scoter` section is yours to set.  The tools read its `path-lists: dev-containers-search` (see [Defining Executables](#defining-executables)).


### The `pull:` section

`scoter pull-project-config` copies the project's files into your own configuration (see [user-owned project files](contributors/user-owned-project-files.md)).  Between copying and storing them, it runs `runs: reviewer`, given the universal configuration file (`{x:universal}`), the working directory's id (`{x:workdir}`) and a session file (`{x:session}`).  The session file holds the pull's options (`allow-opaque`, `known-findings`); the reviewer replaces it with its decision, `result: approve` with the `analysis` id it showed, or `result: deny`.  A reviewer builds on `scoter pull-project-config analyze` and `scoter pull-project-config changed`, and only decides whether to approve: `scoter pull-project-config approve` checks everything again.

`paths: unlocked-dir` is where `scoter unlock` puts a configuration for you to edit (`ENV-ID/files/` and `ENV-ID/host.json`).  While unlocked, every run warns; after `values: unlock-reminder-days` the warning lists the egress rules and host commands, and after `values: unlock-days` (0 for never) runs stop until `scoter lock`.

`scoter unlock` refuses an `unlocked-dir` inside the project, its repository, the project clone, the state directory or the store.  `paths: templates-dir` holds the templates `scoter init` and `scoter unlock --from-template NAME` start from (the distribution's `templates`, never one inside a project or its repository), and `values: default-template` names the one `scoter init` uses by default.

`scoter write-project-config` writes the configuration in use into the project's files directory, after showing the change as a patch; it checks each file against the patch's hash just before replacing it, never deletes, never writes the host file, and leaves committing to your VCS.

The review timers are in the `verification` section's values, in days since you last reviewed the configuration in use, each 0 to turn it off: `review-notice-first-days` and `review-notice-every-days` (a notice at the next run after each due day), `review-warn-days` (a warning on every run) and `review-expire-days` (runs stop until `scoter review`).

The distribution's reviewer, `pull_reviewer.py`, explores the analysis in the terminal, and needs a terminal for its input and output.  A reviewer of your own is trusted setup, like any other program the setup runs: it must show the project's text as plain text only, using the report's `clean` forms, never as HTML or Markdown.  `pull:runs:reviewer` is a [guarded setting](#guarded-settings).

## Value Types

### File Locations

Every `paths` value is a file location.  The tool expands a leading `~` to your home directory, and a leading `./` makes the location relative to the project directory, `${scoter:project-dir}` (without one, a `./` location stays as written).  References to it, such as `${ssh:home}`, get the expanded location.  A file location can't use `{x:...}` values.

A file location that doesn't exist isn't an error, and is kept as it is (in `path-lists` too): configurations often name files that are only needed now and then, or that a tool creates.  The tool that uses the location checks whether it exists, when that matters.

### Programs

A section's `programs` name the executables it runs.  The key's name doesn't matter: anything in `programs` is a program, and nothing in `paths` is, whatever its name.  By convention, a section's main program is called `exec`.

```yaml
ssh:
    programs:
        exec: ssh
        keygen: ~/bin/ssh-keygen
```

A program's value is expanded as a file location is (a leading `~` and `./`, and `${...}` references), and then:

* a bare name, such as `ssh`, is searched for in the `PATH`'s absolute directories.  Relative and empty entries (such as `.`) are skipped: they'd be relative to wherever the tool runs, which is likely the project;
* anything else, such as `~/bin/ssh-keygen` or `/usr/bin/ssh`, is used as is, as long as it's an executable file.

References to a program, such as `${exec}`, get the program found.  If a program can't be found, it has no value, and neither does any value that refers to it (such as a `runs` command that uses it).  The rest of the section is still usable.  Like a file location, a program can't use `{x:...}` values.

### Defining Executables

The tool makes heavy use of running other commands.  In order to remain flexible enough to work with your particular environment, it sets up executables based on the tool name and the uses for it.  In the example above, when the tool builds a container image, it will use the `docker` section's `runs: build` key.  The execution will include external values `{x:tag}`, `{x:dockerfile}`, and `{x:dir}`, and the `${exec}` comes from the `docker` section's `programs: exec`.

When a `runs` pattern is a single string, the tool splits it into arguments at the spaces *before* it replaces the `${...}` references, so a referenced value with spaces in it (such as `C:\Program Files\...`) stays a single argument.  To put spaces into an argument yourself, quote it with `'...'` or `"..."`; inside `"..."`, write `\"` for a `"` and `\\` for a `\`.  A backslash anywhere else is an ordinary character.

A `runs` pattern can also be a list, with one entry per argument.  The tool uses each entry as is, with no splitting and no quote handling, though it still replaces the `${...}` references and keeps the `{x:...}` values:

```yaml
docker:
    runs:
        build:
            - ${exec}
            - build
            - --label=built by "Surf Scoter"
            - -t
            - "{x:tag}"
```

Quote list entries that start with `{`, such as `"{x:tag}"`; otherwise YAML reads them as a mapping.

The tools use these sections:

* `docker`: the container tool.
    * `programs: exec`: the program; defaults to `docker`.
    * `runs: broker`: how `scoter-host` starts the broker inside the development container.  It defaults to `${exec} exec -i {x:container} {x:broker}`, where `{x:container}` is the container name and `{x:broker}` is the `broker-bin` from the container's `dev-env.yaml`.  It must not ask for a TTY.
    * `runs: image-logs` and `logs-follow`: a container's log, all of it (`${exec} logs {x:name}`), and, when set, following it as it grows (`${exec} logs --follow {x:name}`).  `scoter netlog` reads the network gateway's with them.  `logs-follow` isn't set, as some container tools can't follow a log (Podman on WSL2): `scoter netlog --follow` then reads the whole log again every few seconds.
    * `runs: exec-as`: runs a program in a running container as its user `{x:user}`, in its directory `{x:dir}`; the program and its arguments go after it.  It defaults to `${exec} exec -u {x:user} -w {x:dir} {x:container}`.  `scoter push` runs the VCS's `container-fetch` in the dev container's clone this way.  It's a [guarded setting](#guarded-settings).
    * `runs: exec-stdin`: runs a program in a running container with `scoter`'s input as its standard input; the program and its arguments go after it.  It defaults to `${exec} exec -i {x:container}`.  The seekrit gateway's secrets go this way, never on a command line or in a container's environment, so it must not ask for a TTY, which would echo them.
    * `runs: inspect-volume`, `create-volume`, `remove-volume` and `list-volumes`: the dev container's persistent store volume (`{x:name}`): `scoter run` creates it unless `inspect-volume` succeeds for it, `--clean-persistent-store` removes it, and `scoter cleanup --persistent-stores` lists those whose name starts with `{x:prefix}`, one a line.
* `python`: the interpreter that runs the distribution's scripts: the sub-commands (`bin/main_*.py`) and the helpers the other sections' `runs` name.
    * `programs: exec`: the interpreter, normally `python3`.  Point it at a virtual environment's interpreter, such as `${scoter:distribution-dir}/.venv/bin/python`, to give the scripts installed libraries.  It runs on your computer with your privileges, so never point it into a project.
    * `runs: script`: how the tools run one of the distribution's scripts: `${exec} -E -s`.  Every `runs` entry that starts one begins with it (`- ${python:script}`, a reference that puts its items in place), so the flags are in one place: `-E` ignores the `PYTHON*` environment variables (which a project could set when you enter its directory) and `-s` your user site-packages.
    * `runs: sub-command`: how the tool starts a sub-command script: `${script} {x:script}`.  `{x:script}` is the script, and the tool adds the universal configuration file, the sub-command name and its arguments after it.  It must start with the interpreter.
* `git-vcs`: the Git VCS (see [Version control roots](#version-control-roots)).  None of its commands run in the project clone: `refresh-bundle` (`{x:bundle}`) bundles your branches and tags, in your repository, for the clone to fetch, and `set-clone-origin` (`{x:project-clone-dir}`, `{x:origin}`) points a fresh clone's `origin` at the bundle's path in the container, as a file edit.  `scoter fetch` runs `fetch-changes-into` (`{x:project-clone-dir}`, `{x:branch}`) or, for every branch, `fetch-all-changes-into`, in your repository: each branch comes back as `scoter/BRANCH`, without the clone's tags, and no Git remote is made.  After each branch it names, `scoter fetch` runs `changed-files` (`{x:root}`, `{x:branch}`), which lists what merging the fetched branch would change, so the riskier files can be pointed out (see `verification: value-lists: fetch-review-paths`); it's a [guarded setting](#guarded-settings).  `scoter fetch --show` runs `show-fetch-changes` (`{x:branch}`).  Its `values: fetched-hint`, `pushed-hint` and `bundled-hint` are the Git instructions the tools add to their own messages, with `{x:branch}` filled in (`BRANCH` when there's no one branch): after `scoter fetch` and `scoter kill --fetch`, how to review and merge what came back; after `scoter push`, how to use your commits in the dev container; and when `scoter push` only bundled them, how to fetch the bundle there.  A VCS section without them gives only the tools' messages.  `scoter push` runs `refresh-bundle` for a running environment, then its `value-lists: container-fetch` (`git fetch origin`) in the dev container's clone, with `docker: runs: exec-as`; that runs the container's Git, not yours.  Its `value-lists: drop-env` is `GIT_*`, so the Git commands the tools run (`local-clone`, `refresh-bundle`, `set-clone-origin`, `fetch-changes-into`, `fetch-all-changes-into`, `changed-files`, `show-fetch-changes`, `merge-changes`) don't get Git's environment variables, which a project could set as you enter its directory to point Git at another repository, configuration or program.  Set what you need in your Git configuration instead (`core.sshCommand` in place of `GIT_SSH_COMMAND`).
* `file-vcs`: the file VCS, for a project without version control (`vcs: file`), run by the distribution's `vcs_file.py` (see [Merging with the file VCS](security/files.md#merging-with-the-file-vcs)).  `local-clone` copies the project's files into the clone, leaving out `value-lists: clone-exclude` (guarded against removals), what the project's ignore file names (`values: ignore-file`, `.scoterignore`), the tools' own state, and symlinks that lead out of the project.  `scoter fetch` runs `fetch-changes-into`, which copies the clone's files, as data, into `project-state: paths: vcs-state-dir` as a snapshot named `{x:branch}`, or `values: default-branch` (`clone`) when none is named; `changed-files` and `show-fetch-changes` report on it.  `scoter merge` merges a snapshot in stages: `merge-setup` plans it and fills a private workspace, a merge tool (`runs: merge-tool-NAME`, chosen by `values: merge-tool` or `--tool`; `two-way` and `interactive` are the distribution's) makes the workspace's `result/` what your project should become, and `merge-commit` writes your project from it; `merge-abort` throws a stopped merge away.  `values: max-file-bytes`, `max-total-bytes` and `max-files` limit what's read.  `value-lists: handler-options` are the options every command is given.  Its commands, `ignore-file`, `merge-tool` and `handler-options` are [guarded](#guarded-settings).
* `project-state`: where a project's run keeps its files, and its persistent store.
    * `paths: project-state-dir`: the directory holding the files.  The default is `${scoter:state-dir}/projects/${scoter:project-id}`: outside the project, so the project's own files and the container's stay apart, named by the project's id (the same for the same project directory).  For a clone per branch, use `${scoter:state-dir}/projects/${scoter:project-id}/${scoter:project-branch}`.
    * `paths: vcs-state-dir`: the file VCS's private state: what `scoter fetch` copied from the clone, merges in progress, and the files merges replaced.  Never mounted; in `project-state-dir`.
    * `paths: project-clone-dir`, `setup-dir` and `resources-dir`: the clone the container works in (mounted read-write, as the directory itself), the run's settings (mounted read-only), and its resources (not mounted), in `project-state-dir`.  Keep all three where the container can't write: `scoter run` refuses a clone directory that's a symlink.
    * `paths: secret-store`: your secret store for the project, `${scoter:user-dir}/secrets/${scoter:project-id}.toml` by default: the values of the secrets its egress rules name (`secrets:`), or a seekrit.dev token that gives them.  You write it; `scoter` only reads it, when the gateway starts, and never copies it, mounts it or records what's in it.  Only its path is in the configuration.  Keep it outside the project, its clone and `project-state-dir`, readable only by you.  Point several projects at one file to share their secrets.  It's TOML, readable only by you (`chmod 600`), and not a symlink:

      ```toml
      # The values, by name: each a command that prints it (run on your
      # computer, as you), or the value itself.
      [secrets]
      GITHUB_TOKEN = { command = ["gh", "auth", "token"] }
      OTHER_KEY = { value = "..." }
      ```

      or, in place of `[secrets]`, a seekrit.dev service token that gives the values: `seekrit-token = { command = ["pass", "show", "seekrit/my-project"] }`.  Prefer `command` to `value`, so the value stays in your password manager rather than in a plain file.  A command's program is a name found on your `PATH` (its absolute entries) or an absolute path, never in the project; its output, without its line ending, is the value.  Only the secrets the rules name are sent; a name the store doesn't have stops the run before anything is sent.
    * `values: persistent-store-volume`: the name of the container volume mounted at the dev container's `mounts: persistent-store`, kept between runs.  The default is `${persistent-store-prefix}${scoter:project-id}-store`; it must be a volume name, and differ for each project.  It's a volume, not a host directory, so host commands can't reach it.
    * `values: persistent-store-prefix`: what every persistent store's name starts with, `scoter-` by default.  `scoter cleanup --persistent-stores` only looks at volumes named with it.
* `dev-env`: the containers of a development environment, and the compose file `scoter run` assembles for them (`scoter compose show` shows it).  See [the compose file](security/settings.md#the-compose-file) for how it's put together and checked.
    * `role-variants`: a map of the variant chosen for each role: `firewall`, `gateway` and `dev` (`default`, `squid` and `default`).  Each variant is a file, `ROLE/NAME.yaml`, found on `path-lists: compose-search`: it fills in its container's service in the installation's compose frame (`${scoter:distribution-dir}/defaults/frame.yaml`), within the frame's rules, and says what features may change on top of it.  The `dev` variant sets the dev container's limits (CPUs, memory, processes, log size).  Your setup file can set one role and keep the others: `role-variants: {gateway: envoy}`.  A configuration's settings file can choose another for itself (its `roles`; see [the settings file](contributors/user-owned-project-files.md#the-settings-file)), which wins over every setup file's.  The firewall and gateway variants carry their container's own settings (its directory and image, and the gateway's `network-gateway-*` settings below), which no setup file can set too.  Guarded.
    * `path-lists: compose-search`: where variants and features (`features/NAME.yaml`) are found, the first directory that has the file winning: `${scoter:user-dir}/compose`, then the distribution's `defaults`.  A directory inside the project directory, the repository holding it or the project's clone is refused.  `scoter compose list` lists what's found; `scoter compose copy ROLE/NAME` copies one into the first directory to change, with the original beside it as `NAME.yaml.base`, and every run warns once the original has changed since (`scoter compose diff ROLE/NAME` shows how).  Guarded.
    * `values: container-engine`: `podman` (the default) or `docker`, the tool `docker: programs: exec` runs.  It picks the frame's content for that tool, such as Podman's `userns_mode: keep-id`.  Guarded.
    * `values: policy-mode`: what `scoter run` does when the assembled compose file takes a risk (a host mount, a device, an environment variable programs load code from), or the frame no longer keeps the containers apart: `warn` logs them (not shown at the `error` log level) and runs; `prompt` (the default) asks, and Enter, or no terminal to ask at, stops; `stop` refuses.  `scoter run --policy-mode MODE` overrides it once.  A finding at level 10.0 is always refused.  Guarded.
    * `value-lists: accepted-risks`: the ids of the risks (as `scoter compose check` names them, such as `devices`) every run accepts, whatever the mode.  Empty by default.  Guarded.
    * `paths: firewall-router` and `network-gateway`, and `values: firewall-router-image` and `network-gateway-image`: the firewall and gateway containers' directories and images.  The firewall and gateway variants set them.
    * `values: dev-env-image-prefix`: what the images' names start with; the dev container's image is this and the environment's name.
    * `values: start-sshd-port`: the first port tried for a container's sshd when its `dev-env.yaml` leaves it to the run.
    * `values: network-gateway-name`: the network gateway's name (`squid`; `seekrit` or `envoy` for the others): the gateway is the only way out of the development container.  A configuration's egress rules were reviewed for this gateway; it's part of the setup a pull records, so a different one asks for a new pull.
    * `values: network-gateway-config-mount`: where the gateway container reads the configuration `network-gateway-write-config` makes.
    * `values: network-gateway-reads-tls`: `'yes'` for a gateway that looks inside TLS (seekrit), which is given the run's CA, key and all, at `/user-space/ca`; `'no'` (Squid, and Envoy, which gets a certificate for each host it reads in place of the key) gives it an empty directory there, so it never holds the key.  The gateway runs as its own user, so a key it reads is readable by others (mode 644, in a 755 directory): `scoter run` then needs a directory above it that only you can use, as the project state directory is by default.  The dev container always trusts the run's CA, through `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `GIT_SSL_CAINFO` (a bundle of the system's CAs and the run's) and `NODE_EXTRA_CA_CERTS`, in its environment and in each ssh session.
    * `value-lists: network-gateway-ports`: the TCP ports the gateway's firewall lets out (`'443'`), as text.  An egress rule on any other port is refused.  It must match the firewall (`containers/firewall-router/egress.nft`): adding a port here doesn't open it.  None, or not set, means no port, and every rule is refused.
    * `value-lists: network-gateway-tls-ports`: of those, the ports where a gateway that looks inside TLS may do so, and so where `https` rules, and the secrets they carry, are allowed (`'443'`).  The Squid gateway doesn't look inside TLS, so it doesn't use it.
    * Choosing the gateway: the distribution has three, Squid (the default, `role-variants: {gateway: squid}`), seekrit-proxy (`seekrit`) and Envoy (`envoy`).  A gateway is these settings together, which its variant carries: `paths: network-gateway`, `values: network-gateway-image`, `network-gateway-name`, `network-gateway-config-mount` and `network-gateway-reads-tls`, and `runs: network-gateway-write-config` and `network-gateway-post-start`.
    * `runs: network-gateway-mk-ca`: makes a new certificate authority for each run, given where to write its certificate (`{x:ca-cert}`) and its private key (`{x:ca-key}`, PKCS#8): a gateway that looks inside TLS signs its certificates with it, and the dev container trusts it.  `scoter run` makes it whatever the gateway, in the run's resources directory (key readable only by you), and removes it when the run ends (as do `scoter kill` and `scoter cleanup`).  The default uses `programs: openssl` for an EC P-256 key and a 30-day certificate.
    * `runs: network-gateway-write-config`: given the universal configuration file (`{x:universal}`), where to write (`{x:output}`), and the run's CA (`{x:ca-cert}`, `{x:ca-key}`), writes the gateway's configuration from the egress rules, and prints JSON saying what it enforces and what it refuses (each with its reason).  It exits with 1, writing nothing, when it refuses any rule: `scoter run` then shows the refusals and doesn't start.  The distribution runs its `bin/gateway_squid.py`; the seekrit gateway's is `bin/gateway_seekrit.py`, which writes seekrit-proxy's configuration: `tls` rules passed through untouched, `https` and `http` rules read, with their methods and (for `https`) secrets, and every other host refused.  It refuses wildcard hosts, which seekrit-proxy can't match, and one host with rules it can't tell apart (`tls` with `https`, `https` with `http`, or reading rules on two ports).  The Envoy gateway's is `bin/gateway_envoy.py`, which writes Envoy's configuration (JSON): a route for each `tls` rule, matching its whole `host:port` (a wildcard as a pattern), passed through; for each `https` rule's host, a certificate from `runs: network-gateway-mk-leaf`, and requests read, for that host only, with the rules' methods, and its rules' secrets filled into header values by the image's secrets filter, with an inject listener for them; every other request refused.  It refuses `http`, `https` wildcards, and a host and port that one rule reads and another passes through.  The certificates' keys are in its configuration, so it needs the resources directory inside one only you can use.
    * `runs: network-gateway-mk-leaf`: for a gateway that reads TLS without the CA's key (Envoy), makes a certificate for one host, signed by the run's CA (`{x:ca-cert}`, `{x:ca-key}`), with its key, to `{x:leaf-cert}` and `{x:leaf-key}`; `{x:subject}` is `/CN=HOST` and `{x:san}` is `subjectAltName=DNS:HOST`.  The default uses `programs: openssl` (3.0 or later) for an EC P-256 key and a 30-day server certificate.
    * `runs: network-gateway-post-start`: when set, runs once the gateway has started, given the universal configuration file (`{x:universal}`) and the gateway's container (`{x:gateway-container}`), for a gateway that needs something once it's running.  When it fails, the environment stops.  Squid needs nothing, so it isn't set.  The seekrit gateway's is `bin/gateway_postrun_seekrit.py`: it reads the secret names the egress rules give and their values from your secret store (`project-state: paths: secret-store`), and sends them over `docker: runs: exec-stdin` into the gateway's memory, which takes one delivery.  The gateway holds them only in memory, so after it restarts, `scoter gateway-post-start` gives them again; until then, a request with a placeholder gets `503`.  It waits for the gateway's container to run, and to take commands, up to `values: network-gateway-start-seconds`; a gateway that's been running a minute without its socket already has its secrets, so it stops then, rather than waiting on.  The Envoy gateway's is `bin/gateway_postrun_envoy.py`, which does the same with the gateway's `envoy-inject`, but takes only values (`[secrets]`), not a seekrit.dev token; its socket stays after the delivery, and refuses a second one.  When the rules name no secrets, it does nothing.
    * `values: network-gateway-start-seconds`: how long `network-gateway-post-start` waits for the gateway after `compose up`, 300 by default.  A container can take minutes to start, and then to take commands, more so the first time, or on a slow machine.
* `verification`: what the checks on a configuration look for (at `scoter pull-project-config`, `lock`, `review`, and every `scoter run`), and where your configurations are kept (see [The verified store](#the-verified-store)).
    * `host-commands`: every [host command check](#host-command-checks): shells, interpreters, programs that run other programs, options and environment variables that run code, version manager shims, and the `docker` command (mapped to the `docker` section's program).  Keeping them in one section means none is missed by being somewhere else.
    * `paths: store`: where your configurations are kept.  They decide what each project may do, so it must be an absolute path, outside the project directory, the project files directory, the project's clone and the repository holding the project; otherwise the tools stop with an error.  The default is `~/.config/surf-scoter.d/verified`, whether or not a user setup file is found there.
    * `project-files`: checks on the files in a project's container directories, as [project file and egress host checks](#project-file-and-egress-host-checks).  The distribution's `secret-files` warns about names that look like secrets, such as `.env`, `*.pem` or `.aws/`, as everything in a container directory goes into the image.
    * `egress-hosts`: checks on the hosts a project's egress rules reach, the same way.  The distribution's warn about hosts anyone can upload to (`code-hosts`, `paste-sites`, `object-storage`, `user-content`, `webhooks`, `file-sharing`): a rule that reaches one lets the container send data out, whatever the other rules say.
    * `path-lists: public-suffix-lists`: [Public Suffix List](https://publicsuffix.org/) files: a project's egress rule can't allow every subdomain (`*.DOMAIN`) of a public suffix, where anyone can have a name.  None by default.  To use the published list, download it (`curl -o ~/.config/surf-scoter.d/public_suffix_list.dat https://publicsuffix.org/list/public_suffix_list.dat`), name the file here, and refresh it now and then.  Its plain, wildcard (`*.ck`) and exception (`!www.ck`) rules are all used, its private section (shared hosting) too; entries outside ASCII are skipped, as egress hosts are written in their `xn--` form.  A file named here that can't be read is an error.  The refusal applies to the rules a pull reviews, and to the configuration in use at each run, so a refreshed list can refuse a wildcard approved before.
    * `value-lists: egress-refused-wildcards`: the domains a project's egress rule can't allow every subdomain of, such as `github.io` or `co.uk`: public suffixes and shared hosting, where anyone can have a name.  A `*.` on a single label (`*.com`) is always refused.  The distribution gives a starting list; to add to it, copy it into your setup and add your own.
    * `value-lists: fetch-review-paths`: the paths `scoter fetch BRANCH` points out in what a fetched branch would change, beside symlinks, submodules, executables and unusual names: build and test scripts, CI workflows, package manifests, editor settings, the project's `.surf-scoter.d`, and the VCS's own files.  A pattern without a `/` matches any part of a path (`Makefile`, `*.sh`, `.vscode`); one with a `/` matches from the top (`.github/workflows`).  `*`, `?` and `[...]` work within a part, and case is ignored.  To add your project's own (for Surf Scoter itself, say, `dist-files` and `build-scripts`), copy the list into your setup and add to it; leaving one of the default's out is reported, as for `guarded-removals`.
    * `value-lists: guarded` and `guarded-removals`: the settings that keep the tools' protections in place; see [Guarded settings](#guarded-settings).
    * `values: max-file-size` and `max-snapshot-size`: the largest file, and the most for all of a configuration's files, that the tools read from a project or keep in the store, in bytes.  The defaults are 16 MB and 256 MB.  A project over either can't be pulled.
    * `values: review-notice-first-days`, `review-notice-every-days`, `review-warn-days` and `review-expire-days`: the review timers; see [The `pull:` section](#the-pull-section).
* `ssh`: the SSH client used to connect to the development container.
    * `programs: ssh` and `keygen`: the programs, normally `ssh` and `ssh-keygen`.
    * `runs: tunnel-port`: forwards a port on this computer (`{x:host-port}`) to one in the dev container (`{x:container-port}`), through the environment's `Host` (`{x:container-host}`): the `listen` cmdlet's command (see [Interactive cmdlets](#interactive-cmdlets)).  Its local end listens on `127.0.0.1` only, whatever your SSH configuration's `GatewayPorts` says, so other computers can't reach the dev container through it.  It's a [guarded setting](#guarded-settings).
    * `paths: home`: your SSH directory, normally `~/.ssh`.
    * `paths: config-file`: the SSH configuration file each run adds its environment's `Host` entry to.
    * `paths: key-file`: the private key used to connect to the container.
    * `values: host-prefix`: the start of each environment's name, followed by its project's id: `scoter-my-project-c593c7ec2d55`.  The name is the dev container's (the router and gateway add `-fr` and `-ng`), and the `Host` in the SSH configuration, so `ssh scoter-my-project-c593c7ec2d55` connects, and tools that list the hosts there (VS Code's Remote-SSH) offer it.  Lowercase letters, digits, `.` and `-`.  One environment runs for each project at a time: a second `scoter run` of a running project is refused.
    * `values: config-cleanup`: what happens to an environment's `Host` entry, and its host key in `known_hosts`, when it stops (`scoter run` ending, `scoter kill`, or `scoter cleanup` stopping one whose run is gone).  `no` keeps them, for you to remove; `auto` removes them; `ask` (the default) asks, and keeps them when there's no terminal to ask at.  `scoter cleanup` lists the entries left behind: with `auto` it removes them with the rest, with `ask` it asks about them on their own, even with `--force`, and with `no` it only says how many there are.  The tools only change or remove the entries they wrote, which have a `# Surf Scoter environment` line; a `Host` of the same name that you wrote stops the run instead.
* `scoter`: the tool's own settings.
    * `paths`: where the configuration came from, set by the tool (except that you can set `distribution-dir`), as described in [The `scoter:` section](#the-scoter-section).
    * `values: project-id` and `project-branch`, set by the tool for a project: see [The `scoter:` section](#the-scoter-section).
    * `paths: state-dir`: where the tools keep their own state, such as the running environments, and the projects' state by default.  It has the same rules as `verification: paths: store`.  The default is `~/.config/surf-scoter.d/state`.
    * `paths: running-envs` and `running-envs-lock`: the running environments file, in `state-dir`.  It holds each environment's whole configuration, so it's written readable only by you; each change to it is made under the lock, which is let go when the command ends, however it ends.  `scoter kill` stops an environment its `scoter run` left behind (after a crash, say): it stops its containers, and with `--fetch BRANCH` fetches the project clone's branch into the project, with `--clean-project-clone` (or `--clean-project`) removes the clone (never one that is, or holds, the project, its repository or your home directory), and with `--clean-persistent-store` removes the persistent store.  Without `--host`, it stops the project's one.
    * `path-lists: dev-containers-search`: where the project configuration's `dev-container: NAME` looks for the `NAME` directory, with its `Dockerfile` and `dev-env.yaml`, after the project's own containers in `${scoter:config-dir}`, which are always searched first.  The first directory that has both is used.  A dev container, and every parent it builds on, must be inside `${scoter:config-dir}` or one of these directories.  A directory inside the project directory, the repository holding it or the project's clone, once symlinks are resolved, is refused: it would let a project build from, and read, files outside its configuration.  The default is the distribution's `containers` directory.
    * `values: project-files-dir`: the name of the project files directory, which holds the project configuration file and the project's dev containers.  The project directory is the one holding it.  It must be a single directory name; the default is `.surf-scoter.d`.
    * `values: project-file-name`: the name of the project configuration file, in the project files directory.  It must be a single file name; the default is `project.yaml`.

If you find yourself using very obscure versions or alternatives of these tools, you may find yourself needing to use a translator script to convert between what Surf Scoter expects and what your tool does.

### Defining Path Lists

The tool relies upon search paths to find files it uses for running parts of its task.  This allows you to override parts of the configuration to better suit your project.  These lists go in a section's `path-lists`.  Note that, based on the load order above, if a higher level sets a list, this *replaces* the whole lower level list.

Each entry is a file location, like a `paths` value, so a leading `~` is expanded to your home directory and a leading `./` is relative to the project directory (`${scoter:project-dir}`).  When there is no project directory, `./` entries are left out.

```yaml
docker:
    path-lists:
        compose:
            - ./.scoter/compose
            - ${scoter:user-dir}/compose
```

### Value Lists

A section's `value-lists` hold lists of plain text: names, patterns, domains.  Unlike `path-lists`, the entries aren't file locations, so `~` and `./` mean nothing special.  Each entry is expanded like a `values` text (`${...}` references, `$${` for `${`), and an entry that's a whole reference to another list puts its items in its place.  Numbers and `true`/`false` become text.  An entry that needs a `scoter` location this run doesn't have is left out, as for `path-lists`.

```yaml
verification:
    value-lists:
        egress-refused-wildcards:
            - ${my-lists:company-shared-domains}
            - github.io
```

As with `path-lists`, a higher priority file's list replaces the whole list.

Any section can have a `value-lists: drop-env`: the environment variables its `runs` commands don't get, each a name, or a prefix ending in `*` (`GIT_*`).  On Windows, names match ignoring case.

To change a section's `drop-env`, set it in your own setup file.  Your list replaces the distribution's whole, and the rest of the section (its `runs`, `values` and so on) stays as the distribution has it, so you only write the list:

```yaml
# Drop more: copy the distribution's entries, and add yours.
git-vcs:
    value-lists:
        drop-env:
            - GIT_*
            - PAGER
```

```yaml
# Drop less: list only what you want dropped.  (`drop-env: []` drops nothing.)
git-vcs:
    value-lists:
        drop-env:
            - GIT_DIR
            - GIT_WORK_TREE
            - GIT_CONFIG_*
```

A list can't refer to the distribution's copy of itself, so adding means copying its entries; check them again when you update Surf Scoter, as yours won't pick up a new one.  Dropping less lets a project's environment reach those commands again: keep at least the variables that point Git at another repository (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`, `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`), another configuration (`GIT_CONFIG*`), or another program (`GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_ASKPASS`, `GIT_EXEC_PATH`, `GIT_EDITOR`, `GIT_PAGER`, `GIT_EXTERNAL_DIFF`).

The `docker` section has no `drop-env`.  A project could set `DOCKER_HOST`, `DOCKER_CONTEXT` or `DOCKER_CONFIG` as you enter its directory, to point the tools' Docker commands at another daemon, or at a configuration whose credential helpers run programs.  But `DOCKER_HOST` is also how Podman, and remote Docker daemons, are commonly set up, so dropping it by default would break those setups.  If your setup doesn't rely on them, consider adding one in your setup file, such as `docker: value-lists: drop-env: [DOCKER_HOST, DOCKER_CONTEXT, DOCKER_CONFIG, DOCKER_CERT_PATH, DOCKER_TLS_VERIFY]`, and setting what you need in the section's `runs` instead (`--host`, `--config`).

The programs your setup runs are checked before `scoter run` starts anything, and by `scoter user-setup`: a program can't be written relative to the project (`./`), refer to a project location, or be found inside the project, its clone or the repository; nor can another user own it, or anyone write to it or a directory above it (one its group can write to is warned about); nor can it be under a `host-commands` check's `paths`, such as the version manager shims.  A relative `PATH` entry is warned about: the tools skip it when finding programs.

### Plain Values

A section's `values` hold single values that aren't file locations: text, numbers, `true`/`false`, or `null`.  The tool keeps each value's type, and doesn't treat any of them as a file location or a program.  Text may refer to other keys with `${...}`, just like elsewhere; other kinds of values are used as written.

```yaml
ssh:
    values:
        port: 22022
        strict-host-key-checking: false
        banner: Connecting with ${ssh:config-file}
```

### Host Command Checks

A project can ask to run commands on your computer (its `commands`, in the [project configuration file](project-configuration-file.md)).  A section's `host-commands` are checks on those commands: what to refuse, what to warn you about, and what you've decided to allow.  Each key is one check:

```yaml
verification:
    host-commands:
        shells:
            action: refuse
            reason: >-
                A shell runs whatever command it's given, so the container could
                run anything on your computer.
            commands: [sh, bash, zsh, ksh]
        docker:
            action: warn
            reason: An allowed `docker` command can mount your home directory.
            command-map:
                docker: ${docker:exec}
docker:
    programs:
        exec: podman
```

`gen-scoter-uc` checks, expands and combines these (see the universal configuration file's `host-command-checks`), and the checks apply them to a configuration's commands, at each pull, lock, review and run.

The distribution keeps all its checks in the `verification` section, and so should your setup: someone checking what's refused reads one list.  (Any section can still have them, and their names are `section:key`.)  A check has:

* `action` (required): `refuse`, `warn` or `allow`, from most to least restrictive.
* `reason` (required): why, shown when the check matches a project's command.
* What it matches: one or more of these.  With more than one, all of them must match: `commands: [git]` with `options: [-c]` matches `git -c`, not `git` alone.
    * `commands`: command names, as the project file's `command` gives them.  Each is found on the `PATH`, as a `programs` value is.
    * `command-map`: command names, each with the program it runs, written as a `programs` value is (`docker: ${docker:exec}`, or `docker: podman`).  The command `docker` then runs `podman`.  A name can't be in both `commands` and `command-map`.
    * `name-patterns`: patterns for command names, with `*` (any characters), `?` (one character) and `[...]` (one of a set; `[!...]` is one not in it), such as `python*`.
    * `options`: options that run code, such as `-c`.  They match when the project lets the container fill in what follows them.  Without names, they apply to every command.
    * `env`: environment variables, matched against a command's `env` `allow` entries as exact text: `LD_*` matches an `allow: ['LD_*']` entry, but not `allow: ['L*']`.
    * `paths`: directories, written as `path-lists` entries are.  They match a command whose program is in one of them.  `paths` can't go with the other matches.
* `overrides` (optional): the checks (`section:key`) this one replaces, for the commands it names (see below).

Names are case sensitive.  A check doesn't look only at the name: a command whose program is a link to the same file as one a check names matches that check too, and `name-patterns` are also matched against the name of the file the program really is.  So a command `mytool` that's a link to `env` is refused as `env` is.

Only `command-map` values and `paths` entries are expanded.  The other fields are used as written, and a `${` in them is an error.  Every field is checked: a misspelled field, or a value that can't be right (a `commands` entry with a `/` in it, say), is an error.

A command's program can't be in the project directory, the project files directory, the project's clone or the repository holding the project, and two checks can't map the same command to different programs; `gen-scoter-uc` reports either as an error.

#### When checks disagree

A command's action is worked out in two steps:

1. Every check without `overrides` that matches the command counts, and the most restrictive of their actions wins.  So adding a check can only add to what's refused or warned about.  `allow` matters only for a command that no other check matches: it says you've decided about it.
2. Then each [override](#overrides) for the command takes the place of the check it overrides, and the action is again the most restrictive of what's left.  An override changes what one check says about a command; it doesn't decide the command on its own.  The other checks that match still count, and an override for a command no check matches does nothing.

You're shown the reason of every check that counts, and which checks an override replaced.

Your setup file's checks merge with the distribution's key by key, like the other kinds of values:

* to **add** a check, give it a name of your own;
* to **relax** one for some commands, add a check that names those commands and `overrides` it (below);
* to **replace** one, set it again under the same name (the whole check: its fields aren't merged with the distribution's);
* to **remove** one, set it to `null`.

Prefer `overrides` to replacing or removing a check.  A replaced check is frozen: when a later Surf Scoter version adds a newly found shell to `verification: shells`, your replacement doesn't get it.  `scoter user-setup` lists the checks your setup replaces or removes, and what each gives up.

#### Overrides

To allow `ksh` without allowing the other shells:

```yaml
verification:
    host-commands:
        ksh-is-mine:
            action: warn
            reason: I review the ksh scripts this project's commands run.
            commands: [ksh]
            overrides: [verification:shells]
```

For `ksh`, this check's `warn` takes the place of `verification: shells`' `refuse`.  The rest of `shells` still applies, including what later versions add to it, and so does any other check that matches `ksh`: if one refuses it, it's still refused.  So an override can't undo more than you meant:

* It names the checks it overrides exactly.  Any other check that matches `ksh`, including one a later version adds, still applies.
* It names its commands exactly, with `commands` or `command-map`, and can't use `name-patterns` or `paths`.  Its `env` entries must be exact names, too.
* A command (or option, or environment variable) the overridden check doesn't match is reported, as the override does nothing for it.  So is an override of a check that isn't set.
* A check can only override checks from its own setup file or a lower priority one: the distribution's can't override yours.
* It can only override checks without `overrides` of their own.
* Two checks can't override the same check for the same command (or, with `options` or `env`, for the same option or variable): only one can say what the check becomes.  `gen-scoter-uc` reports it as an error, as it does the two above.


## Project File and Egress Host Checks

A section's `project-files` and `egress-hosts` are checks of the same kind as [host command checks](#host-command-checks), each matching one thing:

```yaml
verification:
    project-files:
        keys:
            action: refuse
            reason: A private key doesn't belong in an image.
            patterns: ['*.pem', id_*]
    egress-hosts:
        our-git:
            action: allow
            reason: Our own code host; the container's token only reads.
            hosts: [git.example.com, github.com]
            overrides: [verification:code-hosts]
```

* `action` (required): `refuse`, `warn` or `allow`.  Each check that counts is shown, with its reason, and the most restrictive decides: a configuration with a refused file or egress rule can't be approved, or run.
* `reason` (required): why, shown when the check matches.
* `patterns` (`project-files`): names of files, and, ending in `/`, directories, with `*`, `?` and `[...]`, matched against each file's and directory's own name in the project's container directories.
* `hosts` (`egress-hosts`): host names, or `*.` and a domain for its subdomains.  A check's host matches an egress rule that reaches it: `github.com` matches a rule for `github.com`, `*.githubusercontent.com` one for `raw.githubusercontent.com`, and a rule for `*.github.com` matches a check for `gist.github.com`.
* `overrides` (optional): the checks (`section:key`, of the same kind) this one takes the place of, for what it matches.  An override of a check that doesn't match does nothing; it must name a check that's set, and one that isn't an override itself.

They merge across your setup files key by key, as the other checks do: add a check with a name of your own, set one again to replace it, or set it to `null` to remove it.  Prefer `overrides` to replacing or removing one, for the same reason.

A configuration with a refused egress rule or file can't be approved: change it (edit the pull's working directory while you review it, or `scoter unlock` it), or relax the check in your setup with one that `overrides` it.


## Guarded Settings

Some settings keep the tools' protections in place: `-E` on the Python scripts (so a project's `PYTHONPATH` stays out), `--no-local` on the project's clone, Git's `drop-env`, the network gateway and its configuration, how the tools reach the dev container (`ssh: runs: proxy-command` and `tunnel-port`), where the store and the project state are, the review's checks.  The defaults mark them, in `verification: value-lists: guarded`, as `section:kind:key` (`*` for every key of a kind), and `scoter user-setup` and the review list each one your setup file changes, with the default beside it:

```
Your setup changes these guarded settings; check each is what you want:
  * ~/.config/surf-scoter.d/setup.yaml sets `python: runs: script` to ["${exec}", "-s"]; the default is ["${exec}", "-E", "-s"]
  * ~/.config/surf-scoter.d/setup.yaml leaves out of `git-vcs: value-lists: drop-env` the default's `GIT_*`
```

`scoter user-setup` also lists each compose variant or feature of your own, and each copy you've changed (see `dev-env: path-lists: compose-search`), as they set the containers' defences and name the gateway's programs.

So a change copied in from instructions you didn't look at closely doesn't go unnoticed.  Neither fails the setup: they're your choices to make.

* `guarded` settings are reported for any change, and so is a check of the distribution's that your setup replaces or removes (`verification:egress-hosts:*`); a check of your own isn't, as adding one can only add to what's checked, except that each override is listed too.
* `guarded-removals` are deny-lists, where adding entries only strengthens (`drop-env`, `egress-refused-wildcards`, `fetch-review-paths`): they're reported only when your setup leaves out one of the default's entries.
* Your setup can add guards of its own to either list.  It can't take the distribution's out: they're always used, and a setup that tries is reported too.



## The Verified Store

`verification: paths: store` holds your configurations of each project: for each, a copy of its files (the project file, and the container directories the build uses) and its host file, where each host command's program is on your computer.  Each project's are in a directory named by its `${scoter:project-id}`, with its link: the configuration in use (or that it's unlocked), the snapshot last pulled from the project, and when you last reviewed it.  The tools build and run a project only from a configuration, staged from the store, so what runs is what you approved.  See [user-owned project files](contributors/user-owned-project-files.md) for the whole design.

The copies take disk space.  Each file is kept once, however many configurations share it, so each new one costs a copy of the files that changed.  To keep it bounded:

* A pull keeps the configuration it replaces as `NAME.previous`, and removes the one that had that name: one step of history for each name.  `scoter lock` and `scoter review` remove the one they replace.  One a running environment uses is kept until it stops.
* `scoter remove` removes configurations (`scoter list` lists them), with the files nothing else uses.
* `verification: values: max-file-size` and `max-snapshot-size` limit what one configuration can copy.

Everything in it must belong to you, with no access for anyone else (directories `0700`, files `0600`), and contain no symlinks; the tools refuse to read it otherwise.  On Windows, which has no file modes, that's left to your user profile's permissions.

`scoter run` keeps `scoter-host`'s copy of the configuration in `${scoter:state-dir}/environments/HOST/suc.json`, private to you, and removes it when the environment stops.

The tools lock the store while they change it, so two `scoter` commands can't interleave their changes.  If the store is on a network file system (such as an NFS home directory), the lock may only work between commands on the same computer.

