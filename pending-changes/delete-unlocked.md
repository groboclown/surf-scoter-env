## Delete Unlocked Configurations

The `cleanup` and `remove` commands now allow for you to pass in `--force` to remove project configurations that are unlocked.  Before, this required you to first unlock the configuration before removing it.  In the case of projects that you already removed, this made the process cumbersome.

## Track Persistent Volumes and Images to Projects

Surf Scoter now tracks the persistent volumes and images created for projects along with the project directory.  This allows for the `cleanup` command to more accurately remove leftover files.

## List Disconnected Configurations

The `list` command now allows you to pass the `--gone` argument to view project configurations whose project directory no longer exists.
