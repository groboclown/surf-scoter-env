#SPDX:MIT
"""Remove locked configurations.

A Surf Scoter sub-command.

Removes your locked configurations: by their id (as `scoter list`
shows it), for any project; or, for the current project, by name, or all of
them.  Only your copies go: the project's own files are never touched.  Removing the one in use leaves the project with none: its next run
asks for `scoter pull-project-config`.  One a running environment uses goes once it stops.
Without any, lists the current project's configurations.

The one your unlocked copy came from is refused, unless `--force` throws
the unlocked copy, and its edits, away: a project whose directory is gone
needs it, as `scoter lock` can't run for it.

`scoter remove $(scoter list -q)` removes every configuration;
`scoter remove --force $(scoter list -q --gone)`, those of every project
whose directory is gone.
"""
import sys
from collections.abc import Sequence

from surf_scoter_lib import (
    BAD_EXECUTION_ARGS_CODE,
    UserConfig,
    gen_parser,
    log,
    review,
    run_config,
)
from surf_scoter_lib.err import SurfScoterErr
from surf_scoter_lib.pull import unlocked
from surf_scoter_lib.verified import remove

NO_PROJECT = (
    "There's no project here.  Run this in a project, or give the ids of the configurations "
    "to remove, which you can find by running `scoter list`."
)


def run_remove(
    config: UserConfig, names: Sequence[str], *, pick: remove.Pick = remove.Pick.NAMED,
    discard_unlocked: bool = False,
) -> int:
    """Remove the configurations `names` choose (or, with `Pick.ALL`, all the project's); without any, list them.

    With `discard_unlocked` (`--force`), an unlocked copy in the way is
    thrown away, rather than refused.
    """
    everything = pick == remove.Pick.ALL
    try:
        verified_store = remove.open_store(config)
        if verified_store is None:
            log.info("You have no configurations: there's nothing to remove.")
            return 1 if names else 0
        chosen = {env: [c.id for c in found] for env, found in remove.find_ids(verified_store, names).items()}
        by_id = {i for ids in chosen.values() for i in ids}
        rest = [name for name in names if name not in by_id]
        env = remove.environment(config, verified_store)
        running = run_config.running_config_ids(config)
    except (OSError, SurfScoterErr) as err:
        log.error("Couldn't read your configurations", err=err, describe=review.clean_err)
        return 1

    if rest or everything or not names:
        # Names, `--all` and the listing are the current project's.
        if env is None:
            log.error(NO_PROJECT)
            return 1
        link = env.link()
        if not names and not everything:
            listed = env.configs()
            if not listed:
                log.info("This project has no configurations: there's nothing to remove.")
                return 0
            log.info(f"The configurations of {review.clean(env.project_dir)}, newest first:")
            for found in listed:
                log.required("  " + review.clean(remove.describe(found, link)))
            log.info("Remove them by name or id (`scoter remove NAME...`), or all (`--all`).")
            return 0
        selected, unmatched = remove.select(env, rest)
        if unmatched:
            for name in unmatched:
                log.error(f"No configuration of this project is named, or has the id, `{review.clean(name)}`.")
            log.error("Nothing was removed.")
            return 1
        chosen.setdefault(env, [])
        chosen[env] = [*chosen[env], *(c.id for c in selected if c.id not in chosen[env])]

    removed: list[tuple[str, str]] = []
    discarded: list[remove.Environment] = []
    stopped = False
    try:
        for found_env, ids in chosen.items():
            done = remove.remove(
                found_env, ids, running, everything=everything and found_env == env,
                discard_unlocked=discard_unlocked,
            )
            removed.extend((found_env.project_dir, i) for i in done.ids)
            if done.unlocked_discarded:
                discarded.append(found_env)
    except (OSError, SurfScoterErr) as err:
        log.error("Couldn't remove them", err=err, describe=review.clean_err)
        if removed:
            log.error(f"Removed {len(removed)} before that.")
        stopped = True
    # After the store's lock, as no link names these copies now.
    left = False
    for found_env in discarded:
        if unlocked.discard(config, found_env.env_id, found_env.project_dir):
            log.info(f"Threw away the unlocked copy of {review.clean(found_env.project_dir)}.")
        else:
            left = True
    if stopped:
        return 1
    log.info(f"Removed {len(removed)}:")
    for project_dir, config_id in removed:
        log.required(f"  {review.clean(project_dir)}: {config_id}")
    log.info("A project left without a configuration in use asks for `scoter pull-project-config` at its next run.")
    return 1 if left else 0


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    config, argv, parser = gen_parser(argv, (
        "Remove your locked configurations: by id (as `scoter list` shows it), for "
        "any project; or, for this project, by name, or all of them.  Only your copies go: the "
        "project's own files are never touched.  Without any, lists this "
        "project's configurations.  `scoter remove $(scoter list -q)` removes them all; "
        "`scoter remove --force $(scoter list -q --gone)`, those of projects whose directory is gone."
    ))
    if not config:
        return BAD_EXECUTION_ARGS_CODE
    parser.add_argument(
        "names", nargs="*", metavar="NAME-OR-ID",
        help="A configuration's id, or this project's configuration's name, to remove.",
    )
    parser.add_argument(
        "--all", action="store_true", dest="everything",
        help="Remove all of this project's configurations, and forget the project.",
    )
    parser.add_argument(
        "--force", action="store_true",
        help=(
            "Also throw away an unlocked copy that stands in the way; its edits are lost.  "
            "A project whose directory is gone needs this, as `scoter lock` can't run for it."
        ),
    )
    args = parser.parse_args(argv)
    if args.everything and args.names:
        parser.error("give names and ids, or --all, not both")
    return run_remove(
        config, args.names, pick=remove.Pick.ALL if args.everything else remove.Pick.NAMED,
        discard_unlocked=args.force,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv))
