"""라즈베리파이 ↔ 아두이노 통로.

두 클래스가 같은 사용법을 가진다.
  link = make_link(port, baud, on_line)   # on_line(문자열 한 줄) 로 수신
  link.start()
  link.send("OPEN WEB")

FakeArduino : 아두이노 없이 설계서 4.1·4.3·4.4절의 동작을 흉내 낸다.
SerialLink  : 실제 아두이노 (pyserial).
"""
import queue
import threading
import time


class FakeArduino:
    is_fake = True
    MOVE_SEC = 1.0      # 서보가 움직이는 시간
    OPEN_SEC = 5.0      # 열림 유지 후 자동 닫힘
    BLOCK_SEC = 30.0    # 비밀번호 3회 오류 시 차단

    def __init__(self, on_line):
        self.on_line = on_line
        self.q = queue.Queue()
        self.state = "LOCKED"       # LOCKED / OPENING / OPEN / CLOSING
        self.t_state = 0.0
        self.close_at = 0.0
        self.fails = 0
        self.blocked_until = 0.0
        self.pir_off_at = 0.0

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def send(self, line):
        self.q.put(("CMD", line.strip()))

    def sim(self, what):
        """현장 입력 흉내: KEY_OK, KEY_FAIL, BUTTON, PIR"""
        # 가짜 아두이노는 기록 번호를 쓰지 않는다 (PONG 만 보냄). 번호·SYNC 는 실제 코드로 시험한다.
        self.q.put(("SIM", what))

    # ---- 내부 ----
    def _emit(self, line):
        print(f"[가짜 아두이노 →] {line}")
        self.on_line(line)

    def _set(self, state):
        self.state = state
        self.t_state = time.time()

    def _req_open(self):
        if self.state == "LOCKED":
            self._set("OPENING")
        elif self.state == "CLOSING":          # 닫히는 중 열기 요청 → 방향 반전
            self._set("OPENING")
        elif self.state == "OPEN":             # 이미 열림 → 시간 연장
            self.close_at = time.time() + self.OPEN_SEC
            self._emit("EVT EXTEND")

    def _cmd(self, line):
        if line == "PING":
            self.on_line("PONG")
            return
        print(f"[→ 가짜 아두이노] {line}")
        if line in ("OPEN WEB", "OPEN FACE"):
            self._req_open()
        elif line == "LOCK":
            if self.state == "OPEN":
                self._set("CLOSING")
            else:                              # 열리는 중·이미 잠김이면 거절
                self._emit("EVT REFUSED LOCK")
        elif line == "DENY":
            pass                               # 실물은 빨강 LED + 부저
        # 그 밖의 문자열은 규격 외이므로 버린다

    def _sim(self, what):
        now = time.time()
        if what == "BUTTON":
            self._emit("EVT OK BUTTON")
            self._req_open()
        elif what == "PIR":
            self._emit("EVT PIR")
            self.pir_off_at = now + 5.0        # HC-SR501 유지 시간 흉내
        elif what in ("KEY_OK", "KEY_FAIL"):
            self._emit("EVT KEY")              # 키가 눌리면 결과와 관계없이 알림
            if now < self.blocked_until:
                return                         # 차단 중에는 키패드 무시
            if what == "KEY_OK":
                self.fails = 0
                self._emit("EVT OK KEYPAD")
                self._req_open()
            else:
                self.fails += 1
                self._emit("EVT FAIL KEYPAD")
                if self.fails >= 3:
                    self.fails = 0
                    self.blocked_until = now + self.BLOCK_SEC
                    self._emit("EVT BLOCK")

    def _loop(self):
        self._emit("문 닫힘")                   # 기동 시 닫고 잠김으로 시작
        while True:
            try:
                kind, val = self.q.get(timeout=0.05)
                (self._cmd if kind == "CMD" else self._sim)(val)
            except queue.Empty:
                pass
            now = time.time()
            if self.pir_off_at and now >= self.pir_off_at:
                self.pir_off_at = 0.0
                self._emit("EVT PIR OFF")
            if self.state == "OPENING" and now - self.t_state >= self.MOVE_SEC:
                self._set("OPEN")
                self.close_at = now + self.OPEN_SEC
                self._emit("문 열림")
            elif self.state == "OPEN" and now >= self.close_at:
                self._set("CLOSING")
            elif self.state == "CLOSING" and now - self.t_state >= self.MOVE_SEC:
                self._set("LOCKED")
                self._emit("문 닫힘")


def find_port(port):
    """"auto" 면 꽂혀 있는 아두이노를 찾는다. 다른 USB 자리에 다시 꽂으면 이름이 바뀌기 때문 (이슈 S-35)"""
    if port != "auto":
        return port
    import glob
    found = sorted(glob.glob("/dev/serial/by-id/*Arduino*")) or sorted(glob.glob("/dev/ttyACM*"))
    if not found:
        raise OSError("아두이노가 꽂혀 있지 않음")
    return found[0]


class SerialLink:
    """실제 아두이노. 포트를 한 번 열면 닫지 않는다 (열 때마다 아두이노가 리셋되므로)."""
    is_fake = False

    def __init__(self, port, baud, on_line):
        self.port, self.baud, self.on_line = port, baud, on_line
        self.ser = None
        self.lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def send(self, line):
        with self.lock:
            if self.ser is None:
                return
            try:
                self.ser.write((line + "\n").encode("utf-8"))
            except Exception:
                self.ser = None

    def sim(self, what):
        pass    # 실물에서는 진짜 키패드·버튼을 쓴다

    def _loop(self):
        import serial   # pip install pyserial
        while True:
            try:
                ser = serial.serial_for_url(find_port(self.port), self.baud, timeout=1)   # COM3, /dev/ttyACM0, rfc2217://…, socket://…
                self.ser = ser
                while True:
                    raw = ser.readline()
                    if raw:
                        line = raw.decode("utf-8", errors="ignore").strip()
                        if line:
                            self.on_line(line)
            except Exception as e:
                print(f"[시리얼] {self.port} 연결 실패·끊김: {e}")
                self.ser = None
                time.sleep(2)


def make_link(port, baud, on_line):
    if port == "fake":
        return FakeArduino(on_line)
    return SerialLink(port, baud, on_line)
