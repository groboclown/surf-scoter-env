#!/bin/sh
# Construct an install similar to self-host-install.sh, but with links
# between files, so you can use it to test directly outside a container.

set -e

if [ -z "$1" ] || [ "$1" = "-h" ] || [ "$1" = "--help" ] ; then
    echo "Usage: $0 INSTALL_DIR [-f]"
    echo "You'll need to rerun this when you add or remove files."
    exit 1
fi

here=$( cd "$( dirname "$0" )/.." && pwd )
target="$1"

if [ -e "${target}" ] ; then
    if [ "$2" = "-f" ] ; then
        rm -r "${target}"
    else
        >&2 echo "${target} already exists.  Use '-f' to replace."
        exit 1
    fi
fi

mkdir -p "${target}"
mkdir -p "${target}/bin"

echo "#!/bin/sh" > "${target}/bin/gen-scoter-uc"
echo "exec cargo run --manifest-path \"${here}/rust/host/Cargo.toml\" --bin gen-scoter-uc -- \"\$@\"" >> "${target}/bin/gen-scoter-uc"
chmod +x "${target}/bin/gen-scoter-uc"

echo "#!/bin/sh" > "${target}/bin/scoter-host"
echo "exec cargo run --manifest-path \"${here}/rust/host/Cargo.toml\" --bin scoter-host -- \"\$@\"" >> "${target}/bin/scoter-host"
chmod +x "${target}/bin/scoter-host"

cd "${target}/bin"
ln -s "${here}/py/src/dist_bin/"* .

cd "${target}"

# The tooling never reads these from inside the project: the containers
# (`scoter: dev-containers-search`), the compose variants and features
# (`dev-env: compose-search`, from `defaults`), and the templates (`pull:
# paths: templates-dir`).  A link resolves into this checkout, which is the
# project when Surf Scoter runs on itself, so they're copies, not links.
# Rerun this after changing them.  If you've built in this directory, then
# the "target" directory takes up lots of space and this copy will take
# time and resources.
cp -R "${here}/dist-files/defaults" .
cp -R "${here}/dist-files/templates" .
cp -R "${here}/containers" .

# These need a hard-link, not a symbolic link, because of how the
# file finds itself.  But cross-filesystem hard-links can fail.
link_fail=0
if ! ln "${here}/dist-files/setup.yaml" . ; then
    cp "${here}/dist-files/setup.yaml" .
    echo "dist-files/setup.yaml : link failed."
    link_fail=1
fi
if ! ln "${here}/py/src/dist_root/scoter.py" scoter ; then
    cp "${here}/py/src/dist_root/scoter.py" scoter
    chmod 0755 scoter
    echo "py/src/dist_root/scoter.py : link failed."
    link_fail=1
fi
if [ "${link_fail}" = 1 ] ; then
    echo "   Changes to failed-link files won't take effect until you run this again."
fi
