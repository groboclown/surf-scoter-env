#SPDX:MIT
"""Run commands, and background jobs, against a dev environment.

A Surf Scoter sub-command.

A small shell for the cmdlets your setup declares (its `NAME-cmdlet`
sections), such as `listen 9091 9090` to forward a port into the dev
container, or `run` to start the environment.  Background jobs are listed
with `list-jobs`, stopped with `kill`, and all stopped as the session ends.
It reads the `--init` file's commands first, then the standard input's.
`help` lists the commands; see docs/interactive.md.
"""
import sys
from collections.abc import Sequence
from pathlib import Path

from surf_scoter_lib import BAD_EXECUTION_ARGS_CODE, gen_parser
from surf_scoter_lib.interactive import run_interactive


def main(argv: Sequence[str]) -> int:
    """CLI entrypoint."""
    config, argv, parser = gen_parser(argv, (
        "Run the cmdlets your setup declares (`NAME-cmdlet` sections) at a prompt, some as "
        "background jobs, which are all stopped when the session ends.  Commands come from "
        "the --init file, then from the standard input."
    ))
    if not config:
        return BAD_EXECUTION_ARGS_CODE
    parser.add_argument(
        "--init",
        action="store",
        dest="init",
        type=Path,
        help="A file of commands to run first, before reading the standard input.",
    )
    parser.add_argument(
        "--host",
        action="store",
        dest="host",
        help=(
            "The running environment the built-in values (such as `{x:container-host}`) come "
            "from.  By default, the project's only one."
        ),
    )
    args = parser.parse_args(argv)
    if args.init is not None and not args.init.is_file():
        print(f"{args.init}: no such file.", file=sys.stderr)
        return 1
    return run_interactive(config, init=args.init, host=args.host)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
