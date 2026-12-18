/* 이슈 S-32 측정용. 서보 상태를 바꿔 가며 정해진 줄을 계속 보낸다. 받는 쪽에서 깨진 줄을 센다.
   P0 서보 신호 없음 / P1 서보 멈춤(위치 유지) / P2 도어락과 같은 속도(1초에 90도) / P3 최고 속도로 왕복 */
#include <Servo.h>
#ifndef BAUD
#define BAUD 115200
#endif
#ifndef SPIN
#define SPIN 10      // A5(19) 로 바꾸면 서보는 멈춘 채 코드만 같게 돈다 (비교용)
#endif
Servo sv; unsigned long t0; unsigned int n = 0; int phase = -1;
void setup() { Serial.begin(BAUD); pinMode(11, OUTPUT); delay(500); t0 = millis(); }
void loop() {
  unsigned long t = millis() - t0; int p = (t / 10000) % 4;
  if (t >= 40000) { sv.write(0); delay(800); sv.detach(); Serial.println(F("END")); while (1); }
  if (p != phase) { phase = p; if (p == 0) sv.detach(); else if (!sv.attached()) { sv.attach(SPIN); sv.write(0); } }
  unsigned long c = t % 10000;
  if (p == 2) { unsigned long m = c % 4000; sv.write(m < 1000 ? m * 90 / 1000 : m < 2000 ? 90 : m < 3000 ? 90 - (m - 2000) * 90 / 1000 : 0); }
  if (p == 3) sv.write((c / 600) & 1 ? 90 : 0);
  Serial.print('P'); Serial.print(p); Serial.print(' '); Serial.print(n++); Serial.println(F(" EVT OK BUTTON"));
  delay(10);
}
