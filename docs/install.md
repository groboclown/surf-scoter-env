# Installation and Initial Set Up

To prepare your computer for using Surf Scoter, you'll need to:

1. Ensure you have the [prerequisites](#requisites) installed.
2. Either [install from a download](#install-from-a-download) or [from source](#install-from-source).
3. Set up your [user environment](#basic-user-setup).


## Requisites

To run Surf Scoter, you'll need:

* A computer running Windows, Mac, or Linux.
* Python 3.12 or later installed on it.
* An SSH client installed, such as openssh.
* A container technology running on it, like Podman or Desktop.


## Install from a Download

**Surf Scoter is still pre-release, so you need to install it from source to get it running.**

When you've downloaded the archive for your computer type, you'll need to extract that into an installation directory.

You may find it helpful to add the `scoter` file at the root of the installation directory into your `PATH`.


## Install from Source

To run from source, you'll need not only the above requisites, but you'll also need to install `cargo`, the Rust tool chain.

1. Either pull from git, or download and unpack the tarball from GitHub, into a fresh directory.
2. Inside the directory, run `build-scripts/mk-install.sh surf-scoter-installer`.  This will create the file `surf-scoter-installer.zip` (if you're on Windows) or `surf-scoter-installer.tar.gz` (for all other platforms).
3. Follow the [install from a download directions](#install-from-a-download) above, referencing that created file.

If you're looking to help develop Surf Scoter, then the [contributor's guide](../CONTRIBUTING.md) will help you set up your local install to work that way.


## Basic User Setup

With the distribution downloaded and unpacked into the installation directory, you should then prepare your environment with:

```shell
scoter user-setup
```

If that doesn't start correctly, then either you don't have Python 3.12 or better installed, or you don't have the Surf Scoter installation directory in your `PATH`.

This will examine your environment and interactively help you configure it for use with Surf Scoter.  It won't perform any actions unless you tell it to.  It's also safe to rerun if you don't like what you chose.  Note that you only need to run this once, and the `scoter` command will let you know if there exists some settings that it can't use.

From here, you're ready to get running with Surf Scoter!

* [Configure a project](new-project-setup.md)
* [Your personal configuration](system-config-file.md)
* [Security In Detail](security/README.md)
