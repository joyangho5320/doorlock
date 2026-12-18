// 가상 아두이노를 실제 시간으로 돌리면서 서버가 붙을 수 있게 한다.
//   node bridge.mjs            → 서버 쪽: set DOOR_SERIAL=socket://localhost:4001
//   조작: http://localhost:4002/key?s=1234%23  /press  /set?name=pir&v=1  /cut?v=1 (선 뽑기)  /reset  /state
// name: pir, fire, gap, obstacle, forced
import net from 'node:net';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Board } from './sim.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const b = new Board(process.argv[2] || path.join(here, '../../03_구현/arduino/doorlock/build/doorlock.ino.hex'));
let sock = null, sent = 0, todo = [], rx = '';

setInterval(() => {                                   // 10 ms 씩 진행
  const job = todo.shift(); if (job) job();
  b.run(10);
  for (; sent < b.lines.length; sent++) { const l = b.lines[sent]; if (sock && !l.lost) sock.write(l.text + '\n'); }
}, 10);

net.createServer(s => {
  sock = s; s.setNoDelay(true);
  s.on('data', d => { rx += d.toString('utf8'); let i; while ((i = rx.indexOf('\n')) >= 0) { const line = rx.slice(0, i); rx = rx.slice(i + 1); if (b.serialUp) b.send(line); } });
  s.on('close', () => { if (sock === s) sock = null; }); s.on('error', () => {});
}).listen(4001, '127.0.0.1');

http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x'), q = u.searchParams;
  if (u.pathname === '/key') for (const k of q.get('s')) { todo.push(() => b.set('key', k)); for (let i = 0; i < 8; i++) todo.push(null); todo.push(() => b.set('key', null)); for (let i = 0; i < 8; i++) todo.push(null); }
  else if (u.pathname === '/press') { todo.push(() => b.set('btn', true)); for (let i = 0; i < 15; i++) todo.push(null); todo.push(() => b.set('btn', false)); }
  else if (u.pathname === '/set') b.set(q.get('name'), q.get('v') === '1');
  else if (u.pathname === '/cut') b.serialUp = q.get('v') !== '1';
  else if (u.pathname === '/reset') b.reset();
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.end(JSON.stringify({ servo: Math.round(b.servoDeg), ledG: b.ledG, ledR: b.ledR, buzzer: b.buzzer, serialUp: b.serialUp, lines: b.lines.slice(-15).map(l => l.text + (l.lost ? ' (전달 안 됨)' : '')) }));
}).listen(4002, '127.0.0.1');
console.log('가상 아두이노: 시리얼 socket://localhost:4001 · 조작 http://localhost:4002');
