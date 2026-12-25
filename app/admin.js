// Admin API. Every route except login requires a session on the admin address.
import { randomBytes } from 'node:crypto';
import { existsSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { mailReady, sendMail } from './mail.js';
import { status, connect, disconnect, StripeError, put, SHOP_URL, ticket, sweep, ADMIN_URL, LOCAL, abandon, byHand, resolve } from './stripe.js';
import { Bad, str, int, pics, mailOk } from './check.js';
import { manage, pump } from './market.js';
import { valid, report } from './stats.js';
import { fresh as freshPrices, offer, track, manageSales, removeProduct } from './sale.js';
import { all, get, run, tx, insert, hash, verify, sha, DATA } from './db.js';

const DAY = 864e5, tries = new Map(), DUMMY = hash('x');
const cookie = req => (req.headers.cookie || '').match(/(?:^|; )sid=([A-Za-z0-9_-]+)/)?.[1];
export const whoami = req => { const c = cookie(req); return c && get('SELECT u.id,u.username FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?', sha(c), Date.now()); };

const slugify = s => s.toLowerCase().replace(/[åä]/g, 'a').replace(/ö/g, 'o').replace(/é/g, 'e').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'produkt';
const T = {
  products: b => {
    const online = b.buy_online ? 1 : 0, price = b.price === '' || b.price == null ? null : int(b.price, 'Priset');
    if (online && !price) throw new Bad('Ange ett pris för att sälja online');
    if (!['bordsplankor', 'bordsskivor', 'specialtra', 'mobler'].includes(b.category)) throw new Bad('Välj en avdelning');
    if (!Array.isArray(b.specs) || b.specs.length > 20) throw new Bad('Ogiltiga detaljer');
    return { name: str(b.name, 'Namnet', 120, 1), category: b.category, wood: str(b.wood, 'Träslaget', 60), size: str(b.size, 'Måtten', 120), fit: str(b.fit, 'Passar till', 120), descr: str(b.descr, 'Beskrivningen', 3000), price, price_text: str(b.price_text, 'Pristexten', 60), price_note: str(b.price_note, 'Prisnoten', 120), buy_online: online, stock: int(b.stock, 'Antal i lager', 1e5), published: b.published ? 1 : 0, soon: b.soon ? 1 : 0, soon_text: str(b.soon_text, 'Texten på bandet', 26) || 'Kommer snart igen', sort: int(b.sort ?? 0, 'Ordningen', 1e6), specs: JSON.stringify(b.specs.map(s => ({ l: str(s.l, 'Detaljen', 60, 1), v: str(s.v, 'Detaljen', 120, 1) }))), images: pics(b.images) };
  },
  prices: b => ({ species: str(b.species, 'Träslaget', 60, 1), label: str(b.label, 'Beskrivningen', 160, 1), dim: str(b.dim, 'Måttet', 60), amount: b.amount === '' || b.amount == null ? null : int(b.amount, 'Priset'), unit: ['kr/m³', 'kr st', 'kr', 'På förfrågan'].includes(b.unit) ? b.unit : (() => { throw new Bad('Välj en enhet'); })() }),
  stores: b => { if (!Array.isArray(b.hours) || b.hours.length !== 7) throw new Bad('Ogiltiga öppettider'); return { name: str(b.name, 'Namnet', 60, 1), address: str(b.address, 'Adressen', 120, 1), hours: JSON.stringify(b.hours.map(h => str(h, 'Tiden', 30))), booking: b.booking ? 1 : 0 }; },
  posts: b => { if (!/^\d{4}-\d\d-\d\d$/.test(b.date) || isNaN(Date.parse(b.date))) throw new Bad('Ange ett datum'); return { date: b.date, title: str(b.title, 'Rubriken', 120, 1), body: str(b.body, 'Texten', 6000, 1), images: pics(b.images), published: b.published ? 1 : 0 }; },
};
const SET = { notice: 160, special_title: 100, special_text: 400, special_rows: 1000 };
const out = r => { for (const k of ['specs', 'images', 'hours']) if (r?.[k]) r[k] = JSON.parse(r[k]); return r; };
const pw = p => { if (typeof p !== 'string' || p.length < 10 || p.length > 200) throw new Bad('Lösenordet måste ha minst 10 tecken'); return hash(p); };

// First start: nobody has an account. On a real domain the one-time link in setup-link.txt is needed, so a stranger can't claim the shop.
const SETUP = join(DATA, 'setup-link.txt'), fresh = () => !get('SELECT 1 FROM users');
if (fresh() && !LOCAL) { const c = randomBytes(24).toString('base64url'); put('setup_code', sha(c)); writeFileSync(SETUP, `${ADMIN_URL}/#/start/${c}\n`, { mode: 0o600 }); console.log('Öppna länken i ' + SETUP + ' för att skapa första kontot'); }
// SQLite only knows A to Z as capital and small, so names with Å, Ä and Ö are compared here.
const low = s => s.normalize('NFC').toLowerCase(), named = name => all('SELECT * FROM users').find(u => [u.username, u.email].some(n => low(n) === low(name)));
const free = (username, email, id = 0) => { if (username && (get('SELECT 1 FROM users WHERE username IN (?,?) AND id<>?', username, email, id) || named(username))) throw new Bad('Användarnamnet är upptaget'); if (get('SELECT 1 FROM users WHERE (lower(email)=? OR username=?) AND id<>?', email, email, id)) throw new Bad('E-postadressen används redan'); };
const uname = v => { const s = str(v, 'Användarnamnet', 60, 1); if (s.includes('@')) throw new Bad('Användarnamnet får inte innehålla @'); return s; };
// Only a fingerprint of the link is stored. A new link replaces older ones, and it works once.
const link = (id, ms) => { const t = randomBytes(32).toString('base64url'); tx(() => { run('DELETE FROM links WHERE user_id=? OR expires<?', id, Date.now()); insert('links', { token: sha(t), user_id: id, expires: Date.now() + ms }); }); return `${ADMIN_URL}/#/losenord/${t}`; };
const owner = t => get('SELECT u.id,u.username FROM links l JOIN users u ON u.id=l.user_id WHERE l.token=? AND l.expires>?', sha(String(t || '')), Date.now());
const invite = async u => { const url = link(u.id, 7 * DAY); let sent = false; if (mailReady() && u.email) try { await sendMail(u.email, 'Välj ditt lösenord', `Hej!\n\nDu har fått ett konto i Näfveqvarns admin. Ditt användarnamn är ${u.username}.\n\nVälj ditt lösenord här:\n${url}\n\nLänken fungerar en gång och gäller i 7 dagar.`); sent = true; } catch (e) { console.error('Mejl:', e.message); } return { url, sent }; };
const checkPw = (me, p) => { const k = 'pw' + me.id, now = Date.now(); let t = tries.get(k); if (t && now > t.until) t = null; if (t?.n >= 5) throw new Bad('För många försök. Vänta 15 minuter.', 429); if (!verify(String(p ?? '').slice(0, 200), get('SELECT pass FROM users WHERE id=?', me.id).pass)) { tries.set(k, { n: (t?.n || 0) + 1, until: now + 9e5 }); throw new Bad('Lösenordet stämmer inte'); } tries.delete(k); };

export async function api(req, path, b, secure) {
  try { return await route(req, path, b && typeof b === 'object' ? b : {}, secure); }
  catch (e) { if (e instanceof StripeError) return { code: 400, body: { error: e.message } }; if (e instanceof Bad) return { code: e.http, body: { error: e.message } }; throw e; }
}
async function route(req, path, b, secure) {
  const m = req.method, set = (v, age) => ({ 'Set-Cookie': `sid=${v}; HttpOnly; SameSite=Strict; Path=/; Max-Age=${age}${secure ? '; Secure' : ''}` });
  const enter = u => { run('DELETE FROM sessions WHERE expires<?', Date.now()); const tok = randomBytes(32).toString('base64url'); insert('sessions', { token: sha(tok), user_id: u.id, expires: Date.now() + 14 * DAY }); return { body: { id: u.id, username: u.username }, headers: set(tok, 14 * 86400) }; };
  if (path === 'start' && m === 'GET') return { body: { setup: fresh(), needLink: !LOCAL } };
  if (path === 'setup' && m === 'POST') {
    if (!fresh()) throw new Bad('Appen är redan klar att använda. Logga in i stället.', 403);
    if (!LOCAL && sha(String(b.code || '')) !== get("SELECT val FROM settings WHERE key='setup_code'")?.val) throw new Bad('Länken stämmer inte. Använd den senaste länken.', 403);
    const username = uname(b.username), email = mailOk(b.email), id = insert('users', { username, email, pass: pw(b.password) });
    run("DELETE FROM settings WHERE key='setup_code'"); if (existsSync(SETUP)) rmSync(SETUP); return enter({ id, username });
  }
  if (path === 'forgot' && m === 'POST') { // the answer is the same whether or not the address has an account
    const email = mailOk(b.email), now = Date.now(); for (const [k, max] of [['f' + email, 3], ['f*', 40]]) { let t = tries.get(k); if (!t || now > t.until) t = { n: 0, until: now + 36e5 }; if (++t.n > max) throw new Bad('För många försök. Vänta en timme.', 429); tries.set(k, t); }
    const u = get('SELECT * FROM users WHERE lower(email)=?', email);
    if (u) setImmediate(() => sendMail(u.email, 'Nytt lösenord', `Hej!\n\nVälj ett nytt lösenord för ${u.username} här:\n${link(u.id, 36e5)}\n\nLänken fungerar en gång och gäller i en timme. Har du inte bett om den kan du strunta i mejlet.`).catch(e => console.error('Mejl:', e.message)));
    return { body: { test: !mailReady() } };
  }
  if (path === 'link' && m === 'POST') { const u = owner(b.token); if (!u) throw new Bad('Länken är använd eller för gammal. Be om en ny.'); return { body: { username: u.username } }; }
  if (path === 'reset' && m === 'POST') {
    const u = owner(b.token); if (!u) throw new Bad('Länken är använd eller för gammal. Be om en ny.'); const p = pw(b.password);
    tx(() => { run('UPDATE users SET pass=? WHERE id=?', p, u.id); run('DELETE FROM links WHERE user_id=?', u.id); run('DELETE FROM sessions WHERE user_id=?', u.id); }); tries.delete('u' + u.id); return enter(u);
  }
  if (path === 'login' && m === 'POST') {
    const name = String(b.username ?? '').trim().slice(0, 200), u = get("SELECT * FROM users WHERE username=? OR (email<>'' AND lower(email)=lower(?))", name, name) || (name ? named(name) : undefined), key = u ? 'u' + u.id : 'n' + name.toLowerCase(), now = Date.now(); let t = tries.get(key);
    if (t && now > t.until) { tries.delete(key); t = null; }
    if (t?.n >= 5) throw new Bad('För många försök. Vänta 15 minuter.', 429);
    const ok = verify(String(b.password ?? '').slice(0, 200), u?.pass || DUMMY) && u;
    if (!ok) { if (tries.size > 5000) tries.clear(); tries.set(key, { n: (t?.n || 0) + 1, until: now + 9e5 }); throw new Bad('Fel användarnamn eller lösenord', 401); }
    tries.delete(key); return enter(u);
  }
  const me = whoami(req); if (!me) throw new Bad('Logga in igen', 401);
  if (path === 'me') { // who opens the app now and then stays logged in: the 14 days start again, at most once a day
    const end = Date.now() + 14 * DAY, more = run('UPDATE sessions SET expires=? WHERE token=? AND expires<=?', end, sha(cookie(req)), end - DAY).changes;
    return { body: me, headers: more ? set(cookie(req), 14 * 86400) : {} };
  }
  if (path === 'logout' && m === 'POST') { run('DELETE FROM sessions WHERE token=?', sha(cookie(req))); return { headers: set('', 0) }; }
  if (path === 'password' && m === 'POST') {
    checkPw(me, b.old);
    run('UPDATE users SET pass=? WHERE id=?', pw(b.new), me.id); run('DELETE FROM links WHERE user_id=?', me.id); run('DELETE FROM sessions WHERE user_id=? AND token<>?', me.id, sha(cookie(req))); return {};
  }
  if (path === 'email' && m === 'POST') { const e = mailOk(b.email); checkPw(me, b.password); free('', e, me.id); run('UPDATE users SET email=? WHERE id=?', e, me.id); run('DELETE FROM links WHERE user_id=?', me.id); return {}; }
  if (path === 'settings') {
    if (m === 'PUT') tx(() => { for (const k in SET) if (k in b) run('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET val=excluded.val', k, str(b[k], 'Texten', SET[k])); });
    return { body: Object.fromEntries(all('SELECT * FROM settings').filter(r => r.key in SET).map(r => [r.key, r.val])) };
  }
  if (path === 'stripe') {
    if (m === 'POST' || m === 'DELETE') checkPw(me, b.password);
    if (m === 'POST') await connect(b.key);
    if (m === 'DELETE') await disconnect();
    if (m === 'PUT') {
      if (Array.isArray(b.steps)) put('setup_steps', JSON.stringify([1, 2, 3].filter(x => b.steps.includes(x))));
      if ('open' in b) put('site_open', b.open ? '1' : '0');
    }
    return { body: status() };
  }
  if (path === 'preview' && m === 'POST') return { body: { url: `${SHOP_URL}/forhandsvisa?t=${ticket('link', 3e5)}` } };
  const [t, idS] = path.split('/'), id = Number(idS); freshPrices();
  if (t === 'users') {
    if (m === 'GET') return { body: all('SELECT id,username,email FROM users ORDER BY username') };
    if (m === 'POST') { // no password is chosen for someone else: they get a link and choose their own
      const old = id && get('SELECT * FROM users WHERE id=?', id); if (id && !old) throw new Bad('Finns inte längre', 404); if (old) return { body: await invite(old) };
      const username = uname(b.username), email = mailOk(b.email); free(username, email);
      return { body: await invite({ id: insert('users', { username, email, pass: hash(randomBytes(32).toString('hex')) }), username, email }) };
    }
    if (m === 'DELETE') { if (id === me.id) throw new Bad('Du kan inte ta bort ditt eget konto'); run('DELETE FROM users WHERE id=?', id); return {}; }
  }
  if (t === 'orders') {
    if (m === 'GET') { await sweep().catch(() => {}); return { body: all('SELECT id,ref,kind,created,product_name,amount,store,pay,name,phone,city,email,message,expires,status,test,paid,rea,discount,discount_code FROM orders WHERE hidden=0 ORDER BY id DESC LIMIT 500') }; }
    const o = get('SELECT * FROM orders WHERE id=? AND hidden=0', id); if (!o) throw new Bad('Finns inte längre', 404);
    if (o.status === 'Väntar på betalning' && m === 'PUT' && (b.status === 'Avbruten' || 'resolve' in b)) { // Stripe decides; staff only when Stripe has no answer left to give
      if ('resolve' in b) { if (!['paid', 'unpaid'].includes(b.resolve)) throw new Bad('Ogiltig status'); checkPw(me, b.password); return { body: { status: (await resolve(o, b.resolve === 'paid')).status } }; }
      let now; try { now = await abandon(o); } catch (e) { if (!byHand(o, e)) throw e; return { body: { status: o.status, ask: true } }; }
      if (!now || now.status === o.status) throw new StripeError('Stripe svarar inte just nu. Försök igen om en stund.');
      return { body: { status: now.status } };
    }
    if (o.status === 'Väntar på betalning') throw new Bad('Kunden betalar just nu. Vänta tills betalningen är klar.');
    if (m === 'PUT') tx(() => {
      const S = o.kind === 'order' ? ['Ny', 'Klar att hämta', 'Hämtad', 'Avbruten'] : ['Ny', 'Besvarad']; if (!S.includes(b.status)) throw new Bad('Ogiltig status');
      if (b.was != null && ![b.was, b.status].includes(o.status)) throw new Bad('Någon annan har ändrat detta. Ladda om och försök igen.', 409);
      if (o.kind === 'order' && !o.test && (o.status === 'Avbruten') !== (b.status === 'Avbruten')) { // cancelling returns the item to stock, undoing takes it back
        const back = b.status === 'Avbruten', r = run(`UPDATE products SET stock=stock${back ? '+1' : '-1'},version=version+1 WHERE id=?${back ? '' : ' AND stock>0'}`, o.product_id ?? -1);
        if (!back && !r.changes) throw new Bad('Produkten finns inte längre i lager');
        if (o.discount_id) run('UPDATE discounts SET used=MAX(0,used+?) WHERE id=?', back ? -1 : 1, o.discount_id);
      }
      run('UPDATE orders SET status=? WHERE id=?', b.status, id);
    });
    if (m === 'DELETE') { if (o.kind === 'order' && !['Hämtad', 'Avbruten'].includes(o.status)) throw new Bad('Avsluta eller avbryt beställningen först'); 
      if (o.kind === 'order' && o.paid && !o.test) run("UPDATE orders SET name='',phone='',email='',message='',token='',session='',browser='',hidden=1,city=CASE WHEN city GLOB '*[0-9,]*' THEN '' ELSE city END WHERE id=?", id); // the sale stays in the statistics, the customer does not
      else run('DELETE FROM orders WHERE id=?', id);
    }
    return {};
  }
  if (t === 'stats' && m === 'GET') { if (idS && !valid(idS)) throw new Bad('Välj en månad eller period'); return { body: report(all, idS) }; }
  if (t === 'sales') return { body: manageSales(m, id, b) };
  const extra = await manage(m, path.split('/'), b, me); if (extra) return extra;
  if (!Object.hasOwn(T, t)) throw new Bad('Finns inte', 404);
  if (m === 'GET') return { body: all(`SELECT * FROM ${t} ORDER BY ${t === 'products' ? 'sort,id' : t === 'posts' ? 'date DESC,id DESC' : 'id'}`).map(out).map(r => { if (t !== 'products') return r; const now = offer(r); return { ...r, now: now.id ? now : null }; }) };
  if (m === 'POST') {
    if (t === 'stores') throw new Bad('Nya butiker läggs till av utvecklaren');
    const r = T[t](b);
    if (t === 'products') { const base = slugify(r.name); r.slug = base; for (let i = 2; get('SELECT 1 FROM products WHERE slug=?', r.slug); i++) r.slug = base + '-' + i;
      r.created = new Date().toISOString(); r.id = get('SELECT MAX((SELECT COALESCE(MAX(id),0) FROM products),(SELECT COALESCE(MAX(product_id),0) FROM orders))+1 n').n; } // never reuses the number of a deleted product that has orders
    const made = insert(t, r); if (t === 'products') track();
    return { body: out(get(`SELECT * FROM ${t} WHERE id=?`, made)) };
  }
  if (!get(`SELECT 1 FROM ${t} WHERE id=?`, id)) throw new Bad('Finns inte längre', 404);
  if (m === 'PUT') {
    const r = T[t](b), k = Object.keys(r);
    if (!run(`UPDATE ${t} SET ${k.map(x => x + '=?').join(',')},version=version+1 WHERE id=? AND version=?`, ...Object.values(r), id, Number(b.version) || 0).changes) throw new Bad('Någon annan har ändrat detta. Ladda om och försök igen.', 409);
    if (t === 'products') { track(); pump(); }
    return { body: out(get(`SELECT * FROM ${t} WHERE id=?`, id)) };
  }
  if (m === 'DELETE' && t !== 'stores') { if (t === 'products') removeProduct(id); else run(`DELETE FROM ${t} WHERE id=?`, id); return {}; }
  throw new Bad('Går inte', 405);
}
