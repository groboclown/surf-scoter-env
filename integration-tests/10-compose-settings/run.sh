#!/bin/sh
#SPDX:MIT
# The project's suggestions for the dev environment (`container: runtime`):
# a pull merges them into the configuration's settings file, and `scoter
# compose show` says what became of each (applied, refused outside the `dev`
# variant's rules, a feature two features provide left unmapped); `scoter
# compose check` decides on the risks they bring.  Unlocked, the developer
# chooses a feature and declines a suggestion, and the lock keeps both; the
# project changes its suggestions, and the next pull merges them again
# around the developer's own.  No containers.
. "$( dirname "$0" )/../common/lib.sh"

it_init
it_project "${IT_ROOT}/02-re-pull/project" git
project_file="${IT_PROJECT}/.surf-scoter.d/project.yaml"

# suggest RUNTIME: commit the project file with `container: runtime: RUNTIME`.
suggest() {
    cat > "${project_file}" <<YAML
container:
  dev-container-path: ./env
  runtime: $1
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

it_say "user setup, and pulling a project that suggests a runtime"
scoter user-setup --non-interactive > "${IT_SANDBOX}/user-setup.log" 2>&1 \
    || { cat "${IT_SANDBOX}/user-setup.log" >&2; it_fail "user setup failed"; }
suggest "{cpus: 6, mem-limit: 2g, shm-size: 64g, environment: {MAVEN_OPTS: '-Xmx1g'}, features: [gpu]}"
it_approve pull
it_expect "${IT_SANDBOX}/pull.log" "5 project suggestion(s), 5 changed"
show "${IT_SANDBOX}/show.log"
it_expect "${IT_SANDBOX}/show.log" '* cpus = `6`: applied'
it_expect "${IT_SANDBOX}/show.log" '* mem-limit = `2g`: applied'
it_expect "${IT_SANDBOX}/show.log" '* shm-size = `64g`: refused'
it_expect "${IT_SANDBOX}/show.log" '* environment:MAVEN_OPTS = `-Xmx1g`: applied'
it_expect "${IT_SANDBOX}/show.log" '* features:gpu = `gpu`: unmapped'
it_expect "${IT_SANDBOX}/show.log" '"cpus": 6'
it_expect "${IT_SANDBOX}/show.log" '"MAVEN_OPTS": "-Xmx1g"'
it_expect_not "${IT_SANDBOX}/show.log" '"shm_size"'

it_say "the policy decides on the suggestions' risks"
scoter compose check --policy-mode stop > "${IT_SANDBOX}/check.log" 2>&1 && it_fail "the stop mode ran with findings"
it_expect "${IT_SANDBOX}/check.log" "suggested environment:MAVEN_OPTS"
scoter compose check --policy-mode warn > "${IT_SANDBOX}/check.log" 2>&1 \
    || { cat "${IT_SANDBOX}/check.log" >&2; it_fail "the warn mode refused"; }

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
it_expect "${IT_SANDBOX}/show.log" '* cpus = `6`: declined'
it_expect "${IT_SANDBOX}/show.log" '* features:gpu = `gpu`: yours'
it_expect "${IT_SANDBOX}/show.log" "Features: gpu-cdi"
it_expect_not "${IT_SANDBOX}/show.log" '"cpus": 6'

it_say "the project changes its suggestions, and the pull merges them again"
suggest "{cpus: 8, mem-limit: 3g, features: [gpu]}"
it_approve pull
it_expect "${IT_SANDBOX}/pull.log" "3 project suggestion(s), 4 changed"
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
