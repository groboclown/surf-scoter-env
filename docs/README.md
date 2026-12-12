# User Guide

For details on specific features, see the subsections:

* [Installing](install.md)
* Your configuration:
    * [Your user-wide setup file](system-config-file.md)
    * [Setting up a project to work with Surf Scoter](new-project-setup.md)
        * [The per-project configuration file](project-configuration-file.md)
        * [Making a custom project container](project-dockerfile.md)
    * [Locking down your configuration](patterns-lockdown.md)
* [Connecting to your dev environment](connect.md)
* [Secrets, and seeing the network](secrets-and-netlog.md): the seekrit gateway, which fills in your credentials without the container holding them, and `scoter netlog`
* [Cleaning up after Surf Scoter](cleaning-up.md): old runs, project clones, persistent stores, configurations and images
* [The interactive shell](interactive.md): `scoter interactive`, to run the environment, forward ports into it, and stop it all at once

Here's some guides on working with different environments:

* [Running Surf Scoter on Windows in WSL2](through-wsl.md)
