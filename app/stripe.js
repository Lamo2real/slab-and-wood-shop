// Stripe payments, the "is the shop open" rule, and private previews.
import { createCipheriv, createDecipheriv, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DATA, get, all, run, tx, sha } from './db.js';
import { Bad } from './check.js';
import { orderMails } from './market.js';

export const PORT = Number(process.env.PORT || 4180), SECURE = process.env.HTTPS === '1';
export const SHOP = (process.env.SHOP_HOST || `localhost:${PORT}`).toLowerCase(), ADMIN = (process.env.ADMIN_HOST || `admin.localhost:${PORT}`).toLowerCase();
export const SHOP_URL = `${SECURE ? 'https' : 'http'}://${SHOP}`;
export const LOCAL = !SECURE && /(^|\.)localhost(:\d+)?$/.test(ADMIN);
export const ADMIN_URL = `${SECURE ? 'https' : 'http'}://${ADMIN}`;
const API = (!SECURE && process.env.STRIPE_API) || 'https://api.stripe.com'; // override is for local tests only

// The Stripe key is encrypted with a secret kept outside the database.
const kf = join(DATA, 'secret.key');
if (!process.env.SECRET_KEY && !existsSync(kf)) writeFileSync(kf, randomBytes(32).toString('hex'), { mode: 0o600 });
const MASTER = Buffer.from(process.env.SECRET_KEY || readFileSync(kf, 'utf8').trim(), 'hex');
if (MASTER.length !== 32) throw new Error('SECRET_KEY måste vara 64 hexadecimala tecken');
const seal = s => { const iv = randomBytes(12), c = createCipheriv('aes-256-gcm', MASTER, iv); const d = Buffer.concat([c.update(s, 'utf8'), c.final()]); return Buffer.concat([iv, c.getAuthTag(), d]).toString('base64'); };
const open = s => { const b = Buffer.from(s, 'base64'), d = createDecipheriv('aes-256-gcm', MASTER, b.subarray(0, 12)); d.setAuthTag(b.subarray(12, 28)); return Buffer.concat([d.update(b.subarray(28)), d.final()]).toString('utf8'); };
const S = k => get('SELECT val FROM settings WHERE key=?', k)?.val || '';
export const put = (k, v) => run('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET val=excluded.val', k, String(v));

const key = () => { const s = S('stripe_key'); return s && open(s); };
export const connected = () => !!S('stripe_key');
export const live = () => S('stripe_mode') === 'live';
export const siteOpen = () => S('site_open') !== '0';

const mac = s => createHmac('sha256', MASTER).update(s).digest('base64url');
const same = (a, b) => { const x = Buffer.from(String(a)), y = Buffer.from(String(b)); return x.length === y.length && timingSafeEqual(x, y); };
export const ticket = (use, ms) => { const e = Date.now() + ms; return `${e}.${mac(use + e)}`; };
export const goodTicket = (use, t) => { const [e, m] = String(t || '').split('.'); return Number(e) > Date.now() && same(m || '', mac(use + e)); };

export const sign = (use, id) => `${id}.${mac(use + ':' + id)}`;
export const checkSign = (use, t) => { const [id, m] = String(t || '').split('.'); return /^\d+$/.test(id) && same(m || '', mac(use + ':' + id)) ? Number(id) : 0; };

export class StripeError extends Error {}
function form(o, pre = '', out = new URLSearchParams()) {
  for (const [k, v] of Object.entries(o)) { const n = pre ? `${pre}[${k}]` : k; if (v && typeof v === 'object') form(v, n, out); else if (v !== undefined) out.append(n, v); }
  return out;
}
async function call(method, path, data, idem, k = key()) {
  let r, j;
  try { r = await fetch(API + '/v1/' + path, { method, headers: { Authorization: 'Bearer ' + k, ...(idem ? { 'Idempotency-Key': idem } : {}) }, body: data ? form(data) : undefined, signal: AbortSignal.timeout(15000) }); j = await r.json(); }
  catch { throw new StripeError('Stripe svarar inte just nu. Försök igen om en stund.'); }
  if (!r.ok) { const e = new StripeError(r.status === 401 ? 'Stripe känner inte igen nyckeln. Kopiera den igen.' : r.status === 403 ? `Nyckeln saknar en behörighet. Stripe säger: ${j.error?.message || ''}` : `Stripe säger: ${j.error?.message || 'okänt fel'}`); e.status = r.status; throw e; }
  return j;
}
const session = (o, exp) => ({
  mode: 'payment', locale: 'sv', client_reference_id: o.ref, customer_email: o.email, expires_at: exp,
  success_url: `${SHOP_URL}/tack?o=${o.ref}&t=${o.token}`, cancel_url: `${SHOP_URL}/kassa-avbruten?o=${o.ref}&t=${o.token}`,
  metadata: { order: o.ref }, payment_intent_data: { description: `${o.product_name}, order ${o.ref}`, metadata: { order: o.ref } },
  line_items: { 0: { quantity: 1, price_data: { currency: 'sek', unit_amount: o.amount * 100, product_data: { name: o.product_name, description: `Hämtas i ${o.store}` } } } },
});
const EVENTS = ['checkout.session.completed', 'checkout.session.async_payment_succeeded', 'checkout.session.async_payment_failed', 'checkout.session.expired', 'refund.created', 'refund.updated', 'refund.failed'];

