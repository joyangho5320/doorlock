// 아두이노 우노(ATmega328P)를 PC에서 돌리는 도구.
// 컴파일된 .hex 를 그대로 실행하고, 키패드·버튼·센서·서보·시리얼을 흉내 낸다.
// CPU 는 avr8js (Wokwi 가 쓰는 것과 같은 에뮬레이터) 를 쓴다.
import fs from 'node:fs';
import { CPU, avrInstruction, AVRIOPort, portBConfig, portCConfig, portDConfig, AVRTimer,
  timer0Config, timer1Config, timer2Config, AVRUSART, usart0Config, PinState } from 'avr8js';

const HZ = 16e6;
const KEYS = ['123A', '456B', '789C', '*0#D'];

function loadHex(path) {
  const prog = new Uint8Array(0x8000);
  for (const line of fs.readFileSync(path, 'utf8').split('\n')) {
    if (line[0] !== ':' || line.substr(7, 2) !== '00') continue;
    const n = parseInt(line.substr(1, 2), 16), addr = parseInt(line.substr(3, 4), 16);
    for (let i = 0; i < n; i++) prog[addr + i] = parseInt(line.substr(9 + i * 2, 2), 16);
  }
  return prog;
}

export class Board {
  constructor(hexPath) {
    this.prog = loadHex(hexPath);
    this.world = { pir: false, btn: false, fire: false, gap: false, obstacle: false, forced: false, key: null };
    this.serialUp = true;          // false 면 USB 가 빠진 것: 양방향 모두 전달 안 됨
    this.t0 = 0;                   // 지나간 재시작들의 누적 시간
    this.lines = [];               // 아두이노가 보낸 줄 {t, text, lost}
    this.reset();
  }

  /* 아두이노 재시작 (전원 다시 넣기, 시리얼 포트를 새로 열 때의 리셋) */
  reset() {
    if (this.cpu) this.t0 += this.cpu.cycles / HZ * 1000;
    const cpu = this.cpu = new CPU(new Uint16Array(this.prog.buffer.slice(0)));
    this.B = new AVRIOPort(cpu, portBConfig); this.C = new AVRIOPort(cpu, portCConfig); this.D = new AVRIOPort(cpu, portDConfig);
    new AVRTimer(cpu, timer0Config); new AVRTimer(cpu, timer1Config); new AVRTimer(cpu, timer2Config);
    this.uart = new AVRUSART(cpu, usart0Config, HZ);
    this.txBuf = []; this.rxQ = [];
    this.servoDeg = 0; this.servoRise = 0; this.door = 0; this.buzzLast = -1e12;
    this.uart.onByteTransmit = b => {
      if (b === 10) { const text = Buffer.from(this.txBuf).toString('utf8').replace(/\r$/, ''); this.txBuf = [];
        this.lines.push({ t: this.ms, text, lost: !this.serialUp }); }
      else this.txBuf.push(b);
    };
    this.uart.onRxComplete = () => this.pumpRx();
    let lastB = 0;
    this.B.addListener(v => {
      const ch = v ^ lastB; lastB = v;
      if (ch & 0x04) {                                  // D10 서보 신호: 펄스 폭 → 각도
        if (v & 0x04) this.servoRise = cpu.cycles;
        else { const us = (cpu.cycles - this.servoRise) / (HZ / 1e6); this.servoDeg = (us - 544) / (2400 - 544) * 180; }
      }
      if (ch & 0x08) this.buzzLast = cpu.cycles;       // D11 부저 신호
    });
    this.D.addListener(() => this.applyKey());
    this.applyWorld();
  }

  get ms() { return this.t0 + this.cpu.cycles / HZ * 1000; }

  /* 바깥 세상 → 핀 */
  applyWorld() {
    const w = this.world;
    // 문은 서보를 따라 움직인다. 물건이 끼면 30% 아래로 못 닫히고, 억지로 열면 40% 이상 열린다.
    this.door = Math.max(this.servoDeg / 90, w.obstacle ? 0.3 : 0, w.forced ? 0.4 : 0);
    this.C.setPin(0, w.pir);                           // A0 사람 감지: 감지 HIGH
    this.C.setPin(1, !w.btn);                          // A1 버튼: 누르면 LOW
    this.C.setPin(2, !(this.door < 0.03));             // A2 리드 스위치: 닫히면 LOW
    this.C.setPin(3, !w.fire);                         // A3 불꽃: 감지 LOW
    this.C.setPin(4, !w.gap);                          // A4 문틈: 감지 LOW
    this.applyKey();
  }
  applyKey() {                                         // 키패드: 눌린 키의 행이 LOW 로 구동될 때만 그 열이 LOW
    const k = this.world.key; let low = -1;
    if (k) { const r = KEYS.findIndex(s => s.includes(k)), c = KEYS[r].indexOf(k);
      if (this.D.pinState(2 + r) === PinState.Low) low = c; }
    this.D.setPin(6, low !== 0); this.D.setPin(7, low !== 1); this.B.setPin(0, low !== 2); this.B.setPin(1, low !== 3);
  }
  set(name, v) { this.world[name] = v; this.applyWorld(); }

  /* 시간 보내기 */
  run(ms) {
    const cpu = this.cpu, end = cpu.cycles + ms * HZ / 1000;
    let next = cpu.cycles;
    while (cpu.cycles < end) {
      avrInstruction(cpu); cpu.tick();
      if (cpu.cycles >= next) { next = cpu.cycles + 16000; this.applyWorld(); }   // 1 ms 마다 문·리드 스위치 갱신
    }
  }

  /* 라즈베리파이 → 아두이노 */
  send(text) { if (!this.serialUp) return; for (const b of Buffer.from(text + '\n', 'utf8')) this.rxQ.push(b); this.pumpRx(); }
  sendRaw(bytes) { for (const b of bytes) this.rxQ.push(b); this.pumpRx(); }
  pumpRx() { if (this.rxQ.length && this.uart.writeByte(this.rxQ[0]) !== false) this.rxQ.shift(); }

  /* 사람이 하는 일 */
  key(k) { this.set('key', k); this.run(80); this.set('key', null); this.run(80); }
  type(s) { for (const k of s) this.key(k); }
  press(ms = 150) { this.set('btn', true); this.run(ms); this.set('btn', false); }

  /* 관찰 */
  get ledG() { return this.B.pinState(4) === PinState.High; }
  get ledR() { return this.B.pinState(5) === PinState.High; }
  get buzzer() { return (this.cpu.cycles - this.buzzLast) < HZ / 100; }      // 최근 10 ms 안에 신호가 바뀌었으면 울리는 중
  got(from = 0) { return this.lines.filter(l => l.t >= from && !l.lost).map(l => l.text); }
  all(from = 0) { return this.lines.filter(l => l.t >= from).map(l => l.text); }
  count(text, from = 0) { return this.all(from).filter(x => x === text).length; }
  timeOf(text, from = 0) { const l = this.lines.find(l => l.t >= from && l.text === text); return l ? l.t : null; }
}
