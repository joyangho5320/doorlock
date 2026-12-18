/*
  원격 디지털 도어락 - 아두이노 우노
  기준: 설계서 v0.3 (4.1 · 4.3 · 4.4 · 4.5절) + 기능결정 기록 E-01 ~ E-15
        시나리오 시뮬레이션 v1.0 의 아두이노 부분과 같은 규칙

  역할: 문(서보)·키패드·안쪽 버튼·센서를 직접 다루고, 결과를 USB 시리얼로 라즈베리파이에 알린다.
        라즈베리파이가 꺼져도 키패드와 안쪽 버튼은 그대로 동작한다.

  통신: 115200 bps, 한 줄에 메시지 하나 (UTF-8)
    아두이노 → 라즈베리파이
      문 열림 / 문 닫힘                    과제 지정 문구
      EVT OK KEYPAD / EVT OK BUTTON        현장 인증 성공
      EVT FAIL KEYPAD / EVT BLOCK          비밀번호 오류 / 3회 오류 차단
      EVT FIRE / EVT FORCED / EVT GAP      화재 / 강제 개방 / 닫히는 중 문틈 감지
      EVT REFUSED LOCK / EVT EXTEND        명령 거절 / 열림 시간 연장
      EVT PIR / EVT PIR OFF / EVT KEY      사람 감지 시작·끝 / 키 눌림   (기록 번호 없음)
      PONG <번호>                          생존 응답 + 마지막 기록 번호
      LOG <번호> <경과초> <내용>           SYNC 에 대한 답 (못 받은 기록)
    라즈베리파이 → 아두이노
      PING / OPEN WEB / OPEN FACE / LOCK / DENY / SYNC <번호>
      TEST ON / TEST OFF / TEST KEY <키> / TEST PIR·BTN·REED·GAP <0 또는 1>     검사용 (E-22)
*/
#include <Servo.h>
#include <avr/pgmspace.h>

/* ───────── 핀 (설계서 3.2절, A4 는 E-13 으로 추가) ───────── */
const uint8_t PIN_ROW[4] = {2, 3, 4, 5};      // 키패드 행
const uint8_t PIN_COL[4] = {6, 7, 8, 9};      // 키패드 열
const uint8_t PIN_SERVO = 10;
const uint8_t PIN_BUZZ  = 11;
const uint8_t PIN_LED_G = 12;
const uint8_t PIN_LED_R = 13;
const uint8_t PIN_PIR   = A0;                 // 사람 감지 센서 HC-SR501
const uint8_t PIN_BTN   = A1;                 // 안쪽 열림 버튼
const uint8_t PIN_REED  = A2;                 // 리드 스위치 (문 닫힘 확인)
const uint8_t PIN_FLAME = A3;                 // 불꽃 센서
const uint8_t PIN_GAP   = A4;                 // 문틈 센서 TCRT5000

/* ───────── 센서 극성: 실물 모듈로 확인한 뒤 맞춘다 ───────── */
const uint8_t PIR_ON   = HIGH;                // HC-SR501: 감지하면 HIGH
const uint8_t BTN_ON   = LOW;                 // 버튼: 누르면 GND (내부 풀업)
const uint8_t REED_ON  = LOW;                 // 리드 스위치: 문이 닫히면 GND (내부 풀업)
const uint8_t FLAME_ON = LOW;                 // 불꽃 센서 모듈 DO: 감지하면 LOW (실물 확인)
const uint8_t GAP_ON   = LOW;                 // TCRT5000 모듈 DO: 물체가 있으면 LOW (실물 확인)

/* ───────── 설계 값 ───────── */
const char PASSWORD[] = "1234";               // 시험용 값. 실물에서는 바꾼다
const unsigned long MOVE_MS  = 1000;          // 문이 움직이는 시간
const unsigned long HOLD_MS  = 5000;          // 열림 유지 후 자동 닫힘
const unsigned long BLOCK_MS = 30000;         // 3회 오류 시 키패드 차단
const uint8_t       FAIL_MAX = 3;
const unsigned long ALONE_MS = 10000;         // PING 이 이만큼 없으면 단독 모드
const unsigned long DENY_MS  = 1500;          // 미등록 방문자 표시 시간
const unsigned long FORCED_BUZZ_MS = 3000;
const uint8_t ANGLE_CLOSED = 0;               // 서보 각도. 실물 조립 후 맞춘다
const uint8_t ANGLE_OPEN   = 90;
const uint8_t BUF_MAX = 10;                   // 보관하는 기록 수
const unsigned long ENTRY_MS = 5000;          // 이 시간 동안 다음 키가 없으면 누르다 만 숫자를 지운다 (E-23)
const uint8_t PIN_MAX = 8;                    // 비밀번호 입력 최대 자릿수

