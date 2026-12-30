"""The `dexora` command. The base install is only the SDK, so say what is missing."""

from __future__ import annotations

import sys

HELP = """usage: dexora COMMAND

  test         run the decision tests saved on a Dexora server
  mcp          serve Dexora to a coding agent         needs dexora[mcp]
  create-key, list-keys, revoke-key                   needs dexora[server]
  --version    show the version
"""


def main() -> int:
    if sys.argv[1:] in (["--version"], ["version"]):
        from dexora import __version__

        print(__version__)
        return 0
    if sys.argv[1:] in ([], ["--help"], ["-h"], ["help"]):
        print(HELP, end="")
        return 0
    if sys.argv[1:2] == ["test"]:
        from dexora.testing import run as run_tests

        return run_tests(sys.argv[2:])
    if sys.argv[1:] == ["mcp"]:
        try:
            from dexora.mcp_server import run
        except ModuleNotFoundError as exc:
            print(f'error: {exc.name} is missing. Run: pip install "dexora[mcp]"', file=sys.stderr)
            return 1
        return run()
    try:
        from dexora.server.cli import main as server_main
    except ModuleNotFoundError as exc:
        print(
            f"error: this command needs the server extra ({exc.name} is missing). "
            'Run: pip install "dexora[server]"',
            file=sys.stderr,
        )
        return 1
    return server_main()
