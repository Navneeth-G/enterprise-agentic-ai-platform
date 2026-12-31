#!/bin/bash
# One-time setup of the sample SQL Server. Runs in its own short-lived container.
# Uses the admin login only here. All data and passwords are made up.
set -euo pipefail

SQLCMD=/opt/mssql-tools18/bin/sqlcmd
export SQLCMDPASSWORD="$MSSQL_SA_PASSWORD"   # keeps the password off the command line

for f in /setup/*.sql; do
  echo "running $(basename "$f")"
  "$SQLCMD" -S sample-sqlserver -U sa -C -b -i "$f"
done
echo "sample database ready"
