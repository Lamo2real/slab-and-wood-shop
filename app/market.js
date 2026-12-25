// Discounts, subscribers, back-in-stock notices and email campaigns.
import { randomBytes } from 'node:crypto';
import { all, get, run, tx, insert } from './db.js';
import { Bad, str, int, pics, mailOk } from './check.js';
import { ADMIN_URL, LOCAL, SHOP_URL, put, sign, checkSign, siteOpen } from './stripe.js';
import { mailReady, own, sendMail } from './mail.js';
import { render, worth, svDate } from './email.js';
import { today, day, cost, fresh, offer } from './sale.js';

const now = () => new Date().toISOString(), DAY = 864e5, kr = n => n.toLocaleString('sv-SE').replace(/\s/g, '\u00a0') + '\u00a0kr';
const DEF = { welcome_on: '1', welcome_kind: 'percent', welcome_value: '10', mail_daily: '400' };
const S = k => get('SELECT val FROM settings WHERE key=?', k)?.val ?? DEF[k];
export const welcome = () => S('welcome_on') === '1' ? { kind: S('welcome_kind'), value: Number(S('welcome_value')) } : null;
export const off = d => d.kind === 'percent' ? `${d.value} %` : `${d.value} kr`;

// ---------- discounts ----------

// own: the customer's own unfinished order. A new one replaces it, so it does not count.
const plain = c => c.replace(/[ÅÄ]/g, 'A').replace(/Ö/g, 'O'); // HÖST15 and HOST15 are the same code
export function quote(p, code, email, own) {
  code = plain(String(code || '').trim().toUpperCase()).slice(0, 30); const { price } = cost(p), none = { total: price, off: 0, code }; if (!code) return none;
  const d = get('SELECT * FROM discounts WHERE code=?', code), bad = err => ({ ...none, err }), t = today();
  if (!d || !d.active) return bad('Koden finns inte. Kontrollera att den är rätt skriven.');
  if (d.starts > t) return bad(`Koden börjar gälla ${svDate(d.starts)}.`);
  if (d.ends && d.ends < t) return bad('Koden har gått ut.');
  if (d.max_uses != null && d.used - (own && !own.test && own.discount_id === d.id ? 1 : 0) >= d.max_uses) return bad('Koden är redan använd så många gånger som den gäller.');
  if (d.first_order && email && get("SELECT 1 FROM orders WHERE kind='order' AND test=0 AND status<>'Avbruten' AND lower(email)=lower(?) AND id<>?", email, own?.id ?? 0)) return bad('Koden gäller bara ditt första köp.');
  const o = d.kind === 'percent' ? Math.floor(price * d.value / 100) : d.value;
  return price - o < 3 ? bad(`Koden gäller köp över ${kr(d.value + 3)}.`) : { total: price - o, off: o, code, d };
}
export const usable = d => d && d.active && d.starts <= today() && (!d.ends || d.ends >= today()) && (d.max_uses == null || d.used < d.max_uses);
function discount(b, id = 0) {
  const code = plain(str(b.code, 'Koden', 24, 1).toUpperCase()); if (!/^[A-Z0-9-]{3,24}$/.test(code)) throw new Bad('Koden får bara ha bokstäver, siffror och bindestreck, minst 3 tecken');
  if (get('SELECT 1 FROM discounts WHERE code=? AND id<>?', code, id)) throw new Bad('Den koden finns redan');
  const kind = b.kind === 'amount' ? 'amount' : 'percent', value = int(b.value, 'Rabatten', kind === 'percent' ? 90 : 1e5); if (value < 1) throw new Bad('Välj hur stor rabatten är');
  const starts = b.starts ? day(b.starts, 'Startdatum') : today(), ends = b.ends ? day(b.ends, 'Slutdatum') : null; if (ends && ends < starts) throw new Bad('Slutdatum måste vara efter startdatum');
  const max = b.max_uses === '' || b.max_uses == null ? null : int(b.max_uses, 'Antal användningar', 1e6); if (max === 0) throw new Bad('Antal användningar måste vara minst 1');
  return { code, kind, value, starts, ends, max_uses: max, first_order: b.first_order ? 1 : 0, active: b.active ? 1 : 0 };
}

