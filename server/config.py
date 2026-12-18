"""설정. 환경 변수로 덮어쓸 수 있다."""
import os
import sys
from pathlib import Path

BASE = Path(__file__).parent
DATA = Path(os.environ.get("DOOR_DATA", BASE / "data"))   # 기록·등록 얼굴·녹화가 저장되는 곳 (라즈베리파이 SD카드)

# --- 아두이노 연결 ---
# "fake"  : 아두이노 없이 가짜 아두이노로 동작 (PC 개발용)
# "auto"  : 라즈베리파이에 꽂힌 아두이노를 찾아 연결
# "COM3", "/dev/ttyACM0" 등 : 실제 시리얼 포트
# "rfc2217://localhost:4000" : Wokwi 의 가상 아두이노,  "socket://localhost:4001" : PC 시험용 가상 아두이노
SERIAL_PORT = os.environ.get("DOOR_SERIAL", "fake")
SERIAL_BAUD = 115200

# 검사 모드 (기능결정 E-22): 1 이면 door_test.py 가 센서 값을 넣을 수 있다. 평소에는 꺼 둔다
TEST_MODE = os.environ.get("DOOR_TEST", "0") == "1"

# --- 카메라 ---
CAMERA_INDEX = int(os.environ.get("DOOR_CAMERA", "0"))
# "dshow"     : 윈도우 웹캠 (DirectShow 로 열어야 빨리 열린다)
# "picamera2" : 라즈베리파이 전용 카메라 (납작한 케이블)
# "default"   : 리눅스 USB 웹캠
CAMERA_BACKEND = os.environ.get("DOOR_CAMERA_BACKEND", "dshow" if sys.platform == "win32" else "default")
FRAME_WIDTH, FRAME_HEIGHT = 640, 480
STREAM_FPS = 15
JPEG_QUALITY = 70

# --- 얼굴 인식 (설계서 4.2절) ---
YUNET_MODEL = BASE / "models" / "yunet.onnx"
SFACE_MODEL = BASE / "models" / "sface.onnx"
FACES_FILE = DATA / "faces.json"   # 사진이 아닌 특징값만 저장
FACE_INTERVAL = 0.4        # 초당 2~3프레임만 분석
FACE_SCORE_MIN = 0.8       # 얼굴 검출 신뢰도
FACE_COSINE_MIN = 0.363    # SFace 권장 동일인 기준
FACE_STREAK = 3            # 연속 3프레임 일치 시 개방
UNKNOWN_SECONDS = 3.0      # 3초간 일치 인물 없으면 미등록 판정
UNKNOWN_COOLDOWN = 10.0    # 미등록 알림 반복 방지
REOPEN_COOLDOWN = 15.0     # 같은 사람으로 재개방 금지 시간

# --- 카메라를 켜는 조건 (기능결정 E-04 ~ E-07, E-10) ---
# 사람 감지 중 / 폰에서 실시간 보기 중 / 키패드 입력 녹화 중 / 얼굴이 보인 뒤 CAM_GRACE 초
CAM_GRACE = 3.0            # 얼굴이 보이는 동안은 센서가 꺼져도 유지 (가정값)
KEY_REC_SECONDS = 5.0      # 마지막 키 입력 뒤 녹화를 이어 가는 시간 (가정값)
REC_FPS = 5                # 녹화는 초당 5장의 사진으로 저장 (가정값)
REC_DIR = DATA / "recordings"

# --- 웹 ---
WEB_HOST = "0.0.0.0"
WEB_PORT = int(os.environ.get("DOOR_PORT", "5000"))
WEB_PASSWORD = os.environ.get("DOOR_WEB_PW", "1234")   # 시연 전에 바꿀 것
PING_INTERVAL = 2.0        # 생존 확인 주기
LINK_TIMEOUT = 6.0         # 이 시간 동안 PONG 없으면 연결 끊김으로 표시

DB_FILE = DATA / "door.db"
