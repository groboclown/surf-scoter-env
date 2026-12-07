# General Techniques To Keep Your Surf Scoter Environments Secure

Because Surf Scoter's primary purpose involves keeping things running safely, it incorporates many checks and best practices to keep it that way.  However, there's no silver bullet to security, and simple mistakes can lead to issues.  This document aims to guide you to some best practices and techniques to allow you to get your job done while being safe about it.

## Basic Nomenclature and Principles

Before we get into the details, it's handy to have in mind some basic security principles as they relate to Surf Scoter.

* Your local computer is the "host".  Surf Scoter builds a "dev environment" to run in a container.
* Think of the dev environment as a place where anything that lives there is at risk.
    * You may follow every single rule and nuance, but once you download something, it could potentially have issues such as malware.
    * This means don't put secrets in that environment.
    * Don't assume it has your best interests in mind.


## Don't Ignore Warnings

A really big issue with security is user fatigue.  You've seen that warning message hundreds of times, so you start to ignore *all* warnings.  If you see a warning, pay attention to it and try to resolve it.  If you find yourself looking past warnings, then that itself is a warning that you're doing something wrong.

Likewise, you can configure Surf Scoter to quiet down its messages.  Think about this.  Maybe that one thing has been vetted through multiple layers of security analysis, so you can safely disregard that message.  But is that true for all of them?  If you find that you need specific messages on specific items altered, then you should probably open a bug report to improve the reporting.

If you find yourself in a rush to finish something (deadlines can be rough), keep in mind that taking an extra 5 seconds to think about something can end up saving your computer.


## Temptation to Run Locally

Keeping your activities confined to within the dev environment can be cumbersome.  "Golly, if I extracted that one file, then I could do all kinds of things quickly..."  Yeah, stop there.  The reason you're using Surf Scoter is because you don't trust that thing, and now you want to trust it?

That said, there are some cases where you need to extract data, such as gathering log files to share with colleagues.  That's fine, and Surf Scoter has support for this.  Just put a touch of thought into it before you go trying to run things outside the sandbox.


## Keep the Network Tight

- Keep the egress rules as short as the work permits.  Prefer exact hosts (`registry.npmjs.org`) to wildcards (`*.npmjs.org`).
- Keep your IDE's automatic port forwarding off (see [Connecting through VS Code](../README.md#connecting-through-vs-code)).
- Check the gateway log now and then (`scoter netlog`).  Denied requests show what the code in the container *tried* to reach.
- If you change the network settings, recheck every [required network property](security/network.md#required-properties).  The [settings documentation](security/settings.md) has a checklist.


## Protect your own computer

- Prefer a rootless container runtime.
- On a shared computer, keep your home directory at mode `0700` or `0750`.
- Treat everything inside the container, including your own IDE session there, as visible to the code it runs.


## Review a project before you run it

A project's files (`.surf-scoter.d`) only suggest what its container can do.  `scoter run` never uses them as they are.  It runs *your* configuration, a copy you reviewed and approved with `scoter pull-project-config`, kept outside the project where it can't change behind your back.

The review is the moment that matters.  The files define how the container can communicate outside its sandbox, which means it can do things you're not ready for:

- **The project configuration file** (`.surf-scoter.d/project.yaml`) lists the commands the container may run on your host.  You can read details on do's and don'ts with this file in the [documentation](project-configuration-file.md), and in [Running commands on the host](../README.md#running-commands-on-the-host).
- **The egress rules** (`egress` in `.surf-scoter.d/project.yaml`) say where the container may connect.
- **The dev container's `Dockerfile` and `dev-env.yaml`** build and run the container.  Look for multi-line values in `dev-env.yaml`, a final `USER` other than an unprivileged user, and downloads in `RUN` steps.

When the project's files change, the next run says so; `scoter pull-project-config` shows you what changed, and nothing changes what you run until you approve it.  Treat changes that come back from the project's clone the same way, before you commit them.


## Don't run git or your IDE on the project clone from your host

<!-- Editor note: this should be broken into two sections, one for the IDE and one for VCS. -->

Part of running Surf Scoter clones your project into a directory of its own, the *project clone*, which the dev container works on.  This allows the dev container to make alterations to it without affecting your local copy.  The container's other files, such as its IDE server and caches, are kept in its *persistent store*: a container volume, not a directory on your host.

While this helps keep a strong security setup, you need to bring those changes back into your local copy.  However, you need to take care here.  If an agent or malicious package modified the hooks in that directory, then running commands there could trigger them to run on your host computer.

For strongest safety, treat the project clone as untrusted from the host side:

- Use your IDE through its remote connection to the container, not by opening the project clone's folder on the host.
- Bring changes back by fetching from the project clone into your own repository, then review them before merging or cherry-picking
    - `scoter fetch [BRANCH ...]` brings back the branches named, or every branch, as `scoter/BRANCH`, from the running environment's clone, or the one kept after it stopped.  For each branch named, it lists the changed files that need a closer look: symlinks, submodules, executables, odd names, and build, CI, package and editor files.  `scoter fetch --show BRANCH` shows what one would bring.  In `scoter interactive`, these are the `fetch` and `git-fetch` cmdlets.
    - `scoter kill --fetch BRANCH` brings in one branch as the environment stops, the same way.
    - If you want to do it manually, the Git way is to name the clone's path on each fetch:
      ```sh
      cd ~/src/my-project
      # One branch the container made, as scoter/BRANCH, without its tags.
      git fetch --no-tags --no-recurse-submodules \
          ~/.config/surf-scoter.d/state/projects/my-project-3f9a0b1c2d4e/project-clone \
          '+refs/heads/my-branch:refs/remotes/scoter/my-branch'
      git log -p HEAD..scoter/my-branch
      ```

      Use `'+refs/heads/*:refs/remotes/scoter/*'` to bring back every branch.  Fetching reads the clone's objects without running its hooks or configured commands.
- **Don't add the clone as a Git remote** (`git remote add scoter ...`).  It's convenient, but it makes the unsafe commands as easy to type as the safe one:
    - `git push scoter` pushes into the clone, which runs the clone's hooks and configured programs on your computer (see below).
    - `git pull scoter BRANCH` merges the container's commits into your branch before you've looked at them.
    - A remote fetches the tags that point into what it brings back.  Git reads a tag before a branch of the same name, so a tag `main` made in the container makes `git log main`, `git diff main` and `git merge main` use the container's commit instead of your branch, with only an "ambiguous" warning.

  Naming the path, with `--no-tags`, as above, gives you the same `scoter/BRANCH` refs to review, and leaves `git pull scoter` and `git push scoter` with nothing to act on.
- Never `git push` into the clone: that runs its hooks on your computer.  `scoter run` gives the clone your newer commits as a bundle file, which the container fetches as it starts; `scoter push` does the same for a running environment, with Git in the container doing the fetch, into the clone's `origin/*` branches.
- Review what you bring back as untrusted code, especially build scripts, before you build or run it on your host.  Start with the files `scoter fetch BRANCH` lists, but read the rest too: the list points out the files that act on their own, and any source file the build compiles can still do harm.  `git merge --no-commit --no-ff scoter/BRANCH` stops before committing, so `git diff --cached` shows the result before it's yours.
- Never run programs from the project clone on your host.
- If anything looks suspicious, start over from a fresh clone and an empty persistent store with `scoter run --clean-project-clone --clean-persistent-store`.
- Keep secrets out of the repository and out of the dev container's build context.  Use `vcs: git`, so your untracked files stay behind.