const paying = () => pending().every(old) ? 'En gammal beställning väntar på svar från Stripe. Avsluta den under Beställningar först.' : 'En kund betalar just nu. Försök igen om en halvtimme.';

// Tries the key for real: opens a payment page and closes it again. No money moves.
export async function connect(k) {
  k = String(k || '').trim();
  if (/^pk_/.test(k)) throw new StripeError('Det här är den publika nyckeln. Du behöver den hemliga, som börjar med rk_.');
  if (/^sk_/.test(k)) throw new StripeError('Den nyckeln har full tillgång till ert Stripe-konto. Skapa en med egna behörigheter i stället, den börjar med rk_.');
  if (!/^rk_(test|live)_\w{8,250}$/.test(k)) throw new StripeError('Det ser inte ut som en Stripe-nyckel. Den ska börja med rk_.');
  const mode = k.startsWith('rk_live_') ? 'live' : 'test';
  if (SECURE && mode === 'test') throw new StripeError('Det här är en testnyckel. Använd nyckeln för riktiga betalningar, rk_live_.');
  if (pending().length) throw new StripeError(paying());
  const t = randomBytes(12).toString('hex');
  const s = await call('POST', 'checkout/sessions', session({ ref: 'KONTROLL', email: undefined, token: t, amount: 10, product_name: 'Kontroll av anslutning', store: 'butik' }, Math.floor(Date.now() / 1000) + 3600), 'kontroll-' + t, k);
  await call('GET', 'checkout/sessions/' + s.id, null, null, k); await call('POST', `checkout/sessions/${s.id}/expire`, null, null, k);
  await call('POST', 'refunds', { payment_intent: 'pi_kontroll' }, 'aterbetalning-' + t, k).catch(e => { if (e.status === 403) throw new StripeError('Nyckeln får inte göra återbetalningar. Sätt Charges and Refunds till Write hos Stripe och försök igen.'); if (![400, 404].includes(e.status)) throw e; }); // a payment that does not exist: only the right is tested
  let hook = null;
  if (SECURE) hook = await call('POST', 'webhook_endpoints', { url: SHOP_URL + '/stripe/webhook', enabled_events: { ...EVENTS }, description: 'Näfveqvarns webbshop' }, 'hook-' + t, k);
  const old = connected() && S('stripe_hook_id') ? { id: S('stripe_hook_id'), k: key() } : null;
  tx(() => { put('stripe_key', seal(k)); put('stripe_mode', mode); put('stripe_last4', k.slice(-4)); put('stripe_hook_id', hook?.id || ''); put('stripe_hook_secret', hook ? seal(hook.secret) : ''); });
  if (old) await call('DELETE', 'webhook_endpoints/' + old.id, null, null, old.k).catch(() => {});
}
export async function disconnect() {
  if (pending().length) throw new StripeError(paying());
  const id = S('stripe_hook_id'), k = key();
  tx(() => { put('site_open', '0'); for (const x of ['stripe_key', 'stripe_mode', 'stripe_last4', 'stripe_hook_id', 'stripe_hook_secret']) run('DELETE FROM settings WHERE key=?', x); });
  if (id && k) await call('DELETE', 'webhook_endpoints/' + id, null, null, k).catch(() => {});
}
export const status = () => ({
  connected: connected(), mode: S('stripe_mode'), last4: S('stripe_last4'), open: siteOpen(), needLive: SECURE, steps: JSON.parse(S('setup_steps') || '[]'), shop: SHOP_URL,
  sellable: get('SELECT COUNT(*) n FROM products WHERE published=1 AND buy_online=1 AND price>0 AND stock>0').n,
});

