"""원격 디지털 도어락 - 라즈베리파이 쪽 서버.

실행:  python app.py   →  http://localhost:5000
아두이노가 없으면 가짜 아두이노로 동작한다 (config.SERIAL_PORT = "fake").
"""
import json
import os
import queue
import re
import sqlite3
import threading
import time
from datetime import datetime
from functools import wraps

from flask import (Flask, Response, jsonify, redirect, render_template,
                   request, session, url_for)

import config as C
from door_link import make_link
from vision import Vision

app = Flask(__name__)
app.secret_key = os.urandom(24)

# ------------------------------------------------------------------ 로그 (SQLite)
C.DB_FILE.parent.mkdir(parents=True, exist_ok=True)
_db_lock = threading.Lock()


def _db():
    return sqlite3.connect(C.DB_FILE)


with _db() as con:
    con.execute("CREATE TABLE IF NOT EXISTS logs ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, event TEXT, detail TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS recs (id TEXT PRIMARY KEY, ts TEXT, frames INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")


def meta_get(k, default=""):
    with _db_lock, _db() as con:
        row = con.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    return row[0] if row else default


def meta_set(k, v):
    with _db_lock, _db() as con:
        con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", (k, str(v)))


def add_log(event, detail="", t=None):
    ts = (datetime.fromtimestamp(t) if t else datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    with _db_lock, _db() as con:
        con.execute("INSERT INTO logs (ts, event, detail) VALUES (?, ?, ?)", (ts, event, detail))
    publish("log", {"ts": ts, "event": event, "detail": detail})


def recent_logs(n=50):
    with _db_lock, _db() as con:
        rows = con.execute("SELECT ts, event, detail FROM logs ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    return [{"ts": r[0], "event": r[1], "detail": r[2]} for r in rows]


# ------------------------------------------------------------------ 브라우저로 밀어 주기 (SSE)
_subs = set()
_subs_lock = threading.Lock()


def publish(kind, data):
    msg = json.dumps({"kind": kind, **data}, ensure_ascii=False)
    with _subs_lock:
        for q in list(_subs):
            q.put(msg)


def alert(text, level="info"):
    publish("alert", {"text": text, "level": level})


# ------------------------------------------------------------------ 문 상태
# 문 상태는 아두이노가 보낸 "문 열림"/"문 닫힘" 을 받았을 때만 바꾼다 (설계서 4.2절).
state = {"door": "unknown", "link": False}
_cause = ""             # 이번 개방의 원인 (로그용)
_cause_t = 0.0          # 원인을 정한 시각
_want = None            # 아직 열렸다는 답이 없는 열기 명령 [명령, 보낸 시각, 다시 보낸 횟수]
_lose = False           # 검사: 다음 열기 명령 하나를 잃어버린 것처럼 보내지 않는다 (E-22)
_unlogged = ""          # "문 열림"이 깨져 아직 적지 못한 원인
_last_pong = 0.0
_last_face_open = {}    # 이름 -> 마지막 얼굴 개방 시각

# 아두이노가 번호를 붙여 보관하는 기록 (기능결정 E-11, E-16).
# 실시간으로 받을 때마다 번호를 1씩 올리고, PONG 에 실려 오는 번호와 다르면 못 받은 것이 있다는 뜻이다.
RECORDS = {"문 열림", "문 닫힘", "EVT OK KEYPAD", "EVT OK BUTTON", "EVT FAIL KEYPAD", "EVT BLOCK",
           "EVT FIRE", "EVT FORCED", "EVT GAP", "EVT REFUSED LOCK", "EVT EXTEND"}
_last_seq = int(meta_get("last_seq", "0"))     # 서버가 꺼졌다 켜져도 이어지도록 SD카드에 둔다
_sync_sent = 0.0
_replay_alert = 0.0
_cut_until = 0.0        # 검사 모드에서만 쓴다 (E-22)


_live = []             # _last_seq 뒤에 실시간으로 받은 기록. PONG 번호와 맞으면 비운다
BUF_MAX = 10           # 아두이노가 보관하는 기록 수 (doorlock.ino 와 같게)


def _set_seq(n):
    """번호 n 까지는 빠짐없이 받은 것으로 확인됨"""
    global _last_seq
    _last_seq = n
    meta_set("last_seq", n + len(_live))     # 서버를 다시 켰을 때 이미 받은 기록을 또 받지 않게


def full_state():
    return {**state, "pir": vision.pir_on, "cam": vision.cam_on, "why": vision.why()}


def check_open():
    """열기 명령이 깨져 아두이노가 못 받았으면 다시 보낸다 (이슈 S-32).
    기록 번호가 서로 맞는데도(빠진 기록이 없는데도) 열리지 않았을 때만이므로, 이미 열린 문에 두 번 보내지 않는다."""
    global _want
    if _want is None or time.time() - _want[1] < 1.5:
        return
    if state["door"] == "open" or _want[2] >= 2:
        _want = None
        return
    _want[1], _want[2] = time.time(), _want[2] + 1
    print(f"[시리얼] 열기 명령 다시 보냄: {_want[0]}")
    link.send(_want[0])


def push_state():
    publish("state", full_state())


def handle_record(line, t=None, replay=False):
    """기록되는 메시지 하나. replay: 끊긴 동안의 기록을 나중에 받은 것 (알림은 띄우지 않는다)"""
    global _cause, _cause_t, _unlogged, _want
    late = " (나중에 받음)" if replay else ""
    say = (lambda *a: None) if replay else alert
    if line == "문 열림":
        state["door"] = "open"
        if replay and _unlogged:                                # 이미 닫힌 앞선 열림을 뒤늦게 받음: 그사이 새로 온 요청(_cause)은 건드리지 않는다
            add_log("문 열림", _unlogged + late, t)
            _unlogged = ""
            return
        _want = None
        add_log("문 열림", (_cause or "원인 미상") + late, t)
        _unlogged = ""; _cause_t = 0.0
        say(f"문이 열렸습니다 ({_cause or '원인 미상'})", "ok")
    elif line == "문 닫힘":
        state["door"] = "locked"
        add_log("문 닫힘", late.strip(), t)
        if _cause and _cause_t:                                 # 열림을 적기 전에 닫힘을 받음: 나중에 올 "문 열림"의 원인
            _unlogged = _cause
        _cause = ""
    elif line == "EVT OK KEYPAD":
        _cause, _cause_t = (_cause, _cause_t) if _cause and time.time() - _cause_t < 3 else ("키패드", time.time())
    elif line == "EVT OK BUTTON":
        _cause, _cause_t = (_cause, _cause_t) if _cause and time.time() - _cause_t < 3 else ("안쪽 버튼", time.time())
    elif line == "EVT FAIL KEYPAD":
        add_log("비밀번호 오류", late.strip(), t)
        if not replay:
            vision.keep_rec(C.KEY_REC_SECONDS)                   # E-21: 틀렸을 때만 녹화를 남긴다
        say("키패드 비밀번호 오류", "warn")                       # E-15: 틀릴 때마다 알림
    elif line == "EVT BLOCK":
        add_log("입력 차단", "비밀번호 3회 오류, 30초" + late, t)
        say("비밀번호 3회 오류 - 키패드 30초 차단 (폰으로는 열 수 있습니다)", "bad")
    elif line == "EVT EXTEND":
        add_log("개방 시간 연장", "중복 열기 요청" + late, t)
    elif line == "EVT REFUSED LOCK":
        add_log("명령 거절", "LOCK" + late, t)
        say("아두이노가 명령을 거절했습니다: LOCK", "warn")
    elif line == "EVT FIRE":
        add_log("화재 감지", late.strip(), t)
        say("화재 감지 - 비상 열림", "bad")
    elif line == "EVT FORCED":
        add_log("강제 개방", late.strip(), t)
        say("침입 의심 - 잠긴 문이 열렸습니다", "bad")
    elif line == "EVT GAP":
        add_log("문틈 감지", "닫히다가 다시 열림" + late, t)     # E-13


def on_line(line):
    """아두이노가 보낸 한 줄"""
    global _last_pong, _sync_sent, _replay_alert, _cause
    now = time.time()
    if C.TEST_MODE:                                              # 검사 중에는 받은 줄을 모두 남긴다
        print(f"{time.strftime('%H:%M:%S')}.{int(now * 10) % 10} < {line!r}")
    if now < _cut_until:                                         # 검사: 선이 빠진 것처럼 받은 것을 버린다
        return
    if line == "PONG" or line.startswith("PONG "):
        _last_pong = now
        n = line[5:]
        if n.isdigit():
            n = int(n)
            have = _last_seq + len(_live)
            if n == have:                                        # 빠진 것 없음
                if _live:
                    _live.clear(); _set_seq(n)
                check_open()
            elif n < have:                                       # 아두이노가 다시 켜져 번호가 1부터 다시 시작
                add_log("아두이노 재시작", f"기록 번호 {have} → {n}")
                _live.clear(); _set_seq(n)
            elif now - _sync_sent > 1.5:                           # 깨지거나 끊겨 못 받은 기록이 있음 → 확인된 번호 뒤를 모두 다시 요청
                _sync_sent = now
                if n - _last_seq > BUF_MAX:                      # 아두이노에도 남아 있지 않은 것은 건너뛴다
                    _set_seq(n - BUF_MAX)
                link.send(f"SYNC {_last_seq}")
        return
    if line.startswith("LOG "):                                  # LOG <번호> <경과초> <내용>
        p = line.split(" ", 3)
        if len(p) == 4 and p[1].isdigit() and p[2].isdigit() and p[3] in RECORDS and int(p[1]) == _last_seq + 1:
            seen = bool(_live) and _live[0] == p[3]              # 실시간으로 이미 받은 것이면 다시 적지 않는다
            if seen:
                _live.pop(0)
            _set_seq(int(p[1]))
            if seen:
                if p[3] in ("문 열림", "문 닫힘"):               # 순서를 다시 맞추는 중이므로 문 상태는 따라간다
                    state["door"] = "open" if p[3] == "문 열림" else "locked"
                    if p[3] == "문 닫힘" and not _cause_t:       # _cause_t 가 있으면 이 닫힘 뒤에 새로 온 열기 요청이므로 남긴다
                        _cause = ""
                push_state()
                return
            handle_record(p[3], now - int(p[2]), replay=True)
            if now - _replay_alert > 5:
                _replay_alert = now
                alert("연결이 끊긴 동안의 기록을 받았습니다. 출입 기록을 확인하세요", "warn")
            push_state()
        return
    if line in RECORDS:
        _live.append(line); _set_seq(_last_seq)
        handle_record(line)
    elif line == "EVT PIR":
        vision.pir_on = True                                     # E-04: 감지된 동안 카메라를 켠다
        add_log("사람 감지")                                     # E-08: 시각만 기록, 알림 없음
    elif line == "EVT PIR OFF":
        vision.pir_on = False
    elif line == "EVT KEY":
        vision.record(C.KEY_REC_SECONDS)                         # E-07: 키가 눌리면 카메라를 켜고 찍기 시작 (남길지는 E-21)
    else:
        if line == "TEST OK":
            _test_ok.set()
        elif line != "TEST DONE":
            print(f"[시리얼] 규격 외 줄: {line!r}")               # 깨진 줄을 찾기 위해 남긴다
        return  # 규격 외 메시지는 버린다
    push_state()


link = make_link(C.SERIAL_PORT, C.SERIAL_BAUD, on_line)


def request_open(code, cause):
    """아두이노에 열기 요청. 문 그림은 여기서 바꾸지 않는다."""
    global _cause, _cause_t, _want, _lose
    if not state["link"]:
        alert("아두이노와 연결되어 있지 않습니다", "bad")
        return False
    # 여러 방법이 겹치면 먼저 온 것이 원인이다. 열리지 않고 3초가 지난 요청은 잊는다
    if state["door"] != "open" and (not _cause or time.time() - _cause_t > 3):
        _cause, _cause_t = cause, time.time()
    if state["door"] != "open":
        _want = [f"OPEN {code}", time.time(), 0]
    if _lose:
        _lose = False
        return True
    link.send(f"OPEN {code}")
    return True


def _ping_loop():
    while True:
        if time.time() >= _cut_until:
            link.send("PING")
        time.sleep(C.PING_INTERVAL)
        alive = time.time() - _last_pong < C.LINK_TIMEOUT
        if alive != state["link"]:
            state["link"] = alive
            if not alive:
                vision.pir_on = False       # 끊기면 센서 상태를 알 수 없으므로 꺼진 것으로 본다
            add_log("아두이노 연결" if alive else "아두이노 연결 끊김")
            push_state()


# ------------------------------------------------------------------ 얼굴 인식 결과
def on_match(name):
    now = time.time()
    if state["door"] != "locked":
        return
    if now - _last_face_open.get(name, 0) < C.REOPEN_COOLDOWN:
        return
    _last_face_open[name] = now
    request_open("FACE", f"얼굴 인식: {name}")


def on_unknown():
    link.send("DENY")
    add_log("미등록 방문자")
    alert("등록되지 않은 사람이 문 앞에 있습니다", "warn")


def on_rec_done(rec_id, t0, frames):
    ts = datetime.fromtimestamp(t0).strftime("%Y-%m-%d %H:%M:%S")
    if frames:
        with _db_lock, _db() as con:
            con.execute("INSERT OR REPLACE INTO recs (id, ts, frames) VALUES (?, ?, ?)", (rec_id, ts, frames))
        add_log("키패드 녹화", f"비밀번호 오류, {frames}장 저장", t0)
        publish("rec", {"id": rec_id, "ts": ts, "frames": frames})
    else:
        add_log("키패드 녹화", "카메라 영상이 없어 저장하지 못함", t0)


vision = Vision(on_match, on_unknown, on_rec_done)


# ------------------------------------------------------------------ 웹
def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not session.get("ok"):
            if request.path.startswith("/api/") or request.path in ("/video", "/events"):
                return jsonify(ok=False, msg="로그인이 필요합니다"), 401
            return redirect(url_for("login"))
        return f(*a, **kw)
    return wrapper


@app.before_request
def only_tester():
    """검사 중에는 폰 접속을 막는다. 같이 쓰면 검사 결과가 틀어지고, 그동안의 등록·기록은 남지 않기 때문이다."""
    if C.TEST_MODE and request.remote_addr != "127.0.0.1":
        return ('<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta http-equiv="refresh" content="10">'
                '<p style="font:16px sans-serif;margin:40px 24px">자동 검사 중입니다. 5분쯤 걸리고, 끝나면 저절로 열립니다.</p>'), 503


@app.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    if request.method == "POST":
        if request.form.get("pw") == C.WEB_PASSWORD:
            session["ok"] = True
            return redirect(url_for("index"))
        error = "비밀번호가 틀렸습니다"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def index():
    return render_template("index.html", fake=link.is_fake)


@app.route("/demo")
@login_required
def demo():
    """시연용: 왼쪽에 현관 카메라(얼굴 인식), 오른쪽에 폰 화면"""
    return render_template("demo.html")


# 검사 화면: door_test.py 가 보낸 진행 상황과 넣은 센서 값을 보여 준다 (E-22)
_tview = {"items": [], "now": "", "in": {"PIR": 0, "BTN": 0, "REED": 1, "GAP": 0}, "keys": "", "last": "", "done": False}


@app.route("/test")
@login_required
def test_view():
    return render_template("test.html") if C.TEST_MODE else ("검사 모드가 아닙니다. ./pi_test.sh 로 검사를 시작하면 열립니다.", 404)


@app.get("/api/testview")
@login_required
def api_testview():
    return jsonify(**_tview, state=full_state(), logs=recent_logs(9))


@app.post("/api/testview")
@login_required
def api_testview_set():
    if not C.TEST_MODE or request.remote_addr != "127.0.0.1":
        return jsonify(ok=False), 403
    d = request.get_json()
    _tview.update({k: d[k] for k in ("items", "now", "done") if k in d})
    return jsonify(ok=True)


@app.route("/pc")
@login_required
def index_pc():
    """이전의 한 화면 판 (PC 에서 한눈에 볼 때)"""
    return render_template("index_pc.html", fake=link.is_fake)


@app.route("/video")
@login_required
def video():
    # monitor=1 : 시연 화면의 카메라 창. 카메라를 켜지는 않고, 켜져 있을 때만 영상이 보인다
    watch_only = request.args.get("monitor") == "1"

    def gen():
        if not watch_only:
            vision.viewers += 1             # E-06: 폰에서 보는 동안은 사람이 없어도 카메라를 켠다
        try:
            while True:
                jpg = vision.jpeg()
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
                time.sleep(1 / C.STREAM_FPS)
        finally:
            if not watch_only:
                vision.viewers -= 1
    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/events")
@login_required
def events():
    def gen():
        q = queue.Queue()
        with _subs_lock:
            _subs.add(q)
        try:
            yield f"data: {json.dumps({'kind': 'state', **full_state()}, ensure_ascii=False)}\n\n"
            while True:
                try:
                    yield f"data: {q.get(timeout=15)}\n\n"
                except queue.Empty:
                    yield ": keep-alive\n\n"
        finally:
            with _subs_lock:
                _subs.discard(q)
    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/open")
@login_required
def api_open():
    return jsonify(ok=request_open("WEB", "웹 원격"))


@app.post("/api/lock")
@login_required
def api_lock():
    if not state["link"]:
        alert("아두이노와 연결되어 있지 않습니다", "bad")
        return jsonify(ok=False)
    link.send("LOCK")
    return jsonify(ok=True)


@app.get("/api/logs")
@login_required
def api_logs():
    return jsonify(recent_logs(min(request.args.get("n", 50, type=int), 500)))


@app.get("/api/recs")
@login_required
def api_recs():
    with _db_lock, _db() as con:
        rows = con.execute("SELECT id, ts, frames FROM recs ORDER BY id DESC LIMIT 30").fetchall()
    return jsonify([{"id": r[0], "ts": r[1], "frames": r[2]} for r in rows])


@app.route("/rec/<rec_id>")
@login_required
def rec_play(rec_id):
    """저장된 키패드 녹화를 찍힌 속도로 다시 보여 준다"""
    if not re.fullmatch(r"\d{8}_\d{6}", rec_id):
        return jsonify(ok=False), 404
    files = sorted((C.REC_DIR / rec_id).glob("*.jpg"))
    if not files:
        return jsonify(ok=False), 404

    def gen():
        for f in files:
            yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + f.read_bytes() + b"\r\n"
            time.sleep(1 / C.REC_FPS)
    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/faces")
@login_required
def api_faces():
    return jsonify(faces=vision.names(), seen=vision.seen(), camera=vision.camera_ok,
                   cam_on=vision.cam_on, why=vision.why())


@app.post("/api/faces")
@login_required
def api_enroll():
    # 사진 파일이 같이 오면 그 사진으로, 없으면 지금 카메라 화면으로 등록
    photo = request.files.get("photo")
    name = (request.form.get("name") or (request.get_json(silent=True) or {}).get("name", "")).strip()
    if not name:
        return jsonify(ok=False, msg="이름을 입력하세요")
    ok, msg = vision.enroll(name, photo.read() if photo else None)
    if ok:
        add_log("얼굴 등록", name)
    return jsonify(ok=ok, msg=msg)


@app.delete("/api/faces/<name>")
@login_required
def api_remove(name):
    vision.remove(name)
    add_log("얼굴 삭제", name)
    return jsonify(ok=True)


@app.post("/api/sim/<what>")
@login_required
def api_sim(what):
    """가짜 아두이노의 키패드·버튼을 누른다 (개발용)"""
    if not link.is_fake or what not in ("KEY_OK", "KEY_FAIL", "BUTTON", "PIR"):
        return jsonify(ok=False), 400
    link.sim(what)
    return jsonify(ok=True)


@app.post("/api/test")
@login_required
def api_test():
    """검사 프로그램(door_test.py)이 값을 넣는 곳. 검사 모드이고 같은 기기에서 온 요청만 받는다 (E-22)"""
    if not C.TEST_MODE or request.remote_addr != "127.0.0.1":
        return jsonify(ok=False), 403
    cmd = (request.get_json(silent=True) or {}).get("cmd", "")
    if cmd not in ("ON", "OFF"):
        k, _, v = cmd.partition(" ")
        if k in _tview["in"]:
            _tview["in"][k] = int(v == "1")
        if k == "KEY":
            _tview["keys"] = (_tview["keys"] + v)[-12:]
        _tview["last"] = cmd
    if cmd == "FACE":
        on_match("검사용 얼굴")
    elif cmd == "UNKNOWN":
        on_unknown()
    elif cmd == "LOSE":
        global _lose
        _lose = True
    elif re.fullmatch(r"CUT \d{1,2}", cmd):
        global _cut_until
        _cut_until = time.time() + int(cmd[4:])
    elif re.fullmatch(r"ON|OFF|KEY [0-9A-D*#]|(PIR|BTN|REED|GAP) [01]", cmd):
        return jsonify(ok=send_test(cmd))
    else:
        return jsonify(ok=False), 400
    return jsonify(ok=True)


_test_ok = threading.Event()

if C.TEST_MODE:                                                  # 검사 중에는 보낸 줄도 남긴다
    _send = link.send

    def _send_log(line):
        print(f"{time.strftime('%H:%M:%S')}.{int(time.time() * 10) % 10} > {line!r}")
        _send(line)
    link.send = _send_log



def send_test(cmd):
    """검사 명령을 보내고 아두이노가 받았는지 확인한다. 글자가 깨져 못 받았으면 다시 보낸다."""
    for _ in range(1 if cmd.startswith("KEY") or cmd == "OFF" else 4):     # 키는 두 번 눌리면 안 되므로 한 번만
        _test_ok.clear()
        link.send("TEST " + cmd)
        if _test_ok.wait(0.4) or cmd == "OFF":
            return True
        print(f"[검사] 응답 없음: {cmd}")
    return False


if __name__ == "__main__":
    link.start()
    vision.start()
    threading.Thread(target=_ping_loop, daemon=True).start()
    print(f"웹: http://localhost:{C.WEB_PORT}  (비밀번호 {C.WEB_PASSWORD})")
    app.run(host=C.WEB_HOST, port=C.WEB_PORT, threaded=True, debug=False)