// ---------- emails ----------
const address = () => { const s = get('SELECT address FROM stores ORDER BY id'); return `Näfveqvarns Slab & Wood Shop${s ? ', ' + s.address : ''}`; };
const go = (path, d) => SHOP_URL + path + (d ? `?kod=${encodeURIComponent(d.code)}` : '');
const unsub = s => `${SHOP_URL}/avsluta?t=${sign('sluta', s.id)}`;
const LINKS = { bordsplankor: ['/bordsplankor', 'Se plankorna'], mobler: ['/mobler', 'Se möblerna'], specialtra: ['/specialtra', 'Se specialträ'], hem: ['/', 'Till butiken'] };
const showcase = d => all("SELECT * FROM products WHERE published=1 AND buy_online=1 AND price>0 AND stock>0 ORDER BY sort,id LIMIT 3").map(p => ({ p, c: offer(p) })).map(({ p, c }) => ({ name: p.name, size: p.size, price: kr(c.price), was: c.was && kr(c.was), image: JSON.parse(p.images)[0] || '/img/hero.jpg', url: go('/produkt/' + p.slug, d) }));
export function letter(c, sub, base = SHOP_URL) {
  const d = c.discount_id ? get('SELECT * FROM discounts WHERE id=?', c.discount_id) : null, [p, t] = LINKS[c.link] || LINKS.bordsplankor;
  return render({ subject: c.subject, heading: c.heading, body: c.body, image: c.image, discount: d, button: { t: c.button || (d ? 'Använd rabatten' : t), url: go(p, d) }, products: c.products ? showcase(d) : [], address: address(), why: 'Du får det här för att du har anmält dig till vårt nyhetsbrev.', unsub: sub ? unsub(sub) : SHOP_URL + '/avsluta?test' }, base);
}
const oneClick = s => ({ 'List-Unsubscribe': `<${unsub(s)}>`, 'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click' });
const mail = (to, subject, m, headers) => { const r = render({ subject, address: address(), image: '/img/hero.jpg', ...m }, SHOP_URL); return sendMail(to, subject, r.text, { html: r.html, headers }); };
const log = e => console.error('Mejl:', e.message);
// A paid order to the customer and the shop, a question to the shop. The shop's mail has no personal data.
const toShop = (o, subject, heading, body, t) => mail(own, subject, { heading, body, image: '', button: { t, url: `${ADMIN_URL}/#/orders/${o.id}` }, why: 'Mejlet går bara till butikens egen e-post.' }).catch(log);
export const questionMail = o => toShop(o, 'Ny fråga från en kund', 'Ny fråga från en kund', o.product_name ? `Frågan gäller ${o.product_name}.` : 'Frågan kommer från kontaktsidan.', 'Öppna frågan');
export function orderMails(o) {
  const at = get('SELECT address FROM stores WHERE name=?', o.store)?.address, facts = `Ordernummer: ${o.ref}\nProdukt: ${o.product_name}\nBetalt: ${kr(o.amount)}\nHämtas i: ${o.store}${at ? ', ' + at : ''}`;
  mail(o.email, `Din beställning ${o.ref}`, { heading: 'Tack för din beställning', body: `Vi har fått din betalning.\n\n${facts}\n\nVi hör av oss när allt är klart att hämta. Vänta tills dess med att åka till butiken.\n\nDu har 14 dagars ångerrätt. Vill du ångra köpet eller fråga något? Ring 070-781 80 46.`, why: 'Du får det här för att du har handlat i vår webbutik.' }).catch(log);
  toShop(o, `Ny beställning: ${o.product_name}`, 'Ny betald beställning', facts, 'Öppna beställningen');
}

