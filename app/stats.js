// Sales statistics for the admin app. No imports on purpose: the calculation can be tested without opening a database.
// A counted sale is a real, paid order that is not cancelled. Each order is one piece of one product, and amount is what
// the customer paid, 25 % VAT included. Days, weeks and months follow the calendar in Stockholm.
const FEW = 5; // fewer values than this say too little for a ranking or a median
const clock = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Stockholm', year: 'numeric', month: '2-digit', day: '2-digit' });
export const dayOf = t => clock.format(new Date(t)); // '2026-12-25', which also sorts correctly as text
const num = d => Date.parse(d + 'T00:00:00Z') / 864e5, day = n => new Date(n * 864e5).toISOString().slice(0, 10), add = (d, n) => day(num(d) + n);
const month = (d, n) => { const [y, m] = d.split('-').map(Number); return new Date(Date.UTC(y, m - 1 + n, 1)).toISOString().slice(0, 10); }; // first day of the month n months away
const yearAgo = d => d.endsWith('-02-29') ? `${d.slice(0, 4) - 1}-02-28` : (d.slice(0, 4) - 1) + d.slice(4);

// A period is a month ('2026-12'), '3m' or '12m'. Months that have not started yet are refused.
export const valid = (p, today = dayOf(Date.now())) => p === '3m' || p === '12m' || (/^20\d\d-(0[1-9]|1[0-2])$/.test(p) && p <= today.slice(0, 7));
export function range(period, today) {
  if (period.length === 7) { // the running month is compared with equally many days of the month before, a finished one with that whole month
    const from = period + '-01', end = add(month(from, 1), -1), running = period === today.slice(0, 7), p = month(from, -1), pend = add(from, -1), same = add(p, num(today) - num(from));
    return { from, to: running ? today : end, before: { from: p, to: running && same < pend ? same : pend }, buckets: Array.from({ length: num(end) - num(from) + 1 }, (_, i) => ({ from: add(from, i), to: add(from, i) })) };
  }
  if (period === '12m') {
    const from = month(today, -11), buckets = Array.from({ length: 12 }, (_, i) => ({ from: month(from, i), to: i === 11 ? today : add(month(from, i + 1), -1) }));
    return { from, to: today, before: { from: yearAgo(from), to: yearAgo(today) }, buckets };
  }
  const weeks = 13, from = add(today, 1 - weeks * 7); // blocks of 7 days ending today, so no bar is half a week
  return { from, to: today, before: { from: add(from, -weeks * 7), to: add(from, -1) }, buckets: Array.from({ length: weeks }, (_, i) => ({ from: add(from, i * 7), to: add(from, i * 7 + 6) })) };
}
const sum = L => L.reduce((a, o) => a + o.amount, 0);
const median = L => { const s = [...L].sort((a, b) => a - b), m = s.length >> 1; return Math.round(s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2); };
function group(L, key) {
  const m = new Map(); for (const o of L) { const k = key(o), g = m.get(k) || { key: k, n: 0, kr: 0, last: '' }; g.n++; g.kr += o.amount; if (o.created > g.last) g.last = o.created; m.set(k, g); }
  return [...m.values()].sort((a, b) => (a.key === '') - (b.key === '') || b.n - a.n || b.kr - a.kr || (a.last < b.last ? 1 : -1)); // unknown always comes last
}
const top = (L, name) => ({ rows: L.slice(0, 5).map(g => ({ name: name(g.key), n: g.n, kr: g.kr })), rest: L.slice(5).reduce((a, g) => ({ n: a.n + g.n, kr: a.kr + g.kr }), { n: 0, kr: 0 }) });
const PERSONAL = /^HEJ-[A-HJ-NP-Z2-9]{8}$/; // welcome codes belong to one person each, so they are shown as one line

