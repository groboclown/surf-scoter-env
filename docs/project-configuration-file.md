# The Configuration File

Surf Scoter stores its configuration in a YAML formatted file, `project.yaml`, in a `.surf-scoter.d` directory.  Everything Surf Scoter reads from your project lives in `.surf-scoter.d`: this file, and your development container directories.  The *project directory* is the one holding `.surf-scoter.d`; it's usually the root of your repository, but needn't be.  The directory's name comes from the [system configuration](system-config-file.md)'s `scoter` `values: project-files-dir`; `.surf-scoter.d` is the default, and the name these pages use.

The `scoter` tool looks for a project directory, one holding `.surf-scoter.d/project.yaml`, from the current directory (or the one given with `--project-dir`) up to the root of the repository it's in, never above it (see [Version control roots](system-config-file.md#version-control-roots)).  The file's name comes from the system configuration's `values: project-file-name`; `project.yaml` is the default.

For safety, the tools refuse to read the project file when it, or its `.surf-scoter.d` directory, is a symlink, or when the file isn't a regular file (a FIFO or device, say).

This file tells the Scoter tools which development container the project uses.  It's meant to be shared by everyone working on the project, so settings for a particular computer (such as which executables to use) belong in the [system configuration files](system-config-file.md) instead.

The file is only a suggestion: nothing in it runs until you pull it into your own configuration.  `scoter pull-project-config` copies the project's files (as committed, by default; `--working-tree` for the files on disk), checks them against your setup, and shows them in a terminal reviewer: each host command with the program it runs on your computer, the egress rules, the dev container's values and files, what the checks found, and how it all differs from your last pull and your configuration in use.  You can edit the copy while you review it, and the reviewer checks it again.  Typing `approve` stores it as your configuration, in your `verification: paths: store`, never in the project; anything else denies.  It needs a terminal.  `scoter run` runs only that configuration, staged from the store, with each host command's program from the configuration's host file (never looked up again on the `PATH`), and says when the project's files have changed since your last pull.  To change your configuration, `scoter unlock` gives you a copy to edit and run, and `scoter lock` reviews and stores it; `scoter review` looks at the one in use again; `scoter switch NAME` uses another; `scoter list` and `scoter remove` manage them; and `scoter write-project-config` offers yours back to the project.  See [Setting up a project](new-project-setup.md).

You can also use this with the [scoter-host](../rust/host/) executable to describe ways the container can communicate with the host ("host bypass").  This allows you to grant very limited access to additional privileges that the container normally shouldn't do (access to credentials, the Docker daemon, and so on).  Because those actions run on the host, everything they touch on the file system is restricted to the project's clone (or a throwaway temporary directory).

**Caution!**  Only allow commands that truly need the host's privileges: a command that works inside the container, or that the user can run on the host themselves, doesn't belong here.  Don't allow `find` just because it makes things a little easier.

## Example

```yaml
# optional; how the project's files are kept, for the `scoter` script (see "Version control")
vcs: git
container:
  # The development container: a directory with a Dockerfile and dev-env.yaml,
  # relative to this file, inside .surf-scoter.d.
  dev-container-path: ./dev-env
  # Or, instead, the name of one found in the system configuration's `scoter` `path-lists: dev-containers-search`.
  # dev-container: dev-env
  # optional; where the project's clone is mounted in the container
  # (default: the dev container's `mounts: project-clone`)
  mounts:
    project-clone: /src/my-project
  # optional; suggestions for running the dev container (see "Runtime suggestions")
  runtime:
    cpus: 8
    mem-limit: 16g
    environment: {JAVA_TOOL_OPTIONS: "-Xmx12g"}
    features: [gpu]
# optional; the network destinations the container needs (see "Egress")
egress:
  - host: registry.npmjs.org
    protocol: tls
  - host: '*.pkg.dev'
    protocol: tls
# optional; the environment of every host command (see "Host command environment")
env:
  set:
    HOME: '@HOME@'
# What clients may run: one entry per allowed form of a command.
commands:
  - command: aws
    args: [s3, cp, {any: {prefix: "s3://some-name/"}}, {path: {within: cwd, access: write}}]
  - command: aws-build
    # optional; the name of the program to run on the host (default: `command`)
    program: aws
    args: [codebuild, start-build, --project-name, {any: {}}]
    # optional; added to the top-level `env`
    env:
      allow: ['AWS_*']
      drop: [AWS_SESSION_TOKEN]
      error: ['AWS_SECRET_*']
      default:
        AWS_REGION: us-east-1
  - command: docker
    args: [compose, up]
    # optional; run in the client's directory, when it matches one of these
    cwd:
      allowed-project-clone-dirs:
        - services/*
        - infra/**
```

