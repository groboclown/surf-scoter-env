# User Guide

For details on specific features, see the subsections:

* [Your user-wide setup file](system-config-file.md)
* [Setting up a project to work with Surf Scoter](new-project-setup.md)
    * [The per-project configuration file](project-configuration-file.md)
    * [Making a custom project container](project-dockerfile.md)
* [Secrets, and seeing the network](secrets-and-netlog.md): the seekrit gateway, which fills in your credentials without the container holding them, and `scoter netlog`
* [Cleaning up after Surf Scoter](cleaning-up.md): old runs, project clones, persistent stores, configurations and images
* [The interactive shell](interactive.md): `scoter interactive`, to run the environment, forward ports into it, and stop it all at once

Here's some guides on working with different environments:

* [Running Surf Scoter on Windows in WSL2](through-wsl.md)

## General Notes

### Running a Service

If your project that you run within a Surf Scoter container runs as a service, then you need to set up a special network proxy, because the container does not allow listening to outside service connections.

The `listen` command of [the interactive shell](interactive.md) does this for you.  In a `scoter interactive` session in the project directory, with the environment running (or started from the session with `run`), this forwards the container's port 9090 to port 9091 on your computer, until you `kill` it or the session ends:

```
scoter> listen 9091 9090
```

To do it by hand, say that `scoter run` reports that the generated container is `scoter-my-project-c12345`.  You can then open a local port forward from within the container's port 9090 with a localhost port 9091:

```shell
ssh -N -L 127.0.0.1:9091:127.0.0.1:9090 scoter-my-project-c12345
```

This allows you to then run `curl http://localhost:9091` to connect to the container's service.