/* ───────── 기록되는 메시지 ───────── */
enum { R_OPENED, R_CLOSED, R_OK_KEYPAD, R_OK_BUTTON, R_FAIL, R_BLOCK, R_FIRE, R_FORCED, R_GAP, R_REFUSED_LOCK, R_EXTEND };
const char M0[]  PROGMEM = "문 열림";
const char M1[]  PROGMEM = "문 닫힘";
const char M2[]  PROGMEM = "EVT OK KEYPAD";
const char M3[]  PROGMEM = "EVT OK BUTTON";
const char M4[]  PROGMEM = "EVT FAIL KEYPAD";
const char M5[]  PROGMEM = "EVT BLOCK";
const char M6[]  PROGMEM = "EVT FIRE";
const char M7[]  PROGMEM = "EVT FORCED";
const char M8[]  PROGMEM = "EVT GAP";
const char M9[]  PROGMEM = "EVT REFUSED LOCK";
const char M10[] PROGMEM = "EVT EXTEND";
const char* const MSG[] PROGMEM = {M0, M1, M2, M3, M4, M5, M6, M7, M8, M9, M10};

struct Rec { unsigned long t; unsigned int n; uint8_t code; };
Rec buf[BUF_MAX];
uint8_t bufCount = 0, bufHead = 0;            // bufHead: 가장 오래된 기록의 위치
unsigned int seqNo = 0;                       // 마지막 기록 번호

/* ───────── 상태 ───────── */
enum State { LOCKED, OPENING, OPEN, CLOSING, FIRE };
State state = CLOSING;                        // 기동 시 닫는 동작부터: 리드 스위치로 확인한 뒤 잠김
Servo door;
int pos = 0;                                  // 문 위치 0(닫힘) ~ 1000(열림)
unsigned long now = 0, lastTick = 0;
unsigned long closeAt = 0, blockedUntil = 0, lastPing = 0, denyUntil = 0, buzzUntil = 0;
bool blocked = false, alone = false, denying = false, buzzing = false;
bool forcedSent = false, fireOpenSent = false;
uint8_t fails = 0;
bool pirWas = false, btnWas = false;
bool toneOn = false;

char entry[PIN_MAX + 1]; uint8_t entryLen = 0; unsigned long entryAt = 0;
char rx[24]; uint8_t rxLen = 0; bool rxOver = false;

/* 입력 하나를 흔들림 없이 읽는다: 30 ms 동안 같은 값이어야 바뀐 것으로 본다 */
struct Deb { uint8_t pin; uint8_t on; bool val; bool raw; unsigned long t; uint8_t force; };   // force: 0 실제 핀, 1 꺼짐으로, 2 켜짐으로 (검사용)
Deb dBtn = {PIN_BTN, BTN_ON}, dReed = {PIN_REED, REED_ON}, dFlame = {PIN_FLAME, FLAME_ON}, dGap = {PIN_GAP, GAP_ON}, dPir = {PIN_PIR, PIR_ON};
bool readDeb(Deb &d) {
  bool r = d.force ? d.force == 2 : digitalRead(d.pin) == d.on;
  if (r != d.raw) { d.raw = r; d.t = now; }
  else if (r != d.val && now - d.t >= 30) d.val = r;
  return d.val;
}

/* ───────── 보내기 ───────── */
void printMsg(uint8_t code) { Serial.print((const __FlashStringHelper*)pgm_read_word(&MSG[code])); }

/* 기록되는 메시지: 번호를 붙여 보관하고 보낸다 (E-11) */
void emitRec(uint8_t code) {
  uint8_t i;
  seqNo++;
  if (bufCount < BUF_MAX) i = (bufHead + bufCount++) % BUF_MAX;
  else { i = bufHead; bufHead = (bufHead + 1) % BUF_MAX; }      // 가득 차면 가장 오래된 것을 지운다
  buf[i].t = now; buf[i].n = seqNo; buf[i].code = code;
  printMsg(code); Serial.println();
}

/* ───────── 문 ───────── */
void reqOpen() {
  if (state == LOCKED || state == CLOSING) state = OPENING;      // 닫히는 중이면 방향을 바꾼다
  else if (state == OPEN) { closeAt = now + HOLD_MS; emitRec(R_EXTEND); }
}

