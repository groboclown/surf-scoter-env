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
* [Connect to the dev environment](docs/connect.md)
* [Configuring a project for others to use](docs/project-configuration-file.md)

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
