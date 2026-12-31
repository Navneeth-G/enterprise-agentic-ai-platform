#!/bin/bash
# One-time setup of the sample Oracle database. Runs in its own short-lived container.
# Uses the admin login only here. All data and passwords are made up.
# Passwords go in through stdin, never on the command line.
set -euo pipefail
for f in /setup/*.sql; do
  echo "running $(basename "$f")"
  { echo "CONNECT sys/\"${ORACLE_PWD}\"@//sample-oracle:1521/FREE as sysdba"
    echo "@$f \"${SQ_ORACLE_READER_PASSWORD}\""; } | sqlplus -S -L /nolog
done