// ---------- sign-up ----------
const seen = new Map();
const often = (k, max) => { const t = Date.now(); let s = seen.get(k); if (!s || t > s.until) { if (seen.size > 5000) seen.clear(); s = { n: 0, until: t + 36e5 }; } s.n++; seen.set(k, s); return s.n > max; };
const cleanMail = v => { try { return mailOk(v); } catch { return null; } };
// The answer never reveals who is already signed up.
export function subscribe(v) {
  const email = cleanMail(v); if (!email) return false; if (often('s' + email, 3) || often('s*', 300)) return true;
  let s = get('SELECT * FROM subscribers WHERE email=?', email); if (s?.status === 'active') return true;
  if (!s) { insert('subscribers', { email, status: 'pending', created: now() }); s = get('SELECT * FROM subscribers WHERE email=?', email); }
  const w = !s.discount_id && welcome();
  mail(email, w ? `Bekräfta och få ${off(w)} rabatt` : 'Bekräfta din anmälan', { heading: w ? `Här väntar ${off(w)} rabatt` : 'Välkommen till oss', body: w ? 'Bekräfta din e-post, så visar vi din rabattkod direkt.' : 'Bekräfta din e-post, så hör vi av oss när det händer något i butiken.', button: { t: w ? 'Bekräfta och visa min kod' : 'Bekräfta', url: `${SHOP_URL}/bekrafta?t=${sign('ja', s.id)}` }, why: 'Har du inte anmält dig kan du strunta i mejlet. Då hör vi inte av oss igen.' }).catch(log);
  return true;
}
const bySign = (use, t) => { const id = checkSign(use, t); return id && get('SELECT * FROM subscribers WHERE id=?', id); };
export const pending = t => bySign('ja', t);
export function confirm(t) {
  let made = false; const s = bySign('ja', t); if (!s) return null;
  const d = tx(() => {
    if (s.status !== 'active') run("UPDATE subscribers SET status='active',confirmed=? WHERE id=?", now(), s.id);
    if (s.discount_id) return get('SELECT * FROM discounts WHERE id=?', s.discount_id);
    const w = welcome(); if (!w) return null; const code = 'HEJ-' + [...randomBytes(8)].map(b => 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'[b % 32]).join('');
    const id = insert('discounts', { code, kind: w.kind, value: w.value, starts: today(), ends: new Date(Date.now() + 30 * DAY).toISOString().slice(0, 10), max_uses: 1, first_order: 1, active: 1, subscriber_id: s.id });
    run('UPDATE subscribers SET discount_id=? WHERE id=?', id, s.id); made = true; return get('SELECT * FROM discounts WHERE id=?', id);
  });
  if (made) mail(s.email, `Din rabattkod: ${d.code}`, { heading: 'Välkommen hem till oss', body: 'Tack för att du vill höra av oss. Här är din rabatt på första köpet.', discount: d, button: { t: 'Välj din planka', url: go('/bordsplankor', d) }, why: 'Du får det här för att du har anmält dig till vårt nyhetsbrev.', unsub: unsub(s) }, oneClick(s)).catch(log);
  return { d: usable(d) ? d : null }; // an old code may be used or have ended
}
export const leaving = t => bySign('sluta', t);
export const leave = t => { const s = leaving(t); if (s) run("UPDATE subscribers SET status='left' WHERE id=?", s.id); return !!s; };
export function waitFor(productId, v) { // one single message about one product; the address is removed afterwards
  const email = cleanMail(v), p = get('SELECT id FROM products WHERE id=? AND published=1 AND soon=1 AND stock=0', Number(productId) || 0); if (!email) return false;
  if (p && !often('w' + email, 10) && !often('w*', 300)) run('INSERT OR IGNORE INTO waits(product_id,email,created) VALUES(?,?,?)', p.id, email, now());
  return true;
}

// ---------- the sending queue: one email at a time, continues after a restart ----------
const GAP = Number(process.env.MAIL_GAP || 1000), pause = ms => new Promise(r => setTimeout(r, ms)); let busy = false, misses = 0;
const left = () => { run('DELETE FROM maillog WHERE at<?', Date.now() - DAY); return Number(S('mail_daily')) - get('SELECT COUNT(*) n FROM maillog').n; };
async function one() {
  if ((!mailReady() && !LOCAL) || !siteOpen() || left() <= 0) return false; // while the shop is closed every link would lead to a closed page
  const w = get('SELECT w.*,p.name,p.slug,p.images FROM waits w JOIN products p ON p.id=w.product_id WHERE p.published=1 AND p.stock>0 AND w.next<? AND w.tries<5 ORDER BY w.id LIMIT 1', Date.now());
  if (w) {
    run('UPDATE waits SET tries=tries+1,next=? WHERE id=?', Date.now() + 36e5, w.id);
    try { await mail(w.email, `${w.name} finns igen`, { heading: `${w.name} finns igen`, body: 'Nu kan du köpa den i vår butik. Först till kvarn gäller.', image: JSON.parse(w.images)[0] || '/img/hero.jpg', button: { t: 'Se den nu', url: go('/produkt/' + w.slug) }, why: 'Du bad oss höra av oss om just den här varan. Din adress är nu borttagen från bevakningen.' }); run('DELETE FROM waits WHERE id=?', w.id); insert('maillog', { at: Date.now() }); } catch (e) { log(e); }
    return true;
  }
  const c = get("SELECT * FROM campaigns WHERE status='Skickas' ORDER BY started LIMIT 1"); if (!c) return false;
  const stop = m => { run("UPDATE campaigns SET status='Pausad',error=? WHERE id=?", m, c.id); misses = 0; return true; };
  if (c.discount_id && !usable(get('SELECT * FROM discounts WHERE id=?', c.discount_id))) return stop('Rabattkoden gäller inte längre.');
  const s = get("SELECT * FROM subscribers s WHERE status='active' AND confirmed<=? AND NOT EXISTS(SELECT 1 FROM sends x WHERE x.campaign_id=? AND x.subscriber_id=s.id) ORDER BY id LIMIT 1", c.started, c.id);
  if (!s) { run("UPDATE campaigns SET status='Skickad',error='' WHERE id=? AND status='Skickas'", c.id); return true; }
  run("INSERT INTO sends VALUES(?,?,'sending')", c.id, s.id); // noted first, so nobody gets the same email twice
  try { fresh(); const r = letter(c, s); await sendMail(s.email, c.subject, r.text, { html: r.html, headers: oneClick(s) }); run("UPDATE sends SET status='sent' WHERE campaign_id=? AND subscriber_id=?", c.id, s.id); insert('maillog', { at: Date.now() }); misses = 0; }
  catch (e) { log(e); run("UPDATE sends SET status='failed' WHERE campaign_id=? AND subscriber_id=?", c.id, s.id); if (++misses >= 5) return stop('Mejlservern tar inte emot. Kontrollera e-postinställningarna och fortsätt sedan.'); }
  return true;
}
export async function pump() { if (busy) return; busy = true; try { while (await one()) await pause(mailReady() ? GAP : 0); } catch (e) { log(e); } finally { busy = false; } }
setInterval(pump, 10000).unref();

// ---------- admin ----------
const active = () => get("SELECT COUNT(*) n FROM subscribers WHERE status='active'").n;
function campaign(b) {
  const d = b.discount_id ? get('SELECT * FROM discounts WHERE id=? AND subscriber_id IS NULL', Number(b.discount_id)) : null; if (b.discount_id && !d) throw new Bad('Rabattkoden finns inte längre');
  return { subject: str(b.subject, 'Ämnesraden', 120, 1).replace(/\s+/g, ' '), heading: str(b.heading, 'Rubriken', 120, 1), body: str(b.body, 'Texten', 4000, 1), image: b.image ? JSON.parse(pics([b.image]))[0] : '', discount_id: d?.id ?? null, link: Object.hasOwn(LINKS, b.link) ? b.link : 'bordsplankor', button: str(b.button, 'Knappen', 40), products: b.products ? 1 : 0 };
}
export async function manage(m, [t, idS, verb], b, me) {
  const id = Number(idS) || 0, ok = body => ({ body: body ?? {} }), gone = () => { throw new Bad('Finns inte längre', 404); }, old = () => { throw new Bad('Någon annan har ändrat detta. Ladda om och försök igen.', 409); };
  if (t === 'woods') {
    if (m === 'POST') { const name = str(b.name, 'Träslaget', 60, 1); if (!all('SELECT name FROM woods').some(w => w.name.toLowerCase() === name.toLowerCase())) insert('woods', { name }); }
    if (m === 'DELETE') run('DELETE FROM woods WHERE id=?', id);
    return ok(all('SELECT * FROM woods').sort((a, c) => a.name.localeCompare(c.name, 'sv')));
  }
  if (t === 'templates') {
    if (m === 'POST') { const p = get('SELECT * FROM products WHERE id=?', Number(b.from) || 0) || gone(), d = {}; for (const k of ['name', 'category', 'wood', 'size', 'fit', 'descr', 'price', 'price_text', 'price_note', 'buy_online']) d[k] = p[k]; d.specs = JSON.parse(p.specs); insert('templates', { name: str(b.name, 'Namnet', 80, 1), data: JSON.stringify(d) }); }
    if (m === 'DELETE') run('DELETE FROM templates WHERE id=?', id);
    return ok(all('SELECT * FROM templates ORDER BY id').map(x => ({ ...x, data: JSON.parse(x.data) })));
  }
  if (t === 'waits') return ok(Object.fromEntries(all('SELECT product_id,COUNT(*) n FROM waits GROUP BY product_id').map(w => [w.product_id, w.n])));
  if (t === 'welcome') {
    if (m === 'PUT') { const kind = b.kind === 'amount' ? 'amount' : 'percent', v = int(b.value, 'Rabatten', kind === 'percent' ? 90 : 1e5), n = int(b.daily, 'Mejl per dygn', 1e5); if (!v) throw new Bad('Välj hur stor rabatten är'); tx(() => { put('welcome_on', b.on ? 1 : 0); put('welcome_kind', kind); put('welcome_value', v); put('mail_daily', n); }); }
    return ok({ on: S('welcome_on') === '1', kind: S('welcome_kind'), value: Number(S('welcome_value')), daily: Number(S('mail_daily')), left: Math.max(0, left()), ready: mailReady(), local: LOCAL, active: active() });
  }
  if (t === 'subscribers') {
    if (m === 'DELETE') { run('DELETE FROM subscribers WHERE id=?', id); return ok(); }
    return ok(all('SELECT s.id,s.email,s.status,s.created,s.confirmed,d.code,d.used FROM subscribers s LEFT JOIN discounts d ON d.id=s.discount_id ORDER BY s.id DESC LIMIT 5000'));
  }
  if (t === 'discounts') {
    if (m === 'GET') return ok(all('SELECT * FROM discounts WHERE subscriber_id IS NULL ORDER BY id DESC').map(d => ({ ...d, usable: !!usable(d) })));
    if (m === 'POST') return ok({ id: insert('discounts', discount(b)) });
    get('SELECT 1 FROM discounts WHERE id=? AND subscriber_id IS NULL', id) || gone();
    if (m === 'PUT') { const r = discount(b, id), k = Object.keys(r); run(`UPDATE discounts SET ${k.map(x => x + '=?')},version=version+1 WHERE id=? AND version=?`, ...Object.values(r), id, Number(b.version) || 0).changes || old(); return ok({ id }); }
    if (m === 'DELETE') { if (get("SELECT 1 FROM campaigns WHERE discount_id=? AND status IN ('Skickas','Pausad')", id)) throw new Bad('Koden används i ett utskick som inte är klart'); tx(() => { run('UPDATE campaigns SET discount_id=NULL WHERE discount_id=?', id); run('DELETE FROM discounts WHERE id=?', id); }); return ok(); }
  }
  if (t === 'campaigns') {
    if (idS === 'preview' && m === 'POST') return ok({ html: letter({ ...campaign({ ...b, subject: b.subject || ' - ', heading: b.heading || 'Rubrik', body: b.body || 'Text' }) }, null, '').html });
    if (m === 'GET') return ok(all("SELECT c.*,(SELECT COUNT(*) FROM sends WHERE campaign_id=c.id AND status='sent') sent,(SELECT COUNT(*) FROM sends WHERE campaign_id=c.id AND status='failed') failed,(SELECT COUNT(*) FROM orders WHERE discount_id=c.discount_id AND kind='order' AND test=0 AND paid=1 AND status<>'Avbruten') orders FROM campaigns c ORDER BY id DESC"));
    if (m === 'POST' && !idS) return ok({ id: insert('campaigns', { ...campaign(b), status: 'Utkast', created: now() }) });
    const c = get('SELECT * FROM campaigns WHERE id=?', id) || gone();
    if (m === 'PUT') { if (c.status !== 'Utkast') throw new Bad('Utskicket är redan skickat. Gör en kopia i stället.'); const r = campaign(b), k = Object.keys(r); run(`UPDATE campaigns SET ${k.map(x => x + '=?')},version=version+1 WHERE id=? AND version=? AND status='Utkast'`, ...Object.values(r), id, Number(b.version) || 0).changes || old(); return ok({ id }); }
    if (m === 'DELETE') { if (c.status === 'Skickas') throw new Bad('Pausa utskicket först'); run('DELETE FROM campaigns WHERE id=?', id); return ok(); }
    if (m === 'POST' && ['test', 'send', 'resume'].includes(verb) && !mailReady() && !LOCAL) throw new Bad('E-post är inte inkopplad på servern än');
    if (m === 'POST' && verb === 'test') { const u = get('SELECT email FROM users WHERE id=?', me.id); if (!u.email) throw new Bad('Lägg till din e-post under Konton först'); const r = letter(c, null); try { await sendMail(u.email, 'Test: ' + c.subject, r.text, { html: r.html }); } catch (e) { log(e); throw new Bad('Mejlet kunde inte skickas. Kontrollera e-postinställningarna.'); } return ok({ to: u.email }); }
    if (m === 'POST' && verb === 'send') {
      if (c.discount_id && !usable(get('SELECT * FROM discounts WHERE id=?', c.discount_id))) throw new Bad('Rabattkoden gäller inte just nu. Ändra koden eller välj en annan.');
      if (!active()) throw new Bad('Det finns inga prenumeranter än');
      run("UPDATE campaigns SET status='Skickas',started=?,error='' WHERE id=? AND status='Utkast' AND version=?", now(), id, Number(b.version) || 0).changes || old(); pump(); return ok();
    }
    if (m === 'POST' && verb === 'pause') { run("UPDATE campaigns SET status='Pausad',error='' WHERE id=? AND status='Skickas'", id); return ok(); }
    if (m === 'POST' && verb === 'resume') { tx(() => { if (run("UPDATE campaigns SET status='Skickas',error='' WHERE id=? AND status='Pausad'", id).changes) run("DELETE FROM sends WHERE campaign_id=? AND status='failed'", id); }); pump(); return ok(); }
  }
  return null;
}
