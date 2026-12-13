# The Interactive Shell

`scoter interactive` is a small command shell for working with a dev environment.  It runs the commands your setup declares, called cmdlets, some of them as background jobs: a port forward into the dev container, say, or `scoter run` itself.  It keeps track of the jobs, and stops them all when the session ends, so one terminal does what would otherwise take several.

```
$ scoter interactive
scoter> run --policy-mode warn
[1] started run (pid 41022)
[1] Building the dev-env image...
scoter> wait-env
Waiting for the environment's `scoter run` to build it...
Waiting for scoter-my-project-c593c7ec2d55's container to run...
scoter-my-project-c593c7ec2d55 is running.
scoter> listen 9091 9090
[2] started listen (pid 41388)
scoter> list-jobs
[1] running          pid 41022    run: /usr/bin/python3 -E -s .../main_run.py ... run --policy-mode warn
[2] running          pid 41388    listen: /usr/bin/ssh -N -L 127.0.0.1:9091:127.0.0.1:9090 scoter-my-project-c593c7ec2d55
scoter> exit
[2] stopping listen (pid 41388)...
[2] killed by SIGTERM  listen
[1] stopping run (pid 41022)...
[1] Stopping the environment cluster...
...
```

Run it in the project's directory, as you would `scoter run`.  `--host HOST` picks a running environment by its name instead, as for `scoter kill`.

## Running Commands

The shell reads one command a line.  `help` lists the commands, and `help NAME` shows one command's help.

The built-in commands:

* `help [NAME]`: list the commands, or show one's help.
* `exit`: stop every background job, and end the session.  The end of the input (Ctrl-D) does the same.
* `NAME=VALUE ...`: set variables, which `$NAME` or `${NAME}` fills in.  A line that sets variables runs no command.
* `list-vars`: list the variables that are set.
* `ifz VALUE COMMAND [ARG ...]`: run the command when VALUE is `0`.  `ifz $? listen 9091 9090` forwards the port only if the last command succeeded.
* `ifn VALUE COMMAND [ARG ...]`: run the command when VALUE isn't `0`.
* `list-jobs`: list the background jobs, running or ended.
* `kill JOB-ID`: stop a background job.  `kill $!` stops the last one started.
* `wait-env [SECONDS]`: wait for the dev environment's container to run, at most 300 seconds unless given.  Ctrl-C stops waiting.

Everything else is a cmdlet from your setup.  The distribution's setup has these:

* `listen LOCAL_PORT ENV_PORT`: forward `LOCAL_PORT` on your computer to the dev container's `ENV_PORT`, as a background job.  It listens on `127.0.0.1` only.
* `run [OPTION ...]`: run `scoter run` as a background job.  Stopping the job tears the environment down, as Ctrl-C does for `scoter run`.  The job has no terminal to ask at, so with `dev-env: values: policy-mode: prompt` (the default) a risky setting stops the run: give `--policy-mode warn` to run anyway, or `stop` to refuse.
* `kill-env [OPTION ...]`: run `scoter kill`, to stop an environment left running.
* `fs-put LOCAL_FILE CONTAINER_PATH`: copy a file from your computer into the dev container.
* `fs-get CONTAINER_FILE LOCAL_PATH`: copy a file from the dev container to your computer.
* `netlog [OPTION ...]`: run `scoter netlog`.
* `netlog-bg [OPTION ...]`: run `scoter netlog -f` as a background job.
* `push [OPTION ...]`: run `scoter push`, to give the running dev environment your newer commits.
* `fetch [BRANCH ...] [OPTION ...]`: run `scoter fetch`, to bring the dev environment's commits back for review, as `scoter/BRANCH`.
* `git-put` and `git-fetch`: the same, with `--vcs git`, so they refuse a project that doesn't use Git.

The commit commands are named from your computer's side, and none of them runs Git in the project clone on your computer: see [Push And Pull Commits](patterns-usage.md#push-and-pull-commits).

## Variables and Exit Codes

Like a shell's, each command has an exit code: `0` for success.  `$?` is the last command's exit.  A cmdlet's is its program's (128 plus the signal, for one killed by a signal).  The shell's own problems give these:

