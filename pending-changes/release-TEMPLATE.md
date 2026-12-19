# Release Checklist

First, copy this file to `pending-changes/release.md`, and then proceed to fill it in.

## Standard Release

1. Update dependencies
    * [ ] Python [`dev-requirements.txt`](py/dev-requirements.txt)
    * Rust cargo files
      * [ ] [`rust/container`](rust/container)
      * [ ] [`rust/host`](rust/host)
      * [ ] [`containers/network-gateway-envoy/secrets`](containers/network-gateway-envoy/secrets/).
      * [ ] [host cross image](rust/host/Cross.toml).
    * [ ] [seekrit-dev `SEEKRIT_COMMIT`](containers/network-gateway-seekrit/Dockerfile) + [patches](containers/network-gateway-seekrit/patches/).
    * Container base images.
        * [ ] [dev-env](containers/dev-env/Dockerfile)
        * [ ] [firewall-router](containers/firewall-router/Dockerfile)
        * [ ] [network-gateway-envoy](containers/network-gateway-envoy/Dockerfile)
        * [ ] [network-gateway-seekrit](containers/network-gateway-seekrit/Dockerfile)
        * [ ] [network-gateway-squid](containers/network-gateway-squid/Dockerfile)
    * [ ] [cdxgen version](Makefile)
2. Security review
    * Major and minor versions:
        * [ ] ***NO OPEN SECURITY ISSUES.*** Because of the sensitivity of this project, releases must not have open security issues.
        * [ ] Mark in the changes file any new security issues that rest on the user's side.
        * [ ] Review [`SECURITY.md`](SECURITY.md) for supported versions, updating where necessary.
    * Patch versions:
        * [ ] Mark all newly discovered security issues and resolved ones since the last release.
            * Open security issues are fine, if the patch covers at least one security issue.  This allows incremental fixes for security issues as they close, rather than waiting for all fixes to come in.
3. Bump version numbers:
    * [ ] Run `python3 build-scripts/update-version.py MAJOR.MINOR.PATCH`.  This sets [`version.txt`](version.txt) and copies it into the Cargo manifests and lock files and [`py/pyproject.toml`](py/pyproject.toml).  `make version-check` (part of `make lint`) confirms they agree.
    * [ ] [`scoter.py`](py/src/dist_root/scoter.py) when it supports the version argument.
4. [ ] `SCOTER_COMMIT` in [`containers/dev-env/Dockerfile`](containers/dev-env/Dockerfile) names a commit with the release's `rust/container`, and `make dev-env-pin-check` is quiet.
6. [ ] [Changelog](CHANGELOG.md) updated.  This should come from the `pending-changes` directory.  After updating the changelog, remove these files.  This should also be merged into the `main` branch.
5. [ ] Changes merged into the `main` branch.
7. [ ] **All builds pass.** All builds pass.  Includes lint and tests.

Then, to release:

1. [ ] Create and push into Github a tag off of the `main` branch in the format `vMAJOR.MINOR.PATCH`, with the version number matching the contents of the [`version.txt`](version.txt) file.
2. [ ] Run the `release` workflow off the newly minted tag.  This will construct a draft release for review.
3. [ ] Have stake-holder signoff on the release.
4. [ ] Mark the release as ready.

After release:

1. Change the versions to the next development version: `python3 build-scripts/update-version.py MAJOR.MINOR.PATCH-dev`

## Emergency Release

Emergency releases come from a freshly discovered security issue that requires immediate distribution of the fix.  For these, a minimum process must hold:

1. Make the patch.
2. Bump the version numbers:
    * [ ] Run `python3 build-scripts/update-version.py MAJOR.MINOR.PATCH`.  This sets [`version.txt`](version.txt) and copies it into the Cargo manifests and lock files and [`py/pyproject.toml`](py/pyproject.toml).  `make version-check` (part of `make lint`) confirms they agree.
    * [ ] [`scoter.py`](py/src/dist_root/scoter.py) when it supports the version argument.
3. [ ] If the `rust/container` required an update, then update `SCOTER_COMMIT` in [`containers/dev-env/Dockerfile`](containers/dev-env/Dockerfile) names a commit with the release's `rust/container`, and `make dev-env-pin-check` is quiet.
4. [ ] Include in the [Changelog](CHANGELOG.md) the security notices.
5. [ ] Changes merged into the `main` branch.
6. [ ] **All builds pass.** All builds pass.  Includes lint and tests.

Then, to release:

1. [ ] Create and push into Github a tag off of the `main` branch in the format `vMAJOR.MINOR.PATCH`, with the version number matching the contents of the [`version.txt`](version.txt) file.
2. [ ] Run the `release` workflow off the newly minted tag.  This will construct a draft release for review.
3. [ ] Have stake-holder signoff on the release.
4. [ ] Mark the release as ready.

Repeat for each supported version that needs a patch.

After release:

1. Change the versions to the next development version: `python3 build-scripts/update-version.py MAJOR.MINOR.PATCH-dev`
