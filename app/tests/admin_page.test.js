// The admin app's pages on a small pretend browser: no network, no port. Run from app/: node --test tests/admin_page.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import vm from 'node:vm';

const file = n => readFileSync(new URL('../admin/' + n, import.meta.url), 'utf8');
const CODE = `const { statsPage } = (() => { ${file('stats.js').replace('export async function', 'async function')}; return { statsPage }; })();\nconst { returnsPanel, termsPage } = (() => { ${file('returns.js').replace(/export (async )?function/g, '$1function')}; return { returnsPanel, termsPage }; })();\n` + file('app.js').replace(/^import .*\n/gm, '');
const tick = () => new Promise(r => setImmediate(r)), settle = async () => { for (let i = 0; i < 12; i++) await tick(); };

// One part of a selector: tag, #id, .class, [attr], [attr=value], :not(...)
const hit = (e, s) => { const m = s.match(/^[a-z][a-z0-9]*|#[\w-]+|\.[\w-]+|\[[^\]]+\]|:not\([^)]+\)/g); assert.equal(m?.join(''), s, 'selector ' + s); return m.every(p => p[0] === '#' ? e.id === p.slice(1) : p[0] === '.' ? e.className.split(' ').includes(p.slice(1)) : p[0] === '[' ? (([k, v]) => v === undefined ? e.getAttribute(k) !== null : e.getAttribute(k) === v)(p.slice(1, -1).split('=')) : p[0] === ':' ? !hit(e, p.slice(5, -1)) : e.tagName === p.toUpperCase()); };
function browser({ host = 'admin.localhost', ua = 'Mac', hash = '', answers }) {
  const doc = { title: '' }, on = {}, timers = [], calls = [], says = [];
  class El {
    constructor(tag) { this.tagName = tag.toUpperCase(); this.kids = []; this.at = {}; this.ev = {}; this.style = {}; this.className = ''; this.parentElement = null; this.val = undefined; }
    get id() { return this.at.id; } get firstChild() { return this.kids[0]; }
    get name() { return this.boxName ?? this.at.name; } set name(v) { this.boxName = v; }
    set open(v) { this.setOpen = v; } get open() { return this.setOpen; }
    getAttribute(k) { return k === 'open' ? this.open ? '' : null : this.at[k] ?? null; } setAttribute(k, v) { this.at[k] = String(v); if (k === 'class') this.className = v; }
    removeAttribute(k) { delete this.at[k]; }
    addEventListener(k, f) { (this.ev[k] ??= []).push(f); }
    detach() { const p = this.parentElement; if (p) p.kids.splice(p.kids.indexOf(this), 1); this.parentElement = null; }
    fresh() { if (doc.activeElement !== doc.body && !doc.activeElement.isConnected) doc.activeElement = doc.body; }
    append(...a) { for (let x of a) { if (!(x instanceof El)) { const t = String(x); x = new El('#text'); x.text = t; } x.detach(); x.parentElement = this; this.kids.push(x); } }
    prepend(x) { this.append(x); this.kids.unshift(this.kids.pop()); }
    replaceChildren(...a) { for (const k of [...this.kids]) k.detach(); this.append(...a); this.fresh(); }
    replaceWith(x) { const p = this.parentElement, i = p.kids.indexOf(this); x.detach?.(); this.parentElement = null; if (!(x instanceof El)) { const t = new El('#text'); t.text = String(x); x = t; } p.kids[i] = x; x.parentElement = p; this.fresh(); }
    remove() { this.detach(); this.fresh(); }
    get isConnected() { for (let e = this; e; e = e.parentElement) if (e === doc.body) return true; return false; }
    get textContent() { return this.text ?? this.kids.map(k => k.textContent).join(''); } set textContent(v) { this.replaceChildren(v); }
    get all() { return this.kids.flatMap(k => k.tagName === '#TEXT' ? [] : [k, ...k.all]); }
    querySelectorAll(q) { return this.all.filter(e => q.split(',').some(one => { const s = one.trim().split(/\s+/); if (!hit(e, s.pop())) return false; let p = e.parentElement; while (s.length) { while (p && !hit(p, s.at(-1))) p = p.parentElement; if (!p) return false; s.pop(); p = p.parentElement; } return true; })); }
    querySelector(q) { return this.querySelectorAll(q)[0] ?? null; }
    get options() { return this.kids; }
    get value() { if (this.tagName === 'SELECT') return (this.val !== undefined ? this.val : (this.kids.find(o => o.selected) ?? this.kids[0])?.value) ?? ''; return this.val ?? (this.tagName === 'OPTION' ? this.textContent : ''); } set value(v) { this.val = String(v); }
    get selectedOptions() { return [this.kids.find(o => o.value === this.value)]; }
    get elements() { const f = this; return new Proxy({}, { get: (_, k) => f.all.find(e => e.at.name === k && ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.tagName)) }); }
    reportValidity() { return !this.all.some(e => e.required && !e.value); }
    focus() { if (!this.disabled && this.isConnected) doc.activeElement = this; } select() { this.selected = true; }
    showModal() { this.open = true; this.before = doc.activeElement; this.all.find(e => ['INPUT', 'BUTTON'].includes(e.tagName))?.focus(); }
    close(v) { if (!this.open) return; this.open = false; if (v !== undefined) this.returnValue = v; this.before.focus(); this.fire('close'); this.fresh(); }
    fire(k, more = {}) { const e = { type: k, target: this, currentTarget: this, preventDefault() { }, ...more }; for (let n = this; n; n = ['input', 'change'].includes(k) ? n.parentElement : null) for (const f of n.ev[k] || []) f({ ...e, currentTarget: n }); }
    click() { if (this.disabled) return; this.focus(); this.fire('click'); if (this.tagName === 'BUTTON' && (this.at.type ?? 'submit') === 'submit') this.form()?.sent(this); }
    form() { let p = this; while (p && p.tagName !== 'FORM') p = p.parentElement; return p; }
    sent(b) { if (b?.at.formnovalidate === undefined && !this.reportValidity()) return; if (this.at.method === 'dialog') { let d = this; while (d.tagName !== 'DIALOG') d = d.parentElement; d.close(b.value); } else this.fire('submit', { submitter: b }); }
    enter() { const b = this.form().all.find(e => e.tagName === 'BUTTON' && (e.at.type ?? 'submit') === 'submit'); if (b) b.click(); } // a form's first submit button answers to Enter
    getContext() { return { fillRect() { }, drawImage() { } }; } toBlob(f) { f(new Blob(['x'])); }
  }
  doc.body = new El('body'); doc.activeElement = doc.body; const app = new El('div'); app.at.id = 'app'; doc.body.append(app);
  Object.assign(doc, { createElement: t => new El(t), createElementNS: (ns, t) => Object.assign(new El(t), { namespaceURI: ns }), querySelector: q => doc.body.querySelector(q), querySelectorAll: q => doc.body.querySelectorAll(q), addEventListener() { } });
  const change = () => { const e = {}; for (const f of on.hashchange || []) f(e); };
  const loc = { hostname: host, origin: 'http://' + host, get hash() { return hash; }, set hash(v) { v = v && (v[0] === '#' ? v : '#' + v); if (v !== hash) { hash = v; setImmediate(change); } } };
  const w = {
    document: doc, location: loc, history: { replaceState: (a, b, u) => { hash = u.includes('#') ? u.slice(u.indexOf('#')) : ''; }, pushState: (a, b, u) => { hash = u; } }, navigator: { userAgent: ua, platform: '', onLine: true, clipboard: { writeText: async t => { if (w.noCopy) throw Error('denied'); w.copied = t; } } },
    addEventListener: (k, f) => (on[k] ??= []).push(f), matchMedia: () => ({ matches: false }), scrollTo: (x, y) => { w.scrollY = y; w.jumps = (w.jumps || 0) + 1; }, scrollY: 0, setTimeout: (f, ms) => { timers.push([f, ms]); return timers.length; }, clearTimeout() { }, structuredClone, Blob, console, setImmediate,
    FormData: class { constructor(f) { this.f = f; } *[Symbol.iterator]() { for (const e of this.f.all) if (e.at.name) yield [e.at.name, e.value]; } }, createImageBitmap: async f => { if (f.bad) throw Error('x'); return { width: 10, height: 10 }; },
    fetch: async (url, o) => {
      const path = url.slice(5), body = typeof o.body === 'string' ? JSON.parse(o.body) : o.body; calls.push([o.method, path, body]);
      let r = await answers(o.method, path, body); if (r === undefined) r = BASE[path]; if (r === 'lost') throw Error('network'); if (r === undefined) throw Error('no answer for ' + o.method + ' ' + path);
      const code = r?.code || 200; return { ok: code < 400, status: code, json: async () => structuredClone(code < 400 ? r : { error: r.error || 'Fel ' + code }) };
    },
  };
  w.window = w; vm.runInNewContext(CODE, w);
  const $ = q => doc.querySelector(q), $$ = q => doc.querySelectorAll(q);
  return { w, doc, calls, $, $$, text: () => doc.body.textContent, title: () => $('h1')?.textContent, toast: () => $('.toast')?.textContent,
    button: t => { const b = $$('button').filter(b => b.textContent === t).at(-1); assert.ok(b, 'button ' + t); return b; }, field: n => $$('input,select,textarea').find(e => e.at.name === n),
    type: (e, v) => { e.focus(); e.value = v; e.fire('input'); }, go: async h => { loc.hash = h; await settle(); }, press: async b => { b.click(); await settle(); }, later: async ms => { for (const t of timers.splice(0).filter(t => t[1] === ms)) t[0](); await settle(); } };
}
const AFTER = { left: 1000, refunded: 0, test: false, collected: 0, days: 14, last: '', refunds: [], cases: [] };
const TERMS = { company: '', orgnr: '', vat: '', seat: '', address: '', ready: '', freight: '', extra: '', days: 14, free: 0, arn: '' };
const BASE = { me: { id: 1, username: 'anna' }, 'returns/3': AFTER, terms: TERMS, start: { setup: false }, stripe: { open: true, steps: [], connected: true, last4: '0001', mode: 'live', sellable: 1, shop: 'x' }, orders: [], products: [], woods: [], waits: {}, templates: [], stores: [], settings: {}, campaigns: [], discounts: [], welcome: { on: 1, kind: 'percent', value: 10, daily: 400, active: 3, left: 400, ready: true, local: false }, 'campaigns/preview': { html: 'hej' } };
const open = async (hash, over = {}, more = {}) => { const b = browser({ hash, answers: (m, p, d) => { const a = over[`${m} ${p}`] ?? (m === 'GET' ? over[p] : undefined); return typeof a === 'function' ? a(d) : a; }, ...more }); await settle(); return b; };
const PLANK = { id: 7, name: 'Ekplanka', category: 'bordsplankor', wood: 'Ek', size: '', fit: '', descr: '', price: 1000, price_text: '', price_note: '', buy_online: 1, stock: 1, published: 1, sort: 1, soon: 0, soon_text: 'Kommer snart igen', specs: [], images: [] };
const ORDER = { id: 3, kind: 'order', ref: 'A1', status: 'Ny', product_name: 'Ekplanka', name: 'Kund', email: 'k@example.test', created: '2026-05-01T10:00:00Z', amount: 1000, paid: 1, test: 0 };

test('admin page: no contact at the start does not ask a logged-in person for the password', async () => {
  for (const down of ['lost', { code: 503 }]) {
    let me = down; const b = await open('#/orders', { me: () => me, start: () => me === 'lost' ? 'lost' : BASE.start }); assert.equal(b.title(), 'Ingen kontakt');
    me = BASE.me; await b.press(b.button('Försök igen')); assert.equal(b.title(), 'Beställningar');
  }
  assert.equal((await open('', { me: { code: 401 } })).title(), 'Logga in');
  let start = 'lost'; const b = await open('', { me: { code: 401 }, start: () => start }); assert.equal(b.title(), 'Ingen kontakt'); start = BASE.start; await b.press(b.button('Försök igen')); assert.equal(b.title(), 'Logga in');
});
test('admin page: a login that ends in a form leaves no question about unsaved text', async () => {
  let out = false; const b = await open('#/products/7', { products: [PLANK], 'PUT products/7': () => { out = true; return { code: 401 }; }, 'POST login': BASE.me });
  b.type(b.field('name'), 'Ny'); await b.press(b.button('Spara')); assert.ok(out); assert.equal(b.title(), 'Logga in');
  const [u, p] = b.$$('.login input'); u.value = 'anna'; p.value = 'x'; await b.press(b.button('Logga in')); assert.equal(b.$('dialog'), null); assert.equal(b.title(), 'Beställningar');
});
test('admin page: forgotten password without a mailbox says so, and names the folder only on this computer', async () => {
  const ask = async (host, test) => { const b = await open('#/glomt', { me: { code: 401 }, 'POST forgot': { test } }, { host }); b.$('.login input').value = 'a@example.test'; await b.press(b.button('Skicka länk')); return b; };
  const live = await ask('admin.example.test', true); assert.equal(live.title(), 'E-post är inte inkopplad'); assert.doesNotMatch(live.text(), /outbox|Kolla din/); assert.match(live.text(), /Be en kollega/);
  const local = await ask('admin.localhost', true); assert.equal(local.title(), 'Kolla din e-post'); assert.match(local.text(), /data\/outbox/);
  assert.equal((await ask('admin.example.test', false)).title(), 'Kolla din e-post');
});
test('admin page: a product is not saved while its pictures are on their way', async () => {
  const done = []; const b = await open('#/products/7', { products: [PLANK], 'POST upload': () => new Promise(r => done.push(() => r({ url: `/uploads/${done.length}.jpg` }))), 'PUT products/7': d => d });
  const pick = async (...files) => { const i = b.$('.pics input'); i.files = files; i.fire('input'); i.fire('change'); await settle(); };
  await pick({}, {}); assert.match(b.$('.pics').textContent, /Laddar upp…/); assert.equal(b.$('.pics input').disabled, true);
  await b.press(b.button('Spara')); assert.equal(b.toast(), 'Vänta tills bilderna är uppladdade'); assert.ok(!b.calls.some(c => c[0] === 'PUT'));
  done[0](); await settle(); done[1](); await settle(); assert.equal(b.$$('.pics img').length, 2); assert.match(b.$('.pics').textContent, /Lägg till bild/); assert.match(b.toast(), /uppladdad/);
  await pick({}, { bad: true }); done[2](); await settle(); assert.match(b.toast(), /kan inte läsas/); assert.equal(b.$$('.pics img').length, 3, 'the one that worked is shown');
  await b.press(b.button('Spara')); assert.equal(b.calls.find(c => c[0] === 'PUT')[2].images.length, 3);
  await pick({}); await b.go('#/orders'); await b.press(b.button('Lämna')); assert.equal(b.title(), 'Beställningar'); done[3](); await settle(); await b.go('#/products'); assert.equal(b.$('dialog'), null); assert.equal(b.title(), 'Produkter');
});
test('admin page: messages and opening hours do not lose each other', async () => {
  const shop = { id: 2, name: 'Lund', address: 'Gatan 1', hours: ['', '', '', '', '', '', ''], booking: 0 }, b = await open('#/stores/2', { stores: [shop], 'PUT stores/2': {}, 'PUT settings': {} });
  const save = q => b.press(b.$(q).querySelectorAll('button').find(x => x.textContent === 'Spara'));
  b.type(b.field('notice'), 'Stängt i jul'); b.type(b.field('address'), 'Gatan 2'); await save('section.pane'); assert.equal(b.field('notice').value, 'Stängt i jul');
  await b.go('#/orders'); assert.match(b.$('dialog').textContent, /Lämna utan att spara/); await b.press(b.button('Avbryt'));
  b.type(b.field('address'), 'Gatan 3'); await save('.lst'); await b.go('#/orders'); assert.ok(b.$('dialog'), 'the hours are not saved yet'); await b.press(b.button('Avbryt'));
  await save('section.pane'); await b.go('#/orders'); assert.equal(b.$('dialog'), null); assert.equal(b.title(), 'Beställningar');
});
const fill = b => { b.type(b.field('subject'), 'Hej'); b.type(b.field('heading'), 'Hej'); b.type(b.field('body'), 'Text'); };
test('admin page: a campaign knows that it was saved, also when the next step fails', async () => {
  let sent = 0; const saved = []; const b = await open('#/campaigns/ny', { campaigns: () => saved, 'POST campaigns': d => { saved.push({ ...d, id: saved.length + 5, version: 1, status: 'Utkast' }); return { id: saved.at(-1).id }; }, 'PUT campaigns/5': d => { if (d.version !== saved[0].version) return { code: 409 }; saved[0].version++; return { id: 5 }; }, 'POST campaigns/5/test': { code: 400, error: 'nej' }, 'POST campaigns/5/send': () => { sent++; return 'lost'; } });
  fill(b); await b.press(b.button('Testa')); assert.equal(b.toast(), 'nej'); assert.equal(b.w.location.hash, '#/campaigns/5');
  for (let i = 0; i < 2; i++) { await b.press(b.button('Skicka till 3')); await b.press(b.button('Skicka nu')); assert.match(b.toast(), /Ingen kontakt/); }
  assert.equal(sent, 2); assert.equal(saved.length, 1, 'one campaign, so nobody gets the mail twice'); assert.equal(saved[0].version, 3);
  assert.equal((await open('#/campaigns/ny', { welcome: { ...BASE.welcome, ready: false } })).button('Testa').disabled, true);
});
test('admin page: a campaign on its way leaves the page and the preview alone', async () => {
  let c = { id: 5, status: 'Skickas', subject: 'Hej', started: '2026-05-01T10:00:00Z', sent: 1 }, down = false, shop = BASE.stripe; const b = await open('#/campaigns/5', { campaigns: () => down ? 'lost' : [c], stripe: () => shop });
  const view = b.$('iframe'), jumps = b.w.jumps; b.button('Pausa').focus(); c = { ...c, sent: 2 }; await b.later(4000);
  assert.match(b.$('.dl').textContent, /Skickade mejl2/); assert.equal(b.$('iframe'), view); assert.equal(b.w.jumps, jumps); assert.equal(b.doc.activeElement, b.button('Pausa'));
  shop = { ...shop, open: false }; await b.later(4000); assert.match(b.text(), /Butiken är stängd/); shop = { ...shop, open: true }; await b.later(4000); assert.doesNotMatch(b.text(), /Butiken är stängd/);
  down = true; await b.later(4000); assert.equal(b.$('iframe'), view); down = false; c = { ...c, sent: 3, status: 'Skickad' }; await b.later(4000); assert.match(b.$('.dl').textContent, /Skickad.*mejl3/);
  const n = b.calls.length; await b.later(4000); assert.equal(b.calls.length, n, 'nothing more to ask');
});
test('admin page: a suggestion and a copy need a press on a button', async () => {
  const b = await open('#/campaigns/ny'), idea = b.$('.withbtn select'), pick = v => { idea.value = v; idea.fire('change'); };
  b.type(b.field('subject'), 'Min egen'); pick('jul'); assert.equal(b.field('subject').value, 'Min egen');
  await b.press(b.button('Använd förslaget')); await b.press(b.button('Avbryt')); assert.equal(b.field('subject').value, 'Min egen');
  await b.press(b.button('Använd förslaget')); await b.press(b.button('Ersätt')); assert.equal(b.field('subject').value, 'God jul från oss');
  pick('pask'); await b.press(b.button('Använd förslaget')); assert.equal(b.$('dialog'), null); assert.equal(b.field('subject').value, 'Glad påsk från oss');
  const p = await open('#/products/ny', { products: [PLANK] }), sel = p.$('.withbtn select'); sel.value = '7'; sel.fire('change'); await settle(); assert.equal(p.w.location.hash, '#/products/ny'); await p.press(p.button('Kopiera')); assert.equal(p.field('name').value, 'Ekplanka');
});
test('admin page: Enter in the password box disconnects Stripe', async () => {
  let gone; const b = await open('#/pay', { 'DELETE stripe': d => { gone = d; return {}; } }); await b.press(b.button('Koppla från')); const p = b.$('dialog input'); p.value = 'hemligt'; p.enter(); await settle(); assert.deepEqual({ ...gone }, { password: 'hemligt' });
});
test('admin page: orders say that no mail is sent, and the two buttons about cancelling differ', async () => {
  let o = { ...ORDER }; const b = await open('#/orders/3', { orders: () => [o], 'PUT orders/3': d => { o = { ...o, ...d }; return {}; } });
  assert.match(b.text(), /Kunden får inget automatiskt mejl/); await b.press(b.button('Avbryt beställningen')); assert.deepEqual(b.$$('dialog button').map(x => x.textContent), ['Nej, behåll den', 'Avbryt beställningen']);
  await b.press(b.button('Nej, behåll den')); assert.equal(o.status, 'Ny'); assert.equal(b.doc.activeElement, b.button('Avbryt beställningen'), 'the keyboard is back where it was');
  await b.press(b.button('Klar att hämta')); assert.match(b.toast(), /inget mejl skickas/); assert.doesNotMatch(b.text(), /inget automatiskt mejl/);
  assert.equal(b.doc.activeElement, b.$('section.pane h2')); assert.equal(b.doc.title, 'Beställningar | Näfveqvarns admin'); await b.go('#/campaigns'); assert.equal(b.doc.activeElement.textContent, 'Erbjudanden');
  assert.doesNotMatch((await open('#/orders/3', { orders: [{ ...ORDER, test: 1 }] })).text(), /inget automatiskt mejl/);
});
test('admin page: the guide shows what happened, and the address to copy by hand', async () => {
  const b = await open('', { me: { code: 401 } }, { ua: 'iPhone Instagram' }); assert.equal(b.$('.guide input').value, 'http://admin.localhost');
  await b.press(b.button('Kopiera adressen')); assert.equal(b.w.copied, 'http://admin.localhost'); assert.equal(b.$('.guide .toast').textContent, 'Kopierad');
  b.w.noCopy = true; await b.press(b.button('Kopiera adressen')); assert.match(b.$('.guide .toast').textContent, /kopiera den själv/); b.$('.guide').close();
  const a = await open('', { me: { code: 401 } }, { ua: 'Android' }); vm.runInContext('installed()', a.w); assert.match(a.$('.guide').textContent, /När ikonen syns/); assert.doesNotMatch(a.$('.guide').textContent, /är installerad/);
});
test('admin page: names for screen readers', async () => {
  const label = (b, t) => assert.ok(b.$$('select').some(s => s.at['aria-label'] === t), t);
  const d = await open('#/discounts/ny'); label(d, 'Hur många köp'); label(d, 'Hur länge'); label(await open('#/sales/ny', { sales: [] }), 'Hur länge');
  const p = await open('#/products/7', { products: [PLANK], waits: { 7: 1 } }); label(p, 'Text på bandet över bilden'); assert.match(p.text(), /1 kund väntar på den här\. Kunden får mejl/);
  await p.press(p.button('Ta bort')); assert.equal(p.$('dialog').at['aria-label'], 'Ta bort Ekplanka?'); assert.match(p.$('#' + p.$('dialog').at['aria-describedby']).textContent, /försvinner från butiken/);
  assert.match((await open('#/products/7', { products: [PLANK], waits: { 7: 2 } })).text(), /2 kunder väntar på den här\. De får mejl/);
});
test('admin page: texts that were wrong', async () => {
  const s = await open('#/stats', { stats: { any: false, first: '2026-05-01' } }); assert.match(s.text(), /Inga betalda beställningar än\.Testordrar räknas inte med/);
  assert.match((await open('#/subscribers', { subscribers: [] })).text(), /Högst antal mejl per dygn/);
});
test('admin page: opening the app renews the login in the Node version too', () => { // tests/test_admin.py does the same for Python
  const D = mkdtempSync(join(tmpdir(), 'slab-')), code = `
    const { api } = await import('./admin.js'), { run, get } = await import('./db.js'), DAY = 864e5, out = [];
    const sid = (await api({ method: 'POST', headers: {} }, 'setup', { username: 'a', email: 'a@example.test', password: 'ett-langt-losen' }, false)).headers['Set-Cookie'].split(';')[0];
    for (const left of [13.5, 12, -1]) { run('UPDATE sessions SET expires=?', Date.now() + left * DAY); const r = await api({ method: 'GET', headers: { cookie: sid } }, 'me', {}, false); out.push([r.code || 200, r.headers?.['Set-Cookie']?.replace(sid, 'same') || '', Math.round((get('SELECT expires FROM sessions').expires - Date.now()) / DAY * 2) / 2]); }
    console.log('\\n' + JSON.stringify(out)); process.exit();`;
  try { const t = execFileSync(process.execPath, ['--input-type=module', '-e', code], { cwd: join(import.meta.dirname, '..'), env: { ...process.env, DATA_DIR: D } }).toString(); assert.deepEqual(JSON.parse(t.trim().split('\n').at(-1)), [[200, '', 13.5], [200, 'same; HttpOnly; SameSite=Strict; Path=/; Max-Age=1209600', 14], [401, '', -1]]); } finally { rmSync(D, { recursive: true }); }
});
test('admin page: colours can be told apart', () => {
  const css = file('app.css'), lum = c => { const [r, g, b] = c.match(/\w\w/g).map(x => parseInt(x, 16) / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; }, ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
  assert.ok(ratio(css.match(/\.sw input\{[^}]*background:(#\w{6})/)[1], '#FFFDF8') >= 3); assert.match(css, /\.list a\.on :is\(\.mut,\.pp s\)\{color:var\(--ink\)\}/); assert.ok(ratio('#2B211A', '#D3BB94') >= 4.5);
  const o = +css.match(/\.steps \.later\{opacity:([\d.]+)\}/)[1], mix = (a, b) => '#' + [1, 3, 5].map(i => Math.round(parseInt(a.slice(i, i + 2), 16) * o + parseInt(b.slice(i, i + 2), 16) * (1 - o)).toString(16).padStart(2, '0')).join(''); assert.ok(ratio(mix('#6B4226', '#F8F3EA'), '#F8F3EA') >= 4.5);
});

test('admin page: money back from the order, once and with the amount that was on screen', async () => {
  let r = AFTER; const b = await open('#/orders/3', { orders: [ORDER], 'returns/3': () => r, 'POST returns/3/refund': () => { r = { ...AFTER, left: 0, refunded: 1000, refunds: [{ id: 'a', amount: 1000, status: 'succeeded', created: 1, by: 'anna', why: '' }] }; return { status: 'succeeded' }; } });
  await b.press(b.button('Återbetala')); const d = b.$('dialog'); assert.match(d.textContent, /samma kort eller konto/);
  assert.equal(b.field('amount').value, '1000'); await b.press(b.button('Betala tillbaka 1\u00a0000 kr'));
  const sent = b.calls.filter(c => c[1] === 'returns/3/refund'); assert.equal(sent.length, 1); assert.deepEqual({ ...sent[0][2] }, { amount: '1000', restock: true, seen: 0 });
  assert.match(b.text(), /Återbetalt/); assert.ok(!b.$$('button').some(x => x.textContent === 'Återbetala'));
});

test('admin page: a customer who undid the purchase is shown first, and closing the box refunds nothing', async () => {
  const c = { id: 1, kind: 'Ångrat köp', created: 1, name: 'Kund', email: 'k@example.test', what: '', wish: '', by: 'Kunden', status: 'Ny', answer: '', closed: 0, due: '2026-05-15', late: false };
  const b = await open('#/orders/3', { orders: [{ ...ORDER, case: 'Ångrat köp' }], 'returns/3': { ...AFTER, cases: [c] } });
  assert.match(b.text(), /Betala tillbaka hela beloppet, senast 15 maj 2026/); assert.ok(!b.$$('button').some(x => x.textContent === 'Säg nej'));
  await b.press(b.button('Återbetala')); await b.press(b.$('dialog').querySelector('button')); assert.ok(!b.calls.some(c => c[0] === 'POST'));
});

test('admin page: terms say what is missing', async () => {
  const b = await open('#/terms'); assert.equal(b.title(), 'Villkor och returer'); assert.match(b.text(), /Saknas: företagets namn, organisationsnummer/);
});

test('admin page: an answer that could not be saved is still there to send again', async () => {
  let down = true; const c = { id: 1, kind: 'Reklamation', created: 1, day: '2026-05-01', note: '', name: 'Kund', email: 'k@example.test', what: 'Repa', wish: '', by: 'Kunden', status: 'Ny', answer: '', closed: 0, due: '2026-05-15', late: false };
  const b = await open('#/orders/3', { orders: [ORDER], 'returns/3': { ...AFTER, cases: [c] }, 'PUT returns/3/case': () => down ? 'lost' : {} });
  await b.press(b.button('Säg nej')); b.type(b.$('dialog').querySelector('textarea'), 'Ett långt svar'); await b.press(b.button('Skicka'));
  assert.equal(b.$('dialog').querySelector('textarea').value, 'Ett långt svar'); down = false; await b.press(b.button('Skicka'));
  assert.ok(!b.$('dialog')); assert.equal(b.calls.filter(c => c[0] === 'PUT').at(-1)[2].answer, 'Ett långt svar');
});