const WAIT = 'Väntar på betalning';
const pending = () => all('SELECT * FROM orders WHERE status=?', WAIT);
export const release = o => tx(() => { if (!run("UPDATE orders SET status='Avbruten' WHERE id=? AND status=?", o.id, WAIT).changes || o.test) return; run('UPDATE products SET stock=stock+1,version=version+1 WHERE id=?', o.product_id); if (o.discount_id) run('UPDATE discounts SET used=MAX(0,used-1) WHERE id=?', o.discount_id); });
// Same idempotency key every time, so a retry can never create a second payment page.
export async function payPage(o) {
  if (o.session) return call('GET', 'checkout/sessions/' + o.session);
  const s = await call('POST', 'checkout/sessions', session(o, o.expires), 'order-' + o.ref);
  run('UPDATE orders SET session=? WHERE id=?', s.id, o.id); return s;
}
// The only place an order becomes paid. The answer always comes from Stripe.
export async function settle(o, failed) {
  if (!o || o.status !== WAIT) return o;
  let s; try { s = await payPage(o); } catch (e) { if (!o.session && e.status >= 400 && e.status < 500 && e.status !== 401 && e.status !== 403 && e.status !== 409 && e.status !== 429) release(o); else throw e; return get('SELECT * FROM orders WHERE id=?', o.id); }
  if (s.payment_status === 'paid') {
    if (s.amount_total !== o.amount * 100 || s.currency !== 'sek' || s.client_reference_id !== o.ref) throw new Error('Betalningen matchar inte order ' + o.ref);
    markPaid(o);
  } else if (s.status === 'expired' || failed) release(o);
  return get('SELECT * FROM orders WHERE id=?', o.id);
}
const markPaid = o => { if (run("UPDATE orders SET status='Ny',paid=1 WHERE id=? AND status=?", o.id, WAIT).changes && !o.test) orderMails(o); }; // once, and never for a test order: anyone can write any address there
export async function abandon(o) {
  if (o?.status === WAIT && !o.session) o = await settle(o); // Stripe may have made the page although its answer was lost
  if (o?.status !== WAIT) return o;
  await call('POST', `checkout/sessions/${o.session}/expire`).catch(() => {}); // fails if just paid; settle finds out
  return settle(o);
}
// The customer is back at an order that waits for payment. keep: with the same details, so on to the same payment page.
// Otherwise the page is closed. Gives the order as it is now, and the address of the page if it can still be paid.
export async function resume(o, keep) {
  for (const until = Date.now() + 8000; ;) {
    try { if (!keep) return [await abandon(o), '']; o = await settle(o); const s = o?.status === WAIT ? await payPage(o) : {}; return [o, s.status === 'open' ? s.url : '']; }
    catch (e) { if (e.status !== 409 || Date.now() > until) throw e; }
    await new Promise(r => setTimeout(r, 500)); o = get('SELECT * FROM orders WHERE id=?', o.id); // a double click: Stripe is still making the page for the first one
  }
}
// May staff decide themselves? Only when Stripe can never tell if this order is paid, and nobody can be paying any more.
const old = o => Date.now() > (o.expires + 3600) * 1000;
export const byHand = (o, e) => old(o) && [401, 403, 404].includes(e.status);
// What staff found out themselves at Stripe. Stripe is asked once more first, and its own word wins.
export async function resolve(o, paid) {
  try { o = await settle(o); if (o?.status === WAIT) throw new StripeError('Stripe svarar inte just nu. Försök igen om en stund.'); }
  catch (e) { if (!byHand(o, e)) throw e; if (paid) markPaid(o); else release(o); o = get('SELECT * FROM orders WHERE id=?', o.id); }
  if (!o || o.status === WAIT || !!o.paid !== paid) throw new Bad('Beställningen är redan avslutad. Ladda om sidan.', 409);
  return o;
}
// The last order this browser made for the product. kop is the secret in its cookie; only a fingerprint is stored.
export const mine = (kop, id) => { const o = kop && get('SELECT * FROM orders WHERE browser=? AND product_id=? ORDER BY id DESC LIMIT 1', sha(kop), id); return o && o.token && o.status !== 'Avbruten' ? o : null; };
export const byToken = (ref, t) => { const o = get('SELECT * FROM orders WHERE ref=?', String(ref || '')); return o && o.token && same(o.token, t || '') ? o : null; };
export async function webhook(raw, header) {
  const sec = S('stripe_hook_secret'); if (!sec) return 400;
  const parts = String(header || '').split(',').map(p => p.split('=')), t = parts.find(p => p[0] === 't')?.[1];
  const want = createHmac('sha256', open(sec)).update(`${t}.${raw}`).digest('hex');
  if (!t || Math.abs(Date.now() / 1000 - t) > 300 || !parts.some(p => p[0] === 'v1' && same(p[1] || '', want))) return 400;
  const e = JSON.parse(raw), o = get('SELECT * FROM orders WHERE session=?', e.data?.object?.id || '');
  if (o) await settle(o, e.type === 'checkout.session.async_payment_failed');
  return 200;
}
let busy = false;
export async function sweep() { // catches anyone who paid or left without coming back
  if (busy || !connected()) return; busy = true;
  try { for (const o of pending()) if (Date.now() - Date.parse(o.created) > 12e4) await settle(o).catch(e => console.error('Betalningskontroll:', e.message)); } finally { busy = false; }
}
setInterval(sweep, 12e4).unref();
