#!/bin/bash
# 라즈베리파이에서 서버 켜기 (끄기: ./pi_stop.sh, 로그: server.log)
cd "$(dirname "$0")"
./pi_stop.sh >/dev/null
export DOOR_SERIAL=${DOOR_SERIAL:-auto}
export DOOR_CAMERA_BACKEND=picamera2
export PYTHONUNBUFFERED=1 LIBCAMERA_LOG_LEVELS=*:ERROR
setsid nohup ~/doorlock/venv/bin/python app.py > server.log 2>&1 < /dev/null &
echo $! > server.pid
echo "started $(cat server.pid)"
