// End-to-end checks against a throwaway database and a pretend Stripe. Run: npm test
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { spawn } from 'node:child_process';
import tls from 'node:tls';
import { execFileSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import './tests/admin_page.test.js'; // the admin app's pages, on a pretend browser

const PY = process.env.PYTHON || 'python3', HERE = import.meta.dirname;
// Runs Python in the app folder and gives back what it printed.
const py = (code, env = {}, input = '') => execFileSync(PY, ['-c', code], { cwd: HERE, env: { ...process.env, PYTHONIOENCODING: 'utf-8', ...env }, input }).toString();
// The shop is written in Python: these three pass JSON to slab/stats.py and back.
const bridge = name => (...a) => JSON.parse(py(`import sys; from slab import js, stats; print(js.dumps(stats.${name}(*js.loads(sys.stdin.buffer.read()))))`, {}, JSON.stringify(a)));
const stats = bridge('stats'), range = bridge('rng'), valid = bridge('valid');
// One stored item as it is, or null. Reads a copy, so the running shop's own file is left alone.
const stored = (pk, id) => { const C = mkdtempSync(join(tmpdir(), 'slab-')); try { copyFileSync(join(D, 'shop.db'), join(C, 'shop.db')); return JSON.parse(py(`
import json, os
from dev.ddb import open_table
from slab.store import Store, key
print(json.dumps(Store(*open_table(os.environ["DATA_DIR"]), lambda: 0).get("${pk}", key(${id}))))`, { DATA_DIR: C })); } finally { rmSync(C, { recursive: true }); } };

const D = mkdtempSync(join(tmpdir(), 'slab-')), P = 4391, SHOP = `localhost:${P}`, ADM = `admin.localhost:${P}`;
const KEY = 'rk_live_' + 'pretend0001', TKEY = 'rk_test_' + 'pretend0002';
const ses = new Map(), idem = new Map(); let n = 0, fail = 0, child, stripe, sid = '', pv = '';
function req(host, path, { method = 'GET', body, cookie, origin, type } = {}) {
  return new Promise((ok, no) => { const r = http.request({ port: P, host: '127.0.0.1', path, method, headers: { Host: host, ...(cookie ? { Cookie: cookie } : {}), ...(method !== 'GET' && origin !== null ? { Origin: origin || 'http://' + host } : {}), ...(type ? { 'Content-Type': type } : {}) } }, s => { const c = []; s.on('data', d => c.push(d)); s.on('end', () => { const t = Buffer.concat(c).toString(); let j; try { j = JSON.parse(t); } catch {} ok({ code: s.statusCode, h: s.headers, t, j }); }); }); r.on('error', no); r.end(body); });
}
const api = (path, method = 'GET', data, o = {}) => req(ADM, '/api/' + path, { method, body: data === undefined ? undefined : JSON.stringify(data), cookie: sid, ...o });
const page = (p, o = {}) => req(SHOP, p, { cookie: pv, ...o });
const buy = (slug, pris, over = {}) => page('/kassa/' + slug, { method: 'POST', body: new URLSearchParams({ pris, butik: 'Stockholm', namn: 'Test Kund', telefon: '070-000 00 00', ort: 'Lund', epost: 'kund@example.test', ...over }).toString() });
const product = async slug => (await api('products')).j.find(p => p.slug === slug);
const lastSes = () => [...ses.values()].at(-1), local = u => u.replace('http://' + SHOP, '');
const pass = 'ett-provlosen-123', outbox = () => existsSync(join(D, 'outbox')) ? readdirSync(join(D, 'outbox')).filter(f => f.endsWith('.txt')).sort().map(f => readFileSync(join(D, 'outbox', f), 'utf8')) : [], wait = ms => new Promise(r => setTimeout(r, ms));
before(async () => {
  stripe = http.createServer((q, s) => { const c = []; q.on('data', d => c.push(d)); q.on('end', () => {
    const out = (code, o) => { s.writeHead(code, { 'Content-Type': 'application/json' }); s.end(JSON.stringify(o)); }, b = new URLSearchParams(Buffer.concat(c).toString()), k = q.headers.authorization;
    if (![KEY, TKEY].some(x => k === 'Bearer ' + x)) return out(401, { error: { message: 'bad key' } });
    if (fail) return out(500, { error: { message: 'down' } });
    const m = q.url.match(/^\/v1\/checkout\/sessions(?:\/(\w+)(\/expire)?)?$/); if (!m) return out(404, { error: { message: 'no' } });
    if (!m[1]) { const i = q.headers['idempotency-key']; if (idem.has(i)) return out(200, idem.get(i)); const id = 'cs_' + ++n, o = { id, url: 'https://checkout.stripe.com/c/' + id, status: 'open', payment_status: 'unpaid', amount_total: +b.get('line_items[0][price_data][unit_amount]'), currency: b.get('line_items[0][price_data][currency]'), client_reference_id: b.get('client_reference_id'), success: b.get('success_url'), cancel: b.get('cancel_url'), exp: +b.get('expires_at') }; ses.set(id, o); idem.set(i, o); return out(200, o); }
    const o = ses.get(m[1]); if (m[2]) { if (o.status !== 'open') return out(400, { error: { message: 'not open' } }); o.status = 'expired'; } out(200, o);
  }); }).listen(4392);
  child = spawn(PY, ['-m', 'dev.server'], { cwd: import.meta.dirname, env: { ...process.env, PORT: P, DATA_DIR: D, STRIPE_API: 'http://127.0.0.1:4392' }, stdio: ['ignore', 'pipe', 'inherit'] });
  await new Promise(r => child.stdout.on('data', d => String(d).includes('Admin:') && r()));
});
after(() => { child.kill(); stripe.close(); stripe.closeAllConnections(); rmSync(D, { recursive: true }); });

test('shop is open before anything is set up', async () => { for (const p of ['/', '/bordsplankor', '/kassa/bookmatch-ek']) { const r = await page(p); assert.equal(r.code, 200); assert.doesNotMatch(r.t, /Webbshoppen är stängd just nu/); } assert.match((await page('/kassa/bookmatch-ek')).t, /Inga pengar dras/); });
test('admin and shop are separate addresses', async () => {
  assert.equal((await req(SHOP, '/api/me')).code, 404); assert.equal((await req('evil.example', '/')).code, 421);
  for (const p of ['products', 'orders', 'stripe', 'users', 'settings']) assert.equal((await api(p)).code, 401, p);
  assert.equal((await api('upload', 'POST', {})).code, 401);
  for (const p of ['/../data/first-login.json', '/%2e%2e/data/shop.db', '/uploads/..%2fsecret.key', '/uploads/../first-login.json', '/server.js']) assert.equal((await req(ADM, p)).code, 404, p);
});
test('first-time setup works once', async () => {
  const f = { username: 'admin', email: 'Agare@example.test', password: pass };
  assert.equal((await api('start')).j.setup, true); for (const bad of [{ password: 'kort' }, { email: 'x' }, { email: 'a@b.se\r\nBcc: c@d.se' }, { username: '' }]) assert.equal((await api('setup', 'POST', { ...f, ...bad })).code, 400);
  const r = await Promise.all([api('setup', 'POST', f), api('setup', 'POST', f)]); assert.deepEqual(r.map(x => x.code).sort(), [200, 403]); assert.equal((await api('start')).j.setup, false);
});
test('login', async () => {
  assert.equal((await api('login', 'POST', { username: 'admin', password: 'fel' })).code, 401);
  const r = await api('login', 'POST', { username: 'Admin', password: pass }); assert.equal(r.code, 200); const c = r.h['set-cookie'][0]; assert.match(c, /HttpOnly; SameSite=Strict/); assert.doesNotMatch(c, /Domain/); sid = c.split(';')[0];
  assert.equal((await api('me')).j.username, 'admin'); assert.equal((await api('products', 'POST', {}, { origin: 'http://' + SHOP })).code, 403); assert.equal((await api('products', 'POST', {}, { origin: null })).code, 403);
  for (let i = 0; i < 5; i++) await api('login', 'POST', { username: 'gissa', password: 'x' }); assert.equal((await api('login', 'POST', { username: 'gissa', password: 'x' })).code, 429);
});
test('private preview shows the closed shop', async () => { await api('stripe', 'PUT', { open: false }); const u = local((await api('preview', 'POST', {})).j.url); const r = await req(SHOP, u); pv = r.h['set-cookie'][0].split(';')[0]; const h = await page('/'); assert.equal(h.code, 200); assert.match(h.t, /Förhandsvisning/); assert.equal((await page('/', { cookie: '' })).code, 503); assert.equal((await req(SHOP, '/forhandsvisa?t=9999999999999.x')).code, 403); await api('stripe', 'PUT', { open: true }); assert.doesNotMatch((await page('/')).t, /Förhandsvisning/); });
test('all pages render with no leftovers', async () => { for (const p of ['/', '/sortiment', '/bordsplankor', '/specialtra', '/mobler', '/prislista', '/aktuellt', '/kundgalleri', '/butiker', '/om-oss', '/kontakt', '/meny', ...(await api('products')).j.map(x => '/produkt/' + x.slug)]) { const r = await page(p); assert.equal(r.code, 200, p); assert.doesNotMatch(r.t, /\{\{|undefined|NaN|\[object|>null/, p); for (const b of r.t.match(/<(a|button) [^>]*class="btn[^>]*>/g) || []) assert.ok(r.t.includes(b + '<svg class="wi'), p + b); } });
test('product create, edit, hide, delete', async () => {
  const b = { name: 'Ek <script>alert(1)</script> åäö', category: 'bordsplankor', wood: 'Ek', size: '1', fit: '', descr: '"x"', price: '5000', price_text: '', price_note: '', buy_online: 1, stock: 2, published: 1, sort: 1, specs: [{ l: 'Kant', v: 'Rå' }], images: ['/img/hero.jpg'] };
  const c = (await api('products', 'POST', b)).j; assert.ok(c.slug); let r = await page('/bordsplankor'); assert.ok(r.t.includes('/produkt/' + c.slug)); assert.doesNotMatch(r.t, /<script>alert/);
  const u = await api('products/' + c.id, 'PUT', { ...c, price: 6100 }); assert.equal(u.code, 200); assert.match((await page('/produkt/' + c.slug)).t, /6&nbsp;100/);
  assert.equal((await api('products/' + c.id, 'PUT', { ...c, price: 1 })).code, 409);
  for (const bad of [{ price: -1 }, { price: '1,5' }, { price: '' }, { stock: '' }, { name: '' }, { category: 'x' }, { images: ['https://evil.example/a.jpg'] }]) assert.equal((await api('products', 'POST', { ...b, ...bad })).code, 400, JSON.stringify(bad));
  const hid = (await api('products/' + c.id, 'PUT', { ...u.j, published: 0 })).j; assert.equal((await page('/produkt/' + c.slug)).code, 404); assert.equal(hid.published, 0);
  assert.equal((await api('products/' + c.id, 'DELETE')).code, 200); assert.equal((await api('products/' + c.id, 'DELETE')).code, 404);
});
test('the admin app reads prices the way people write them', async () => {
  const src = readFileSync(join(HERE, 'admin/app.js'), 'utf8'), tidy = Function(src.match(/^const tidy = .*$/m)[0] + '\nreturn tidy;')();
  for (const v of ['10.900', '10 900', '10\u00a0900', '10900', '10.900 kr', '10 900:-', '10900,00', '10900.00', '10.900,00', '10 900.00', ' 10 900 kr ']) assert.equal(tidy(v), '10900', v);
  assert.equal(tidy(''), ''); assert.equal(tidy('15 %'), '15'); assert.equal(tidy('1.250.000'), '1250000');
  const b = { name: 'Prisprov', category: 'bordsplankor', buy_online: 1, stock: 1, published: 0, specs: [], images: [] };
  for (const v of ['12.00', '100.00', '500.00', '1.100.00', '12 00', '1.2000', '0.500', '12,000']) assert.equal((await api('products', 'POST', { ...b, price: tidy(v) })).code, 400, v);
  assert.match(src, /b\[x\.k\] = .*x\.num \? tidy\(el\.value\)/); assert.match(src, /value: n \|\| tidy\(own\.value\) }/);
  assert.doesNotMatch(src.match(/k: 'unit'.*$/m)[0], /På förfrågan/); // an empty price already means that
});
test('an old price row on request opens without its hidden amount', () => {
  const src = readFileSync(join(HERE, 'admin/app.js'), 'utf8'), seen = {}, F = { text: (f, v) => { seen[f.k] = v; } };
  const editor = Function('h', 'F', 'act', src.match(/^function editor\(.*?^}$/ms)[0] + '\nreturn editor;')(() => ({}), F, f => f), K = { name: () => '', f: [{ k: 'amount' }, { k: 'unit' }] };
  editor('prices', K, { id: 1, amount: 9500, unit: 'På förfrågan' }); assert.equal(seen.amount, null);
  editor('prices', K, { id: 1, amount: 9500, unit: 'kr st' }); assert.equal(seen.amount, 9500);
});
test('prices, hours, news and notices reach the shop', async () => {
  const p = (await api('prices')).j[0]; await api('prices/' + p.id, 'PUT', { ...p, amount: 98765 }); assert.match((await page('/prislista')).t, /98&nbsp;765/);
  const s = (await api('stores')).j[0]; s.hours[0] = '07–23'; assert.equal((await api('stores/' + s.id, 'PUT', s)).code, 200); assert.match((await page('/butiker')).t, /07–23/);
  await api('posts', 'POST', { date: '2026-12-24', title: 'Provnyhet', body: 'Hej\n\nDu', images: [], published: 1 }); assert.match((await page('/aktuellt')).t, /Provnyhet/);
  await api('settings', 'PUT', { notice: 'Provrad', site_open: '1', stripe_key: 'x' }); assert.match((await page('/')).t, /Provrad/); assert.equal((await page('/', { cookie: '' })).code, 200); assert.ok(!('stripe_key' in (await api('settings')).j));
});
test('image upload checks the real content', async () => { const up = b => req(ADM, '/api/upload', { method: 'POST', body: b, cookie: sid }); assert.equal((await up('<svg onload=alert(1)>')).code, 400); const r = await up(readFileSync(import.meta.dirname + '/public/img/hero.jpg')); assert.equal(r.code, 200); assert.equal((await page(r.j.url)).h['content-type'], 'image/jpeg'); });
test('the shop can be closed and opened without Stripe', async () => {
  assert.equal((await api('stripe', 'PUT', { open: false })).j.open, false); const r = await page('/', { cookie: '' }); assert.equal(r.code, 503); assert.match(r.t, /Webbshoppen är stängd just nu/); const s = (await api('settings')).j;
  assert.equal((await api('settings', 'PUT', { special_title: 'Jul & nyår', special_rows: 'Alla butiker: Stängt' })).code, 200); assert.match((await page('/', { cookie: '' })).t, /<h2 class="d">Jul &#38; nyår<\/h2>.*<li><span>Alla butiker<\/span><b class="b">Stängt<\/b><\/li>.*Besök oss/s);
  assert.equal((await api('settings', 'PUT', { special_title: s.special_title, special_rows: s.special_rows })).code, 200);
  assert.equal((await api('stripe', 'PUT', { open: true })).j.open, true); assert.equal((await page('/', { cookie: '' })).code, 200);
});
test('only a restricted Stripe key is accepted', async () => {
  for (const k of ['pk_live_abcdefghijk', 'sk_live_abcdefghijk', 'hej', 'rk_live_wrongwrong']) assert.equal((await api('stripe', 'POST', { key: k, password: pass })).code, 400, k);
  assert.equal((await api('stripe', 'POST', { key: KEY, password: 'fel' })).code, 400);
  let r = await api('stripe', 'POST', { key: TKEY, password: pass }); assert.equal(r.code, 200); assert.equal(r.j.mode, 'test'); assert.equal(lastSes().status, 'expired');
  assert.ok(!r.t.includes(TKEY)); assert.ok(!readFileSync(join(D, 'shop.db')).includes(TKEY)); 
});
test('test orders never touch stock', async () => { const a = await product('bookmatch-ek'); const r = await buy('bookmatch-ek', a.price); assert.equal(r.code, 303); const s = lastSes(); s.status = 'complete'; s.payment_status = 'paid'; assert.match((await page(local(s.success))).t, /Inga pengar har dragits.*inte reserverad/); assert.equal((await product('bookmatch-ek')).stock, a.stock); });
test('live: connect, open, buy', async () => {
  assert.equal((await api('stripe', 'POST', { key: KEY, password: pass })).j.mode, 'live'); assert.equal((await page('/', { cookie: '' })).code, 200); assert.equal((await api('stripe', 'PUT', { open: true })).j.open, true); assert.equal((await page('/', { cookie: '' })).code, 200); pv = '';
  const a = await product('bookmatch-ek'); assert.equal((await buy('bookmatch-ek', 1)).code, 409); assert.equal((await buy('bookmatch-ek', a.price, { epost: 'x' })).code, 400); assert.equal((await buy('bookmatch-ek', a.price, { butik: 'Mars' })).code, 400);
  const rs = await Promise.all(Array.from({ length: a.stock + 3 }, () => buy('bookmatch-ek', a.price))); assert.equal(rs.filter(r => r.code === 303).length, a.stock); assert.equal((await product('bookmatch-ek')).stock, 0); assert.match((await page('/bordsplankor')).t, /Såld/);
  const s = lastSes(); assert.equal(s.amount_total, a.price * 100); assert.ok(s.exp * 1000 - Date.now() > 18e5);
  assert.match((await page(local(s.success))).t, /Vi väntar på betalningen/); // returning is not proof of payment
  s.status = 'complete'; s.payment_status = 'paid'; assert.match((await page(local(s.success))).t, /Tack för din beställning/); const o = (await api('orders')).j.find(x => x.ref === s.client_reference_id); assert.equal(o.paid, 1); assert.equal(o.status, 'Ny'); assert.ok(!('token' in o));
  assert.match((await page(local(s.cancel))).t, /Tack för din beställning/); assert.equal((await page(local(s.success).replace(/t=.*/, 't=x'))).code, 404);
  await api('orders/' + o.id, 'PUT', { status: 'Avbruten' }); assert.equal((await product('bookmatch-ek')).stock, 1); await api('orders/' + o.id, 'PUT', { status: 'Ny' }); assert.equal((await product('bookmatch-ek')).stock, 0);
});
test('cancelled and failed payments give the plank back', async () => {
  const a = await product('trissa-i-alm'); await buy('trissa-i-alm', a.price); assert.equal((await product('trissa-i-alm')).stock, a.stock - 1); const s = lastSes(); assert.match((await page(local(s.cancel))).t, /Köpet avbröts/); await page(local(s.cancel)); assert.equal((await product('trissa-i-alm')).stock, a.stock);
  const o = (await api('orders')).j.find(x => x.ref === s.client_reference_id); assert.equal(o.status, 'Avbruten');
  fail = 1; const r = await buy('trissa-i-alm', a.price); fail = 0; assert.equal(r.code, 502); assert.match(r.t, /Inga pengar har dragits/);
});
test('going back or pressing twice leads to the own payment, never to somebody else\'s', async () => {
  const s = 'bookmatch-ek', a = await product(s); assert.equal((await api('products/' + a.id, 'PUT', { ...a, stock: 1 })).code, 200);
  const first = await page('/kassa/' + s), kop = first.h['set-cookie'].at(-1).split(';')[0], mine = { cookie: kop }; assert.match(kop, /^kop=[\w-]{32}$/);
  const press = (o, x = {}) => page('/kassa/' + s, { method: 'POST', body: new URLSearchParams({ pris: a.price, butik: 'Stockholm', namn: 'Test Kund', telefon: '070', ort: 'Lund', epost: 'kund@example.test', ...x }).toString(), ...o });
  const [x, y] = await Promise.all([press(mine), press(mine)]); assert.equal(x.code, 303); assert.equal(x.h.location, y.h.location); assert.match((await page('/kassa/' + s, mine)).t, /Du har redan börjat betala/);
  assert.equal((await press({ cookie: '' })).code, 409); assert.equal((await page('/kassa/' + s, { cookie: '' })).code, 303); assert.equal((await press(mine)).h.location, x.h.location);
  const o = (await api('orders')).j[0]; assert.equal(o.status, 'Väntar på betalning'); assert.ok(o.expires > Date.now() / 1000 && !('browser' in o)); assert.equal((await api('orders/' + o.id, 'PUT', { status: 'Avbruten' })).j.status, 'Avbruten'); assert.equal((await product(s)).stock, 1); assert.equal(lastSes().status, 'expired');
  const b = await product(s); await api('products/' + b.id, 'PUT', { ...b, stock: a.stock });
});
test('questions and hidden trap field', async () => { const q = x => page('/fraga', { method: 'POST', body: new URLSearchParams({ namn: 'A', epost: 'a@example.test', meddelande: 'Hej', ...x }).toString() }); const c = (await api('orders')).j.length; await q({ webb: 'spam' }); assert.equal((await api('orders')).j.length, c); assert.equal((await q({})).code, 303); assert.equal((await api('orders')).j.length, c + 1); assert.equal((await q({ epost: 'x' })).code, 400); });
test('forgotten password', async () => {
  const start = outbox().length, sent = () => outbox().slice(start); // before it: mails about orders and questions
  const f = email => api('forgot', 'POST', { email }, { cookie: '' }); const a = await f('ingen@example.test'); await wait(50); assert.equal(sent().length, 0); const b = await f('AGARE@example.test'); assert.equal(a.t, b.t); assert.equal(a.code, b.code); await wait(80); assert.equal(sent().length, 1);
  const tok = m => m.match(/#\/losenord\/([\w-]+)/)[1], t1 = tok(sent()[0]); assert.ok(sent()[0].includes(`http://${ADM}/#/losenord/`)); assert.ok(!readFileSync(join(D, 'shop.db-wal')).includes(t1));
  await f('agare@example.test'); await wait(80); const t2 = tok(sent()[1]), reset = (token, password) => api('reset', 'POST', { token, password }, { cookie: '' });
  assert.equal((await reset(t1, 'nytt-losenord-1')).code, 400); assert.equal((await reset(t2, 'kort')).code, 400); assert.equal((await reset('x', 'nytt-losenord-1')).code, 400);
  const r = await reset(t2, 'nytt-losenord-1'); assert.equal(r.code, 200); assert.equal((await api('me')).code, 401); assert.equal((await reset(t2, 'nytt-losenord-2')).code, 400); // old logins end, link is used up
  sid = r.h['set-cookie'][0].split(';')[0]; assert.equal((await api('me')).code, 200); assert.equal((await api('login', 'POST', { username: 'admin', password: pass })).code, 401); assert.equal((await api('login', 'POST', { username: 'agare@example.test', password: 'nytt-losenord-1' })).code, 200);
  await f('agare@example.test'); assert.equal((await f('agare@example.test')).code, 429);
});
test('colleagues choose their own password', async () => {
  assert.equal((await api('users', 'POST', { username: 'x', email: 'agare@example.test' })).code, 400); assert.equal((await api('users', 'POST', { username: 'ADMIN', email: 'n@example.test' })).code, 400);
  const r = await api('users', 'POST', { username: 'butik', email: 'butik@example.test' }); assert.equal(r.j.sent, false); const token = r.j.url.split('/').pop(); assert.equal((await api('link', 'POST', { token }, { cookie: '' })).j.username, 'butik');
  const l = await api('reset', 'POST', { token, password: 'ett-langt-losen' }, { cookie: '' }), c = l.h['set-cookie'][0].split(';')[0], id = l.j.id; assert.equal((await api('me', 'GET', undefined, { cookie: c })).code, 200);
  assert.equal((await api('email', 'POST', { email: 'agare@example.test', password: 'ett-langt-losen' }, { cookie: c })).code, 400); assert.equal((await api('email', 'POST', { email: 'ny@example.test', password: 'fel' }, { cookie: c })).code, 400); assert.equal((await api('email', 'POST', { email: 'ny@example.test', password: 'ett-langt-losen' }, { cookie: c })).code, 200);
  assert.ok((await api('users/' + id, 'POST', {})).j.url); await api('users/' + id, 'DELETE'); assert.equal((await api('me', 'GET', undefined, { cookie: c })).code, 401); const me = (await api('me')).j; assert.equal((await api('users/' + me.id, 'DELETE')).code, 400); await api('logout', 'POST', {}); assert.equal((await api('me')).code, 401);
});
const mails = to => outbox().filter(m => m.startsWith('Till: ' + to + '\n')), post = (p, b, o = {}) => page(p, { method: 'POST', body: new URLSearchParams(b).toString(), ...o }), until = async f => { for (let i = 0; i < 60; i++) { if (await f()) return; await wait(50); } throw Error('timeout ' + f); };
let hello;
test('wood list and templates', async () => {
  sid = (await api('login', 'POST', { username: 'admin', password: 'nytt-losenord-1' })).h['set-cookie'][0].split(';')[0];
  const n = (await api('woods')).j.length; assert.ok(n > 15); const r = (await api('woods', 'POST', { name: 'Björk' })).j; assert.equal(r.length, n + 1); assert.equal((await api('woods', 'POST', { name: 'björk' })).j.length, n + 1); assert.equal((await api('woods/' + r.find(w => w.name === 'Björk').id, 'DELETE')).j.length, n); assert.equal((await api('woods', 'POST', { name: '' })).code, 400);
  const p = await product('bookmatch-ek'), t = (await api('templates', 'POST', { name: 'Min mall', from: p.id })).j.at(-1); assert.equal(t.data.price, p.price); assert.ok(!t.data.images); assert.ok((await api('templates')).j.length >= 5); await api('templates/' + t.id, 'DELETE');
});
test('discount codes', async () => {
  const mk = x => api('discounts', 'POST', { code: 'host15', kind: 'percent', value: 15, max_uses: 1, active: 1, ...x }); const d = (await mk({})).j; assert.ok(d.id);
  for (const bad of [{ code: 'HOST15' }, { code: 'a b' }, { code: 'X1Y', value: 0 }, { code: 'X1Y', value: 95 }, { code: 'X1Y', max_uses: 0 }, { code: 'X1Y', starts: '2026-05-10', ends: '2026-05-01' }, { code: 'X1Y', ends: '2026-02-31' }]) assert.equal((await mk(bad)).code, 400, JSON.stringify(bad));
  await mk({ code: 'GAMMAL', starts: '2020-01-01', ends: '2020-02-01' }); await mk({ code: 'FRAMTID', starts: '2090-01-01' }); await mk({ code: 'AVSTANGD', active: 0 }); await mk({ code: 'STOR', kind: 'amount', value: 90000 });
  const a = await product('trissa-i-alm'), pris = a.price * .85, s = 'trissa-i-alm'; await api('products/' + a.id, 'PUT', { ...a, stock: 3 });
  let r = await buy(s, a.price, { kod: ' Host15 ', anvand: '1', namn: '' }); assert.equal(r.code, 200); assert.match(r.t, /Koden är inlagd/); assert.ok(r.t.includes(`name="pris" value="${pris}"`)); assert.match(r.h['set-cookie'][0], /^kod=HOST15; HttpOnly/);
  for (const [k, m] of [['GAMMAL', /har gått ut/], ['FRAMTID', /börjar gälla/], ['AVSTANGD', /finns inte/], ['NEJ', /finns inte/], ['STOR', /gäller köp över/]]) { r = await buy(s, a.price, { kod: k }); assert.equal(r.code, 400, k); assert.match(r.t, m); }
  assert.equal((await buy(s, a.price, { kod: 'HOST15' })).code, 409); assert.equal((await buy(s, 5, { kod: 'HOST15' })).code, 409); assert.equal((await buy(s, pris)).code, 409);
  const two = await Promise.all([buy(s, pris, { kod: 'HOST15' }), buy(s, pris, { kod: 'HOST15' })]); assert.equal(two.filter(x => x.code === 303).length, 1); const x = lastSes(); assert.equal(x.amount_total, pris * 100); assert.equal((await api('discounts')).j.find(q => q.id === d.id).used, 1);
  await page(local(x.cancel)); assert.equal((await api('discounts')).j.find(q => q.id === d.id).used, 0); assert.equal((await buy(s, pris, { kod: 'HOST15' })).code, 303); const y = lastSes(); y.status = 'complete'; y.payment_status = 'paid'; await page(local(y.success)); const o = (await api('orders')).j.find(q => q.ref === y.client_reference_id); assert.equal(o.discount, a.price - pris); assert.equal(o.discount_code, 'HOST15'); assert.equal(o.paid, 1);
  assert.equal((await buy(s, a.price, { kod: 'HOST15', visatfel: 'HOST15' })).code, 303); await page(local(lastSes().cancel)); assert.match((await page('/', { cookie: 'kod=STOR' })).t, /Din rabattkod/);
});
test('sign-up, personal code, first order only', async () => {
  assert.match((await page('/')).t, /class="pop" hidden/); assert.doesNotMatch((await page('/kassa/trissa-i-alm')).t, /class="pop"/); assert.match((await page('/om-oss')).t, /href="\/nyhetsbrev"/);
  assert.equal((await post('/nyhetsbrev', { epost: 'x' })).code, 400); await post('/nyhetsbrev', { epost: 'bot@example.test', webb: 'x' }); await post('/nyhetsbrev', { epost: 'Anna@example.test' }); await until(() => mails('anna@example.test').length === 1); assert.equal(mails('bot@example.test').length, 0);
  const t = new URL(mails('anna@example.test')[0].match(/http\S+bekrafta\S+/)[0]).searchParams.get('t'); assert.match((await page('/bekrafta?t=' + t)).t, /Ett klick kvar/); assert.equal((await api('subscribers')).j[0].status, 'pending'); // opening the link is not enough
  assert.equal((await post('/bekrafta', { t: t.replace(/^\d+/, '999') })).code, 404); const r = await post('/bekrafta', { t }); hello = r.t.match(/<b>(HEJ-\w+)<\/b>/)[1]; assert.match(r.h['set-cookie'][0], new RegExp(hello)); await until(() => mails('anna@example.test').length === 2); assert.ok(mails('anna@example.test')[1].includes('DIN RABATTKOD: ' + hello));
  assert.ok((await post('/bekrafta', { t })).t.includes(hello)); assert.equal(mails('anna@example.test').length, 2); assert.ok(!(await api('discounts')).j.some(d => d.code === hello));
  const a = await product('trissa-i-alm'); assert.equal((await buy('trissa-i-alm', a.price * .9, { kod: hello })).code, 400); assert.equal((await buy('trissa-i-alm', a.price * .9, { kod: hello, epost: 'anna@example.test' })).code, 303); await page(local(lastSes().cancel)); // kund@ has already bought something
});
test('campaigns reach each active subscriber once', async () => {
  const d = (await api('discounts', 'POST', { code: 'JUL20', kind: 'percent', value: 20, active: 1 })).j, b = { subject: 'God jul', heading: 'God <b>jul</b>', body: 'Hej\n\nPå er', image: '/img/hero.jpg', discount_id: d.id, link: 'bordsplankor', button: '', products: 1 };
  for (const e of ['bo', 'cia', 'dan']) { await post('/nyhetsbrev', { epost: e + '@example.test' }); await until(() => mails(e + '@example.test').length); if (e !== 'dan') await post('/bekrafta', { t: new URL(mails(e + '@example.test')[0].match(/http\S+bekrafta\S+/)[0]).searchParams.get('t') }); }
  const pv = (await api('campaigns/preview', 'POST', b)).j.html; assert.ok(pv.includes('JUL20') && pv.includes('20 % rabatt') && !pv.includes('<b>jul')); assert.equal((await api('campaigns', 'POST', { ...b, image: 'https://evil.example/x.png' })).code, 400);
  const id = (await api('campaigns', 'POST', b)).j.id; await api(`campaigns/${id}/test`, 'POST', {}); await until(() => mails('agare@example.test').some(m => m.includes('Ämne: Test: God jul')));
  const bo = (await api('subscribers')).j.find(s => s.email === 'bo@example.test'), seenBy = e => mails(e + '@example.test').filter(m => m.includes('Ämne: God jul'));
  assert.equal((await api(`campaigns/${id}/send`, 'POST', { version: 9 })).code, 409); const rs = await Promise.all([1, 2].map(() => api(`campaigns/${id}/send`, 'POST', { version: 1 }))); assert.deepEqual(rs.map(r => r.code).sort(), [200, 409]);
  await until(async () => (await api('campaigns')).j[0].status === 'Skickad'); for (const e of ['anna', 'bo', 'cia']) assert.equal(seenBy(e).length, 1, e); assert.equal(seenBy('dan').length, 0); assert.equal((await api('campaigns')).j[0].sent, 3); assert.equal((await api('campaigns/' + id, 'PUT', { ...b, version: 1 })).code, 400);
  const m = seenBy('bo')[0]; assert.ok(m.includes('DIN RABATTKOD: JUL20') && m.includes('?kod=JUL20')); const u = m.match(/http\S+avsluta\S+/)[0]; await page(local(u)); assert.equal((await api('subscribers')).j.find(s => s.id === bo.id).status, 'active');
  assert.equal((await req(SHOP, local(u), { method: 'POST', body: 'List-Unsubscribe=One-Click', origin: null })).code, 303); assert.equal((await api('subscribers')).j.find(s => s.id === bo.id).status, 'left'); assert.equal((await req(SHOP, '/avsluta?t=1.x', { method: 'POST', origin: null })).code, 403);
  await api('welcome', 'PUT', { on: true, kind: 'percent', value: 10, daily: 4 }); const id2 = (await api('campaigns', 'POST', { ...b, subject: 'Nr 2' })).j.id; await api(`campaigns/${id2}/send`, 'POST', { version: 1 }); await wait(300); const c2 = (await api('campaigns')).j[0]; assert.equal(c2.status, 'Skickas'); assert.equal(c2.sent, 1); assert.equal(mails('bo@example.test').filter(x => x.includes('Nr 2')).length, 0); // daily limit
  await api(`campaigns/${id2}/pause`, 'POST', {}); await api('welcome', 'PUT', { on: true, kind: 'percent', value: 10, daily: 400 }); await api(`campaigns/${id2}/resume`, 'POST', {}); await until(async () => (await api('campaigns')).j[0].status === 'Skickad'); assert.equal((await api('campaigns')).j[0].sent, 2);
  await api('subscribers/' + (await api('subscribers')).j.find(s => s.email === 'anna@example.test').id, 'DELETE'); assert.match((await buy('trissa-i-alm', 1, { kod: hello })).t, /finns inte/);
  assert.equal((await api('campaigns', 'GET', undefined, { cookie: '' })).code, 401);
});
test('sale prices on one, several or all products', async () => {
  const a = await product('bookmatch-europeisk-valnot'), b = await product('soffbord-europeisk-valnot'), mk = x => api('sales', 'POST', { products: [a.id], kind: 'price', value: 10900, active: 1, ...x }), fmt = n => String(n).replace(/\B(?=(\d{3})+$)/g, '&nbsp;') + '&nbsp;kr', url = '/produkt/' + a.slug;
  assert.equal((await req(ADM, '/api/sales')).code, 401);
  for (const bad of [{ products: [] }, { products: [99999] }, { value: a.price }, { value: 0 }, { value: 2 }, { products: [a.id, b.id] }, { everything: 1 }, { kind: 'percent', value: 95 }, { kind: 'amount', value: a.price }, { ends: '2020-01-01' }, { starts: '2026-02-31' }]) assert.equal((await mk(bad)).code, 400, JSON.stringify(bad));
  assert.doesNotMatch((await page(url)).t, /class="rea/); const off = (await mk({ active: 0 })).j.id, future = (await mk({ starts: '2090-01-01' })).j.id, past = (await mk({ starts: '2020-01-01', ends: '2020-02-01', active: 0 })).j.id; assert.doesNotMatch((await page(url)).t, /class="rea/);
  // one product with a price of its own: old price struck through, new price in the button, checkout and payment
  const one = (await mk({})).j.id, t = (await page(url)).t; assert.ok(t.includes(`30-dagarspris <s>${fmt(a.price)}</s>`)); assert.ok(t.includes(`Nu </span>${fmt(10900)}</b>`)); assert.match((await page('/bordsplankor')).t, /class="rea"/);
  assert.equal((await buy(a.slug, a.price)).code, 409); assert.equal((await buy(a.slug, 10900)).code, 303); const s = lastSes(); assert.equal(s.amount_total, 1090000); s.status = 'complete'; s.payment_status = 'paid'; await page(local(s.success));
  const o = (await api('orders')).j.find(x => x.ref === s.client_reference_id); assert.equal(o.amount, 10900); assert.equal(o.rea, a.price - 10900); assert.doesNotMatch((await page(url)).t, /class="rea/); await api('orders/' + o.id, 'PUT', { status: 'Avbruten' });
  // a code is taken off the sale price, and the lowest of several sales wins
  await api('discounts', 'POST', { code: 'REAKOD', kind: 'percent', value: 10, active: 1 }); assert.equal((await buy(a.slug, 9810, { kod: 'REAKOD' })).code, 303); assert.equal(lastSes().amount_total, 981000); await page(local(lastSes().cancel));
  const every = (await mk({ everything: 1, kind: 'percent', value: 10 })).j.id; assert.equal((await product(a.slug)).now.price, 10900); assert.equal((await product(b.slug)).now.price, b.price * .9); assert.equal((await product('breda-ekplankor')).now, null);
  // editing needs the latest version; ending the sale restores the ordinary price
  const row = (await api('sales')).j.find(x => x.id === every); assert.equal((await api('sales/' + every, 'PUT', { ...row, value: 20 })).code, 200); assert.equal((await api('sales/' + every, 'PUT', { ...row, value: 30 })).code, 409); assert.equal((await product(b.slug)).now.price, b.price * .8);
  for (const id of [one, every, off, future, past]) assert.equal((await api('sales/' + id, 'DELETE')).code, 200); assert.equal((await product(a.slug)).now, null); assert.equal((await buy(a.slug, 10900)).code, 409);
  // 30-day rule: it was just sold for 10 900, so a new sale at 12 000 may not be shown as a reduction, while 9 000 is measured from 10 900
  const again = (await mk({ value: 12000 })).j.id; assert.doesNotMatch((await page(url)).t, /class="rea/); assert.match((await page('/kassa/' + a.slug)).t, new RegExp(fmt(12000))); await api('sales/' + again, 'DELETE');
  const deep = (await mk({ value: 9000 })).j.id; assert.ok((await page(url)).t.includes(`<s>${fmt(10900)}</s>`)); await api('sales/' + deep, 'DELETE');
  // a sale can always be switched off, may not already be over, and a deleted product never passes its sale on to the next one
  const x = (await mk({ active: 1 })).j.id, now = await product(a.slug); await api('products/' + a.id, 'PUT', { ...now, price: 10500 }); const sx = (await api('sales')).j.find(q => q.id === x); assert.equal((await api('sales/' + x, 'PUT', sx)).code, 400); assert.equal((await api('sales/' + x, 'PUT', { ...sx, active: 0 })).code, 200); await api('sales/' + x, 'DELETE'); await api('products/' + a.id, 'PUT', { ...await product(a.slug), price: a.price });
  assert.equal((await mk({ starts: '2020-01-01', ends: '2020-02-01' })).code, 400); assert.equal((await mk({ everything: 1, kind: 'amount', value: 900000 })).code, 400);
  const plank = { name: 'Rea-arv', category: 'bordsplankor', price: 13900, buy_online: 1, stock: 1, published: 1, specs: [], images: [] }, p1 = (await api('products', 'POST', plank)).j, both = (await mk({ products: [p1.id, b.id], kind: 'percent', value: 10 })).j.id; await mk({ products: [p1.id], value: 900 }); await api('products/' + p1.id, 'DELETE');
  const S = (await api('sales')).j; assert.equal(S.length, 1); assert.deepEqual(S[0].products, [b.id]); const p2 = (await api('products', 'POST', { ...plank, price: 45000 })).j; assert.equal((await product(p2.slug)).now, null); await api('products/' + p2.id, 'DELETE'); await api('sales/' + both, 'DELETE');
});
test('the top bar buys the product being viewed', async () => {
  const bar = async u => (await page(u)).t.match(/<header[\s\S]*?<\/header>/)[0], p = await product('trissa-i-alm'); await api('products/' + p.id, 'PUT', { ...p, stock: 1, soon: 0 });
  let h = await bar('/produkt/trissa-i-alm'); assert.equal(h.split('href="/kassa/trissa-i-alm"').length, 3); assert.match(h, /Köp nu<\/a>/); assert.ok(!h.includes('planka'));
  await api('products/' + p.id, 'PUT', { ...(await product('trissa-i-alm')), stock: 0 }); h = await bar('/produkt/trissa-i-alm'); assert.ok(!h.includes('/kassa/')); assert.match(h, /href="\/bordsplankor"/);
  assert.ok(!(await bar('/bordsplankor')).includes('/kassa/')); assert.match(await bar('/meny'), /class="menu" href="\/">Stäng/);
});
test('coming soon: band, one email when it is back', async () => {
  let a = await product('trissa-i-mappa-burl'); a = (await api('products/' + a.id, 'PUT', { ...a, stock: 0, soon: 1, soon_text: 'Snart <tillbaka>' })).j; const l = await page('/bordsplankor'); assert.ok(l.t.includes('class="band">Snart &#60;tillbaka&#62;')); assert.ok(l.t.includes('/produkt/trissa-i-mappa-burl#bevaka')); assert.equal((await page('/kassa/trissa-i-mappa-burl')).code, 303);
  const w = e => post('/bevaka', { produkt: a.id, epost: e }); await w('eva@example.test'); await w('EVA@example.test'); await post('/bevaka', { produkt: (await product('trissa-i-alm')).id, epost: 'eva@example.test' }); assert.deepEqual((await api('waits')).j, { [a.id]: 1 });
  await api('products/' + a.id, 'PUT', { ...a, stock: 1 }); await until(() => mails('eva@example.test').length); await wait(100); assert.equal(mails('eva@example.test').length, 1); assert.match(mails('eva@example.test')[0], /finns igen/); assert.deepEqual((await api('waits')).j, {}); assert.doesNotMatch((await page('/bordsplankor')).t, /class="band"/);
});
// ---------- statistics: numbers with known answers ----------
const NOW = '2026-05-20T10:00:00Z'; let nr = 0;
const ord = (day, amount, x = {}) => ({ kind: 'order', test: 0, paid: 1, status: 'Hämtad', created: day.length > 10 ? day : day + 'T10:00:00.000Z', amount, product_id: ++nr + 100, product_name: 'P' + nr, wood: 'Ek', category: 'bordsplankor', store: 'Stockholm', city: '', email: '', discount: 0, discount_code: '', ...x });
const prod = (id, x = {}) => ({ id, name: 'Vara ' + id, price: 1000, stock: 1, published: 1, buy_online: 1, created: '', ...x });
const st = (o = {}, period = '3m', now = NOW) => stats({ orders: [], products: [], waits: [], subscribers: [], ...o }, period, now);
test('statistics: empty shop', () => {
  for (const p of ['', '3m', '12m']) { const s = st({}, p); assert.deepEqual([s.any, s.total, s.n, s.net, s.before, s.last, s.typical, s.time, s.share.of, s.repeat.of], [false, 0, 0, 0, null, '', null, null, 0, 0]); assert.equal(s.bars.length, { '': 31, '3m': 13, '12m': 12 }[p]); assert.doesNotMatch(JSON.stringify(s), /NaN|Infinity/); }
});
test('statistics: only real, paid, uncancelled orders count, after discount', () => {
  const s = st({ orders: [ord('2026-05-19', 10000), ord('2026-05-18', 8500, { discount: 1500, discount_code: 'HOST15' }), ord('2026-05-18', 900, { discount: 100, discount_code: 'HEJ-ABCDEFGH' }), ord('2026-05-17', 1800, { discount: 200, discount_code: 'HEJ-ZZZZ2222' }),
    ord('2026-05-19', 7000, { status: 'Avbruten' }), ord('2026-05-19', 500, { status: 'Avbruten', paid: 0 }), ord('2026-05-19', 3000, { test: 1 }), ord('2026-05-19', 4000, { paid: 0, status: 'Väntar på betalning' }), ord('2026-05-19', null, { kind: 'question', paid: 0 })] });
  assert.equal(s.total, 21200); assert.equal(s.net, 16960); assert.equal(s.n, 4); assert.deepEqual(s.cancelled, { n: 1, kr: 7000 }); assert.equal(s.bars.reduce((a, b) => a + b.kr, 0), s.total); assert.equal(s.list.length, 4); assert.equal(s.top, null);
  assert.deepEqual(s.codes, [{ name: 'Välkomstkoder', n: 2, kr: 300 }, { name: 'HOST15', n: 1, kr: 1500 }]); // personal codes are never shown
});
test('statistics: months follow Swedish time, winter and summer', () => {
  const n = (t, period, now) => st({ orders: [ord(t, 100)] }, period, now).n;
  assert.deepEqual([n('2026-01-31T22:59:59Z', '2026-01'), n('2026-01-31T23:00:00Z', '2026-01'), n('2026-01-31T23:00:00Z', '2026-02')], [1, 0, 1]); // midnight is 23:00 UTC in winter
  assert.deepEqual([n('2026-04-30T21:59:59Z', '2026-04'), n('2026-04-30T22:00:00Z', '2026-04'), n('2026-04-30T22:00:00Z', '2026-05')], [1, 0, 1]); // and 22:00 UTC in summer
  assert.deepEqual([n('2025-12-31T23:30:00Z', '2025-12'), n('2025-12-31T23:30:00Z', '2026-01')], [0, 1]);
  assert.equal(st({}, '', '2026-07-31T21:59:00Z').period, '2026-07'); assert.equal(st({}, '', '2026-07-31T22:00:00Z').period, '2026-08'); // the page itself turns to the new month at midnight in Sweden
  const mar = st({ orders: [ord('2026-03-28T23:30:00Z', 5), ord('2026-03-29T21:30:00Z', 7), ord('2026-03-29T22:30:00Z', 9)] }, '2026-03').bars; assert.deepEqual([mar.length, mar[28].kr, mar[29].kr], [31, 12, 9]); // the clocks change on 29 March
});
test('statistics: the running month is compared with as many days, a finished month with the whole one', () => {
  const b = (p, today) => { const r = range(p, today); return [r.from, r.to, r.before.from, r.before.to]; };
  assert.deepEqual(b('2026-05', '2026-05-20'), ['2026-05-01', '2026-05-20', '2026-04-01', '2026-04-20']); assert.deepEqual(b('2026-04', '2026-05-20'), ['2026-04-01', '2026-04-30', '2026-03-01', '2026-03-31']);
  assert.deepEqual(b('2026-03', '2026-03-31'), ['2026-03-01', '2026-03-31', '2026-02-01', '2026-02-28']); assert.deepEqual(b('2028-03', '2028-03-30').slice(2), ['2028-02-01', '2028-02-29']); assert.deepEqual(b('2026-01', '2026-01-01'), ['2026-01-01', '2026-01-01', '2025-12-01', '2025-12-01']);
  const o = [ord('2026-05-20', 1), ord('2026-05-01', 20), ord('2026-04-20', 300), ord('2026-04-21', 4000), ord('2026-04-01', 50000), ord('2026-03-31', 600000), ord('2026-02-02', 9)];
  const may = st({ orders: o }, ''), apr = st({ orders: o }, '2026-04'); assert.deepEqual([may.period, may.total, may.n, may.before.total, may.before.n, may.first], ['2026-05', 21, 2, 50300, 2, '2026-02-02']); assert.deepEqual([apr.total, apr.n, apr.before.total, apr.bars[20].kr], [54300, 3, 600000, 4000]);
  for (const s of [may, apr, st({ orders: o }, '3m'), st({ orders: o }, '12m')]) assert.equal(s.bars.reduce((a, x) => a + x.kr, 0), s.total); assert.equal(may.bars.length, 31); assert.equal(st({ orders: o.slice(0, 3) }, '').before, null);
});
test('statistics: only months that exist can be picked', () => { for (const p of ['2026-05', '2025-12', '3m', '12m']) assert.ok(valid(p, '2026-05-20'), p); for (const p of ['2026-06', '2026-13', '2026-00', '2026-5', '4v', '1999-01', '2026-05-01', 'x']) assert.ok(!valid(p, '2026-05-20'), p); });
test('statistics: 3 and 12 months', () => {
  let r = range('3m', '2026-05-20'); assert.deepEqual([r.from, r.before.from, r.before.to, r.buckets.at(-1).from], ['2026-02-19', '2025-11-20', '2026-02-18', '2026-05-14']);
  r = range('12m', '2026-05-20'); assert.deepEqual([r.from, r.before.from, r.before.to], ['2025-06-01', '2024-06-01', '2025-05-20']); assert.deepEqual(r.buckets[8], { from: '2026-02-01', to: '2026-02-28' }); assert.deepEqual(r.buckets[11], { from: '2026-05-01', to: '2026-05-20' }); assert.equal(range('12m', '2028-02-29').before.to, '2027-02-28');
  const edge = [ord('2026-02-19', 1), ord('2026-02-18', 20), ord('2025-11-20', 300)]; let s = st({ orders: edge }); assert.equal(s.total, 1); assert.deepEqual(s.before, { from: '2025-11-20', to: '2026-02-18', total: 320, n: 2 });
  assert.equal(st({ orders: edge.slice(0, 2) }).before, null); s = st({ orders: [ord('2025-09-04', 5)] }); assert.deepEqual([s.any, s.n, s.last], [true, 0, '2025-09-04']);
});
test('statistics: best sellers, renamed and deleted products, medians', () => {
  const d = '2026-05-10', o = [ord(d, 1000, { product_id: 1, product_name: 'Gammalt namn' }), ord(d, 1000, { product_id: 1, product_name: 'Vara 1' }), ord(d, 5000, { product_id: 2, product_name: 'Borttagen före' }), ord('2026-05-12', 5000, { product_id: 2, product_name: 'Borttagen' }), ord(d, 9000, { product_id: 3, wood: '', category: '' }), ord(d, 9000, { product_id: 3, wood: '', category: '' }), ord(d, 9000, { product_id: 3, wood: '', category: '' }), ord(d, 2000, { product_id: 4, wood: 'Alm', category: 'mobler', store: 'Halmstad', status: 'Ny' })];
  const s = st({ orders: o, products: [prod(1, { created: '2026-05-01T10:00:00Z' }), prod(3, { stock: 0, created: '2026-04-30T10:00:00Z' }), prod(5, { stock: 3, created: '2026-04-20T10:00:00Z' }), prod(6), prod(7, { published: 0, created: d }), prod(8, { buy_online: 0, created: d })] });
  assert.deepEqual(s.top.wood.rows, [{ name: 'Ek', n: 4, kr: 12000 }, { name: 'Alm', n: 1, kr: 2000 }, { name: 'Okänt', n: 3, kr: 27000 }]); // unknown is never the winner
  assert.deepEqual(s.top.product.rows, [{ name: 'Vara 3', n: 3, kr: 27000 }, { name: 'Borttagen', n: 2, kr: 10000 }, { name: 'Vara 1', n: 2, kr: 2000 }, { name: 'P' + nr, n: 1, kr: 2000 }]);
  assert.deepEqual(s.typical, { median: 5000, mean: 5125 }); assert.equal(s.time, 10); // 9, 9, 10, 10, 10
  assert.deepEqual(s.oldest.map(p => [p.id, p.days]), [[5, 30], [1, 19]]); assert.equal(s.undated, 1); assert.deepEqual(s.share, { sold: 8, of: 13 }); assert.deepEqual(s.todo, { n: 1, stores: [{ name: 'Halmstad', n: 1 }] }); assert.deepEqual(s.stores[1], { name: 'Halmstad', n: 1, kr: 2000 });
  const many = st({ orders: Array.from({ length: 7 }, (_, i) => ord(d, 100 + i, { wood: 'T' + i })) }).top.wood; assert.deepEqual([many.rows.length, many.rows[0].name, many.rest], [5, 'T6', { n: 2, kr: 201 }]);
});
test('statistics: customers, newsletter, waiting list', () => {
  const e = email => ({ email }), s = st({ orders: [ord('2025-01-10', 1, e('A@example.test')), ord('2026-05-10', 1, e('a@example.test ')), ord('2026-05-10', 1, e('b@example.test')), ord('2026-05-10', 1), ord('2026-05-11', 1), ord('2026-05-11', 1, { ...e('b@example.test'), status: 'Avbruten' })], products: [prod(1), prod(2)], waits: [{ product_id: 1, n: 1 }, { product_id: 2, n: 4 }], subscribers: [{ status: 'active', confirmed: '2026-05-01T10:00:00Z' }, { status: 'active', confirmed: '2025-05-01T10:00:00Z' }, { status: 'left', confirmed: '2026-05-01T10:00:00Z' }, { status: 'pending', confirmed: null }] });
  assert.deepEqual(s.repeat, { n: 1, of: 2 }); assert.deepEqual(s.news, { active: 2, fresh: 1 }); assert.deepEqual(s.waits.map(w => [w.name, w.n]), [['Vara 2', 4], ['Vara 1', 1]]); assert.doesNotMatch(JSON.stringify(s), /@/);
});
test('statistics in the admin app: login, snapshot, deleted order keeps the sale without the customer', async () => {
  for (const p of ['stats', 'stats/12m']) assert.equal((await api(p, 'GET', undefined, { cookie: '' })).code, 401); assert.equal((await req(SHOP, '/api/stats')).code, 404); for (const p of ['x', '2026-13', '2999-01', '3m;']) assert.equal((await api('stats/' + p)).code, 400, p); assert.equal((await api('stats/2024-02')).j.bars.length, 29);
  const b = { name: 'Provplanka', category: 'mobler', wood: 'Provträ', size: '1', fit: '', descr: '', price: 5000, price_text: '', price_note: '', buy_online: 1, stock: 3, published: 1, sort: 1, specs: [], images: [], created: '2001-01-01' }, get = async p => (await api('stats' + (p ? '/' + p : ''))).j;
  const p = (await api('products', 'POST', b)).j, was = await get(''); assert.ok(Date.now() - Date.parse(p.created) < 6e4); assert.equal((await api('products/' + p.id, 'PUT', { ...p, created: '2001-01-01' })).j.created, p.created); assert.ok(!('created' in (await api('templates', 'POST', { name: 'M', from: p.id })).j.at(-1).data));
  const pay = async () => { assert.equal((await buy(p.slug, 5000, { epost: 'statistik@example.test', namn: 'Hemlig Kund' })).code, 303); const s = lastSes(); s.status = 'complete'; s.payment_status = 'paid'; await page(local(s.success)); return { s, o: (await api('orders')).j.find(o => o.ref === s.client_reference_id) }; };
  const one = await pay(), two = await pay(); let now = await get(''); assert.equal(now.total, was.total + 10000); assert.equal(now.n, was.n + 2); assert.equal(now.todo.n, was.todo.n + 2); assert.ok(now.cities.rows.find(r => r.name === 'Lund').n >= 2); assert.equal(one.o.city, 'Lund');
  await api('orders/' + two.o.id, 'PUT', { status: 'Avbruten' }); now = await get(''); assert.equal(now.total, was.total + 5000); assert.equal(now.cancelled.n, was.cancelled.n + 1);
  assert.equal((await api('orders/' + one.o.id, 'DELETE')).code, 400); await api('orders/' + one.o.id, 'PUT', { status: 'Hämtad' }); for (const x of [one, two]) assert.equal((await api('orders/' + x.o.id, 'DELETE')).code, 200);
  const after = await get(''); assert.deepEqual([after.total, after.n, after.cancelled], [now.total, now.n, now.cancelled]); assert.doesNotMatch(JSON.stringify([after, await get('12m')]), /@|Hemlig|070/);
  assert.ok(!(await api('orders')).j.some(o => [one.o.id, two.o.id].includes(o.id))); assert.equal((await api('orders/' + one.o.id, 'PUT', { status: 'Ny' })).code, 404); assert.equal((await api('orders/' + one.o.id, 'DELETE')).code, 404); assert.equal((await page(local(one.s.success))).code, 404);
  { const row = id => stored('ORDER', id) ?? undefined;
    const r = row(one.o.id); assert.deepEqual([r.name, r.phone, r.email, r.message, r.token, r.session, r.hidden, r.wood, r.category, r.amount], ['', '', '', '', '', '', 1, 'Provträ', 'mobler', 5000]);
    await api('products/' + p.id, 'DELETE'); const q = (await api('products', 'POST', b)).j; assert.ok(q.id > p.id); await api('products/' + q.id, 'DELETE'); assert.equal((await get('')).total, now.total); // a new product never inherits old sales
    const ask = (await api('orders')).j.find(o => o.kind === 'question'); await api('orders/' + ask.id, 'DELETE'); assert.equal(row(ask.id), undefined); const t = (await api('orders')).j.find(o => o.test); await api('orders/' + t.id, 'PUT', { status: 'Hämtad' }); await api('orders/' + t.id, 'DELETE'); assert.equal(row(t.id), undefined);
  }
  assert.match((await req(ADM, '/stats.js')).h['content-type'], /javascript/); for (const h of [SHOP, ADM]) assert.match((await req(h, '/sound.js')).t, /ClickSounds/);
});
test('orders keep the wood and category they were sold with, and numbers are never used again', async () => {
  const b = { name: 'Minnesplanka', category: 'mobler', wood: 'Alm', price: 4000, buy_online: 1, stock: 2, published: 1, specs: [], images: [] }, total = async () => { const s = (await api('stats')).j; return [s.total, s.n]; };
  const p = (await api('products', 'POST', b)).j, was = await total(); assert.equal((await buy(p.slug, 4000)).code, 303); const s = lastSes(); s.status = 'complete'; s.payment_status = 'paid'; await page(local(s.success));
  const o = (await api('orders')).j.find(o => o.ref === s.client_reference_id), kept = () => { const r = stored('ORDER', o.id); return [r.product_id, r.wood, r.category, r.hidden]; }, want = [p.id, 'Alm', 'mobler', 0]; assert.deepEqual(kept(), want);
  assert.equal((await api('products/' + p.id, 'PUT', { ...(await product(p.slug)), wood: 'Ek', category: 'bordsplankor' })).code, 200); assert.equal(stored('PRODUCT', p.id).wood, 'Ek'); assert.deepEqual(kept(), want); // what the product says later changes nothing
  assert.equal((await api('products/' + p.id, 'DELETE')).code, 200); assert.equal(stored('PRODUCT', p.id), null); assert.deepEqual(kept(), want);
  const q = (await api('products', 'POST', b)).j; assert.ok(q.id > p.id); assert.equal(q.slug, p.slug); assert.deepEqual(await total(), [was[0] + 4000, was[1] + 1]); assert.deepEqual(kept(), want); // same name and address, but not the old one's number or sales
  assert.equal((await api('products/' + q.id, 'DELETE')).code, 200); const last = (await api('products', 'POST', b)).j; assert.ok(last.id > q.id); assert.equal((await api('products/' + last.id, 'DELETE')).code, 200);
});
test('on a real domain setup needs the private link, and links expire', () => {
  const E = mkdtempSync(join(tmpdir(), 'slab-')); try {
    const out = py(`
import json, os
from dev.boot import boot
from slab import admin
from slab.store import update
from slab.vault import sha
from slab.wire import Request
x = boot(); R = []; file = os.environ["DATA_DIR"] + "/setup-link.txt"
code = open(file).read().strip().split("/")[-1]
f = dict(username="a", email="a@example.test", password="ett-langt-losen")
def c(p, b=None, ck=""): return admin.api(x, Request("POST" if b else "GET", {"cookie": ck}), p, b or {})
R += [c("start").body["needLink"], c("setup", f).code, c("setup", {**f, "code": "x"}).code]
ok = c("setup", {**f, "code": code})
R += ["; Secure" in ok.cookies[0], os.path.exists(file), c("setup", {**f, "code": code}).code]
u = c("users", dict(username="b", email="b@example.test"), ok.cookies[0].split(";")[0])
R.append(u.body["url"].startswith("https://admin.example.test/#/losenord/"))
t = u.body["url"].split("/")[-1]; x.store.write(update("LINK#" + sha(t), "-", "SET #expires = :e", e=1))
R.append(c("link", dict(token=t)).code); print("R" + json.dumps(R, separators=(",", ":")))`, { DATA_DIR: E, HTTPS: '1', SHOP_HOST: 'example.test', ADMIN_HOST: 'admin.example.test' });
    assert.equal(out.split('\n').find(l => l.startsWith('R')), 'R[true,403,403,true,false,403,true,400]');
  } finally { rmSync(E, { recursive: true }); }
});
test('mail goes out over an encrypted connection', async () => {
  const E = mkdtempSync(join(tmpdir(), 'slab-')), k = join(E, 'k.pem'), c = join(E, 'c.pem'); execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', k, '-out', c, '-days', '2', '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'], { stdio: 'ignore' });
  let log = '', data = false; const srv = tls.createServer({ key: readFileSync(k), cert: readFileSync(c) }, s => { s.on('error', () => {}); s.write('220 hej\r\n'); s.on('data', d => { log += d; if (data) { if (log.endsWith('\r\n.\r\n')) { data = false; s.write('250 ok\r\n'); } } else if (/^EHLO/.test(d)) s.write('250-localhost\r\n250 AUTH PLAIN\r\n'); else if (/^AUTH/.test(d)) s.write('235 ok\r\n'); else if (/^DATA/.test(d)) { data = true; s.write('354 go\r\n'); } else if (/^QUIT/.test(d)) s.end('221 bye\r\n'); else s.write('250 ok\r\n'); }); });
  await new Promise(r => srv.listen(0, r)); const go = extra => new Promise(ok => { const p = spawn(PY, ['-c', `
from dev.boot import boot
from slab import mail
x = boot()
try:
    mail.send(x, 'till@example.test', 'Lösenord', 'Välj här åäö'); print('SENT')
except mail.MailError: print('FAIL')`], { cwd: HERE, env: { ...process.env, DATA_DIR: E, SMTP_HOST: 'localhost', SMTP_PORT: srv.address().port, SMTP_USER: 'fran@example.test', SMTP_PASS: 'prov', ...extra } }); let o = ''; p.stdout.on('data', d => o += d); p.on('close', () => ok(o.trim())); });
  try { assert.equal(await go({ SSL_CERT_FILE: c }), 'SENT'); assert.match(log, /RCPT TO:<till@example\.test>/); assert.ok(Buffer.from(log.split('base64\r\n\r\n')[1].split('\r\n.')[0], 'base64').toString().includes('Välj här åäö')); log = ''; assert.equal(await go({}), 'FAIL'); assert.doesNotMatch(log, /AUTH/); } finally { srv.close(); rmSync(E, { recursive: true }); }
});
