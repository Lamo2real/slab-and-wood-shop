// Sends mail through the shop's own mailbox (SMTP over TLS). Without settings, mail is saved in data/outbox instead.
import tls from 'node:tls';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { randomBytes } from 'node:crypto';
import { DATA } from './db.js';

const { SMTP_HOST: HOST, SMTP_USER: USER, SMTP_PASS: PASS } = process.env, PORT = Number(process.env.SMTP_PORT || 465), FROM = process.env.MAIL_FROM || USER;
export const mailReady = () => !!(HOST && USER && PASS);
export const own = FROM || 'test@localhost'; // the shop's own address: the one its mails come from
const b64 = s => Buffer.from(s, 'utf8').toString('base64');

export async function sendMail(to, subject, text, { html, headers = {} } = {}) {
  if (/[\r\n<>]/.test(to)) throw new Error('Ogiltig mottagare');
  const msg = [`From: =?UTF-8?B?${b64('Näfveqvarns Slab & Wood Shop')}?= <${own}>`, `To: <${to}>`, `Subject: =?UTF-8?B?${b64(subject)}?=`, `Date: ${new Date().toUTCString().replace('GMT', '+0000')}`, `Message-ID: <${randomBytes(16).toString('hex')}@${(FROM || 'x@localhost').split('@')[1]}>`, ...Object.entries(headers).map(([k, v]) => `${k}: ${v}`), 'MIME-Version: 1.0'];
  const part = (type, s) => [`Content-Type: text/${type}; charset=utf-8`, 'Content-Transfer-Encoding: base64', '', b64(s).replace(/.{76}/g, '$&\r\n')], cut = 'del-' + randomBytes(12).toString('hex');
  const content = html ? [`Content-Type: multipart/alternative; boundary="${cut}"`, '', '--' + cut, ...part('plain', text), '--' + cut, ...part('html', html), `--${cut}--`] : part('plain', text);
  if (!mailReady()) { const d = join(DATA, 'outbox'); mkdirSync(d, { recursive: true }); const f = join(d, `${Date.now()}-${randomBytes(3).toString('hex')}`); if (html) writeFileSync(f + '.html', html, { mode: 0o600 }); writeFileSync(f + '.txt', `Till: ${to}\nÄmne: ${subject}\n\n${text}\n`, { mode: 0o600 }); return; }
  const s = tls.connect({ host: HOST, port: PORT, servername: HOST }); s.setTimeout(20000, () => s.destroy(new Error('Mejlservern svarar inte')));
  let buf = '', wake, dead; const poke = () => { wake?.(); wake = null; };
  s.on('data', d => { buf += d; poke(); }); s.on('error', e => { dead = e; poke(); }); s.on('close', () => { dead ||= new Error('Mejlservern stängde'); poke(); });
  const want = async code => { for (;;) { const m = buf.match(/^(?:\d{3}-.*\r\n)*(\d{3})(?: .*)?\r\n/); if (m) { buf = buf.slice(m[0].length); if (m[1][0] !== String(code)[0]) throw new Error('Mejlservern svarade ' + m[1]); return; } if (dead) throw dead; await new Promise(r => { wake = r; }); } };
  const say = async (line, code) => { s.write(line + '\r\n'); await want(code); };
  try {
    await want(220); await say('EHLO localhost', 250); await say('AUTH PLAIN ' + b64(`\0${USER}\0${PASS}`), 235);
    await say(`MAIL FROM:<${FROM}>`, 250); await say(`RCPT TO:<${to}>`, 250); await say('DATA', 354);
    await say([...msg, ...content, '.'].join('\r\n'), 250); s.write('QUIT\r\n');
  } finally { s.end(); }
}
