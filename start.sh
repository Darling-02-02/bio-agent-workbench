#!/usr/bin/env bash
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT/server"
echo "Only for your Bio"
echo "Workdir: $(pwd)"
echo "Default: http://127.0.0.1:8000/ (serves web/dist if built)"
if [ ! -f data/app.db ]; then
  echo "First run: database and seed data will be created automatically."
fi
exec python3 run_server.py --host 127.0.0.1 --port 8000
