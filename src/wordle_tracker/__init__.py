"""Track your NYT Wordle games, with WordleBot-style skill and luck."""

import sys

USAGE = """usage: wordle <command> [options]

commands:
  fetch   update data/wordle_scores.csv from your NYT account
  share   print a game the way WordleBot shares it

Run `wordle <command> --help` for a command's options."""


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return
    command, rest = argv[0], argv[1:]
    if command == "fetch":
        from .tracker import main as run
    elif command == "share":
        from .share import main as run
    else:
        sys.exit(f"wordle: unknown command {command!r}\n\n{USAGE}")
    run(rest)
