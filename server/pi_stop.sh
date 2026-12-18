#!/bin/bash
cd "$(dirname "$0")"
if [ -f server.pid ]; then
  p=$(cat server.pid)
  if grep -aq "app.py" /proc/$p/cmdline 2>/dev/null; then
    kill $p; for i in $(seq 20); do kill -0 $p 2>/dev/null || break; sleep 0.2; done
    kill -9 $p 2>/dev/null
  fi
  rm -f server.pid
fi
echo stopped
