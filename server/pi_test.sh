#!/bin/bash
# 자동 검사: 서버를 검사 모드로 켜고 검사한 뒤 평소 상태로 되돌린다. 실제 기록(data)은 건드리지 않는다.
cd "$(dirname "$0")"
trap 'cp server.log ~/doorlock/test_server.log; ./pi_start.sh; rm -rf "$HOME/doorlock/testdata"' EXIT
rm -rf "$HOME/doorlock/testdata"
DOOR_TEST=1 DOOR_DATA="$HOME/doorlock/testdata" ./pi_start.sh
sleep 6
PYTHONIOENCODING=utf-8 ~/doorlock/venv/bin/python door_test.py "$HOME/doorlock/test_result"