* `1`: the command failed, such as a cmdlet that needs the running environment when there's none.
* `2`: the line, or a command's arguments, are wrong.
* `126`: the cmdlet's program couldn't be started.
* `127`: there's no such command.
* `130`: Ctrl-C stopped it.

Starting a background job sets `$!` to its job id, and `$?` to `0`.  `ifz` and `ifn` leave `$?` as it was when they don't run their command.

A variable that isn't set is an error: the line doesn't run.  The shell doesn't read your environment variables; set what you need with `NAME=VALUE`.

## How a Line Is Read

The shell splits a line into words, as a shell does, but with fewer rules:

* Spaces and tabs separate words.  A `#` at the start of a word starts a comment.
* `'...'` is taken as it is.
* `"..."` fills in variables, and takes `\"`, `\\` and `\$` for `"`, `\` and `$`.
* Outside quotes, `\` takes the next character as it is.
* `$NAME`, `${NAME}`, `$?` and `$!` are filled in where they are, and never split the word: a value with spaces stays one word.

There's no `;`, `|`, `>`, `&&` or `*`: each is just a character in a word.

## Cmdlet Arguments

A cmdlet that runs a command on your computer takes its arguments by position, or by name.  The distribution's `listen` names its two `host-port` and `container-port`, so these are the same:

```
scoter> listen 9091 9090
scoter> listen host-port=9091 container-port=9090
scoter> listen container-port=9090 9091
```

A word is a named argument only when you type its `NAME=` plainly.  To give a positional argument that has an `=` in it, start it with `=`, which is dropped (`=a=b` gives `a=b`), or quote it (`'a=b'`).  A value from a variable is never read as a name: with `P=a=b`, `listen $P 9090` gives `a=b` as the port.

A cmdlet that runs a Surf Scoter sub-command, such as `run`, takes the words as the sub-command's own options, as they are.

## Background Jobs

A background job's output comes to the terminal, each line marked with its job id (`[2] ...`).  When a job ends, the shell says so before its next prompt.  Ctrl-C at the prompt doesn't reach the jobs: it drops the line you're typing.  A command in the foreground gets the terminal, and Ctrl-C goes to it.

Each job runs in its own process group.  `kill`, and the end of the session, stop the job and everything it started: with its cmdlet's signal (`TERM`, unless it says otherwise; `run` uses `INT`), and then, if it hasn't ended in its time (5 seconds, unless it says otherwise; `run` has 300), they kill it.  The last job started is stopped first, so a port forward ends before the environment it goes to.  While the session waits for a job to stop, Ctrl-C once says so, and twice kills the job.

The session stops its jobs however it ends: `exit`, the end of the input, `SIGTERM`, or `SIGHUP`, which a terminal window that closes sends.

## Startup Commands

`--init FILE` runs the file's commands first, then reads the terminal's.  It's read the same way, a command a line.  A problem in it is reported with its line (`init.txt:3: ...`), and the session goes on to the next line.

```
# ~/my-project-init.txt
run --policy-mode warn
wait-env
ifn $? exit
listen 9091 9090
listen 5433 5432
```

```
$ scoter interactive --init ~/my-project-init.txt
```

Commands piped in, or from a file (`scoter interactive < commands.txt`), run the same way, without the prompt.  The session ends when they do, stopping its jobs.  Alternatively, you can terminate an init script with `exit` to force an exit after it finishes.

## Writing Your Own Cmdlets

Each `NAME-cmdlet` section of your setup file is the command `NAME`.  See [Interactive cmdlets](system-config-file.md#interactive-cmdlets) for every setting.  For example, a cmdlet that follows the dev container's log in the background:

```yaml
logs-cmdlet:
    runs:
        exec: ${docker:exec} logs --follow {x:container}
    values:
        description: Follow the dev container's log.
        mode: background
```

And one that copies a file into the dev container, given its name and where it goes there (`copy-in notes.txt /tmp/`):

```yaml
copy-in-cmdlet:
    runs:
        exec:
            - ${docker:exec}
            - cp
            - "{x:host-file}"
            - "{x:container}:{x:target-path}"
    values:
        description: Copy a file into the dev container.
        help: |
            Usage: copy-in HOST-FILE CONTAINER-PATH
    value-lists:
        arguments:
            - host-file
            - target-path
```

A cmdlet runs with your privileges, on your computer: it's your own setup, never a project's.