/* ───────── 검사 모드 (E-22): 센서 값을 넣어 본다. 30초 동안 TEST 명령이 없으면 저절로 끝난다 ───────── */
void onKey(char k);
const unsigned long TEST_MS = 30000;
bool testing = false; unsigned long testUntil = 0;
void testOff() { testing = false; dBtn.force = dReed.force = dGap.force = dPir.force = 0; }
void onTest(const char* s) {                  // "TEST " 다음 글자부터
  if (!strcmp_P(s, PSTR("ON"))) testing = true;
  else if (!testing) return;
  else if (!strcmp_P(s, PSTR("OFF"))) { testOff(); Serial.println(F("TEST DONE")); return; }
  else if (!strncmp_P(s, PSTR("KEY "), 4) && s[4] && !s[5]) onKey(s[4]);
  else {
    Deb* d = !strncmp_P(s, PSTR("PIR "), 4) ? &dPir : !strncmp_P(s, PSTR("BTN "), 4) ? &dBtn : !strncmp_P(s, PSTR("GAP "), 4) ? &dGap : 0;
    const char* v = s + 4;
    if (!strncmp_P(s, PSTR("REED "), 5)) { d = &dReed; v = s + 5; }
    if (!d || (*v != '0' && *v != '1')) return;
    d->force = *v == '1' ? 2 : 1;
  }
  testUntil = now + TEST_MS;
  Serial.println(F("TEST OK"));
}

/* ───────── 라즈베리파이 명령 ───────── */
void onCommand(const char* s) {
  if (!strcmp_P(s, PSTR("PING"))) {
    lastPing = now; alone = false;
    Serial.print(F("PONG ")); Serial.println(seqNo);
  } else if (!strcmp_P(s, PSTR("OPEN WEB")) || !strcmp_P(s, PSTR("OPEN FACE"))) {
    reqOpen();
  } else if (!strcmp_P(s, PSTR("LOCK"))) {
    if (state == OPEN) state = CLOSING; else emitRec(R_REFUSED_LOCK);
  } else if (!strcmp_P(s, PSTR("DENY"))) {
    denyUntil = now + DENY_MS; denying = true;
  } else if (!strncmp_P(s, PSTR("TEST "), 5)) {
    onTest(s + 5);
  } else if (!strncmp_P(s, PSTR("SYNC "), 5) && isDigit(s[5])) {
    unsigned int from = (unsigned int)atol(s + 5);
    for (uint8_t k = 0; k < bufCount; k++) {
      Rec &e = buf[(bufHead + k) % BUF_MAX];
      if (e.n <= from) continue;                                  // 이미 받은 기록은 보내지 않는다
      Serial.print(F("LOG ")); Serial.print(e.n); Serial.print(' ');
      Serial.print((now - e.t) / 1000); Serial.print(' ');
      printMsg(e.code); Serial.println();
    }
  }
  // 그 밖의 문자열은 규격 외이므로 버린다
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      if (!rxOver && rxLen) { rx[rxLen] = 0; onCommand(rx); }
      rxLen = 0; rxOver = false;
    } else if (rxLen < sizeof(rx) - 1) rx[rxLen++] = c;
    else rxOver = true;                                           // 너무 긴 줄은 통째로 버린다
  }
}

/* ───────── 키패드 ───────── */
const char KEYS[4][4] = {{'1','2','3','A'}, {'4','5','6','B'}, {'7','8','9','C'}, {'*','0','#','D'}};
char keyStable = 0, keyRaw = 0; unsigned long keyT = 0;

char scanKeypad() {                           // 지금 눌려 있는 키 하나 (없으면 0)
  char found = 0;
  for (uint8_t r = 0; r < 4; r++) {
    pinMode(PIN_ROW[r], OUTPUT); digitalWrite(PIN_ROW[r], LOW);
    for (uint8_t c = 0; c < 4; c++) if (!found && digitalRead(PIN_COL[c]) == LOW) found = KEYS[r][c];
    pinMode(PIN_ROW[r], INPUT);
  }
  return found;
}

char readKey() {                              // 새로 눌린 순간에만 그 키를 돌려준다
  char k = scanKeypad();
  if (k != keyRaw) { keyRaw = k; keyT = now; return 0; }
  if (k != keyStable && now - keyT >= 30) { keyStable = k; return k; }
  return 0;
}

void submitEntry() {
  bool ok = entryLen == strlen(PASSWORD) && !strncmp(entry, PASSWORD, entryLen);
  entryLen = 0;
  if (state == FIRE) {                        // 비상 열림은 불이 꺼진 뒤 비밀번호로만 푼다
    if (ok && !dFlame.val) state = CLOSING;
    return;
  }
  if (ok) { fails = 0; emitRec(R_OK_KEYPAD); reqOpen(); }
  else {
    fails++; emitRec(R_FAIL); buzzUntil = now + 200; buzzing = true;
    if (fails >= FAIL_MAX) { fails = 0; blockedUntil = now + BLOCK_MS; blocked = true; emitRec(R_BLOCK); buzzUntil = now + 1000; }
  }
}

void onKey(char k) {
  Serial.println(F("EVT KEY"));               // E-07: 키가 눌리면 결과와 관계없이 알린다 (카메라·녹화용)
  entryAt = now;
  if (blocked) { entryLen = 0; return; }      // 차단 중에는 키패드를 무시한다
  if (k == '*') entryLen = 0;
  else if (k == '#') { if (entryLen) submitEntry(); }
  else if (entryLen < PIN_MAX) entry[entryLen++] = k;
  else entryLen = PIN_MAX;                    // 자릿수 초과: 더 받지 않는다 (제출하면 틀린 번호)
}