## Version control

`vcs` is optional text (not empty) that tells the `scoter` script how the project's files are kept, such as `git`, so it can set up the project for the development container.  The host tools don't interpret it; they check that it's text, and pass it along in the universal configuration file's `project`.  Quote values that YAML would otherwise read as a number or `true`/`false`.

## The development container

The `container` section sets exactly one of:

* `dev-container-path`: a directory, relative to this file, holding the container's `Dockerfile` and its `dev-env.yaml` file (see [the developer environment Dockerfile](project-dockerfile.md)).
* `dev-container`: the name of such a directory, found in `.surf-scoter.d` itself, or else in one of the `scoter` section's `path-lists: dev-containers-search` directories of the [system configuration](system-config-file.md).  The standard installation provides `dev-env`.

The container directory, and every parent its `dev-env.yaml` builds on, must be inside `.surf-scoter.d` or one of the `dev-containers-search` directories, once symlinks are resolved.  The directory is the container's build context, so keep files you don't want in the image, such as `.env` files and keys, out of it.

`mounts: project-clone` (optional) says where the project's clone is mounted in the container, in place of the dev container's own `mounts: project-clone` (`/src/my-project`, say, rather than `/project`).  It's a container path, held to the same rules as the dev container's mount points (see [the `dev-env.yaml` file](project-dockerfile.md#the-dev-envyaml-file)), and it can't be at, or inside, the container's other mounts.  It only moves where the container sees the clone: on the host, the clone is always the setup's `project-state: paths: project-clone-dir` itself.

The `dev-env.yaml` file says how to run the container, including where the broker is inside it (`broker-bin`).  The command that starts the broker comes from the system configuration's `docker` section (its `runs: broker` key).

### Runtime suggestions

`runtime` (optional) suggests how to run the dev container: more memory for a large build, say, or a GPU.  It's only a suggestion.  Each developer's pull, lock and review writes it into their own [settings file](contributors/user-owned-project-files.md#the-settings-file), and the review shows the result.  Each developer's values there win, and they can decline any suggestion.  A run applies each remaining suggestion only within the limits of the developer's `dev` variant (`scoter compose show`).  One outside them isn't applied, and the review says so.  Every key is optional:

| Key | Value | In the compose file |
| --- | --- | --- |
| `cpus` | a number above 0 | `cpus` |
| `mem-limit` | a size, such as `16g` | `mem_limit` and `memswap_limit` |
| `pids-limit` | a whole number above 0 | `pids_limit` |
| `shm-size` | a size | `shm_size` |
| `read-only-root` | `true` or `false` | `read_only` |
| `environment` | variable names to text | `environment` |
| `tmpfs` | a list of `{path, size}`, each path a container path | size-limited `tmpfs` mounts |
| `features` | names features provide, such as `gpu` | the feature each developer's installation provides it with |

Sizes are a number with an optional unit (`k`, `m`, `g`, `t`, with or without `b`), with no spaces.  No text may have a `$`: values are taken as written.  Nothing else can be suggested.  There's no raw compose, and no devices, capabilities, mounts, ports or variants.  A suggested feature names what's needed (`gpu`), not how to provide it.  Each developer's installation maps the name to the one feature file that `provides` it, such as `gpu-nvidia`.  When none provides it, or more than one does, the developer chooses.

## Egress

`egress` lists the network destinations the development container needs.  The rules say what's needed, not how a gateway provides it; the gateway enforces what it can of each rule, and refuses to start with a rule it can't enforce.  The standard gateway (Squid) enforces `tls` rules on port 443; it refuses `http`, `https`, `secrets` and other ports for now.  The Envoy gateway enforces `tls` rules on any port the setup lets out, and `https` rules, with their methods and secrets, for hosts named exactly; it refuses `http`, and fills a secret only into a request's header values.  Each rule has:

* `host` (required): a host name, such as `registry.npmjs.org`, or `*.` and a host name for its subdomains (`*.pkg.dev` allows `us.pkg.dev`, not `pkg.dev` itself).  Lower-case letters, digits and `-`, in at least two parts.  No IP addresses.  Write a name with non-ASCII letters in its `xn--` form, so the file says exactly what the review shows (a Cyrillic `a`, `\u0430`, in `github.com` can't hide).  A bare `*` is refused, and so is `*.` on a top-level domain (`*.com`), or on a domain where anyone can have a name (`*.github.io`, `*.co.uk`; the system configuration's `verification: value-lists: egress-refused-wildcards`).
* `protocol` (required):
    * `tls`: a TLS connection, such as HTTPS, that the gateway sees only the host name of.
    * `https`: HTTP over TLS that the gateway looks inside, so it can enforce `methods`.  It needs a gateway that does that; the standard one doesn't.
    * `http`: plain HTTP.  Anyone between you and the host can read and change it, downloads included, so prefer `tls`.
* `port` (optional): 443 for `tls` and `https`, 80 for `http`, by default.
* `methods` (optional, `http` and `https` only): the HTTP methods allowed, in upper case, such as `[GET, HEAD]`.  A `GET` still carries data in its address and headers, so this limits what the container can do (no uploads, say); it doesn't stop it sending data out.
* `secrets` (optional, `https` only, on a host named exactly): the names of the secrets the gateway may put into requests to this host, such as `[GITHUB_TOKEN]`.  Each is an upper-case letter, then upper-case letters, digits and `_`.  Inside the container, a tool sends the placeholder `{{seekrit:GITHUB_TOKEN}}` (a form kept from the former seekrit gateway) where the value goes (in a header), and the gateway replaces it with your value on the way out, only toward this host.  The container never holds the value.  The values are yours: they come from your secret store (the system configuration's `project-state: paths: secret-store`), never from the project, so a project can ask for a secret but gets one only if you've put it there.  The rule must be on a port in the system configuration's `dev-env: value-lists: network-gateway-tls-ports` (443 by default).  The review shows which secrets go to which host, and it's a change to review when that changes.  It needs a gateway that looks inside TLS (the Envoy gateway): the standard one (Squid) refuses a rule with `secrets`.

## Host commands

`command` is the name the client was run as in the container.  `program` is the name of the program the host runs (by default, the same as `command`).  Both are names, never paths: the host finds the program by its name, through your system configuration's [`command-map`](system-config-file.md#host-command-checks), or else on its `PATH`.  A name is ASCII without spaces or control characters, doesn't start with `-`, and has no `/`, `\` or `:`, and isn't a Windows device name (such as `NUL` or `COM1`).  A request is allowed by the first entry with that command whose `args` match (and whose current working directory (`cwd`) allows the client's directory, when the entry has one).

Without `cwd`, the process runs in a new temporary directory.  With `cwd`, it runs in the host directory matching the client's working directory.  That directory must be inside the project clone once symlinks are resolved, and its resolved path must match one of the `allowed-project-clone-dirs` patterns:

* Patterns are relative to the project clone; `.` is the clone itself, and a leading `./` is allowed.
* `*` matches any characters within one directory name, and `?` matches one character.
* `**`, as a whole directory name, matches any number of directories, including none: `infra/**` allows `infra` too, and `**` allows the whole project clone.
* Quote patterns that start with `*`; YAML reads a bare `*...` as an alias.

`args` is a list of tokens, matched one-to-one against the client's arguments.  A string token must match exactly.  A map token is a placeholder, `any` or `path`.

`any` matches a value, with these options:

* `prefix`: the value must start with this text.
* `allow-leading-dash`: allow values starting with '-' (normally refused, so a placeholder can't be used to slip in an option).  Text given in `prefix` doesn't count; only the part the client chose is checked.
* `allow-empty`: allow an empty value (or nothing after the prefix).

`path` matches a file path.  `within` says where it may be:

* `{path: {within: cwd, access: read}}`: at or below the client's working directory.
* `{path: {within: project-clone, access: write, allowed: [build/**, '*.txt']}}`: in the project clone, matching one of `allowed` (patterns like `allowed-project-clone-dirs`, but they may name files too).
* `{path: {within: temp}}`: a throwaway file in a temporary directory, deleted when the process exits.  The client's value only picks the file name, and only with `keep-name: true`; otherwise the name is generated.  Kept names may not contain separators or characters Windows refuses, nor be `.`, `..` or a Windows device name like `NUL`.

A file in the project clone is never given to the host program by its path in the clone: the container could change what that path leads to while the program runs.  Instead it goes through a private temporary directory, under its own name (so its extension is kept), and `access` (required for `cwd` and `project-clone`) says which way:

* `read`: the file is copied there before the program starts.  It must exist.
* `write`: the program writes it there, and it's put back into the project clone when the program exits.  It may not exist yet, as long as its directory does.
* `read-write`: both.  It must exist.

So the program sees only the file, not the files next to it, and a file it writes appears in the project clone when it exits, not as it writes.  If the file can't be put back (its directory is gone, say), the command exits with 125, and says why on its standard error.  Only files: a directory can't be a `path` argument.

Client paths are relative to the client's working directory, or absolute container paths; either way they must be inside the project clone's mount.  They're taken as written, with `.` and `..` worked out, and no name on the way may be a symlink, not even one that stays in the project clone.  Paths in the persistent store, or anywhere else in the container, are refused: there's no host directory to map them to.  `allow-leading-dash` is also a `path` option.

## Host command environment

A host command starts with an **empty** environment: it doesn't get the host's environment variables, and it gets none of the container's unless you allow them.  The `env` blocks say what it gets.  A top-level `env` applies to every command, and a command's own `env` adds to it.

```yaml
env:
  allow: [LANG, 'LC_*']
  drop: [LC_IDENTIFICATION]
  error: ['AWS_SECRET_*']
  set:
    HOME: '@HOME@'
    PATH: '@PATH@'
  default:
    LANG: C.UTF-8
```

All four parts are optional:

* `allow`: the container's variables that come through, as name patterns.
* `drop`: name patterns of allowed variables that don't come through after all.  For example, `allow: ['AWS_*']` with `drop: [AWS_SESSION_TOKEN]` passes every `AWS_` variable but the session token.
* `error`: name patterns that refuse the request when the container sends a matching variable, whether or not it's allowed.  Use this for values the container should never have, such as credentials.
* `set`: variables always set, whatever the container sends.
* `default`: variables set when the container's value doesn't come through (because the container didn't send it, or it isn't allowed).

In the patterns, `*` matches any characters and `?` matches one character; a pattern matches the whole name, case and all.  Quote patterns that start with `*`, as YAML reads a bare `*...` as an alias.

A command's `env` adds its `allow`, `drop` and `error` patterns to the top-level ones, and its `set` and `default` values replace the top-level ones of the same name.

`set` and `default` values can refer to the [system configuration](system-config-file.md) as `${section:key}`, which gives a `paths` value, the program found for a `programs` value, or a `values` value.  That keeps settings for a particular computer out of this shared file.  `$${` stands for `${`.  A reference to something that isn't set is an error when the configuration is loaded.

`@NAME@` is the host's `NAME` environment variable, as `scoter-host` sees it when it starts (it's left as written in the universal configuration file, which another program makes):

* On Windows hosts, the name is matched without regard to case, as Windows does (`@PATH@` finds `Path`).
* When the host doesn't have the variable, it's the system configuration's `host` section's `NAME` key, matched exactly, if that's set.  So each computer can supply values its environment doesn't have.
* Otherwise it's empty.
* `NAME` is letters, digits, `_`, `(` and `)`.  Any other `@` is kept as it is (so `me@example.com` is fine), and `@@` stands for `@`.
* YAML can't start a plain value with `@`, so quote such values: `HOME: '@HOME@'`.

So a command that needs the host's `HOME` or `PATH` must be given them with `set`, as in the example above.  The command's program is found by its name on the host (see [Host commands](#host-commands)), whatever its environment says.

## Keys

Keys are kebab-case.  Unknown keys are rejected, so typos don't silently fall back to defaults.

No key or value can have a control character, such as a newline or a tab: none of them needs one, and a newline in a value could look like another line when you review the file.  Duplicate keys are refused, and so are YAML merge keys (`<<`), which the tools don't apply.  YAML aliases (`*name`) are expanded, within a limit, so a file can't grow into something huge.
