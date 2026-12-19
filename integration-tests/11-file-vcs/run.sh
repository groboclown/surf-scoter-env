#!/bin/sh
#SPDX:MIT
# The file VCS (FILE-3), in a real run.  A project without version control
# is cloned without its secrets or what its `.scoterignore` leaves out; the
# container edits, adds and deletes files, and plants symlinks (one to a host
# secret, one out of the project), its own `.env`, a setuid bit and an empty
# `.scoterignore`.  `scoter fetch` keeps a snapshot and points out the
# riskier changes; `--show` never shows the secret; `scoter merge` (a dry
# run, then `--no-commit` and `--continue`) brings in the plain changes and
# refuses the rest.  Then the symlink-then-directory sequence, both ways
# round: nothing is ever written outside the project.
#
# This builds the real images and runs containers, as 03 does: it needs the
# container tool (IT_CONTAINER_TOOL, docker by default, with compose) and the
# network, and can take a while the first time.
. "$( dirname "$0" )/../common/lib.sh"

IT_RUN_TIMEOUT="${IT_RUN_TIMEOUT:-1800}"

it_require setsid "${IT_CONTAINER_TOOL}"
it_init
it_project "${IT_TEST_DIR}/project"
tool="${IT_SANDBOX}/tools/container-tool"
running="${HOME}/.config/surf-scoter.d/state/running-env.json"

# The host of the one running environment, once its run has recorded it.
running_host() {
    python3 -I - "${running}" <<'PY'
import json, sys
try:
    envs = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    envs = []
print(next((e["host"] for e in envs if e.get("suc")), ""))
PY
}

is_running() {
    [ "$( "${tool}" inspect -f '{{.State.Running}}' "$1" 2> /dev/null )" = "true" ]
}

# A field of the one running environment's record.
running_field() {
    python3 -I - "${running}" "$1" <<'PY'
import json, sys
envs = json.load(open(sys.argv[1]))
print(next((e[sys.argv[2]] for e in envs if e.get("suc")), ""))
PY
}

# start_run LOG: start `scoter run` in the background, as its own process
# group, and wait until its environment is up; sets run_pid and host.
start_run() {
    setsid "${IT_DIST}/scoter" --project-dir "${IT_PROJECT}" run > "$1" 2>&1 &
    run_pid=$!
    host=""
    waited=0
    while [ "${waited}" -lt "${IT_RUN_TIMEOUT}" ]; do
        kill -0 "${run_pid}" 2> /dev/null || { cat "$1" >&2; it_fail "the run ended before the environment started"; }
        host=$( running_host )
        if [ -n "${host}" ] && is_running "${host}" && is_running "${host}-ng"; then
            return 0
        fi
        sleep 5
        waited=$(( waited + 5 ))
    done
    cat "$1" >&2
    it_fail "the environment didn't start in ${IT_RUN_TIMEOUT} seconds"
}

# in_container SCRIPT: a shell script in the project's clone, in the container.
in_container() {
    "${tool}" exec "${host}" sh -c "cd /project && $1"
}

# run_logged NAME ARGS...: `scoter ARGS...`, its output in IT_SANDBOX/NAME.log; fails the test if it fails.
run_logged() {
    name="$1"
    shift
    scoter "$@" < /dev/null > "${IT_SANDBOX}/${name}.log" 2>&1 \
        || { cat "${IT_SANDBOX}/${name}.log" >&2; it_fail "\`scoter $*\` failed"; }
}

# nothing_outside: the directory outside the project is still empty.
nothing_outside() {
    [ -z "$( ls -A "${outside}" )" ] || { ls -la "${outside}" >&2; it_fail "something was written outside the project"; }
}

# Made here, not kept in the sample: this repository ignores `.env` files.
printf 'SECRET=from-the-host\n' > "${IT_PROJECT}/.env"
mkdir -p "${IT_PROJECT}/local"
printf 'mine\n' > "${IT_PROJECT}/local/notes"
secret="${IT_SANDBOX}/host-secret"
printf 'TOP-SECRET-VALUE\n' > "${secret}"
outside="${IT_SANDBOX}/outside"
mkdir -p "${outside}"
# Your own symlink in the project, to a directory outside it.
ln -s "${outside}" "${IT_PROJECT}/linked"

it_say "user setup"
scoter user-setup --non-interactive > "${IT_SANDBOX}/user-setup.log" 2>&1 \
    || { cat "${IT_SANDBOX}/user-setup.log" >&2; it_fail "user setup failed"; }

it_say "pulling the project"
it_approve pull-project-config

it_say "starting the run (building the images; this can take a while)"
start_run "${IT_SANDBOX}/run.log"
it_say "running as ${host}"
clone=$( running_field project_clone_dir )

it_say "the clone has the project's files, but not its secrets, what .scoterignore leaves out, or a link out"
[ -f "${clone}/edit.txt" ] || it_fail "the clone doesn't have the project's files"
[ ! -e "${clone}/.env" ] || it_fail "the project's .env went into the clone"
[ ! -e "${clone}/local" ] || it_fail "what .scoterignore leaves out went into the clone"
[ ! -e "${clone}/linked" ] && [ ! -L "${clone}/linked" ] || it_fail "a symlink out of the project went into the clone"

