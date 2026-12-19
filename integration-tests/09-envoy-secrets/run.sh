#!/bin/sh
#SPDX:MIT
# `07`'s secrets, with the Envoy gateway: the user's setup chooses it, and the
# project's egress rules pass one host through untouched and let the gateway
# read another, filling in a secret from the user's secret store with its
# secrets filter.  Checks, from an ssh session in the dev container:
#   * the session has the secret's placeholder, never its value;
#   * the read host gets the secret, only with the methods its rule gives,
#     only in a header (a placeholder in the path is refused), and nothing
#     else gets out;
#   * the container tool shows no value: not in the gateway's environment,
#     configuration, or logs;
#   * after the gateway restarts, a placeholder gets 503 until
#     `scoter gateway-post-start` gives the secrets again, and a second
#     delivery is refused;
#   * `scoter kill` stops it all.
#
# Like 03, it builds the real images (the gateway compiles its secrets
# filter), runs containers, and needs the network: npm's registry answers the
# request the secret goes into (401, for the made-up value).
. "$( dirname "$0" )/../common/lib.sh"

IT_RUN_TIMEOUT="${IT_RUN_TIMEOUT:-1800}"
# A made-up value: it must never show anywhere but the gateway's memory.
SECRET_VALUE="it-09-not-a-real-token-8c1e4b"

it_require setsid ssh "${IT_CONTAINER_TOOL}"
it_init
it_project "${IT_TEST_DIR}/project" git
tool="${IT_SANDBOX}/tools/container-tool"
running="${HOME}/.config/surf-scoter.d/state/running-env.json"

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

# start_run LOG: start `scoter run`, and wait until it's up, with its secrets
# given (`envoy-inject` says what it took).
start_run() {
    setsid "${IT_DIST}/scoter" --project-dir "${IT_PROJECT}" run > "$1" 2>&1 &
    run_pid=$!
    host=""
    waited=0
    while [ "${waited}" -lt "${IT_RUN_TIMEOUT}" ]; do
        kill -0 "${run_pid}" 2> /dev/null || { cat "$1" >&2; it_fail "the run ended before the environment started"; }
        host=$( running_field host )
        if [ -n "${host}" ] && is_running "${host}" && is_running "${host}-ng" \
                && grep -q "took 1 secret(s): NPM_TOKEN" "$1"; then
            return 0
        fi
        sleep 5
        waited=$(( waited + 5 ))
    done
    cat "$1" >&2
    it_fail "the environment didn't start, with its secrets, in ${IT_RUN_TIMEOUT} seconds"
}

# in_ssh COMMAND: run the shell COMMAND in an ssh session in the dev
# container; its output on stdout.  sshd may still be starting: tries a while.
in_ssh() {
    tries=0
    until ssh -F "${HOME}/.ssh/config" -o "UserKnownHostsFile=${HOME}/.ssh/known_hosts" \
            -o BatchMode=yes -o ConnectTimeout=10 "${host}" "$1" 2> "${IT_SANDBOX}/ssh.err"; do
        status=$?
        # 255: ssh itself failed; anything else is the command's own status.
        [ "${status}" -eq 255 ] || return "${status}"
        tries=$(( tries + 1 ))
        [ "${tries}" -lt 12 ] || { cat "${IT_SANDBOX}/ssh.err" >&2; it_fail "couldn't ssh into the environment"; }
        sleep 5
    done
}

# status_of ARGS...: the HTTP status curl gets in the dev container, through
# the gateway; 000 when the connection itself is refused.  The ARGS are read
# by the session's shell, so `"$NPM_TOKEN"` there is its placeholder.
status_of() {
    in_ssh "curl -s -o /dev/null -w '%{http_code}' --max-time 30 $*" || true
}

# gateway_log TEXT: the gateway's log, once it has TEXT (Envoy writes its
# access log every second, not line by line).
gateway_log() {
    waited=0
    until "${tool}" logs "${host}-ng" > "${IT_SANDBOX}/gateway.log" 2>&1 \
            && grep -qF -- "$1" "${IT_SANDBOX}/gateway.log"; do
        waited=$(( waited + 1 ))
        [ "${waited}" -lt 15 ] || break
        sleep 1
    done
}

it_say "the user's setup chooses the Envoy gateway, with its post-start"
# The gateway variant carries the gateway's settings; added to the
# `dev-env` section lib.sh writes last.
cat >> "${SURF_SCOTER_HOME}/setup.yaml" <<'YAML'
    role-variants:
        gateway: envoy
YAML

it_say "user setup"
scoter user-setup --non-interactive > "${IT_SANDBOX}/user-setup.log" 2>&1 \
    || { cat "${IT_SANDBOX}/user-setup.log" >&2; it_fail "user setup failed"; }

it_say "pulling the project"
it_approve pull-project-config

it_say "the secret store, only the user's"
store=$( "${IT_DIST}/bin/gen-scoter-uc" --distribution-dir "${IT_DIST}" --project-dir "${IT_PROJECT}" \
    | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["resolved"]["project-state"]["paths"]["secret-store"])' )
