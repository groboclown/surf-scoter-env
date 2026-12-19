# Integration Tests

End-to-end runs of the `scoter` tools, from a pull to a running environment, with sample projects.  `make test` doesn't run them, as some build images, pull from the network and start containers.  They have their own targets: `make integration-tests-local` runs the ones that start no containers, `make integration-tests` runs them all, and `make integration-test-NAME` runs one (`make integration-test-03-run-and-kill`).  Each first builds the debug host tools, and passes `IT_CONTAINER_TOOL` (below) on.  The [Integration workflow](../.github/workflows/integration.yml) runs them on each pull request: the local tests in one job, and each container test in its own, with Podman (or Docker, when it's run by hand).

Each test is a directory with a number in front of its name, holding a `run.sh` and the sample files it uses.  Run one from anywhere:

```shell
./integration-tests/01-pull-and-remove/run.sh
```

It prints each step, and ends with `PASS` or `FAIL`.

## What they need

* The debug build of the host tools: `cd rust/host && cargo build`.
* For the tests that build the distribution's `dev-env` image: the network, to fetch `rust/container` at the commit its Dockerfile pins (`SCOTER_COMMIT`).
* `python3`, `git`, and `script` (from util-linux, to give the pull's reviewer a terminal).
* For the tests that run containers (`03`, `07`, `08`, `09`, `10`, `11`): the container tool, with `compose`, and the network.

## The sandbox

A test never touches your own setup.  Each one makes a private temporary directory (under `TMPDIR`), and runs the tools with `HOME` set inside it, so their setup file, ssh key and configuration, state, verified store and unlocked copies all go there.  Its distribution is this checkout: the debug binaries, the scripts (`py/src/dist_bin`), the containers and `dist-files`' defaults and templates are linked in, and the distribution's `setup.yaml` and `scoter` are copied.  The sample project is copied into the sandbox too (as a Git repository, for the tests that need one), so the tests don't write into this repository.

The container tool is the exception: the sandbox's setup runs it through a small wrapper with your own `HOME`, so it uses your image store and registry logins, rather than pulling every image again.  The containers it starts are named after the sandbox's environments, and the tests stop them.

The sandbox is removed when the test ends, unless it fails (it says where it is, to look at), or `KEEP_SANDBOX=1` is set.

| Variable | Default | What it does |
|---|---|---|
| `KEEP_SANDBOX` | (unset) | Set to keep the sandbox after a passing test. |
| `IT_CONTAINER_TOOL` | `docker` | The container tool to run: `docker`, `podman`, or anything that takes their commands.  The tests tell the frame it's Podman (for its `keep-id`) only when the tool's `--version` says so: if you run Podman under another name, such as a `docker` alias or wrapper, give `IT_CONTAINER_TOOL=podman`, or the dev container's user can't write the project clone. |
| `IT_RUN_TIMEOUT` | `1800` | How long `03`, `07`, `08`, `09`, `10` and `11` wait for the environment to start, in seconds.  The first run builds the images. |

## The tests

* **`01-pull-and-remove`**: the run refuses a project with no configuration; `scoter pull-project-config` without a terminal approves nothing; then the pull's plumbing: `seed` (a working directory of `files/` and `host.json`), `analyze` (the setup refuses the project's shell), `approve` refused, the copy edited, `changed` naming the file, the old analysis refused, a new one approved; `scoter list`; `scoter remove $(scoter list -q)`.  No containers.
* **`02-re-pull`**: pulls a project (as committed), and changes it.  A run still builds the configuration in use, and says the project's files changed since the last pull; a pull of the committed files finds nothing new; `--working-tree` pulls the change, flagging what isn't committed, and keeps the old configuration as `default.previous`, which `scoter switch` goes back to.  No containers: the container tool is a stand-in that keeps what a build was given, and fails it.
* **`03-run-and-kill`**: `scoter user-setup`, pulling a project that uses the distribution's `dev-env` container, then a real `scoter run`.  Once the environment is up, it checks that the gateway lets out the allowed host (`registry.npmjs.org`) and not another (`example.com`), and that `scoter netlog` reads both from Squid's log, suggesting a rule for the refused one.  It checks the run's gateway CA: private while it runs, trusted by an ssh session, never given to Squid, and gone after the kill.  Then it kills the run as a crash would, leaving its containers running, and checks that `scoter kill` stops them and forgets the environment.  With hooks and configuration planted in the clone, as a container could, a second run gives the clone the project's new commit from the bundle, `scoter push` gives the running container a new commit, and `scoter fetch` brings the container's branches back as `scoter/BRANCH`, without its tags or a Git remote, refusing a refspec as a branch name; after a second kill, it fetches from the kept clone.  None of it runs anything planted in the clone.
* **`04-lock-and-unlock`**: pulls 02's sample project, unlocks it, edits the copy, and runs it (with the unlocked warning); a pull and a push refuse while unlocked; `scoter lock --revert` asks, then throws the edit away; an edit is locked, with a settings file that chooses the Envoy gateway and two CPUs, replacing the configuration it came from, and `scoter compose show` shows them; `scoter write-project-config --yes` writes it into the project (not the host file or the settings file), and the next run doesn't take it for a change; `scoter review` approves it again, keeping the settings file.  No containers, as in 02.
* **`05-cleanup`**: pulls 02's sample project, then moves it and pulls it again, and leaves a run's files, a project state directory, a persistent store and an image behind.  `scoter cleanup --dry-run` lists them; without a terminal or `--force`, and answering no, nothing goes; `--force` removes the run's files and the gone directory's configuration, but not the project state, store or image; `--project-state --persistent-stores --images` removes those too.  No containers: the container tool is a stand-in that lists one image and one volume, and records what it's asked.
* **`06-init`**: `scoter init` refuses a project with its own files; for one without, it starts a configuration from the distribution's template without writing into the project; a run uses the unlocked copy; `scoter lock` stores it, finding the project by its configuration; the first `scoter write-project-config` creates the project's files directory.  No containers: the container tool's builds fail.
* **`08-envoy-gateway`**: `03`'s run with the Envoy gateway in place of Squid, chosen by the user's setup, for a project that reads `registry.npmjs.org` (`https`, `GET` only) and passes `*.github.com` through.  The gateway's configuration has a certificate for the read host, never the CA's key, and its `/user-space/ca` is empty.  From an ssh session in the dev container: the read host works through the gateway's certificate; a `POST`, or a request naming another host on its connection, gets the gateway's 403; `api.github.com` is passed through; `github.com`, `example.com`, `registry.npmjs.org:8443`, and plain HTTP to `registry.npmjs.org` are refused by Envoy's routes (404, `NR`), with no upstream (Envoy never resolved them); a slow download outlives Envoy's default route timeout.  `scoter netlog` reads Envoy's log: the requests it read, and a rule for each refused host.  `scoter kill` stops it all.  Needs the container tool and the network, as `03` does.
* **`09-envoy-secrets`**: `03`'s run with the Envoy gateway filling in secrets, chosen by the user's setup with its `network-gateway-post-start` (`gateway_postrun_envoy.py`), for a project that passes `pypi.org` through and lets the gateway read `api.github.com`, filling in `GITHUB_TOKEN` from the user's secret store with its secrets filter.  The gateway's configuration has the filter and its inject socket, never the value.  From an ssh session in the dev container: the session has the placeholder, never the value; the GitHub request gets the secret in its header (the access log's `injected` says so; GitHub answers 401 for the made-up value); a `POST`, a placeholder in the path, and a secret the rules don't name get the gateway's 403; `example.com` is refused.  The container tool's `inspect` and `logs`, the run's log and the gateway's configuration never show the value, and `scoter netlog` shows the secret put in, by name.  After `restart`, a placeholder gets 503 until `scoter gateway-post-start` gives the secret again; a second one is refused, as the gateway already has it.  `scoter kill` stops it all.  Needs the container tool and the network, as `03` does.
* **`10-compose-settings`**: a project suggests a runtime (`container: runtime`: CPUs, memory, an `shm-size` beyond the `dev` variant's range, an environment variable and the `gpu` feature).  The pull merges the suggestions into the configuration's settings file, and `scoter compose show` says what became of each: applied, refused outside the variant's rules, or unmapped because two features provide `gpu`.  `scoter compose check` stops on their risks in the `stop` mode, and runs in `warn`.  A variant copied with `scoter compose copy`, whose original then changes, warns, and `scoter compose diff` shows the change.  A real `scoter run --policy-mode warn` then applies the suggestions: compose accepts the file it assembled (`compose config`), the dev container has the suggested CPUs, memory and environment variable, and `scoter kill` stops it.  `scoter compose merge` refuses without a terminal, and while unlocked.  Unlocked, the settings file chooses `gpu-cdi` and declines `cpus`, and the lock keeps both.  The project then changes its suggestions, and the next pull, and a `scoter compose merge`, merge them again around the developer's own.  Needs the container tool and the network, as `03` does.
* **`11-file-vcs`**: `03`'s run for a project with `vcs: file` and no Git.  The clone leaves out the project's `.env`, the `.scoterignore`d `local/`, and your own symlink out of the project.  The container then edits, adds and deletes files, and plants what an attack would: a symlink out of the project, one to a host secret, its own `.env`, an emptied `.scoterignore`, and a setuid file.  `scoter merge` before a fetch fails.  `scoter fetch` keeps a snapshot and names the `Makefile` and the symlink in its report; `--show` shows the symlink's target, never the secret.  `scoter merge --dry-run` writes nothing; `--no-commit`, then `--continue`, brings in the edits and additions, refuses the symlinks, `.env` and `.scoterignore`, keeps the deleted file, and drops the setuid bit.  A second round turns a symlink into a directory and writes through your own symlink's name: the merge refuses the write through your link, and deletes only with `--delete`.  Nothing is ever written outside the project.  `scoter kill` stops it.  Needs the container tool and the network, as `03` does.

## Adding a test

Make a directory with the next number, and a `run.sh` that sources the shared functions:

```shell
#!/bin/sh
. "$( dirname "$0" )/../common/lib.sh"

it_init                                   # the sandbox
it_project "${IT_TEST_DIR}/project" git   # copy in the sample project (as a Git repository)
it_approve pull-project-config            # pull it, approving the review as it stands
scoter list > "${IT_SANDBOX}/list.log"
it_expect "${IT_SANDBOX}/list.log" "some text"
it_pass
```

[`common/lib.sh`](common/lib.sh) has the rest: `it_overlay` (copy changed files over the project), `it_expect_not`, `it_say`, `it_fail` and `it_require`.  Keep each test's files in its own directory, and the shared scripts in `common`.
