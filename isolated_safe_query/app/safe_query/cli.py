"""Type a query by hand and see what the fixed rules do with it.

docker compose run --rm safe-query python -m safe_query.cli --agent test-agent "SELECT ..."
"""
from __future__ import annotations

import argparse

from . import runner, telemetry


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one query through Safe Query's fixed rules.")
    parser.add_argument("sql")
    parser.add_argument("--agent", default="test-agent")
    parser.add_argument("--source", default="sqlserver_trades")
    args = parser.parse_args()

    out = runner.run(args.agent, args.source, args.sql)
    print(f"job {out.job_id}: {out.status}" + (f" ({out.reason_code}) {out.reason}" if out.reason_code else ""))
    if out.guard:
        for c in out.guard.checks:
            print(f"  check {c.number:>2} {'pass' if c.passed else 'FAIL'}  {c.name}  {c.detail}")
    if out.query:
        print("ran:", out.query)
    if out.columns:
        print(" | ".join(out.columns))
        for row in out.rows:
            print(" | ".join(str(v) for v in row))
    telemetry.flush()


if __name__ == "__main__":
    main()
