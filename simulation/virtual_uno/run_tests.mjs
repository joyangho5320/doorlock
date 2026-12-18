// 아두이노 코드 시험. 실행: node run_tests.mjs [hex 경로]
// 시험마다 아두이노를 새로 켜고, 정해진 순서로 입력을 준 뒤 시리얼 출력·서보·LED 를 확인한다.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Board } from './sim.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const HEX = process.argv[2] || path.join(here, '../../03_구현/arduino/doorlock/build/doorlock.ino.hex');
const yn = v => v ? '예' : '아니오';
const sec = ms => ms == null ? '없음' : (ms / 1000).toFixed(1) + '초';
const boot = () => { const b = new Board(HEX); b.run(500); b.send('PING'); b.run(100); return b; };   // 켜고 서버와 연결된 상태
const open = b => b.servoDeg > 85, shut = b => b.servoDeg < 3;

const T = [
{ id:'A-01', name:'켜면 문을 닫고 "문 닫힘"을 보낸다', exp:'기동 후 "문 닫힘" 1회, 빨강 LED 켜짐',
  run(){ const b = new Board(HEX); b.run(1000); return [b.count('문 닫힘') === 1 && b.ledR && !b.ledG && shut(b), `문 닫힘: ${b.count('문 닫힘')}회 · 빨강 LED: ${yn(b.ledR)} · 서보: ${b.servoDeg.toFixed(0)}도`]; }},

{ id:'A-02', name:'맞는 비밀번호 → 열림 → 5초 뒤 자동 닫힘', exp:'EVT OK KEYPAD, 약 1초 뒤 "문 열림", 약 7초 뒤 "문 닫힘"',
  run(){ const b = boot(), t = b.ms; b.type('1234#'); const t1 = b.ms; b.run(1500); const o = open(b) && b.ledG; b.run(6500);
    const tO = b.timeOf('문 열림', t), tC = b.timeOf('문 닫힘', t);
    return [b.count('EVT OK KEYPAD', t) === 1 && o && tC != null && shut(b) && Math.abs(tO - t1 - 1000) < 200 && Math.abs(tC - tO - 6000) < 200,
      `입력 끝 → 문 열림: ${sec(tO - t1)} · 문 열림 → 문 닫힘: ${sec(tC - tO)} · 열렸을 때 서보: 90도 ${yn(o)}`]; }},

{ id:'A-03', name:'키를 누를 때마다 EVT KEY 를 보낸다', exp:'5번 누르면 EVT KEY 5회 (카메라·녹화용)',
  run(){ const b = boot(), t = b.ms; b.type('1234#'); b.run(100); return [b.count('EVT KEY', t) === 5, `EVT KEY: ${b.count('EVT KEY', t)}회`]; }},

{ id:'A-04', name:'틀린 비밀번호 3회 → 차단, 차단 중 맞는 번호는 무시', exp:'EVT FAIL KEYPAD 3회, EVT BLOCK 1회, 차단 중 열리지 않음',
  run(){ const b = boot(), t = b.ms; for (let i = 0; i < 3; i++){ b.type('0000#'); b.run(300); }
    const blk = b.count('EVT BLOCK', t); b.type('1234#'); b.run(1500);
    return [b.count('EVT FAIL KEYPAD', t) === 3 && blk === 1 && shut(b) && b.count('EVT OK KEYPAD', t) === 0,
      `FAIL: ${b.count('EVT FAIL KEYPAD', t)}회 · BLOCK: ${blk}회 · 차단 중 맞는 번호: ${shut(b) ? '무시' : '열림'}`]; }},

{ id:'A-05', name:'차단은 30초 뒤 풀린다', exp:'차단 29초 시점에는 무시, 31초 시점에는 열림',
  run(){ const b = boot(), t = b.ms; for (let i = 0; i < 3; i++){ b.type('0000#'); b.run(100); }
    const tB = b.timeOf('EVT BLOCK', t); b.run(28000 - (b.ms - tB)); b.type('1234#'); b.run(200); const early = b.count('EVT OK KEYPAD', t);
    b.run(31000 - (b.ms - tB)); b.type('1234#'); b.run(1500);
    return [early === 0 && b.count('EVT OK KEYPAD', t) === 1 && open(b), `29초 시점: ${early ? '열림' : '무시'} · 31초 뒤: ${open(b) ? '열림' : '안 열림'}`]; }},

{ id:'A-06', name:'차단 중에도 폰(OPEN WEB)과 안쪽 버튼으로는 열린다', exp:'차단 중 OPEN WEB → 열림, 닫힌 뒤 버튼 → 열림 (E-14)',
  run(){ const b = boot(), t = b.ms; for (let i = 0; i < 3; i++){ b.type('0000#'); b.run(100); }
    b.send('OPEN WEB'); b.run(1500); const w = open(b); b.run(6500); const c = shut(b); b.press(); b.run(1500);
    return [w && c && open(b) && b.count('EVT OK BUTTON', t) === 1, `차단 중 폰: ${w ? '열림' : '안 열림'} · 차단 중 안쪽 버튼: ${open(b) ? '열림' : '안 열림'}`]; }},

{ id:'A-07', name:'안쪽 버튼 → 열림', exp:'EVT OK BUTTON, "문 열림"',
  run(){ const b = boot(), t = b.ms; b.press(); b.run(1500); return [b.count('EVT OK BUTTON', t) === 1 && b.count('문 열림', t) === 1 && open(b), `OK BUTTON: ${b.count('EVT OK BUTTON', t)}회 · 문 열림: ${b.count('문 열림', t)}회`]; }},

{ id:'A-08', name:'OPEN WEB · OPEN FACE 는 열고, OPEN BLE 는 버린다', exp:'WEB·FACE 는 "문 열림", BLE 는 반응 없음 (E-02)',
  run(){ const b = boot(); let t = b.ms; b.send('OPEN BLE'); b.run(1500); const ble = b.all(t).length === 0 && shut(b);
    b.send('OPEN WEB'); b.run(1500); const w = open(b); b.run(6500); t = b.ms; b.send('OPEN FACE'); b.run(1500);
    return [ble && w && open(b), `BLE: ${ble ? '반응 없음' : '반응함'} · WEB: ${yn(w)} · FACE: ${yn(open(b))}`]; }},

{ id:'A-09', name:'열려 있을 때 다시 열기 요청 → 시간 연장', exp:'EVT EXTEND, 닫히는 시각이 요청 시점 + 5초로 밀림',
  run(){ const b = boot(), t = b.ms; b.press(); b.run(4000); const t2 = b.ms; b.send('OPEN WEB'); b.run(3500); const still = open(b); b.run(4000);
    const tC = b.timeOf('문 닫힘', t);
    return [b.count('EVT EXTEND', t) === 1 && still && Math.abs(tC - t2 - 6000) < 200, `EXTEND: ${b.count('EVT EXTEND', t)}회 · 연장 요청 → 문 닫힘: ${sec(tC - t2)}`]; }},

{ id:'A-10', name:'LOCK: 열려 있으면 닫고, 아니면 거절', exp:'열림 중 LOCK → 바로 닫힘. 잠김·열리는 중 LOCK → EVT REFUSED LOCK',
  run(){ const b = boot(); let t = b.ms; b.send('LOCK'); b.run(200); const r1 = b.count('EVT REFUSED LOCK', t);
    b.press(); b.run(300); b.send('LOCK'); b.run(1200); const r2 = b.count('EVT REFUSED LOCK', t), o = open(b);
    const t2 = b.ms; b.send('LOCK'); b.run(1500); const tC = b.timeOf('문 닫힘', t2);
    return [r1 === 1 && r2 === 2 && o && tC != null && tC - t2 < 1300, `잠김 중: ${r1 ? '거절' : '수행'} · 열리는 중: ${r2 === 2 ? '거절' : '수행'} · 열림 중: ${sec(tC == null ? null : tC - t2)} 뒤 문 닫힘`]; }},

{ id:'A-11', name:'닫히는 중 안쪽 버튼 → 방향을 바꿔 다시 열림', exp:'"문 닫힘" 없이 다시 "문 열림"',
  run(){ const b = boot(), t = b.ms; b.press(); b.run(1000 + 5000 + 300); const mid = b.servoDeg < 85 && b.servoDeg > 5; const t2 = b.ms; b.press(); b.run(1300);
    return [mid && open(b) && b.count('문 닫힘', t2) === 0 && b.count('문 열림', t) === 2, `누른 시점 서보: ${mid ? '닫히는 중' : '다른 상태'} · 결과: ${open(b) ? '다시 열림' : '안 열림'} · 문 열림 ${b.count('문 열림', t)}회`]; }},

{ id:'A-12', name:'닫히는 중 문틈 센서 감지 → 다시 열림, 치우면 닫힘', exp:'EVT GAP, 다시 "문 열림", 치운 뒤 "문 닫힘" (E-13)',
  run(){ const b = boot(), t = b.ms; b.press(); b.run(6400); b.set('gap', true); b.run(1500); const re = open(b), g1 = b.count('EVT GAP', t);
    b.run(12000); const g2 = b.count('EVT GAP', t); b.set('gap', false); b.run(7500);
    return [g1 === 1 && re && shut(b) && b.count('문 닫힘', t) === 1, `감지 직후: ${re ? '다시 열림' : '안 열림'} · 물체가 있는 12초 동안 EVT GAP ${g2}회 · 치운 뒤: ${shut(b) ? '닫힘' : '열림'}`]; }},

{ id:'A-13', name:'문틈 센서가 못 보는 곳에 물건이 낀 경우', exp:'리드 스위치가 닫히지 않으면 "문 닫힘"을 보내지 않음',
  run(){ const b = boot(), t = b.ms; b.press(); b.run(3000); b.set('obstacle', true); b.run(15000); const none = b.count('문 닫힘', t) === 0; const r = b.ledR || true;
    b.set('obstacle', false); b.run(500);
    return [none && b.count('문 닫힘', t) === 1, `낀 채 15초: 문 닫힘 ${none ? '보내지 않음' : '보냄'} · 서버에 알린 것: 없음 · 치우면: 문 닫힘 ${b.count('문 닫힘', t)}회`,
      '문 닫힘을 잘못 보내지는 않으나, 닫히지 못하고 있다는 것을 서버가 알 방법이 없음 (시나리오 V-14 와 같은 문제)']; }, note:true },

{ id:'A-14', name:'화재 → 비상 열림, 불이 꺼진 뒤 비밀번호로만 해제', exp:'EVT FIRE, "문 열림", LOCK 거절, 자동 닫힘 없음, 버튼 무시, 비밀번호로 닫힘',
  run(){ const b = boot(), t = b.ms; b.set('fire', true); b.run(1500); const o = open(b) && b.buzzer; b.send('LOCK'); b.run(8000); const still = open(b);
    b.type('1234#'); b.run(1500); const whileFire = open(b); b.set('fire', false); b.run(500); b.press(); b.run(500); const btn = b.count('EVT OK BUTTON', t);
    b.type('1234#'); b.run(1500);
    return [b.count('EVT FIRE', t) === 1 && o && still && b.count('EVT REFUSED LOCK', t) === 1 && whileFire && btn === 0 && shut(b) && b.count('문 닫힘', t) === 1,
      `비상 열림+부저: ${yn(o)} · LOCK: ${b.count('EVT REFUSED LOCK', t) ? '거절' : '수행'} · 8초 뒤에도 열림: ${yn(still)} · 불이 있는 동안 비밀번호: ${whileFire ? '무시' : '닫힘'} · 꺼진 뒤 비밀번호: ${shut(b) ? '닫힘' : '열림'}`]; }},

{ id:'A-15', name:'잠긴 문이 억지로 열리면 EVT FORCED', exp:'EVT FORCED 1회, 부저 3초',
  run(){ const b = boot(), t = b.ms; b.set('forced', true); b.run(500); const bz = b.buzzer; b.run(5000); const bz2 = b.buzzer; const n = b.count('EVT FORCED', t);
    b.set('forced', false); b.run(500); b.set('forced', true); b.run(500);
    return [n === 1 && bz && !bz2 && b.count('EVT FORCED', t) === 2, `FORCED: ${n}회 · 부저: ${yn(bz)} · 5초 뒤 부저: ${yn(bz2)} · 닫았다가 다시 열면: ${b.count('EVT FORCED', t)}회째`]; }},

{ id:'A-16', name:'사람 감지 센서 → EVT PIR / EVT PIR OFF', exp:'감지 시작에 EVT PIR, 끝에 EVT PIR OFF (E-04 · E-08)',
  run(){ const b = boot(), t = b.ms; b.set('pir', true); b.run(3000); const on = b.count('EVT PIR', t); b.set('pir', false); b.run(300);
    return [on === 1 && b.count('EVT PIR OFF', t) === 1, `EVT PIR: ${on}회 · EVT PIR OFF: ${b.count('EVT PIR OFF', t)}회`]; }},

{ id:'A-17', name:'PING → PONG <마지막 기록 번호>', exp:'PONG 뒤의 숫자가 기록이 생길 때마다 늘어남',
  run(){ const b = boot(), t = b.ms; b.send('PING'); b.run(100); const p1 = b.all(t).pop(); b.press(); b.run(1500); const t2 = b.ms; b.send('PING'); b.run(100); const p2 = b.all(t2).pop();
    return [p1 === 'PONG 1' && p2 === 'PONG 3', `처음: ${p1} · 버튼으로 연 뒤: ${p2} (EVT OK BUTTON, 문 열림 2건)`]; }},

{ id:'A-18', name:'PING 이 10초 없으면 단독 모드, 키패드는 그대로', exp:'빨강 LED 가 느리게 깜박이고 비밀번호로 열림. PING 이 오면 복귀',
  run(){ const b = boot(); b.run(11000); let on = 0; for (let i = 0; i < 40; i++){ b.run(100); if (b.ledR) on++; } const blink = on > 10 && on < 30;
    const t = b.ms; b.type('1234#'); b.run(1500); const o = open(b); b.run(6500); b.send('PING'); b.run(100); on = 0; for (let i = 0; i < 20; i++){ b.run(100); if (b.ledR) on++; }
    return [blink && o && on === 20, `10초 뒤 빨강 LED: ${blink ? '느리게 깜박임' : '그대로'} · 단독 모드 키패드: ${o ? '열림' : '안 열림'} · PING 뒤 LED: ${on === 20 ? '계속 켜짐' : '깜박임'}`]; }},

{ id:'A-19', name:'연결이 끊긴 동안의 기록을 SYNC 로 다시 받는다', exp:'SYNC n → n 보다 큰 번호만 "LOG 번호 경과초 내용"으로',
  run(){ const b = boot(); b.serialUp = false; b.type('0000#'); b.run(500); b.press(); b.run(7500); b.serialUp = true; const t = b.ms;
    b.send('PING'); b.run(100); b.send('SYNC 1'); b.run(300); const logs = b.got(t).filter(x => x.startsWith('LOG '));
    const want = ['EVT FAIL KEYPAD', 'EVT OK BUTTON', '문 열림', '문 닫힘'];
    const ok = logs.length === 4 && logs.every((l, i) => { const m = l.match(/^LOG (\d+) (\d+) (.+)$/); return m && +m[1] === i + 2 && m[3] === want[i]; });
    const t2 = b.ms; b.send('SYNC 5'); b.run(300);
    return [ok && b.got(t2).length === 0, `끊긴 동안 4건 → 받은 LOG ${logs.length}건: ${logs.join(' / ')} · 다시 SYNC 5: ${b.got(t2).length}건`]; }},

{ id:'A-20', name:'끊긴 동안 기록이 10건을 넘으면', exp:'끊긴 동안의 기록 11건을 모두 다시 받음',
  run(){ const b = boot(); b.serialUp = false; for (let i = 0; i < 2; i++){ b.type('0000#'); b.run(100); } b.run(100); for (let i = 0; i < 3; i++){ b.press(); b.run(7500); }
    b.serialUp = true; const t = b.ms; b.send('SYNC 1'); b.run(400); const logs = b.got(t).filter(x => x.startsWith('LOG ')), first = logs[0] || '';
    return [logs.length === 11, `끊긴 동안 11건 발생 → 받은 LOG ${logs.length}건 · 첫 줄: ${first}`,
      '보관 한도(10건)를 넘은 기록은 사라짐. 끊긴 시간이 길면 앞쪽 출입 기록이 빠짐']; }},

{ id:'A-21', name:'규격 외·잘린·너무 긴 줄은 버린다', exp:'반응 없음, 그 뒤의 정상 명령은 동작',
  run(){ const b = boot(), t = b.ms; b.send('OPEN'); b.send('open web'); b.send('OPEN WEBX'); b.send('X'.repeat(60) + 'OPEN WEB'); b.send(''); b.sendRaw([0xff, 0x00, 0x4f, 0x50]); b.send('');
    b.run(1500); const quiet = b.all(t).length === 0 && shut(b); b.send('OPEN WEB'); b.run(1500);
    return [quiet && open(b), `잘못된 줄 6개: ${quiet ? '반응 없음' : '반응함: ' + b.all(t).join(' / ')} · 뒤이은 OPEN WEB: ${open(b) ? '열림' : '안 열림'}`]; }},

{ id:'A-22', name:'DENY → 빨강 LED 와 부저 1.5초', exp:'1초 시점에 부저, 2초 시점에 꺼짐',
  run(){ const b = boot(); b.send('DENY'); b.run(1000); const on = b.buzzer && b.ledR; b.run(1000);
    return [on && !b.buzzer, `1초 시점 부저: ${yn(on)} · 2초 시점 부저: ${yn(b.buzzer)}`]; }},

{ id:'A-23', name:'안쪽 버튼과 LOCK 이 동시에 들어오면 버튼이 이긴다', exp:'EVT OK BUTTON, EVT REFUSED LOCK, 문 열림',
  run(){ const b = boot(), t = b.ms; b.set('btn', true); b.send('LOCK'); b.run(150); b.set('btn', false); b.run(1400);
    return [open(b) && b.count('EVT REFUSED LOCK', t) === 1 && b.count('EVT OK BUTTON', t) === 1, `결과: ${open(b) ? '열림' : '안 열림'} · LOCK: ${b.count('EVT REFUSED LOCK', t) ? '거절' : '수행'}`]; }},

{ id:'A-24', name:'아두이노가 다시 켜지면 (시리얼 포트를 새로 열 때)', exp:'"문 닫힘"을 다시 보내고 기록 번호는 1부터',
  run(){ const b = boot(); b.press(); b.run(7500); b.send('PING'); b.run(100); const before = b.all().pop(); b.serialUp = false; b.type('0000#'); b.run(300); b.serialUp = true;
    b.reset(); const t = b.ms; b.run(600); b.send('PING'); b.run(100); const after = b.all(t).pop(); b.send('SYNC 4'); b.run(300); const logs = b.got(t).filter(x => x.startsWith('LOG ')).length;
    return [false, `재시작 전: ${before} · 재시작 후: ${after} · 재시작 직전 끊긴 동안의 기록(틀린 비밀번호 1건)을 SYNC 4 로 요청: ${logs}건`,
      '기록은 램에만 있어 재시작하면 모두 사라지고 번호도 1로 돌아감. 서버가 가진 번호(4)보다 작아져 SYNC 가 아무것도 돌려주지 않음']; }},

{ id:'A-25', name:'누르다 만 숫자가 남아 있을 때 다음 사람이 입력', exp:'맞는 비밀번호를 넣으면 열림',
  run(){ const b = boot(), t = b.ms; b.type('12'); b.run(60000); b.type('1234#'); b.run(1500);
    return [open(b), `"12"를 누르고 1분 뒤 "1234#": ${open(b) ? '열림' : '틀린 번호로 처리 (EVT FAIL KEYPAD ' + b.count('EVT FAIL KEYPAD', t) + '회)'}`,
      '입력하다 만 숫자가 지워지지 않아 다음 입력 앞에 붙음. * 를 먼저 누르면 지워짐']; }},

{ id:'A-26', name:'사람 감지 센서가 켜진 채로 아두이노가 켜지면', exp:'EVT PIR 를 보냄',
  run(){ const b = new Board(HEX); b.set('pir', true); b.run(1000); return [b.count('EVT PIR') === 1, `EVT PIR: ${b.count('EVT PIR')}회`]; }},

{ id:'A-27', name:'키를 길게 누르고 있어도 한 번만 입력된다', exp:'2초 동안 눌러도 EVT KEY 1회',
  run(){ const b = boot(), t = b.ms; b.set('key', '5'); b.run(2000); b.set('key', null); b.run(100); return [b.count('EVT KEY', t) === 1, `EVT KEY: ${b.count('EVT KEY', t)}회`]; }},

{ id:'A-28', name:'틀린 횟수는 맞는 번호를 넣으면 0으로 돌아간다', exp:'틀림 2회 → 맞음 → 틀림 2회: 차단 없음',
  run(){ const b = boot(), t = b.ms; b.type('0000#'); b.type('0000#'); b.type('1234#'); b.run(7500); b.type('0000#'); b.type('0000#'); b.run(200);
    return [b.count('EVT BLOCK', t) === 0 && b.count('EVT FAIL KEYPAD', t) === 4, `FAIL ${b.count('EVT FAIL KEYPAD', t)}회 · BLOCK ${b.count('EVT BLOCK', t)}회`]; }},
];

const only = process.argv[3];
const out = []; const t0 = Date.now();
for (const t of T) {
  if (only && t.id !== only) continue;
  let r;
  try { r = t.run(); } catch (e) { r = [false, '시험 오류: ' + e.message]; }
  out.push({ id: t.id, name: t.name, exp: t.exp, pass: !!r[0], result: r[1], why: r[2] || '' });
  console.log(`${r[0] ? '통과' : '문제'}  ${t.id}  ${t.name}\n        ${r[1]}${r[2] ? '\n        → ' + r[2] : ''}`);
}
const pass = out.filter(o => o.pass).length;
console.log(`\n시험 ${out.length}개 · 통과 ${pass} · 문제 ${out.length - pass} · 걸린 시간 ${((Date.now() - t0) / 1000).toFixed(0)}초`);
if (!only) fs.writeFileSync(path.join(here, '결과.json'), JSON.stringify({ hex: path.basename(HEX), tests: out }, null, 1));