export function stats({ orders, products, waits, subscribers }, period, now = Date.now()) {
  const today = dayOf(now); period ||= today.slice(0, 7); const R = range(period, today), within = (r, d) => d >= r.from && d <= r.to;
  const real = orders.filter(o => o.kind === 'order' && !o.test).map(o => ({ ...o, amount: o.amount || 0, day: dayOf(o.created) }));
  const paid = real.filter(o => o.paid), sold = paid.filter(o => o.status !== 'Avbruten'), L = sold.filter(o => within(R, o.day)), before = sold.filter(o => within(R.before, o.day));
  const first = real.reduce((a, o) => !a || o.day < a ? o.day : a, ''), byId = new Map(products.map(p => [p.id, p]));
  // The latest name of the product, also when it has been renamed or deleted since.
  const names = new Map(); for (const o of [...real].sort((a, b) => a.created < b.created ? -1 : 1)) if (o.product_id != null) names.set(o.product_id, o.product_name);
  const pkey = o => o.product_id != null ? o.product_id : 'n:' + o.product_name, pname = k => typeof k === 'number' ? byId.get(k)?.name ?? names.get(k) : k.slice(2);
  const forSale = products.filter(p => p.published && p.buy_online && p.price > 0 && p.stock > 0), dated = forSale.filter(p => p.created);
  const yearStart = add(yearAgo(today), 1), year = sold.filter(o => o.day >= yearStart && o.day <= today);
  const waited = year.filter(o => byId.get(o.product_id)?.created).map(o => num(o.day) - num(dayOf(byId.get(o.product_id).created))).filter(n => n >= 0);
  const times = new Map(), mail = o => (o.email || '').trim().toLowerCase(); for (const o of sold) if (mail(o)) times.set(mail(o), (times.get(mail(o)) || 0) + 1);
  const buyers = [...new Set(L.map(mail).filter(Boolean))], gone = paid.filter(o => o.status === 'Avbruten' && within(R, o.day)), todo = sold.filter(o => o.status !== 'Hämtad'), codes = L.filter(o => o.discount > 0).map(o => ({ ...o, amount: o.discount }));
  const total = sum(L), active = subscribers.filter(s => s.status === 'active');
  return {
    period, today, from: R.from, to: R.to, any: paid.length > 0, first: sold.reduce((a, o) => !a || o.day < a ? o.day : a, ''), last: sold.reduce((a, o) => o.day > a ? o.day : a, ''),
    total, net: Math.round(total / 1.25), n: L.length,
    before: first && first <= R.before.from ? { ...R.before, total: sum(before), n: before.length } : null, // hidden until the shop is old enough to compare with
    bars: R.buckets.map(b => { const x = L.filter(o => within(b, o.day)); return { ...b, kr: sum(x), n: x.length }; }),
    todo: { n: todo.length, stores: group(todo, o => o.store).map(g => ({ name: g.key, n: g.n })) },
    list: L.length < FEW ? [...L].sort((a, b) => a.created < b.created ? 1 : -1).map(o => ({ name: pname(pkey(o)), wood: o.wood, day: o.day, kr: o.amount })) : null,
    top: L.length < FEW ? null : { wood: top(group(L, o => o.wood), k => k || 'Okänt'), product: top(group(L, pkey), pname), category: top(group(L, o => o.category), k => k) },
    oldest: dated.map(p => ({ id: p.id, name: p.name, days: num(today) - num(dayOf(p.created)), price: p.price })).sort((a, b) => b.days - a.days || a.id - b.id).slice(0, 5), undated: forSale.length - dated.length,
    waits: waits.map(w => ({ id: w.product_id, name: byId.get(w.product_id)?.name ?? '', n: w.n })).sort((a, b) => b.n - a.n || a.id - b.id).slice(0, 5),
    typical: L.length < FEW ? null : { median: median(L.map(o => o.amount)), mean: Math.round(total / L.length) },
    time: waited.length < FEW ? null : median(waited),
    share: { sold: year.length, of: year.length + forSale.reduce((a, p) => a + p.stock, 0) },
    cities: top(group(L, o => o.city || ''), k => k || 'Okänd ort'),
    stores: group(L, o => o.store).map(g => ({ name: g.key, n: g.n, kr: g.kr })),
    codes: group(codes, o => PERSONAL.test(o.discount_code) ? 'Välkomstkoder' : o.discount_code).map(g => ({ name: g.key, n: g.n, kr: g.kr })),
    repeat: { n: buyers.filter(m => times.get(m) > 1).length, of: buyers.length },
    news: { active: active.length, fresh: active.filter(s => s.confirmed && within(R, dayOf(s.confirmed))).length },
    cancelled: { n: gone.length, kr: sum(gone) },
  };
}
// Reads only the columns that are needed. Emails are used for counting and never leave stats().
export const report = (all, period) => stats({
  orders: all("SELECT kind,test,paid,status,created,amount,product_id,product_name,wood,category,store,city,email,discount,discount_code FROM orders WHERE kind='order' AND test=0"),
  products: all('SELECT id,name,price,stock,published,buy_online,created FROM products'),
  waits: all('SELECT product_id,COUNT(*) n FROM waits GROUP BY product_id'),
  subscribers: all('SELECT status,confirmed FROM subscribers'),
}, period);
