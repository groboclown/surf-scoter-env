#!/bin/sh
#SPDX:MIT
# The project's suggestions for the dev environment (`container: runtime`):
# a pull merges them into the configuration's settings file, and `scoter
# compose show` says what became of each (applied, refused outside the `dev`
# variant's rules, a feature two features provide left unmapped); `scoter
# compose check` decides on the risks they bring.  A copied variant whose
# original changed warns.  A real run applies the suggestions: compose
# accepts the file it assembled, and the dev container has the suggested
# limits and environment; `scoter kill` stops it.  Unlocked, the developer
# chooses a feature and declines a suggestion, and the lock keeps both; the
# project changes its suggestions, and the next pull, and `scoter compose
# merge`, merge them again around the developer's own.
#
# The run builds the real images, as 03 does: it needs the container tool
# (IT_CONTAINER_TOOL, docker by default, with compose) and the network.
. "$( dirname "$0" )/../common/lib.sh"

# How long to wait for the environment to start, in seconds.
IT_RUN_TIMEOUT="${IT_RUN_TIMEOUT:-1800}"

it_require setsid "${IT_CONTAINER_TOOL}"
it_init
it_project "${IT_ROOT}/03-run-and-kill/project" git
project_file="${IT_PROJECT}/.surf-scoter.d/project.yaml"
tool="${IT_SANDBOX}/tools/container-tool"
running="${HOME}/.config/surf-scoter.d/state/running-env.json"

# suggest RUNTIME: commit the project file with `container: runtime: RUNTIME`.
suggest() {
    cat > "${project_file}" <<YAML
container:
  dev-container: dev-env
  runtime: $1
vcs: git
egress:
  - {host: registry.npmjs.org, protocol: tls}
commands:
  - {command: ls, args: [{any: {}}]}
YAML
    git -C "${IT_PROJECT}" -c user.name=it -c user.email=it@example.invalid \
        commit -q -am "Suggest a runtime"
}

# show LOG: `scoter compose show --full` into LOG.
show() {
    scoter compose show --full > "$1" 2>&1 || { cat "$1" >&2; it_fail "compose show failed"; }
}

# A field of the one running environment's record; empty without one.
running_field() {
    python3 -I - "${running}" "$1" <<'PY'
import json, sys
try:
    envs = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    envs = []
print(next((e[sys.argv[2]] for e in envs if e.get("suc")), ""))
PY
}

is_running() {
    [ "$( "${tool}" inspect -f '{{.State.Running}}' "$1" 2> /dev/null )" = "true" ]
}

# start_run LOG ARGS...: start `scoter run ARGS` in the background, as its
# own process group, and wait until its environment is up; sets run_pid and host.
start_run() {
    log="$1"
    shift
    setsid "${IT_DIST}/scoter" --project-dir "${IT_PROJECT}" run "$@" > "${log}" 2>&1 &
    run_pid=$!
    host=""
    waited=0
    while [ "${waited}" -lt "${IT_RUN_TIMEOUT}" ]; do
        kill -0 "${run_pid}" 2> /dev/null || { cat "${log}" >&2; it_fail "the run ended before the environment started"; }
        host=$( running_field host )
        if [ -n "${host}" ] && is_running "${host}" && is_running "${host}-ng"; then
            return 0
        fi
        sleep 5
        waited=$(( waited + 5 ))
    done
    cat "${log}" >&2
    it_fail "the environment didn't start in ${IT_RUN_TIMEOUT} seconds"
}

it_say "user setup, and pulling a project that suggests a runtime"
scoter user-setup --non-interactive > "${IT_SANDBOX}/user-setup.log" 2>&1 \
    || { cat "${IT_SANDBOX}/user-setup.log" >&2; it_fail "user setup failed"; }
suggest "{cpus: 2, mem-limit: 2g, shm-size: 64g, environment: {MAVEN_OPTS: '-Xmx1g'}, features: [gpu]}"
it_approve pull-project-config
it_expect "${IT_SANDBOX}/pull-project-config.log" "5 project suggestion(s), 5 changed"
show "${IT_SANDBOX}/show.log"
it_expect "${IT_SANDBOX}/show.log" '* cpus = `2`: applied'
it_expect "${IT_SANDBOX}/show.log" '* mem-limit = `2g`: applied'
it_expect "${IT_SANDBOX}/show.log" '* shm-size = `64g`: refused'
it_expect "${IT_SANDBOX}/show.log" '* environment:MAVEN_OPTS = `-Xmx1g`: applied'
it_expect "${IT_SANDBOX}/show.log" '* features:gpu = `gpu`: unmapped'
it_expect "${IT_SANDBOX}/show.log" '"cpus": 2'
it_expect "${IT_SANDBOX}/show.log" '"MAVEN_OPTS": "-Xmx1g"'
it_expect_not "${IT_SANDBOX}/show.log" '"shm_size"'

it_say "the policy decides on the suggestions' risks"
scoter compose check --policy-mode stop > "${IT_SANDBOX}/check.log" 2>&1 && it_fail "the stop mode ran with findings"
it_expect "${IT_SANDBOX}/check.log" "suggested environment:MAVEN_OPTS"
scoter compose check --policy-mode warn > "${IT_SANDBOX}/check.log" 2>&1 \
    || { cat "${IT_SANDBOX}/check.log" >&2; it_fail "the warn mode refused"; }

