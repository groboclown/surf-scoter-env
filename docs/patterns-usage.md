# Some General Usage Patterns

Setting up your [user configuration](system-config-file.md) and each [project's setup](new-project-setup.md) can take up a lot of the air around using Surf Scoter.  However, what's most important is how you go about using it once it's all configured.  Well, second most important - [keeping it secure](patterns-lockdown.md) is most.


## Daily Task

When you start your time working on a project, you'll want to start up the dev environment, initialize any additional features that you'll need, start your IDE connected to the environment, and get working.

You'll probably find it helpful to create in the project a startup file named `.scoter-init`, where you collect in it all the commands you normally run at startup.

To perform your tasks, run `scoter interactive --init .scoter-init` in the project directory.  That starts up the interactive shell and initializes `scoter` with all your normal setup commands.

Note that if you change your project or user configuration, you may need to either restart the dev environment, or perhaps even restart the `scoter interactive` session.

### Start the Dev Environment

To start the dev environment and wait for it to finish launching before allowing another command to run:

```
run --policy-mode warn
wait-env
```

### Access a Service

If the dev environment runs a service that listens on a port that you want to test:

```
listen 9090 3000
```

This will allow you to connect your browser (or other client) to local port 9090, which will forward to the dev environment's port 3000.

### Use the Dev Environment As a Shell

You can run `ssh` to log into the container and use its shell in your terminal.  The `scoter interactive` shell doesn't provide this functionality, you need to run this from a separate host shell (that's intentional).

```shell
ssh HOSTNAME
```

### Push And Pull Commits

In modern development, you have a version control system (VCS).  Surf Scoter expects the project that you run in your dev environment to be VCS backed, and provides helpful commands to use it *safely*.

***Safely*** is the key here.  It's very easy to accidentally use your VCS in such a way that it runs commands in the wrong context, specifically dev environment files run on your host.  To avoid that, the interactive shell makes it easy.

If you forget which direction these mean, remember that your `scoter` commands, including stuff you run through `scoter interactive`, run *on your host*, so the commands reflect the actions from the host's perspective.

**New changes came in.**  Someone pushed up some changes, and you want to use them.

1. You first use your host command to pull in the changes (e.g. `git pull`).
2. Then, put those into the dev environment.  From the interactive shell just use `push`, or, from the project directory `scoter push`.
3. **For Git**, the push command copies the updates into the dev environment's `origin` remote.  This means, from the dev environment, you can pull in those changes with `git merge origin/main`  (or whichever branch you need).

**Get your yummy changes.** You did work in the dev environment, and now it's time to extract them into your host for upload.

1. In the dev environment, commit the work as usual.  **For Git**, use `git commit`.
2. On your host, you can run `fetch NAME` from the interactive shell, or `scoter fetch NAME`.  This will copy over the branch named `NAME` from the dev environment into `scoter/NAME` (e.g. from `main` into `scoter/main`).

   **Security side note:** For Git, this doesn't create a `scoter` remote, as that leads to the potential for running dev environment files in your host through the dev environment hooks.  While the fetch could also copy over tags, that leads to a different security issue; Git gives tag names a priority, so if it brought over a tag named `main`, that would take priority over the host branch named `main`.

   For each branch you name, the fetch lists the changed files that deserve a closer look before you merge: symlinks, submodules, executables, files with odd names, and build, CI, package and editor files (`.surf-scoter.d` included).

   If you have a lot of branches to pull over, you can leave off the `NAME` argument, but then Surf Scoter won't highlight any files to take interest in.
3. You can review the commits you brought in from the dev environment with `fetch --show NAME`.

   With git, you can also run `git diff HEAD...scoter/main`.
4. When you're satisfied with the changes, you can run on your host `git merge scoter/main`.  To look over the result before it's committed, use `git merge --no-commit --no-ff scoter/main`, then `git diff --cached`.

**Without Git (the file VCS).**  A project with `vcs: file` has no commits, so the same steps work on files, and always in two steps:

1. `fetch` (or `scoter fetch`) copies the dev environment's files into a private snapshot, and lists the riskier changes.  `fetch --show` shows them as a diff.
2. `merge` (or `scoter merge`) prints the plan, then brings the changes into your project.  Try `scoter merge --dry-run` first; `--tool interactive` asks about each file.  It never makes symlinks, never touches `.scoterignore`, deletes files only with `--delete`, and keeps every file it replaced.  See [Merging with the file VCS](security/files.md#merging-with-the-file-vcs).

For Git, there's a bit of oddness you may have noticed.  Your usual `git pull` then `git push` operations in the dev environment are different.  You need your `git pull`, but you skip out the `git push` and instead use `scoter fetch` from the host.  Running `git push` in the dev environment causes an error.

### Extract Logs

To copy out the test log files onto your local computer for sharing with other people:

```
fs-get /opt/tests.log /tmp/
```

This copies the file `/opt/tests.log` out of the dev environment into `/tmp/tests.log` on your local computer.

### Access a Locally Downloaded File

Because the dev environment has strict network restrictions, you may find yourself needing to download something on a one-off basis.  Rather than shutting everything down, adding in the host rule, starting it up, downloading it, then restarting with that host disabled, you can download it from your host and push it into the dev environment.

```
fs-put /home/me/Downloads/records.csv /tmp/
```

This copies your `records.csv` file into `/tmp/records.csv` in the dev environment.

### Stop the Dev Environment

When you're finished with the dev environment, you can stop it:

```
kill-env
```


## Project Setup

When you start on a new project, and you want to configure Surf Scoter to work with it, you have several approaches.  Full details are in the [new project setup guide](new-project-setup.md).  Once you set it up, you can [tweak the configuration](#iterating-on-the-configuration).

### The Project Has Hints

A project can provide a `.surf-scoter.d/project.yaml` file with *recommendations* on how to use the project from within Surf Scoter.  However, these are just recommendations because otherwise you'd be trusting the project.  It's up to you to make the Smart and Safe Choices.

From the project directory, you can use the `scoter pull-project-config` command to integrate those suggestions into your project configuration.  Because you're pulling in their suggestions, this isn't simple.  You need to review all the settings and code that they want to do.

Start by seeding your configuration with the suggestions:

```shell
scoter pull-project-config seed [--ref REF | --working-tree]
```

That will give you an unlocked configuration to examine and alter to fit your needs.

Then, you can run:

```shell
scoter pull-project-config analyze WORKDIR-ID
```

to review the configuration with Surf Scoter.  If it outputs too much data, you can pass in the `--output FILE` arguments to send it to a file to review.

When you're satisfied with it, you can approve the configuration:

```shell
scoter pull-project-config approve WORKDIR-ID ANALYSIS-ID
```

### Start from a Template

If the project doesn't have a recommendation, or you want to ignore it, you can instead initialize the project configuration from a template.  From the project directory, run:

```shell
scoter init
```

to use the default template, or

```shell
scoter init NAME
```

to use the `NAME` template (you can find them in the Surf Scoter installation directory `templates` or in your `$HOME/.config/surf-scoter.d/templates` directory).


## Iterating on the Configuration

Your project configuration may require tweaking.  That's fine.

### Unlock the Config

In order to alter the project configuration, run:

```shell
scoter unlock
```

You can then edit the project files in the declared location.  You may need to stop and restart the environment to have it pick up changes.

### Lock When You're Done

It's tempting to keep the configuration unlocked for tweaks whenever you need.  However, that can lead to unintentional modifications or loosening of the security profile.  Locking the configuration also gives Surf Scoter and you a chance to work through potential weaknesses in the configuration.  It also allows you to [switch between configurations](#switch-between-configurations) and [revert](#whoops) when you make a mistake.

```shell
scoter lock
```

### Whoops

If you made a mistake, you can throw away that work and go back to what you had before the unlock:

```shell
scoter lock --revert
```


## Switch Between Configurations

Sometimes, you have different ways of working on a project, or you want to test out different configurations.

### Copy the Current Configuration

Sometimes, you want to make a tweaked version of the configuration that you want to swap to sometimes.  Say, one configuration is for the Java and the other is for the C++, and each one has different IDE and other setups that you'd rather not mix.

First, unlock your current configuration to allow you to tweak it:

```shell
scoter unlock
```

After you make your edits (or, maybe you just want a copy and don't edit), save it to a new configuration name:

```shell
scoter lock --name NEW_NAME
```

The old one will still exist, and you can swap back to it.

### Incorporate Different Project Suggestions

If the project includes an updated `.surf-scoter.d` directory, or you switch to a different branch that has a different directory, then you can use the [`scoter pull-project-config`](#the-project-has-hints) workflow, finishing on `scoter pull-project-config approve --name NAME` to save it under a different name.

### Swap to a Different Config

Note you need to [lock your configuration](#lock-when-youre-done) before you can switch between them.

```shell
scoter switch NAME
```

### Finished With a Config

Done with that configuration and want to clean up disk space?

```shell
scoter remove NAME
```
