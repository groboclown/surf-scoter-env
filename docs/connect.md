# Connecting to the Dev Environment

After you have [installed Surf Scoter](install.md), set your [user settings](system-config-file.md) to taste, [added the project](new-project-setup.md), [locked it down](patterns-lockdown.md), and [started it](interactive.md), you're ready to connect.

The following commands assume you use `podman`.  If you use `docker`, then switch the command execution to instead be `docker`.

When you launch the environment, scoter will tell you the container's hostname: `scoter-` and the project's id, such as `scoter-my-project-c593c7ec2d55`.  You use this as the connection ID.  Each running environment has its own entry in your `~/.ssh/config`; when it stops, scoter asks whether to remove it (see `ssh: values: config-cleanup` in [the setup file's documentation](docs/system-config-file.md)).

## Direct connect to the container

Connecting to the container is direct:

```shell
podman exec -it HOSTNAME /bin/bash
```

## Connect through SSH

Part of the `scoter` setup configures your user SSH so that you can just run.

Means you can run:

```shell
ssh HOSTNAME
```

without opening a port into the container.

This SSH capability allows you to take advantage of newer IDE features that allow for remote environments.

## Connect through VS Code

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

## Connect with Zeditor ("zed")

The zeditor ("zed") editor allows for connecting to remote projects.  *Note that it still performs IDE actions from your local computer, such as running your IDE extensions.*

Zed will attempt to make connections to some sites, but it's fine to prevent those.

From the IDE:

1. Use the "projects: open remote" palate command.  That presents a dialog for adding a connection, and opening a project from the list of registered connections.
2. Select "Connect SSH Server", and enter the SSH command that the `scoter run` outputs as the connection command (e.g. `ssh scoter-proj-d65ab96fd90f`).  If that worked successfully, you'll now have the dialog include the connection with a "Open folder" setting.
3. Select "Open folder" for the dev environment container, and select the project folder (usually `/project`).


## Connect through JetBrains "Pro" IDEs

The JetBrains "Pro" (paid or trial) IDEs allows for connecting to a remote project over SSH.  This uses the JetBrains' "Remote Development" plugin to perform the actions, so you need to ensure you have that installed and active to perform these actions.

As a pre-requisite, you'll need the dev environment to allow downloads from some JetBrains sites.  JetBrains will try to download the IDE server components from the container, which means you need to allow them.  *I couldn't find settings to force the download through the IDE; if you find it, please submit a ticket to improve this document!*  Unlock your project, and add these settings to your `project.yaml` file:

```yaml
egress:
  # Access to the download hosts does not seem to be through
  # standard HTTP methods, so the tls protocol is used here.
  - host: download.jetbrains.com
    protocol: tls
  - host: download-cdn.jetbrains.com
    protocol: tls
  - host: resources.jetbrains.com
    protocol: https
    methods: [GET, HEAD]
  - host: www.jetbrains.com
    protocol: https
    methods: [GET, HEAD]
```

*If you're using the squid proxy, then you'll need to use `tls` as the `protocol` and leave off the `methods`.*

From the IDE:

1. Start by selecting "Connect to Remote", either from the "Projects" view in the main window, or from the "File" menu in an open project.
2. This will present you with a dialog to connect to the container.
3. The drop-down box will read from your `~/.ssh/config` file, which should include your running container.  Select it and click the "Connect" button.
4. If all that went right, you then select the project directory (default is `/project`).

You should track what else the IDE attempts to connect to in the container by running the `scoter netlog` command, or `netlog-bg` in the interactive shell.

When it finishes starting, the IDE will ask you if you trust the Surf Scoter CA certificate.  Double check that the certificate matches the one constructed for the gateway, and, if they match, approve it.