it_say "a copied variant whose original changed warns"
scoter compose copy dev/default > "${IT_SANDBOX}/copy.log" 2>&1 \
    || { cat "${IT_SANDBOX}/copy.log" >&2; it_fail "compose copy failed"; }
copied=$( sed -n 's/^Copied .* to \(.*\); change it there\..*/\1/p' "${IT_SANDBOX}/copy.log" )
[ -f "${copied}" ] && [ -f "${copied}.base" ] || { cat "${IT_SANDBOX}/copy.log" >&2; it_fail "the copy, or its .base, isn't there"; }
show "${IT_SANDBOX}/show.log"
it_expect_not "${IT_SANDBOX}/show.log" "Warning:"
# As if the distribution's file changed since the copy.
printf '# an older distribution\n' >> "${copied}.base"
show "${IT_SANDBOX}/show.log"
it_expect "${IT_SANDBOX}/show.log" "Warning: Your copy ${copied} is behind"
scoter compose diff dev/default > "${IT_SANDBOX}/diff.log" 2>&1 || true
it_expect "${IT_SANDBOX}/diff.log" "an older distribution"
rm "${copied}" "${copied}.base"

it_say "a run applies the suggestions (building the images; this can take a while)"
start_run "${IT_SANDBOX}/run.log" --policy-mode warn
resources=$( running_field resources_dir )
"${tool}" compose -f "${resources}/docker-compose.json" config > "${IT_SANDBOX}/compose-config.log" 2>&1 \
    || { cat "${IT_SANDBOX}/compose-config.log" >&2; it_fail "compose refused the assembled file"; }
[ "$( "${tool}" exec "${host}" printenv MAVEN_OPTS )" = "-Xmx1g" ] || it_fail "the suggested environment isn't in the dev container"
[ "$( "${tool}" inspect -f '{{.HostConfig.Memory}}' "${host}" )" = 2147483648 ] || it_fail "the suggested memory limit wasn't applied"
[ "$( "${tool}" inspect -f '{{.HostConfig.NanoCpus}}' "${host}" )" = 2000000000 ] || it_fail "the suggested CPUs weren't applied"
kill -TERM -- "-${run_pid}" 2> /dev/null || kill -TERM "${run_pid}"
wait "${run_pid}" 2> /dev/null || true
scoter kill < /dev/null > "${IT_SANDBOX}/kill.log" 2>&1 || true
for name in "${host}" "${host}-fr" "${host}-ng"; do
    if is_running "${name}"; then
        it_fail "${name} is still running"
    fi
done
[ -z "$( running_field host )" ] || it_fail "the environment is still listed"

it_say "choosing a feature and declining a suggestion, through unlock and lock"
scoter compose merge > "${IT_SANDBOX}/merge.log" 2>&1 < /dev/null && it_fail "a merge was approved without a terminal"
scoter unlock > "${IT_SANDBOX}/unlock.log" 2>&1 || { cat "${IT_SANDBOX}/unlock.log" >&2; it_fail "unlock failed"; }
unlocked=$( sed -n 's/^Unlocked: edit \(.*\)\.  `scoter lock`.*/\1/p' "${IT_SANDBOX}/unlock.log" )
settings="$( dirname "${unlocked}" )/settings.yaml"
it_expect "${settings}" "# ---- The project's suggestions"
{ printf 'features: [gpu-cdi]\ndeclined: [cpus]\n'; cat "${settings}"; } > "${IT_SANDBOX}/settings.yaml"
cp "${IT_SANDBOX}/settings.yaml" "${settings}"
scoter compose merge > "${IT_SANDBOX}/merge.log" 2>&1 && it_fail "a merge ran while unlocked"
it_expect "${IT_SANDBOX}/merge.log" "reviewed by \`scoter lock\`"
it_approve lock
show "${IT_SANDBOX}/show.log"
it_expect "${IT_SANDBOX}/show.log" '* cpus = `2`: declined'
it_expect "${IT_SANDBOX}/show.log" '* features:gpu = `gpu`: yours'
it_expect "${IT_SANDBOX}/show.log" "Features: gpu-cdi"
it_expect_not "${IT_SANDBOX}/show.log" '"cpus": 2'

it_say "the project changes its suggestions, and the pull merges them again"
suggest "{cpus: 8, mem-limit: 3g, features: [gpu]}"
it_approve pull-project-config
it_expect "${IT_SANDBOX}/pull-project-config.log" "3 project suggestion(s), 4 changed"
show "${IT_SANDBOX}/show.log"
it_expect "${IT_SANDBOX}/show.log" '* cpus = `8`: declined'
it_expect "${IT_SANDBOX}/show.log" '* mem-limit = `3g`: applied'
it_expect "${IT_SANDBOX}/show.log" "Features: gpu-cdi"
it_expect_not "${IT_SANDBOX}/show.log" "MAVEN_OPTS"

it_say "a review merges them again, and keeps your own"
it_approve compose merge
show "${IT_SANDBOX}/show.log"
it_expect "${IT_SANDBOX}/show.log" '* cpus = `8`: declined'

it_pass