/* ───────── 표시 ───────── */
void showOutputs() {
  bool blink = (now / 250) & 1, slow = (now / 1000) & 1;
  bool g = false, r = false, bz = buzzing;
  if (state == FIRE) { g = r = blink; bz = true; }
  else if (state == OPENING) g = blink;
  else if (state == OPEN) g = true;
  else if (state == CLOSING) r = blink;
  else r = alone ? slow : true;               // 잠김. 단독 모드에서는 느리게 깜박임
  if (denying || blocked) r = true;
  if (denying) bz = true;
  digitalWrite(PIN_LED_G, g); digitalWrite(PIN_LED_R, r);
  if (bz != toneOn) { toneOn = bz; if (bz) tone(PIN_BUZZ, 2000); else noTone(PIN_BUZZ); }
}

/* ───────── 기본 ───────── */
void setup() {
  Serial.begin(115200);
  for (uint8_t i = 0; i < 4; i++) { pinMode(PIN_ROW[i], INPUT); pinMode(PIN_COL[i], INPUT_PULLUP); }
  pinMode(PIN_BUZZ, OUTPUT); pinMode(PIN_LED_G, OUTPUT); pinMode(PIN_LED_R, OUTPUT);
  pinMode(PIN_PIR, INPUT);
  pinMode(PIN_BTN, INPUT_PULLUP); pinMode(PIN_REED, INPUT_PULLUP);
  pinMode(PIN_FLAME, INPUT_PULLUP); pinMode(PIN_GAP, INPUT_PULLUP);
  door.attach(PIN_SERVO); door.write(ANGLE_CLOSED);
  lastTick = millis();
}

void loop() {
  now = millis();
  unsigned long dt = now - lastTick; lastTick = now;

  // 시간이 지난 것들
  if (blocked  && (long)(now - blockedUntil) >= 0) blocked = false;
  if (denying  && (long)(now - denyUntil)   >= 0) denying = false;
  if (buzzing  && (long)(now - buzzUntil)   >= 0) buzzing = false;
  if (entryLen && now - entryAt >= ENTRY_MS) entryLen = 0;        // 누르다 만 숫자 지우기
  if (testing  && (long)(now - testUntil)   >= 0) testOff();
  if (!alone && now - lastPing >= ALONE_MS) alone = true;         // PING 10초 없음 → 단독 모드

  readSerial();

  // 센서
  bool reedClosed = readDeb(dReed), flame = readDeb(dFlame), gap = readDeb(dGap);
  bool pir = readDeb(dPir), btn = readDeb(dBtn);

  if (pir != pirWas) { pirWas = pir; Serial.println(pir ? F("EVT PIR") : F("EVT PIR OFF")); }   // E-04 · E-08

  // 1순위: 화재 → 즉시 비상 열림
  if (flame && state != FIRE) { fireOpenSent = (state == OPEN); state = FIRE; emitRec(R_FIRE); }

  // 2순위: 안쪽 버튼 (누른 순간)
  if (btn && !btnWas && state != FIRE) { emitRec(R_OK_BUTTON); reqOpen(); }
  btnWas = btn;

  // 3순위: 키패드
  char k = readKey();
  if (k) onKey(k);

  // 문 움직이기
  int target = (state == OPENING || state == OPEN || state == FIRE) ? 1000 : 0;
  int step = (int)min(dt * 1000UL / MOVE_MS, 1000UL);
  if (pos < target) pos = min(pos + step, 1000);
  else if (pos > target) pos = max(pos - step, 0);
  door.write(map(pos, 0, 1000, ANGLE_CLOSED, ANGLE_OPEN));

  // 상태 전환
  if (state == OPENING && pos >= 1000) { state = OPEN; closeAt = now + HOLD_MS; emitRec(R_OPENED); }
  else if (state == FIRE && pos >= 1000 && !fireOpenSent) { fireOpenSent = true; emitRec(R_OPENED); }
  else if (state == OPEN && (long)(now - closeAt) >= 0) state = CLOSING;
  else if (state == CLOSING && gap) { state = OPENING; emitRec(R_GAP); }                 // E-13: 닫히는 중 문틈 감지 → 다시 열림
  else if (state == CLOSING && pos <= 0 && reedClosed) { state = LOCKED; emitRec(R_CLOSED); }   // 리드 스위치로 확인한 뒤 보고

  if (state == LOCKED) {
    if (!reedClosed && !forcedSent) { forcedSent = true; buzzUntil = now + FORCED_BUZZ_MS; buzzing = true; emitRec(R_FORCED); }
    if (reedClosed) forcedSent = false;
  }

  showOutputs();
}
