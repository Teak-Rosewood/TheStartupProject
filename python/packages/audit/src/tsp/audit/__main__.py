"""``python -m tsp.audit seal|verify``: run the tamper-evidence chain against DATABASE_URL."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from tsp.db import Database

from .seal import seal, verify


async def _run(args: argparse.Namespace) -> int:
    db = Database(args.url)
    try:
        async with db.session() as s:
            if args.command == "seal":
                made = await seal(s)
                print(
                    "nothing to seal"
                    if made is None
                    else f"sealed rows {made.first_id}-{made.last_id} ({made.rows}): {made.hash}"
                )
                return 0
            result = await verify(s, expect_last_hash=args.expect)
            for p in result.problems:
                print("PROBLEM:", p)
            print(f"{result.seals} seals over {result.rows} rows; latest {result.last_hash}")
            return 0 if result.ok else 1
    finally:
        await db.dispose()


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m tsp.audit")
    p.add_argument("command", choices=["seal", "verify"])
    p.add_argument("--url", default=os.environ.get("DATABASE_URL"))
    p.add_argument("--expect", help="the latest seal hash you kept elsewhere (verify only)")
    args = p.parse_args()
    if not args.url:
        print("DATABASE_URL (or --url) is required", file=sys.stderr)
        return 2
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
