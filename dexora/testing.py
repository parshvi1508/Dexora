"""`dexora test`: run the saved decision tests of a workspace, for CI (SPEC 26).

Reads DEXORA_ENDPOINT and DEXORA_ADMIN_KEY from the environment. Exit code 0: every test passed.
1: one failed. 2: they could not be run, which must not look like a pass.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx


def _message(resp: httpx.Response) -> str:
    try:
        return str(resp.json()["error"]["message"])
    except (ValueError, LookupError, TypeError):
        return f"HTTP {resp.status_code}"


def run(argv: list[str], transport: httpx.BaseTransport | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dexora test", description="Run the saved tests.")
    parser.add_argument("--system", type=Path, help="file with a new system prompt to try")
    parser.add_argument("--model", help="another model to try")
    args = parser.parse_args(argv)
    key = os.environ.get("DEXORA_ADMIN_KEY", "")
    if not key:
        print("error: set DEXORA_ADMIN_KEY to a key of your workspace", file=sys.stderr)
        return 2
    base = os.environ.get("DEXORA_ENDPOINT", "http://localhost:8000").rstrip("/")
    try:
        system = args.system.read_text(encoding="utf-8") if args.system else None
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    body = {k: v for k, v in (("system", system), ("model", args.model)) if v}
    failed = broken = 0
    try:
        with httpx.Client(
            base_url=f"{base}/api/v1/",
            headers={"X-API-Key": key},
            timeout=300,
            transport=transport,
        ) as client:
            resp = client.get("tests")
            if resp.status_code != 200:
                print(f"error: {_message(resp)}", file=sys.stderr)
                return 2
            tests = resp.json()["tests"]
            for test in tests:
                resp = client.post(f"tests/{test['id']}/run", json=body)
                if resp.status_code != 200:
                    broken += 1
                    print(f"ERROR  {test['name']}: {_message(resp)}")
                    continue
                result = resp.json()
                failed += not result["passed"]
                print(f"{'PASS ' if result['passed'] else 'FAIL '}  {test['name']}")
                for one in result["runs"]:
                    if one["problem"]:
                        print(f"         {one['problem']}")
    except httpx.HTTPError as exc:
        print(f"error: Dexora is not reachable: {type(exc).__name__}", file=sys.stderr)
        return 2
    if not tests:
        print("error: this workspace has no tests yet", file=sys.stderr)
        return 2
    print(f"{len(tests) - failed - broken} passed, {failed} failed, {broken} not run")
    return 2 if broken else 1 if failed else 0
