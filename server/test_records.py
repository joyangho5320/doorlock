"""기록 복구 시험 (PC 에서 실행, 장치 필요 없음): python test_records.py
아두이노 흉내가 번호 붙은 기록을 보내고, 일부를 깨뜨린 뒤 서버 기록이 맞게 복구되는지 본다."""
import os, shutil, sys, tempfile
D = tempfile.mkdtemp(); os.environ.update(DOOR_DATA=D, DOOR_CAMERA="9"); os.environ.pop("DOOR_TEST", None)
import app

sent = []; app.link.send = sent.append
fails = 0


class Uno:
    def __init__(s): s.r = []

    def ev(s, x, ok=True):
        s.r.append(x); app.on_line(x if ok else "\x15z" + x)

    def pong(s):
        app._sync_sent = 0; sent.clear(); app.on_line(f"PONG {len(s.r)}")
        for c in [c for c in sent if c.startswith("SYNC")]:
            f = int(c.split()[1])
            for i, x in enumerate(s.r[-10:], max(0, len(s.r) - 10) + 1):
                if i > f: app.on_line(f"LOG {i} 1 {x}")


def L(): return [(l["event"], l["detail"]) for l in reversed(app.recent_logs(99))]
def opens(): return [d.replace(" (나중에 받음)", "") for e, d in L() if e == "문 열림"]
def n(ev): return sum(e == ev for e, _ in L())


def chk(name, c):
    global fails
    fails += not c; print("통과" if c else "실패", name)


app.state["link"] = True
a = Uno(); a.ev("문 닫힘"); a.pong()
a.ev("EVT OK BUTTON"); a.ev("문 열림", False); a.ev("문 닫힘"); a.pong(); a.pong()
chk("'문 열림'이 깨져도 원인까지 복구, 중복 없음", opens() == ["안쪽 버튼"] and n("문 닫힘") == 2 and app.state["door"] == "locked")
# H-09: 닫힌 직후(아직 번호 확인 전) 새로 열고, 그 '문 열림'이 깨짐
app.request_open("WEB", "웹 원격"); a.ev("문 열림"); a.pong(); a.ev("문 닫힘")
app.request_open("FACE", "얼굴 인식: 시험"); a.ev("문 열림", False); a.pong(); a.pong()
chk("닫힌 직후 새로 연 원인이 지워지지 않음 (H-09)", opens()[-1] == "얼굴 인식: 시험"); a.ev("문 닫힘"); a.pong()
# 앞의 열림이 깨졌고, 복구 전에 다른 방법으로 또 엶
app.request_open("WEB", "웹 원격"); a.ev("문 열림", False); a.ev("문 닫힘"); app.request_open("FACE", "얼굴 인식: 시험2"); a.pong(); a.ev("문 열림"); a.pong()
chk("복구 중 새로 열어도 두 원인이 섞이지 않음", opens()[-2:] == ["웹 원격", "얼굴 인식: 시험2"]); a.ev("문 닫힘"); a.pong()
c = len(L()); a.pong(); a.pong(); chk("다시 물어도 늘지 않음", len(L()) == c)
for _ in range(13): a.ev("EVT EXTEND", False)
a.pong(); a.pong(); chk("10건 넘게 잃으면 남은 10건", n("개방 시간 연장") == 10 and app._last_seq == len(a.r))
b = Uno(); b.ev("문 닫힘"); b.pong(); chk("아두이노 재시작 감지", n("아두이노 재시작") == 1 and app._last_seq == 1)
shutil.rmtree(D, ignore_errors=True); print("실패", fails); sys.stdout.flush(); os._exit(fails > 0)
