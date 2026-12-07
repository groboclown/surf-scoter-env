# surf-scoter-env

Constructs and maintains a secure environment for local development.  It helps you keep your computer and secrets safe, even when running AI agents or tools that might pull down malware.

![logo](docs/logo.svg)

Developers need a way to run all their tooling, use their IDE of choice, and help prevent them from common security mistakes.  Due to pressure from malware and agents, the development environment increasingly needs to be treated like production from a cybersecurity perspective.  Additionally, with increasingly strict regulations and compliance requirements, we need ways to make sure we aren't putting ourselves in hot water.

Surf Scoter has you run your environment inside a container, using another container like a VPN to control network connectivity, and a small access module to enable limited external access to your host.

**Surf Scoter has your back, but it can never prevent social engineering.  In the end, the weak point is you.**

## Using Surf Scoter

Surf Scoter requires you to have Python 3.12 or better installed, and a container technology running (such as Docker or Podman).  It's written to work on Windows, Mac, or Linux.

Once you have it [installed](docs/install.md), you'll want to look at:

* [Basic usage patterns](docs/patterns-usage.md)
* [Keeping your environment secure](docs/patterns-lockdown.md)
* [Configuring your user settings](docs/system-config-file.md).  No developer environment is the same, so Surf Scoter allows for lots of configuration.
* [Initial project setup](docs/new-project-setup.md)
* [Configuring a project for others to use](docs/project-configuration-file.md)

## Security Notes

These are the things you need to do to keep Surf Scoter's protections working.  The [security documentation](docs/security/README.md) explains the reasons behind each one.


## Connecting to a Developer Environment

The following commands assume you use `podman`.  If you use `docker`, then switch the command execution to instead be `docker`.

When you launch the environment, scoter will tell you the container's hostname: `scoter-` and the project's id, such as `scoter-my-project-c593c7ec2d55`.  You use this as the connection ID.  Each running environment has its own entry in your `~/.ssh/config`; when it stops, scoter asks whether to remove it (see `ssh: values: config-cleanup` in [the setup file's documentation](docs/system-config-file.md)).

### Direct connect to the container

Connecting to the container is direct:

```shell
podman exec -it HOSTNAME /bin/bash
```

### Connect through SSH

Part of the `scoter` setup configures your user SSH so that you can just run.

Means you can run:

```shell
ssh HOSTNAME
```

without opening a port into the container.

This SSH capability allows you to take advantage of newer IDE features that allow for remote environments.

### Connecting through VS Code

With VS Code, you need to install Microsoft's [Remote - SSH](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-ssh) extension.  This allows the IDE to connect to the environment through SSH.

In order to make the IDE then perform its work in the sandbox, rather than continuing to run things on your host, make these changes in your user settings (`settings.json`):

- *Remote.SSH: Local Server Download*: set to "always" (`"remote.SSH.localServerDownload": "always"`)
    - Download the VS Code server on your computer and copy it into the container, since the container can't reach Microsoft's download servers.
- *Remote: Download Extensions Locally*: enable (`"remote.downloadExtensionsLocally": true`)
    - Download extensions on your computer and copy them into the container, for the same reason as above.
- *Remote: Auto Forward Ports*: disable (`"remote.autoForwardPorts": false`)
    - Don't automatically expose services running in the container on your computer.
    - To try out a server you're developing, use **Forward a Port** in the Ports view.  A forwarded port lets anything in the container serve content to your computer's `localhost`, so close it when you're done.

Once you have the developer environment running, you can then:

1. Run the palette command `Remote-SSH: Connect to Host...`.  It lists the hosts in your `~/.ssh/config`, where each running environment has its own entry, named after its project (such as `scoter-my-project-c593c7ec2d55`).
2. Choose the environment's host.

Some things to keep in mind:

- **Be careful with recommended extensions.**  The project can list extensions for VS Code to recommend (`.vscode/extensions.json`), and anything in the container can edit that list.  Some extensions run on your computer rather than in the container, so only install ones you'd install anyway.
- **Tasks and terminals run in the container.**  That's what keeps them contained, so don't work around it by opening the project clone's folder on your computer (see [Security Notes](#security-notes)).

### Connecting through JetBrains

***TBD***

## Running commands on the host

Some actions need privileges the container deliberately doesn't have, such as cloud credentials or access to the Docker daemon.  For these, the container can ask the host to run a command for it.  The host only runs the exact command forms you list in its configuration file, and refuses everything else.

Because these commands run on your host with your privileges, every file they're given is restricted to the project clone (or a throwaway temporary directory).  A path argument must be a file in the project clone, reached without following any symlink.  The command never gets the clone's path: it gets a private copy of the file, under the same name, and a file it writes is put back into the clone when it exits (each path argument says which, with `access`), so nothing the container does to the clone meanwhile can point the command at another file.  The command's working directory follows the same rules, and the command starts in the directory that was checked.  Host commands can't reach the container's persistent store at all: it's a container volume, not a host directory.

Some suggestions for what to allow running on the host:

- **Only list commands that truly need the host's privileges.**  If a command works inside the container, run it there.  If it's something you can run on your host yourself, do that instead.  Every command you add is a way for whatever runs in the container, such as an agent or malware, to act on your host.
- **Put hard limits on files.** If you allow, say `docker compose up` with a file that the dev container can control, then you've opened yourself up to a root escape.  It's much safer to require the files to be ones the container can't edit.  This goes for commands like `make`, `npm run`, `terraform`, `docker build`, `bash`, and other ones that allow the caller to bypass your controls.  Never allow a command that reads code or configuration from a place the container can write.
- **Pin every argument you can.**  Write arguments as plain strings where possible.  Use `prefix` on `any` placeholders, and `allowed` patterns on `path` placeholders.
- **Pass the fewest environment variables you can.**  List credential names under `error`, so a request carrying them is refused.
- **Watch what host commands print.**  Their output lands in the container, so a command that prints a token hands it to the code you were keeping it from.


## "Surf Scoter"?

Yes, Surf Scoter.  That's not a typo.  It's a [large sea duck](https://en.wikipedia.org/wiki/Surf_scoter).

## License

[MIT](LICENSE)

