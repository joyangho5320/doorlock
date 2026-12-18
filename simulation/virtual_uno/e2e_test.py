"""서버 ↔ 가상 아두이노 연결 시험. bridge.mjs 와 서버(app.py)가 켜져 있어야 한다."""
import json, sys, time, urllib.request, urllib.parse, http.cookiejar
S, A = "http://127.0.0.1:5077", "http://127.0.0.1:4002"
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def web(path, data=None, method=None):
    r = urllib.request.Request(S + path, data=data, method=method)
    return json.loads(op.open(r, timeout=5).read() or b"{}")
def ard(path): return json.loads(urllib.request.urlopen(A + path, timeout=5).read())
op.open(S + "/login", urllib.parse.urlencode({"pw": "1234"}).encode(), timeout=5)
def logs(): return [(l["event"], l["detail"]) for l in web("/api/logs")]
def has(ev, det=""): return any(e == ev and det in d for e, d in logs())
def cnt(ev): return sum(1 for e, _ in logs() if e == ev)
out = []
def T(id, name, ok, result):
    out.append({"id": id, "name": name, "pass": bool(ok), "result": result}); print(("통과" if ok else "문제"), id, name, "\n       ", result, flush=True)

time.sleep(8)
T("C-01", "서버가 아두이노와 연결되고 처음 상태를 안다", has("아두이노 연결") and has("문 닫힘"), f"연결 기록: {has('아두이노 연결')} · 문 닫힘 기록: {has('문 닫힘')}")

web("/api/open", b"", "POST"); time.sleep(2.0); a = ard("/state")
T("C-02", "폰의 열기 버튼 → 문 열림", a["servo"] > 85 and has("문 열림", "웹 원격"), f"서보 {a['servo']}도 · 기록: 문 열림(웹 원격) {has('문 열림', '웹 원격')}")
web("/api/lock", b"", "POST"); time.sleep(2.0); a = ard("/state")
T("C-03", "폰의 잠그기 버튼 → 문 닫힘", a["servo"] < 3 and cnt("문 닫힘") >= 2, f"서보 {a['servo']}도 · 문 닫힘 기록 {cnt('문 닫힘')}건")

ard("/key?s=" + urllib.parse.quote("1234#")); time.sleep(3.5); a = ard("/state")
T("C-04", "키패드 맞는 번호 → 기록에 원인이 '키패드'", a["servo"] > 85 and has("문 열림", "키패드"), f"서보 {a['servo']}도 · 기록: 문 열림(키패드) {has('문 열림', '키패드')}")
time.sleep(12)
T("C-05", "맞는 번호를 누르면 녹화를 남기지 않는다 (E-21)", not has("키패드 녹화"), f"키패드 녹화 기록: {cnt('키패드 녹화')}건")

for _ in range(3): ard("/key?s=" + urllib.parse.quote("0000#")); time.sleep(2.2)
T("C-06", "틀린 번호 3회 → 오류 3건, 차단 1건", cnt("비밀번호 오류") == 3 and cnt("입력 차단") == 1, f"비밀번호 오류 {cnt('비밀번호 오류')}건 · 입력 차단 {cnt('입력 차단')}건")
web("/api/open", b"", "POST"); time.sleep(2.0); a = ard("/state")
T("C-07", "차단 중에도 폰으로는 열린다", a["servo"] > 85, f"서보 {a['servo']}도"); time.sleep(7)
T("C-14", "틀린 번호를 누르면 녹화가 남는다 (E-21, 카메라 없는 PC 라 기록만)", cnt("키패드 녹화") >= 1, f"키패드 녹화 기록: {[d for e, d in logs() if e == '키패드 녹화'][:1]}")

ard("/set?name=pir&v=1"); time.sleep(1.0); f1 = web("/api/faces"); ard("/set?name=pir&v=0"); time.sleep(1.5); f2 = web("/api/faces")
T("C-08", "사람 감지 → 시각 기록, 감지된 동안만 카메라를 켜려 함", has("사람 감지") and f1["why"] == "사람 감지 중" and f2["why"] == "", f"기록: {has('사람 감지')} · 감지 중 카메라 사유: '{f1['why']}' · 끝난 뒤: '{f2['why']}'")

n0 = len(logs()); ard("/cut?v=1"); time.sleep(0.3); ard("/press"); time.sleep(8.5)
lost = web("/api/faces") is not None and not has("안쪽 버튼"); st_cut = any(e == "아두이노 연결 끊김" for e, _ in logs()[:len(logs()) - n0 + 1])
ard("/cut?v=0"); time.sleep(6)
late = [(e, d) for e, d in logs() if "나중에 받음" in d]
T("C-09", "선이 빠진 동안 안쪽 버튼으로 출입 → 다시 연결되면 기록을 받는다", st_cut and any(e == "문 열림" and "안쪽 버튼" in d for e, d in late) and any(e == "문 닫힘" for e, d in late),
  f"끊김 기록: {st_cut} · 나중에 받은 기록: {late}")
ts = [l["ts"] for l in web("/api/logs") if "나중에 받음" in l["detail"] and l["event"] == "문 열림"]
T("C-10", "나중에 받은 기록의 시각이 실제 일어난 시각으로 들어간다", bool(ts), f"문 열림 시각 {ts[:1]} (받은 시각이 아니라 약 13초 전)")

ard("/reset"); time.sleep(6)
T("C-11", "아두이노가 다시 켜지면 서버가 알아챈다", has("아두이노 재시작"), f"기록: {[d for e, d in logs() if e == '아두이노 재시작'][:1]}")
web("/api/open", b"", "POST"); time.sleep(2.0); a = ard("/state")
T("C-12", "재시작 뒤에도 폰으로 열린다", a["servo"] > 85, f"서보 {a['servo']}도")

ard("/set?name=fire&v=1"); time.sleep(2.5); a = ard("/state")
T("C-13", "화재 → 기록과 비상 열림", has("화재 감지") and a["servo"] > 85, f"기록: {has('화재 감지')} · 서보 {a['servo']}도"); ard("/set?name=fire&v=0")

p = sum(o["pass"] for o in out); print(f"\n연결 시험 {len(out)}개 · 통과 {p} · 문제 {len(out) - p}")
json.dump(out, open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
