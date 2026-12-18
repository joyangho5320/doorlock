"""도어락 자동 검사. 센서 값을 넣고 아두이노·서버·카메라가 맞게 움직이는지 본다.

라즈베리파이에서는 ./pi_test.sh 로 실행한다 (서버를 검사 모드로 켰다가 끝나면 원래대로 돌린다).
서보와 부저는 실제로 움직인다. 센서 부품과 배선은 이 검사로 확인되지 않는다.
"""
import html, http.cookiejar, json, os, sys, time, urllib.error, urllib.parse, urllib.request

S = f"http://127.0.0.1:{os.environ.get('DOOR_PORT', '5000')}"
WEB_PW = os.environ.get("DOOR_WEB_PW", "1234")
KEY_PW = os.environ.get("DOOR_KEY_PW", "1234")      # doorlock.ino 의 PASSWORD 와 같아야 한다
WRONG = "9" * len(KEY_PW) if KEY_PW != "9" * len(KEY_PW) else "8" * len(KEY_PW)
CAMERA = os.environ.get("DOOR_TEST_CAMERA", "1") == "1"
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def web(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(S + path, data=data, headers={"Content-Type": "application/json"})
    return json.loads(op.open(r, timeout=10).read() or b"{}")


class Broken(Exception):
    """검사 도중 아두이노가 다시 켜졌거나 빠짐"""


def put(*cmds):
    for c in cmds:
        if not web("/api/test", {"cmd": c})["ok"]:
            # 키는 글자가 깨져 답만 못 받았을 수 있으니, 검사 모드가 살아 있는지 한 번 더 본다
            if not c.startswith("KEY") or not web("/api/test", {"cmd": "BTN 0"})["ok"]:
                raise Broken(c)
        time.sleep(0.15)


def keys(s): put(*["KEY " + c for c in s])
def logs(): return [(l["event"], l["detail"]) for l in web("/api/logs?n=500")]
def cnt(ev, det=""): return sum(1 for e, d in logs() if e == ev and det in d)


def wait(f, sec):
    """f() 가 참이 될 때까지 최대 sec 초. (됐는지, 걸린 초)"""
    t = time.time()
    while time.time() - t < sec:
        if f(): return True, time.time() - t
        time.sleep(0.2)
    return bool(f()), time.time() - t


def more(ev, det, n0, sec): return wait(lambda: cnt(ev, det) > n0, sec)


out = []
PLAN = [("H-%02d" % i, n) for i, n in enumerate((
    "아두이노와 서버 통신", "켜진 뒤 잠김 상태", "사람 감지 기록", "사람 감지되면 카메라 켜짐", "감지가 끝나면 카메라를 끔", "안쪽 버튼으로 열림",
    "맞는 비밀번호로 열림", "폰 단추로 열림", "등록된 얼굴이면 열림", "미등록 얼굴은 열지 않고 기록", "닫히는 중 문틈에 물체가 있으면 다시 열림",
    "잠긴 문이 열리면 강제 개방 경보", "틀린 번호 3회면 차단", "차단 중에는 맞는 번호도 거절", "차단 중에도 폰으로는 열림", "틀린 번호를 누르면 녹화가 남음",
    "30초 뒤 차단이 풀림"), 1)] + [
    ("X-01", "방문부터 잠김까지 전체 흐름"), ("X-02", "문이 덜 닫히면 닫혔다고 하지 않음"), ("X-03", "문틈에 물건이 계속 있으면 닫지 않음"),
    ("X-04", "세 방법으로 동시에 열기"), ("X-05", "닫히는 도중에 맞는 번호"), ("X-06", "침입 시도 중 안에서 나가기"), ("X-07", "차단 중 문을 억지로 엶"),
    ("X-08", "통신이 끊긴 동안의 출입 기록"), ("X-09", "누르다 만 숫자 뒤 맞는 번호"), ("X-11", "천천히 누른 맞는 번호"),
    ("X-12", "열기 명령이 깨져도 다시 보냄"), ("X-10", "6번 이어서 여닫기")]


def show(done=False):
    """검사 화면(/test)에 진행 상황을 보낸다"""
    got = {o["id"]: o for o in out}; rest = [i for i, _ in PLAN if i not in got]
    web("/api/testview", {"items": [{"id": i, "name": n, "pass": got[i]["pass"] if i in got else None, "result": got[i]["result"] if i in got else ""} for i, n in PLAN],
                          "now": "" if done or not rest else rest[0], "done": done})


def T(id, name, put_in, ok, result):
    out.append({"id": id, "name": name, "input": put_in, "pass": bool(ok), "result": result})
    print(("[통과] " if ok else "[실패] ") + f"{id} {name}  ->  {result}", flush=True)
    show()


def opens(id, name, put_in, act, cause, extra=lambda: (True, "")):
    """act() 뒤에 문이 열리고, 저절로 닫히는 것까지 본다"""
    o, c = cnt("문 열림", cause), cnt("문 닫힘")
    act()
    ok1, t1 = more("문 열림", cause, o, 8)      # 글자가 깨지면 다시 받는 데 몇 초 걸린다
    ok2, t2 = more("문 닫힘", "", c, 14) if ok1 else (False, 0)
    ok3, r3 = extra()
    T(id, name, put_in, ok1 and ok2 and ok3,
      (f"{t1:.1f}초 뒤 열림" if ok1 else "열리지 않음") + (f", {t2:.1f}초 뒤 닫힘" if ok2 else ", 닫힘 확인 안 됨" if ok1 else "") + r3)


def main():
    for _ in range(40):
        try:
            op.open(S + "/login", urllib.parse.urlencode({"pw": WEB_PW}).encode(), timeout=5); break
        except (urllib.error.URLError, ConnectionError): time.sleep(1)
    try: put("ON")
    except urllib.error.HTTPError:
        print("서버가 검사 모드가 아닙니다. ./pi_test.sh 로 실행하세요"); return 2

    show()
    ok, t = wait(lambda: cnt("아두이노 연결") > 0, 15)
    T("H-01", "아두이노와 서버 통신", "-", ok, f"{t:.1f}초 안에 응답" if ok else "응답 없음")
    if not ok: return finish()
    put("ON", "REED 1", "PIR 0", "BTN 0", "GAP 0")
    ok, _ = wait(lambda: cnt("문 닫힘") > 0, 6)
    T("H-02", "켜진 뒤 잠김 상태", "리드 스위치 = 닫힘", ok, "문 닫힘 보고 " + ("받음" if ok else "없음"))
    if not ok: return finish()

    n = cnt("사람 감지"); put("PIR 1")
    ok, _ = more("사람 감지", "", n, 3)
    T("H-03", "사람 감지 기록", "사람 감지 = 켜짐", ok, "기록 " + ("남음" if ok else "없음"))
    if CAMERA:
        ok, t = wait(lambda: web("/api/faces")["cam_on"], 8); time.sleep(1.5)
        T("H-04", "사람 감지되면 카메라 켜짐", "사람 감지 = 켜짐", ok, f"{t:.1f}초 안에 켜짐" if ok else "켜지지 않음")
    put("PIR 0"); time.sleep(1)
    f = web("/api/faces"); ok = f["why"] in ("", "얼굴이 보임", "실시간 보기 중")
    T("H-05", "감지가 끝나면 카메라를 끔", "사람 감지 = 꺼짐", ok, "카메라를 켤 이유 없음" if not f["why"] else "켜 두는 이유: " + f["why"])

    def press(): put("BTN 1"); time.sleep(0.3); put("BTN 0")
    opens("H-06", "안쪽 버튼으로 열림", "버튼 누름", press, "안쪽 버튼")
    r = cnt("키패드 녹화")
    def norec(): time.sleep(1); k = cnt("키패드 녹화") == r; return k, ", 녹화 안 남김" if k else ", 녹화가 남음"
    opens("H-07", "맞는 비밀번호로 열림", "키패드 맞는 번호", lambda: keys(KEY_PW + "#"), "키패드", norec)
    opens("H-08", "폰 단추로 열림", "폰 열기", lambda: web("/api/open", {}), "웹 원격")
    opens("H-09", "등록된 얼굴이면 열림", "얼굴 일치 결과", lambda: put("FACE"), "검사용 얼굴")

    n = cnt("미등록 방문자"); put("UNKNOWN")
    ok, _ = more("미등록 방문자", "", n, 3)
    T("H-10", "미등록 얼굴은 열지 않고 기록", "얼굴 불일치 결과", ok, "기록 " + ("남음" if ok else "없음"))

    g, o = cnt("문틈 감지"), cnt("문 열림"); web("/api/open", {}); more("문 열림", "", o, 5)
    web("/api/lock", {}); time.sleep(0.25); put("GAP 1"); time.sleep(1); ok, _ = more("문틈 감지", "", g, 8); put("GAP 0")
    c = cnt("문 닫힘"); ok2, _ = more("문 닫힘", "", c, 14)
    T("H-11", "닫히는 중 문틈에 물체가 있으면 다시 열림", "문틈 = 물체 있음", ok and ok2, ("다시 열림" if ok else "다시 열리지 않음") + (", 치우면 닫힘" if ok2 else ", 닫힘 확인 안 됨"))

    n = cnt("강제 개방"); put("REED 0"); ok, _ = more("강제 개방", "", n, 8); time.sleep(1.5); put("REED 1"); time.sleep(3)
    T("H-12", "잠긴 문이 열리면 강제 개방 경보", "리드 스위치 = 열림", ok, "경보 " + ("기록됨" if ok else "없음"))

    n, b, r = cnt("비밀번호 오류"), cnt("입력 차단"), cnt("키패드 녹화")
    for _ in range(3): keys(WRONG + "#"); time.sleep(0.5)
    t0 = time.time(); wait(lambda: cnt("비밀번호 오류") - n >= 3 and cnt("입력 차단") > b, 8); n2, b2 = cnt("비밀번호 오류") - n, cnt("입력 차단") - b
    T("H-13", "틀린 번호 3회면 차단", "키패드 틀린 번호 3회", n2 == 3 and b2 == 1, f"오류 {n2}건, 차단 {b2}건")
    o = cnt("문 열림"); keys(KEY_PW + "#"); ok, _ = more("문 열림", "", o, 3)
    T("H-14", "차단 중에는 맞는 번호도 거절", "키패드 맞는 번호", not ok, "열렸음" if ok else "열리지 않음")
    opens("H-15", "차단 중에도 폰으로는 열림", "폰 열기", lambda: web("/api/open", {}), "웹 원격")
    ok, _ = more("키패드 녹화", "", r, 12)
    d = next((d for e, d in logs() if e == "키패드 녹화"), "기록 없음")
    T("H-16", "틀린 번호를 누르면 녹화가 남음", "키패드 틀린 번호", ok and ("장 저장" in d or not CAMERA), d)
    while time.time() - t0 < 31: put("ON"); time.sleep(1)
    opens("H-17", "30초 뒤 차단이 풀림", "키패드 맞는 번호", lambda: keys(KEY_PW + "#"), "키패드")
    combo()
    return finish()


def since(n):
    """검사 시작 뒤에 생긴 기록, 오래된 것부터"""
    L = logs(); return [x for x in reversed(L[:len(L) - n])]


def press(): put("BTN 1"); time.sleep(0.2); put("BTN 0")


def combo():
    """여러 상황이 겹치는 경우"""
    # 사람이 와서 얼굴로 열고, 문이 실제로 열렸다가 닫히기까지
    n = len(logs()); put("PIR 1")
    cam = wait(lambda: web("/api/faces")["cam_on"], 8)[0] if CAMERA else True
    put("FACE", "REED 0", "PIR 0"); a = wait(lambda: any(e == "문 열림" for e, _ in since(n)), 8)[0]
    time.sleep(6.5); early = any(e == "문 닫힘" for e, _ in since(n))
    put("REED 1"); b = wait(lambda: any(e == "문 닫힘" for e, _ in since(n)), 4)[0]
    forced = any(e == "강제 개방" for e, _ in since(n))
    T("X-01", "방문부터 잠김까지 전체 흐름", "사람 감지 → 얼굴 → 자석 떨어짐 → 자석 붙음", cam and a and b and not early and not forced,
      f"카메라 {'켜짐' if cam else '안 켜짐'}, {'열림' if a else '안 열림'}, {'닫힘' if b else '닫힘 없음'}" + (", 자석이 붙기 전에 닫힘 보고" if early else "") + (", 강제 개방 오경보" if forced else ""))

    # 문이 덜 닫힌 채로 있음
    n = len(logs()); put("REED 0"); web("/api/open", {}); time.sleep(12)
    bad = any(e == "문 닫힘" for e, _ in since(n)); put("REED 1"); b = wait(lambda: any(e == "문 닫힘" for e, _ in since(n)), 4)[0]
    T("X-02", "문이 덜 닫히면 닫혔다고 하지 않음", "열기 → 자석이 12초 동안 안 붙음", not bad and b, ("덜 닫혔는데 닫힘 보고" if bad else "기다리는 동안 닫힘 보고 없음") + (", 자석이 붙자 닫힘" if b else ", 자석이 붙어도 닫힘 없음"))

    # 문틈에 물건이 계속 있음 → 계속 다시 열리고, 잠기지 않아야 함
    n = len(logs()); web("/api/open", {}); time.sleep(2); put("GAP 1"); time.sleep(14)
    L = since(n); g = sum(e == "문틈 감지" for e, _ in L); bad = any(e == "문 닫힘" for e, _ in L)
    put("GAP 0"); b = wait(lambda: any(e == "문 닫힘" for e, _ in since(n)), 14)[0]
    T("X-03", "문틈에 물건이 계속 있으면 닫지 않음", "열기 → 물건이 14초 동안 있음 → 치움", g >= 2 and not bad and b, f"다시 열림 {g}회" + (", 물건이 있는데 닫힘" if bad else "") + (", 치우자 닫힘" if b else ", 치워도 안 닫힘"))

    # 얼굴·버튼·폰이 거의 동시에
    time.sleep(1); n = len(logs()); put("FACE", "BTN 1"); web("/api/open", {}); put("BTN 0")
    wait(lambda: {"문 열림", "문 닫힘"} <= {e for e, _ in since(n)}, 18); time.sleep(3); L = since(n); o = [d for e, d in L if e == "문 열림"]
    T("X-04", "세 방법으로 동시에 열어도 한 번만 열림, 원인은 먼저 온 것", "얼굴 + 안쪽 버튼 + 폰 열기", len(o) == 1 and "검사용 얼굴" in o[0], f"열림 {len(o)}회, 기록된 원인: {', '.join(o) or '없음'}")

    # 닫히는 도중에 맞는 번호
    n = len(logs()); web("/api/open", {}); wait(lambda: any(e == "문 열림" for e, _ in since(n)), 5)
    keys(KEY_PW); web("/api/lock", {}); time.sleep(0.1); keys("#")
    a = wait(lambda: sum(e == "문 열림" for e, _ in since(n)) == 2, 8)[0]; b = wait(lambda: any(e == "문 닫힘" for e, _ in since(n)), 14)[0]
    T("X-05", "닫히는 도중에 맞는 번호를 누르면 다시 열림", "잠그기 → 바로 맞는 번호", a and b, ("다시 열림" if a else "다시 열리지 않음") + (", 이후 닫힘" if b else ""))

    # 미등록 방문자가 번호를 3번 틀리는 동안 안에서 버튼으로 나감
    n = len(logs()); put("PIR 1", "UNKNOWN")
    for _ in range(3): keys(WRONG + "#"); time.sleep(0.3)
    t0 = time.time(); press(); a = wait(lambda: any(e == "문 열림" and "안쪽 버튼" in d for e, d in since(n)), 8)[0]
    b = wait(lambda: any(e == "문 닫힘" for e, _ in since(n)), 14)[0]
    put("PIR 0"); r = wait(lambda: any(e == "키패드 녹화" for e, _ in since(n)), 10)[0]; L = [e for e, _ in since(n)]
    ok = a and b and r and "미등록 방문자" in L and L.count("비밀번호 오류") == 3 and "입력 차단" in L
    T("X-06", "침입 시도 중에도 안에서는 나갈 수 있음", "미등록 얼굴 + 틀린 번호 3회 + 안쪽 버튼", ok, f"오류 {L.count('비밀번호 오류')}건, 차단 {L.count('입력 차단')}건, 녹화 {'남음' if r else '없음'}, 안쪽 버튼 {'열림' if a else '안 열림'}")

    # 차단 중 문을 억지로 엶
    n = len(logs()); put("REED 0"); a = wait(lambda: any(e == "강제 개방" for e, _ in since(n)), 8)[0]; put("REED 1")
    T("X-07", "차단 중 문을 억지로 열면 경보", "차단 중 자석 떨어짐", a, "경보 " + ("기록됨" if a else "없음"))
    while time.time() - t0 < 32: put("ON"); time.sleep(1)

    # 통신이 끊긴 동안의 출입
    n = len(logs()); web("/api/test", {"cmd": "CUT 14"}); time.sleep(1)
    for c in ("BTN 1", "BTN 0"): web("/api/test", {"cmd": c})      # 끊긴 동안이라 답이 없는 것이 정상
    time.sleep(16)
    ok = wait(lambda: sum("나중에 받음" in d for e, d in since(n) if e in ("문 열림", "문 닫힘")) == 2, 8)[0]; L = since(n)
    T("X-08", "통신이 끊긴 동안의 출입도 기록됨", "14초 끊김 + 안쪽 버튼", ok and any(e == "문 열림" and "안쪽 버튼" in d for e, d in L), ", ".join(f"{e}({d})" if d else e for e, d in L if e.startswith("문") or "아두이노" in e) or "기록 없음")

    # 누르다 만 숫자 (이슈 S-27)
    n = len(logs()); keys("12"); time.sleep(10); keys(KEY_PW + "#"); a = wait(lambda: any(e == "문 열림" for e, _ in since(n)), 8)[0]
    T("X-09", "누르다 만 숫자가 있어도 다음 사람이 맞는 번호로 열림", "12 누르고 10초 뒤 맞는 번호", a, "열림" if a else "틀린 번호로 처리됨")
    wait(lambda: any(e == "문 닫힘" for e, _ in since(n)), 9 if a else 0); time.sleep(1)
    opens("X-11", "천천히 눌러도 맞는 번호면 열림", "한 자리마다 3초씩 쉬며 맞는 번호", lambda: [(keys(c), time.sleep(3)) for c in KEY_PW] and keys("#"), "키패드")

    # 열기 명령이 통신에서 사라짐 (이슈 S-32)
    def lost(): web("/api/test", {"cmd": "LOSE"}); web("/api/open", {})
    time.sleep(1); opens("X-12", "열기 명령이 깨져도 다시 보내서 열림", "폰 열기 명령 1개를 버림", lost, "웹 원격")

    # 되풀이
    time.sleep(1); n = len(logs())
    for i in range(6):
        k = sum(e == "문 닫힘" for e, _ in since(n)); (press if i % 2 else lambda: web("/api/open", {}))()
        wait(lambda: sum(e == "문 열림" for e, _ in since(n)) > i, 5); web("/api/lock", {}); wait(lambda: sum(e == "문 닫힘" for e, _ in since(n)) > k, 9)
    time.sleep(6); L = [e for e, _ in since(n)]; a, b = L.count("문 열림"), L.count("문 닫힘")
    T("X-10", "6번 이어서 여닫아도 기록이 빠지거나 겹치지 않음", "폰과 버튼 번갈아 6회", a == 6 and b == 6, f"열림 {a}건, 닫힘 {b}건")


def finish():
    show(done=True); time.sleep(4)          # 검사 화면이 마지막 상태를 보여 줄 시간
    try: web("/api/test", {"cmd": "OFF"})
    except Exception as e: print("검사 모드 끄기 실패:", e)
    p = sum(o["pass"] for o in out); when = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n검사 {len(out)}개 · 통과 {p} · 실패 {len(out) - p}  ({when})", flush=True)
    if len(sys.argv) > 1:
        rows = "".join("<tr>" + "".join(f"<td>{html.escape(x)}</td>" for x in (o["id"], o["name"], o["input"], o["result"])) +
                       f"<td class='{'ok' if o['pass'] else 'bad'}'>{'통과' if o['pass'] else '실패'}</td></tr>" for o in out)
        open(sys.argv[1] + ".json", "w", encoding="utf-8").write(json.dumps({"when": when, "results": out}, ensure_ascii=False, indent=1))
        open(sys.argv[1] + ".html", "w", encoding="utf-8").write(f"""<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><title>도어락 자동 검사 결과</title>
<style>body{{font-family:"Malgun Gothic",sans-serif;max-width:980px;margin:30px auto;padding:0 16px;color:#111;background:#fff}}table{{border-collapse:collapse;width:100%;font-size:14px}}
th,td{{border:1px solid #999;padding:7px 9px;text-align:left}}th{{background:#e5e5e5}}.ok{{color:#15803d;font-weight:700}}.bad{{color:#dc2626;font-weight:700}}</style>
<h1>도어락 자동 검사 결과</h1><p>{when} · {len(out)}개 중 통과 {p}, 실패 {len(out) - p}</p>
<table><tr><th>번호</th><th>검사 항목</th><th>넣은 값</th><th>결과</th><th>판정</th></tr>{rows}</table>
<p>센서 값을 넣어 아두이노, 서버, 카메라의 동작을 확인한 결과. 센서 부품과 배선은 범위에 포함되지 않음.</p></html>""")
    return 0 if p == len(out) else 1


if __name__ == "__main__":
    try: code = main()
    except Broken as e:
        print(f"\n검사 중단: 아두이노가 검사 명령({e})에 답하지 않습니다. USB 가 빠졌거나 다시 켜졌는지 보고 다시 실행하세요. 결과는 저장하지 않았습니다.")
        code = 2
    sys.exit(code)
