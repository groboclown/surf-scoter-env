#!/bin/sh
#SPDX:MIT
# Shared functions for the integration tests.  Source this from a test's
# `run.sh`; see ../README.md.
#
# Each test runs in a sandbox: a private temporary directory with its own
# HOME, so the tools' setup, ssh files, state and verified store go there,
# never into your own.  The sandbox's distribution is built from this
# checkout: the debug binaries (`cd host && cargo build`) and the scripts.

set -eu

IT_COMMON=$( cd "$( dirname "$0" )/../common" && pwd )
IT_ROOT=$( cd "${IT_COMMON}/.." && pwd )
IT_REPO=$( cd "${IT_ROOT}/.." && pwd )
IT_TEST_DIR=$( cd "$( dirname "$0" )" && pwd )
IT_NAME=$( basename "${IT_TEST_DIR}" )

# The container tool the tests drive (docker, or anything that takes its
# commands, such as podman).  It runs with your own HOME, so it uses your
# image store and logins, not the sandbox's.
IT_CONTAINER_TOOL="${IT_CONTAINER_TOOL:-docker}"

it_say() {
    printf '\n== %s: %s\n' "${IT_NAME}" "$*"
}

it_fail() {
    printf '\nFAIL %s: %s\n' "${IT_NAME}" "$*" >&2
    if [ -n "${IT_SANDBOX:-}" ]; then
        printf 'The sandbox is kept for a look: %s\n' "${IT_SANDBOX}" >&2
        IT_KEEP=1
    fi
    exit 1
}

it_pass() {
    printf '\nPASS %s\n' "${IT_NAME}"
}

it_require() {
    for cmd in "$@"; do
        command -v "${cmd}" > /dev/null 2>&1 || it_fail "needs \`${cmd}\` on the PATH"
    done
}

# it_init: make the sandbox, its distribution and its user setup.
it_init() {
    it_require python3 script git
    for exe in gen-scoter-uc scoter-host; do
        [ -x "${IT_REPO}/rust/host/target/debug/${exe}" ] \
            || it_fail "needs the debug build: cd rust/host && cargo build"
    done

    IT_SANDBOX=$( mktemp -d "${TMPDIR:-/tmp}/surf-scoter-it-${IT_NAME}-XXXXXX" )
    chmod 700 "${IT_SANDBOX}"
    IT_KEEP="${KEEP_SANDBOX:-}"
    trap it_cleanup EXIT

    IT_REAL_HOME="${HOME}"
    export HOME="${IT_SANDBOX}/home"
    mkdir -m 700 "${HOME}"
    export SURF_SCOTER_HOME="${HOME}/.config/surf-scoter.d"
    mkdir -p -m 700 "${SURF_SCOTER_HOME}"
    # Nothing from your shell steers the tools or Git in here.
    unset GIT_DIR GIT_WORK_TREE GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM XDG_CONFIG_HOME || true

    # The distribution: like an installed one, but from this checkout.
    IT_DIST="${IT_SANDBOX}/dist"
    mkdir -p "${IT_DIST}/bin"
    ln -s "${IT_REPO}/rust/host/target/debug/gen-scoter-uc" "${IT_DIST}/bin/gen-scoter-uc"
    ln -s "${IT_REPO}/rust/host/target/debug/scoter-host" "${IT_DIST}/bin/scoter-host"
    for script in "${IT_REPO}/py/src/dist_bin/"*.py "${IT_REPO}/py/src/dist_bin/"*.txt; do
        ln -s "${script}" "${IT_DIST}/bin/"
    done
    ln -s "${IT_REPO}/py/src/dist_bin/surf_scoter_lib" "${IT_DIST}/bin/surf_scoter_lib"
    ln -s "${IT_REPO}/dist-files/defaults" "${IT_DIST}/defaults"
    ln -s "${IT_REPO}/containers" "${IT_DIST}/containers"
    ln -s "${IT_REPO}/dist-files/templates" "${IT_DIST}/templates"
    cp "${IT_REPO}/dist-files/setup.yaml" "${IT_DIST}/setup.yaml"
    # A copy, not a link: it finds the distribution from where it is.
    cp "${IT_REPO}/py/src/dist_root/scoter.py" "${IT_DIST}/scoter"
    chmod 755 "${IT_DIST}/scoter"

    # The container tool, with your own HOME.
    tool=$( command -v "${IT_CONTAINER_TOOL}" || true )
    mkdir -m 700 "${IT_SANDBOX}/tools"
    cat > "${IT_SANDBOX}/tools/container-tool" <<EOF
#!/bin/sh
HOME='${IT_REAL_HOME}' exec '${tool:-${IT_CONTAINER_TOOL}}' "\$@"
EOF
    chmod 700 "${IT_SANDBOX}/tools/container-tool"

    # The frame's `container-engine` option follows the tool (Podman's
    # `keep-id`, say), which may be Podman under Docker's name.
    engine=docker
    if "${IT_SANDBOX}/tools/container-tool" --version 2> /dev/null | grep -qi podman; then
        engine=podman
    fi
    # `dev-env` last, so a test can add to it (`role-variants`, say).
    cat > "${SURF_SCOTER_HOME}/setup.yaml" <<EOF
docker:
    programs:
        exec: ${IT_SANDBOX}/tools/container-tool
dev-env:
    values:
        container-engine: ${engine}
EOF
    chmod 600 "${SURF_SCOTER_HOME}/setup.yaml"
    it_say "sandbox ${IT_SANDBOX}"
}

