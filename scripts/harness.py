"""Run the project's existing verification checks from a single entry point."""

import argparse
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1]))

from scripts import check, daily, research_screening
from scripts.data.strategy_data_store import DB_PATH
from scripts.io_utils import LockBusyError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    research_commands = {
        "research-review": "check-review",
        "research-handoff": "check-handoff",
        "research-publish": "publish-handoff",
    }
    parser.add_argument("check", choices=("repository", "daily", "memory", *research_commands))
    parser.add_argument("options", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.check == "repository":
        argparse.ArgumentParser(prog=f"{parser.prog} repository").parse_args(args.options)
        return check.main()

    try:
        if args.check == "memory":
            from scripts import memory_check

            argparse.ArgumentParser(prog=f"{parser.prog} memory").parse_args(args.options)
            return memory_check.run(check.ROOT, check.SOURCE_REPO)

        if args.check == "daily":
            daily_parser = argparse.ArgumentParser(prog=f"{parser.prog} daily")
            daily_parser.add_argument("--date", required=True)
            date = daily.normalize_date_arg(daily_parser.parse_args(args.options).date)
            with closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                return 0 if daily.verify_pipeline_outputs(date, strategy_conn=conn) else 2

        return research_screening.main([research_commands[args.check], *args.options])
    except (OSError, ValueError, KeyError, sqlite3.Error, LockBusyError) as error:
        print(f"[harness] {args.check} 检查失败：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
