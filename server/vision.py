"""카메라 + 얼굴 인식 (YuNet 검출 + SFace 대조).

같은 프레임을 웹 영상·얼굴 인식·키패드 녹화에 함께 쓴다.
카메라는 필요할 때만 켠다 (기능결정 E-04 ~ E-07, E-10):
  사람 감지 중 / 폰에서 실시간 보기 중 / 키패드 입력 녹화 중 / 얼굴이 보인 뒤 CAM_GRACE 초
"""
import json
import shutil
import threading
import time

import cv2
import numpy as np

import config as C

_EMPTY = np.array([], dtype=np.uint8)


def _load(path):
    # 경로에 한글이 있으면 OpenCV가 파일을 못 열어서, 내용을 읽어 넘긴다
    return np.fromfile(str(path), dtype=np.uint8)


class PiCam:
    """라즈베리파이 전용 카메라를 cv2.VideoCapture 와 같은 방식으로 쓰게 감싼다."""
    def __init__(self):
        self.cam = None
        try:
            from picamera2 import Picamera2
            self.cam = Picamera2(C.CAMERA_INDEX)
            self.cam.configure(self.cam.create_video_configuration(
                main={"size": (C.FRAME_WIDTH, C.FRAME_HEIGHT), "format": "RGB888"},   # 배열은 BGR 순서로 나온다
                sensor={"output_size": (1640, 1232), "bit_depth": 10},                # 화각이 잘리지 않는 모드
                controls={"FrameRate": C.STREAM_FPS}))
            self.cam.start()
        except Exception as e:
            print(f"[카메라] 라즈베리파이 카메라 열기 실패: {e}")
            self.release()

    def isOpened(self):
        return self.cam is not None

    def read(self):
        try:
            return True, self.cam.capture_array("main")
        except Exception as e:
            print(f"[카메라] 읽기 실패: {e}")
            return False, None

    def release(self):
        if self.cam is not None:
            try:
                self.cam.close()
            except Exception as e:
                print(f"[카메라] 닫기 실패: {e}")
            self.cam = None


