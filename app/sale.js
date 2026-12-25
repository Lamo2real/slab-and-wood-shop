// Sale prices ("rea") on one product, several or all of them, and the price history the 30-day rule needs.
import { all, get, run, tx, insert, db } from './db.js';
import { Bad, int } from './check.js';

export const today = () => new Date().toLocaleDateString('sv-SE', { timeZone: 'Europe/Stockholm' });
export const day = (v, n) => { if (!/^\d{4}-\d\d-\d\d$/.test(v) || isNaN(Date.parse(v)) || new Date(v).toISOString().slice(0, 10) !== v) throw new Bad(`${n} är inget giltigt datum`); return v; };
db.exec(`CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY AUTOINCREMENT, everything INTEGER NOT NULL, products TEXT NOT NULL, kind TEXT NOT NULL, value INTEGER NOT NULL, starts TEXT NOT NULL, ends TEXT, active INTEGER NOT NULL DEFAULT 1, version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS price_log(id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE, price INTEGER NOT NULL, rea INTEGER NOT NULL, at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS price_log_product ON price_log(product_id,id);`);

const MIN = 3; // Stripe can't charge less than 3 kr
const cut = (price, s) => s.kind === 'price' ? s.value : price - (s.kind === 'percent' ? Math.floor(price * s.value / 100) : s.value);
const running = () => { const t = today(); return all('SELECT * FROM sales WHERE active=1 AND starts<=? AND (ends IS NULL OR ends>=?)', t, t).map(s => ({ ...s, products: JSON.parse(s.products) })); };
// What a product costs right now. When several sales cover it, the customer gets the lowest price.
export function cost(p, S = running()) {
  let price = p.price, ends = null, id = null;
  if (p.id && p.buy_online && p.price > 0) for (const s of S) if (s.everything || s.products.includes(p.id)) { const n = cut(p.price, s); if (n >= MIN && n < price) { price = n; ends = s.ends; id = s.id; } }
  return { price, off: p.price - price, ends, id };
}
// What the customer is shown. The struck-through price must be the lowest one from the 30 days before the sale (7 a § prisinformationslagen),
// normally the ordinary price. If the product has already been that cheap, only the new price is shown.
export function offer(p) { const c = cost(p), low = c.id ? lowest(p.id) : null; return { ...c, low, was: low > c.price ? low : null }; }

// ---------- price history: one row each time the price a customer sees changes ----------
let logged = '';
export function track() {
  const S = running(), at = Date.now(); logged = today();
  tx(() => { for (const p of all('SELECT id,price,buy_online FROM products WHERE published=1 AND buy_online=1 AND price>0')) {
    const c = cost(p, S), last = get('SELECT price,rea FROM price_log WHERE product_id=? ORDER BY id DESC LIMIT 1', p.id), rea = c.id ? 1 : 0;
    if (!last || last.price !== c.price || last.rea !== rea) insert('price_log', { product_id: p.id, price: c.price, rea, at });
  } });
}
export const fresh = () => { if (logged !== today()) track(); }; // a sale can start or end at midnight
// The lowest price during the 30 days before this reduction began. A reduction that only gets deeper counts as the same one.
export function lowest(id) {
  const L = all('SELECT price,rea,at FROM price_log WHERE product_id=? ORDER BY id DESC', id); if (!L[0]?.rea) return null;
  let i = 0; while (L[i + 1]?.rea && L[i + 1].price > L[i].price) i++;
  const from = L[i].at - 30 * 864e5, before = L.slice(i + 1), n = before.findIndex(r => r.at <= from), seen = n < 0 ? before : before.slice(0, n + 1);
  return seen.length ? Math.min(...seen.map(r => r.price)) : null;
}

// ---------- admin ----------
function sale(b) {
  const everything = b.everything ? 1 : 0, ids = everything ? [] : [...new Set((Array.isArray(b.products) ? b.products : []).map(Number))];
  const P = ids.map(id => get('SELECT id,name,price,buy_online FROM products WHERE id=?', id)).filter(p => p && p.buy_online && p.price > 0);
  if (!everything && !P.length) throw new Bad('Välj minst en produkt');
  const kind = ['amount', 'price'].includes(b.kind) ? b.kind : 'percent', value = int(b.value, kind === 'price' ? 'Reapriset' : 'Rabatten', kind === 'percent' ? 90 : 1e7);
  if (value < 1) throw new Bad(kind === 'price' ? 'Skriv det nya priset' : 'Välj hur stor rabatten är');
  if (kind === 'price' && (everything || P.length !== 1)) throw new Bad('Ett nytt pris kan bara gälla en produkt. Välj procent eller kronor för flera.');
  for (const p of P) { const n = cut(p.price, { kind, value }); if (n >= p.price) throw new Bad(`Reapriset måste vara lägre än ${p.price.toLocaleString('sv-SE')} kr`); if (n < MIN) throw new Bad(`Rabatten är för stor för ${p.name}`); }
  const starts = b.starts ? day(b.starts, 'Startdatum') : today(), ends = b.ends ? day(b.ends, 'Slutdatum') : null; if (ends && ends < starts) throw new Bad('Slutdatum måste vara efter startdatum');
  return { everything, products: JSON.stringify(P.map(p => p.id)), kind, value, starts, ends, active: b.active ? 1 : 0 };
}
export function manageSales(m, id, b) {
  if (m === 'GET') return all('SELECT * FROM sales ORDER BY id DESC').map(s => ({ ...s, products: JSON.parse(s.products) }));
  if (m === 'POST') { const r = insert('sales', sale(b)); track(); return { id: r }; }
  if (!get('SELECT 1 FROM sales WHERE id=?', id)) throw new Bad('Finns inte längre', 404);
  if (m === 'PUT') { const r = sale(b), k = Object.keys(r); if (!run(`UPDATE sales SET ${k.map(x => x + '=?')},version=version+1 WHERE id=? AND version=?`, ...Object.values(r), id, Number(b.version) || 0).changes) throw new Bad('Någon annan har ändrat detta. Ladda om och försök igen.', 409); track(); return { id }; }
  if (m === 'DELETE') { run('DELETE FROM sales WHERE id=?', id); track(); return {}; }
  throw new Bad('Går inte', 405);
}
track();