case "${store}" in
    "${SURF_SCOTER_HOME}"/secrets/*.toml) ;;
    *) it_fail "the secret store isn't where it should be: ${store}" ;;
esac
mkdir -p -m 700 "$( dirname "${store}" )"
printf '[secrets]\nNPM_TOKEN = { command = ["printf", "%%s\\n", "%s"] }\n' "${SECRET_VALUE}" > "${store}"
chmod 600 "${store}"

it_say "starting the run (building the images; this can take a while)"
start_run "${IT_SANDBOX}/run.log"
it_say "running as ${host}"
resources=$( running_field resources_dir )

it_say "the gateway is Envoy, without the run's CA key, with its secrets filter"
"${tool}" exec "${host}-ng" /usr/local/bin/envoy --version > /dev/null || it_fail "the gateway isn't Envoy"
ca_source=$( "${tool}" inspect -f '{{range .Mounts}}{{if eq .Destination "/user-space/ca"}}{{.Source}}{{end}}{{end}}' "${host}-ng" )
[ -z "$( ls -A "${ca_source}" )" ] || it_fail "the Envoy gateway was given the CA's directory (${ca_source})"
it_expect "${resources}/gateway-config" "envoy.filters.http.wasm"
it_expect "${resources}/gateway-config" "/run/envoy/inject.sock"

it_say "an ssh session has the placeholder, never the value"
in_ssh 'printenv NPM_TOKEN' > "${IT_SANDBOX}/env.log" || it_fail "no NPM_TOKEN in the session"
it_expect "${IT_SANDBOX}/env.log" "{{seekrit:NPM_TOKEN}}"
in_ssh 'env' > "${IT_SANDBOX}/all-env.log" || true
it_expect_not "${IT_SANDBOX}/all-env.log" "${SECRET_VALUE}"

it_say "the passed-through host works"
got=$( status_of https://pypi.org/simple/ )
[ "${got}" = 200 ] || it_fail "pypi.org wasn't reachable (got ${got})"

it_say "the read host gets the secret, in a header, with the methods its rule gives, and nothing else gets out"
got=$( status_of -H '"Authorization: Bearer $NPM_TOKEN"' https://registry.npmjs.org/-/whoami )
[ "${got}" = 401 ] || it_fail "registry.npmjs.org didn't answer the request (with the made-up value, 401; got ${got})"
gateway_log '"injected":"NPM_TOKEN"'
it_expect "${IT_SANDBOX}/gateway.log" '"injected":"NPM_TOKEN"'
got=$( status_of -X POST https://registry.npmjs.org/-/whoami )
[ "${got}" = 403 ] || it_fail "a POST got past the rule's methods (got ${got})"
got=$( status_of -g "'https://registry.npmjs.org/-/whoami?t={{seekrit:NPM_TOKEN}}'" )
[ "${got}" = 403 ] || it_fail "a placeholder in the path wasn't refused (got ${got})"
got=$( status_of -H '"X-Other: {{seekrit:OTHER_TOKEN}}"' https://registry.npmjs.org/-/whoami )
[ "${got}" = 403 ] || it_fail "a secret the rules don't name wasn't refused (got ${got})"
got=$( status_of https://example.com/ )
[ "${got}" = 000 ] || it_fail "a host without a rule was reachable (got ${got})"

it_say "the container tool shows no value"
"${tool}" inspect "${host}-ng" > "${IT_SANDBOX}/inspect.log" 2>&1
gateway_log '"refused":"not_allowed"'
for file in inspect.log gateway.log run.log; do
    it_expect_not "${IT_SANDBOX}/${file}" "${SECRET_VALUE}"
done
it_expect_not "${resources}/gateway-config" "${SECRET_VALUE}"

it_say "scoter netlog shows what it did"
scoter netlog < /dev/null > "${IT_SANDBOX}/netlog.log" 2>&1 || { cat "${IT_SANDBOX}/netlog.log" >&2; it_fail "netlog failed"; }
it_expect "${IT_SANDBOX}/netlog.log" "GET registry.npmjs.org/-/whoami -> 401"
it_expect "${IT_SANDBOX}/netlog.log" "with NPM_TOKEN"
it_expect "${IT_SANDBOX}/netlog.log" "POST registry.npmjs.org/-/whoami -> 403"
it_expect_not "${IT_SANDBOX}/netlog.log" "${SECRET_VALUE}"

it_say "after the gateway restarts, a placeholder waits for scoter gateway-post-start"
"${tool}" restart "${host}-ng" > /dev/null || it_fail "couldn't restart the gateway"
waited=0
until got=$( status_of -H '"Authorization: Bearer $NPM_TOKEN"' https://registry.npmjs.org/-/whoami ) \
        && [ "${got}" = 503 ]; do
    waited=$(( waited + 5 ))
    [ "${waited}" -lt 120 ] || it_fail "the restarted gateway didn't refuse the placeholder with 503 (got ${got})"
    sleep 5
done
scoter gateway-post-start < /dev/null > "${IT_SANDBOX}/post-start.log" 2>&1 \
    || { cat "${IT_SANDBOX}/post-start.log" >&2; it_fail "gateway-post-start failed"; }
it_expect_not "${IT_SANDBOX}/post-start.log" "${SECRET_VALUE}"
got=$( status_of -H '"Authorization: Bearer $NPM_TOKEN"' https://registry.npmjs.org/-/whoami )
[ "${got}" = 401 ] || it_fail "the secret wasn't given again (got ${got})"
it_say "a second gateway-post-start is refused"
scoter gateway-post-start < /dev/null > "${IT_SANDBOX}/post-start2.log" 2>&1 \
    && it_fail "a second delivery was taken"
it_expect "${IT_SANDBOX}/post-start2.log" "already has its secrets"

it_say "scoter kill stops it all"
kill -KILL -- "-${run_pid}" 2> /dev/null || kill -KILL "${run_pid}"
wait "${run_pid}" 2> /dev/null || true
scoter kill < /dev/null > "${IT_SANDBOX}/kill.log" 2>&1 || { cat "${IT_SANDBOX}/kill.log" >&2; it_fail "kill failed"; }
it_expect "${IT_SANDBOX}/kill.log" "Stopped ${host}."
for name in "${host}" "${host}-fr" "${host}-ng"; do
    if is_running "${name}"; then
        it_fail "${name} is still running"
    fi
done
"${tool}" volume rm "${host}-store" > /dev/null 2>&1 || true

it_pass