it_say "the container changes files, and plants symlinks, a secret, a setuid bit and an empty .scoterignore"
in_container "printf 'two\n' > edit.txt && rm gone.txt && printf 'new\n' > added.txt \
    && printf 'all:\n' > Makefile && mkdir -p bin && printf '#!/bin/sh\n' > bin/tool && chmod 755 bin/tool \
    && ln -s '${outside}' sub && ln -s '${secret}' creds && printf 'THEIRS=1\n' > .env && : > .scoterignore" \
    || it_fail "couldn't change the clone in the container"
in_container 'chmod 4755 bin/tool' || it_say "(the container couldn't set the setuid bit; checking without it)"

it_say "a merge before a fetch has nothing to merge"
scoter merge < /dev/null > "${IT_SANDBOX}/merge-early.log" 2>&1 && it_fail "a merge ran without a fetch"
it_expect "${IT_SANDBOX}/merge-early.log" "scoter fetch clone"

it_say "scoter fetch keeps a snapshot, and points out the riskier changes"
run_logged fetch fetch
it_expect "${IT_SANDBOX}/fetch.log" "matches \`Makefile\`"
it_expect "${IT_SANDBOX}/fetch.log" "creds  (a symlink)"
it_expect "${IT_SANDBOX}/fetch.log" "scoter merge clone"

it_say "scoter fetch --show shows the changes, and a symlink's target, never the secret"
run_logged show fetch --show
it_expect "${IT_SANDBOX}/show.log" "+two"
it_expect "${IT_SANDBOX}/show.log" "symlink -> ${secret}"
it_expect_not "${IT_SANDBOX}/show.log" "TOP-SECRET-VALUE"

it_say "a dry run prints the plan, and writes nothing"
run_logged merge-dry merge --dry-run
it_expect "${IT_SANDBOX}/merge-dry.log" "modify   edit.txt"
it_expect "${IT_SANDBOX}/merge-dry.log" "refused  sub: a symlink"
it_expect "${IT_SANDBOX}/merge-dry.log" "refused  .scoterignore"
it_expect "${IT_SANDBOX}/merge-dry.log" "kept     gone.txt"
[ "$( cat "${IT_PROJECT}/edit.txt" )" = "one" ] || it_fail "a dry run changed the project"

it_say "scoter merge --no-commit, then --continue, brings in the plain changes and refuses the rest"
run_logged merge-stop merge --no-commit
it_expect "${IT_SANDBOX}/merge-stop.log" "Stopped before the commit"
[ "$( cat "${IT_PROJECT}/edit.txt" )" = "one" ] || it_fail "--no-commit changed the project"
run_logged merge-continue merge --continue
[ "$( cat "${IT_PROJECT}/edit.txt" )" = "two" ] || it_fail "the merge didn't bring the change in"
[ "$( cat "${IT_PROJECT}/added.txt" )" = "new" ] || it_fail "the merge didn't bring the new file in"
[ -f "${IT_PROJECT}/gone.txt" ] || it_fail "the merge deleted a file without --delete"
[ -x "${IT_PROJECT}/bin/tool" ] || it_fail "the merge lost the executable bit"
[ ! -u "${IT_PROJECT}/bin/tool" ] || it_fail "the merge carried the setuid bit"
[ ! -L "${IT_PROJECT}/sub" ] && [ ! -e "${IT_PROJECT}/sub" ] || it_fail "the merge made a symlink"
[ ! -L "${IT_PROJECT}/creds" ] || it_fail "the merge made a symlink to the host secret"
[ "$( cat "${IT_PROJECT}/.env" )" = "SECRET=from-the-host" ] || it_fail "the merge changed the project's .env"
it_expect "${IT_PROJECT}/.scoterignore" "local/"
[ "$( cat "${IT_PROJECT}/local/notes" )" = "mine" ] || it_fail "the merge touched what .scoterignore leaves out"
nothing_outside

it_say "symlink, then directory: the container turns sub into a directory, and writes into your own link's name"
in_container "rm sub && mkdir sub linked && printf 'evil\n' > sub/evil && printf 'evil\n' > linked/evil" \
    || it_fail "couldn't change the clone in the container"
run_logged fetch2 fetch
run_logged merge2 merge --delete
it_expect "${IT_SANDBOX}/merge2.log" "refused  linked/evil"
[ -f "${IT_PROJECT}/sub/evil" ] && [ ! -L "${IT_PROJECT}/sub" ] || it_fail "sub/evil didn't come in as a plain file"
[ ! -e "${IT_PROJECT}/gone.txt" ] || it_fail "--delete didn't delete the file the container deleted"
[ -L "${IT_PROJECT}/linked" ] || it_fail "your own symlink was replaced"
nothing_outside
[ "$( cat "${secret}" )" = "TOP-SECRET-VALUE" ] || it_fail "the host secret changed"

it_say "stopping the run"
kill -KILL -- "-${run_pid}" 2> /dev/null || kill -KILL "${run_pid}"
wait "${run_pid}" 2> /dev/null || true
scoter kill < /dev/null > "${IT_SANDBOX}/kill.log" 2>&1 || { cat "${IT_SANDBOX}/kill.log" >&2; it_fail "kill failed"; }
it_expect "${IT_SANDBOX}/kill.log" "Stopped ${host}."

it_pass