class Vision:
    def __init__(self, on_match, on_unknown, on_rec_done):
        self.on_match = on_match        # on_match(이름)
        self.on_unknown = on_unknown    # on_unknown()
        self.on_rec_done = on_rec_done  # on_rec_done(녹화 id, 시작 시각, 장수)
        self.pir_on = False             # 사람 감지 센서 (app 이 바꾼다)
        self.viewers = 0                # 실시간 영상을 보고 있는 브라우저 수
        self.hold_until = 0.0           # 얼굴이 보여서 유지하는 시각
        self.rec_until = 0.0            # 키패드 녹화를 이어 가는 시각
        self.rec = None                 # 진행 중인 녹화 {id, dir, t0, n, last}
        self.rec_lock = threading.Lock()
        self.cam_on = False
        self.detector = cv2.FaceDetectorYN.create(
            "onnx", _load(C.YUNET_MODEL), _EMPTY,
            (C.FRAME_WIDTH, C.FRAME_HEIGHT), C.FACE_SCORE_MIN)
        self.recognizer = cv2.FaceRecognizerSF.create(
            "onnx", _load(C.SFACE_MODEL), _EMPTY)
        self.model_lock = threading.Lock()

        self.frame = None
        self.frame_lock = threading.Lock()
        self.camera_ok = False
        self.results = []               # [(x, y, w, h, 이름 또는 None, 점수)]

        self.faces = {}                 # 이름 -> [특징값(1x128), ...]
        self.faces_lock = threading.Lock()
        self._load_faces()

    def start(self):
        threading.Thread(target=self._camera_loop, daemon=True).start()
        threading.Thread(target=self._face_loop, daemon=True).start()

    # ---- 카메라 ----
    def _open(self):
        if C.CAMERA_BACKEND == "picamera2":
            return PiCam()
        if C.CAMERA_BACKEND == "dshow":
            cap = cv2.VideoCapture(C.CAMERA_INDEX, cv2.CAP_DSHOW)
        else:
            cap = cv2.VideoCapture(C.CAMERA_INDEX)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, C.FRAME_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, C.FRAME_HEIGHT)
        return cap

    def wanted(self):
        now = time.time()
        return self.pir_on or self.viewers > 0 or now < self.hold_until or now < self.rec_until

    def why(self):
        now = time.time()
        if self.pir_on: return "사람 감지 중"
        if now < self.rec_until: return "키패드 입력 녹화 중"
        if self.viewers > 0: return "실시간 보기 중"
        if now < self.hold_until: return "얼굴이 보임"
        return ""

    def _camera_loop(self):
        while True:
            self._rec_poll(None)
            if not self.wanted():
                time.sleep(0.1)
                continue
            cap = self._open()
            if not cap.isOpened():
                self.camera_ok = False
                print(f"[카메라] {C.CAMERA_INDEX}번을 열 수 없음. 1초 후 재시도")
                cap.release()
                time.sleep(1)
                continue
            self.cam_on = True
            while self.wanted():
                ok, frame = cap.read()
                if not ok:
                    self.camera_ok = False
                    break
                self.camera_ok = True
                with self.frame_lock:
                    self.frame = frame
                self._rec_poll(frame)
            cap.release()                       # 필요 없으면 카메라를 끈다
            self.cam_on = False
            with self.frame_lock:
                self.frame = None
            self.results = []

    # ---- 키패드 입력 녹화 (E-07): 사진 여러 장으로 SD카드에 저장 ----
    def record(self, seconds):
        """지금부터 seconds 초 동안 녹화한다. 녹화 중이면 끝나는 시각만 늦춘다."""
        now = time.time()
        with self.rec_lock:
            if self.rec is None:
                rid = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
                d = C.REC_DIR / rid
                d.mkdir(parents=True, exist_ok=True)
                self.rec = {"id": rid, "dir": d, "t0": now, "n": 0, "last": 0.0, "keep": False}
            self.rec_until = now + seconds

    def keep_rec(self, seconds):
        """비밀번호가 틀렸음 (E-21): 지금 녹화를 남기고 seconds 초 더 찍는다."""
        self.record(seconds)
        with self.rec_lock:
            if self.rec is not None:
                self.rec["keep"] = True

    def _rec_poll(self, frame):
        done = None
        with self.rec_lock:
            r = self.rec
            if r is None:
                return
            now = time.time()
            if now >= self.rec_until:
                done, self.rec = r, None
            elif frame is not None and now - r["last"] >= 1 / C.REC_FPS:
                ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, C.JPEG_QUALITY])
                if ok:
                    buf.tofile(str(r["dir"] / f"{r['n']:04d}.jpg"))   # 경로에 한글이 있어도 저장되게
                    r["n"] += 1
                    r["last"] = now
        if done and not done["keep"]:           # 틀리지 않은 입력: 저장하지 않고 지운다
            shutil.rmtree(done["dir"], ignore_errors=True)
        elif done:
            self.on_rec_done(done["id"], done["t0"], done["n"])

    def _snapshot(self):
        with self.frame_lock:
            return None if self.frame is None else self.frame.copy()

    # ---- 얼굴 ----
    def _detect(self, frame):
        """[(얼굴 행, 특징값)] 큰 얼굴부터"""
        h, w = frame.shape[:2]
        with self.model_lock:
            self.detector.setInputSize((w, h))
            _, found = self.detector.detect(frame)
            out = []
            if found is not None:
                for row in sorted(found, key=lambda r: -r[2] * r[3]):
                    aligned = self.recognizer.alignCrop(frame, row)
                    out.append((row, self.recognizer.feature(aligned).copy()))
        return out

    def _identify(self, feat):
        best_name, best = None, 0.0
        with self.faces_lock:
            for name, feats in self.faces.items():
                for f in feats:
                    s = self.recognizer.match(feat, f, cv2.FaceRecognizerSF_FR_COSINE)
                    if s > best:
                        best_name, best = name, s
        return (best_name, best) if best >= C.FACE_COSINE_MIN else (None, best)

    def _face_loop(self):
        streak_name, streak = None, 0
        unknown_since, unknown_mute_until = None, 0.0
        while True:
            time.sleep(C.FACE_INTERVAL)
            frame = self._snapshot()
            if frame is None:                   # 카메라가 꺼져 있음
                streak_name, streak, unknown_since = None, 0, None
                continue
            results = []
            for row, feat in self._detect(frame):
                name, score = self._identify(feat)
                x, y, w, h = (int(v) for v in row[:4])
                results.append((x, y, w, h, name, float(score)))
            self.results = results
            now = time.time()
            if results:                         # E-10: 얼굴이 보이는 동안은 센서가 꺼져도 카메라 유지
                self.hold_until = max(self.hold_until, now + C.CAM_GRACE)

            name = results[0][4] if results else None   # 가장 큰 얼굴 기준
            if name:
                streak = streak + 1 if name == streak_name else 1
                streak_name = name
                if streak == C.FACE_STREAK:
                    self.on_match(name)
            else:
                streak_name, streak = None, 0

            if results and not name:
                if unknown_since is None:
                    unknown_since = now
                elif now - unknown_since >= C.UNKNOWN_SECONDS and now >= unknown_mute_until:
                    unknown_since = None
                    unknown_mute_until = now + C.UNKNOWN_COOLDOWN
                    self.on_unknown()
            else:
                unknown_since = None

    # ---- 등록 ----
    def _load_faces(self):
        if C.FACES_FILE.exists():
            raw = json.loads(C.FACES_FILE.read_text(encoding="utf-8"))
            self.faces = {n: [np.array(f, dtype=np.float32).reshape(1, -1) for f in fs]
                          for n, fs in raw.items()}

    def _save_faces(self):
        C.FACES_FILE.parent.mkdir(exist_ok=True)
        raw = {n: [f.flatten().tolist() for f in fs] for n, fs in self.faces.items()}
        C.FACES_FILE.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    def enroll(self, name, image_bytes=None):
        """얼굴 1개를 name 으로 등록. (성공 여부, 안내문)

        image_bytes 가 있으면 그 사진(증명사진 등)에서, 없으면 지금 카메라 화면에서 뽑는다.
        사진 자체는 저장하지 않고 특징값만 남긴다.
        """
        if image_bytes is not None:
            frame = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                return False, "사진 파일을 읽을 수 없습니다 (jpg·png 만 가능)"
            big = max(frame.shape[:2])
            if big > 1024:      # 너무 큰 사진은 줄여야 검출이 잘 된다
                frame = cv2.resize(frame, None, fx=1024 / big, fy=1024 / big)
        else:
            frame = self._snapshot()
            if frame is None:
                return False, "카메라 영상이 없습니다"
        found = self._detect(frame)
        if len(found) != 1:
            return False, f"얼굴이 정확히 1개 보여야 합니다 (지금 {len(found)}개)"
        with self.faces_lock:
            self.faces.setdefault(name, []).append(found[0][1])
            n = len(self.faces[name])
            self._save_faces()
        return True, f"{name} 등록 ({n}장째)"

    def remove(self, name):
        with self.faces_lock:
            self.faces.pop(name, None)
            self._save_faces()

    def names(self):
        with self.faces_lock:
            return {n: len(fs) for n, fs in self.faces.items()}

    # ---- 웹 영상 ----
    def jpeg(self):
        frame = self._snapshot()
        if frame is None:
            frame = np.zeros((C.FRAME_HEIGHT, C.FRAME_WIDTH, 3), dtype=np.uint8)
            cv2.putText(frame, "CAMERA OFF" if not self.cam_on else "NO CAMERA", (170, 250),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 2)
        for x, y, w, h, name, score in self.results:
            color = (80, 200, 80) if name else (60, 60, 230)
            cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
            # OpenCV 글자는 한글을 못 그리므로 영상 위에는 점수만, 이름은 웹 화면에 표시
            cv2.putText(frame, f"{'OK' if name else '?'} {score:.2f}", (x, y - 8),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, C.JPEG_QUALITY])
        return buf.tobytes() if ok else b""

    def seen(self):
        """지금 화면에 보이는 얼굴 이름 목록 (미등록은 None)"""
        return [r[4] for r in self.results]