it_cleanup() {
    status=$?
    if [ -n "${IT_SANDBOX:-}" ] && [ -d "${IT_SANDBOX}" ]; then
        if [ -n "${IT_KEEP:-}" ]; then
            printf 'Sandbox kept: %s\n' "${IT_SANDBOX}"
        else
            chmod -R u+w "${IT_SANDBOX}" 2> /dev/null || true
            rm -rf "${IT_SANDBOX}"
        fi
    fi
    exit "${status}"
}

# it_project DIR [git]: copy a sample project into the sandbox, as the
# project to work on (IT_PROJECT); with `git`, as a commit in a repository.
it_project() {
    IT_PROJECT="${IT_SANDBOX}/project"
    rm -rf "${IT_PROJECT}"
    cp -R "$1" "${IT_PROJECT}"
    if [ "${2:-}" = "git" ]; then
        git -C "${IT_PROJECT}" init -q -b main
        git -C "${IT_PROJECT}" add -A
        git -C "${IT_PROJECT}" -c user.name=it -c user.email=it@example.invalid \
            commit -q -m "Sample project"
    fi
}

# it_overlay DIR: copy DIR's files over the project's.
it_overlay() {
    cp -R "$1/." "${IT_PROJECT}/"
}

# scoter ARGS...: the sandbox's scoter, in the project.
scoter() {
    ( cd "${IT_PROJECT}" && "${IT_DIST}/scoter" "$@" )
}

# it_tty COMMAND: run the shell COMMAND through a terminal, with `script`.
# The util-linux `script` takes the command with `-c`; the BSD one (macOS)
# takes it after the output file.
it_tty() {
    case "$( uname -s )" in
        Linux) script -qec "$1" /dev/null ;;
        *) script -q /dev/null sh -c "$1" ;;
    esac
}

# it_approve COMMAND [ARGS...]: run `scoter COMMAND` (`pull-project-config`, `lock` or
# `review`) through a terminal (the reviewer refuses to ask without one), and
# approve what the reviewer shows as it stands: `a`, then `approve`.  Its
# output goes to IT_SANDBOX/COMMAND.log.
it_approve() {
    out="${IT_SANDBOX}/$1.log"
    printf 'a\napprove\n' | it_tty "cd '${IT_PROJECT}' && '${IT_DIST}/scoter' $*" \
        > "${out}" 2>&1 || true
    grep -q "Approved: the configuration" "${out}" || { cat "${out}" >&2; it_fail "\`scoter $*\` wasn't approved"; }
}

# it_expect FILE TEXT: FILE has a line holding TEXT.
it_expect() {
    grep -qF -- "$2" "$1" || { printf -- '--- %s\n' "$1" >&2; cat "$1" >&2; it_fail "expected: $2"; }
}

# it_expect_not FILE TEXT: no line of FILE holds TEXT.
it_expect_not() {
    if grep -qF -- "$2" "$1"; then
        printf -- '--- %s\n' "$1" >&2
        cat "$1" >&2
        it_fail "didn't expect: $2"
    fi
}
