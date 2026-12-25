// The shop as customers see it once it is open. Own throwaway data and a stand-in for Stripe; no money, no real emails.
import http from 'node:http';
import { rmSync } from 'node:fs';
import { join } from 'node:path';

const DATA = join(import.meta.dirname, 'data-demo'); rmSync(DATA, { recursive: true, force: true });
const ses = new Map(); let n = 0;
const fake = http.createServer((q, s) => { let t = ''; q.on('data', d => t += d); q.on('end', () => {
  const b = new URLSearchParams(t), m = q.url.match(/sessions(?:\/(\w+))?(\/expire)?$/); let o;
  if (m?.[1]) { o = ses.get(m[1]); if (m[2] && o) o.status = 'expired'; }
  else { o = { id: 'cs_' + ++n, url: b.get('success_url'), status: 'complete', payment_status: 'paid', amount_total: +b.get('line_items[0][price_data][unit_amount]'), currency: 'sek', client_reference_id: b.get('client_reference_id') }; ses.set(o.id, o); }
  s.writeHead(o ? 200 : 404, { 'Content-Type': 'application/json' }); s.end(JSON.stringify(o || { error: { message: 'saknas' } }));
}); });
await new Promise(r => fake.listen(0, '127.0.0.1', r));
for (const k of ['HTTPS', 'SHOP_HOST', 'ADMIN_HOST', 'SECRET_KEY', 'SMTP_HOST', 'SMTP_USER', 'SMTP_PASS']) delete process.env[k];
Object.assign(process.env, { DATA_DIR: DATA, PORT: '4181', STRIPE_API: `http://127.0.0.1:${fake.address().port}` });
const { run, insert } = await import('./db.js'), { connect, put } = await import('./stripe.js');
await connect('rk_test_' + 'demobutik'); put('site_open', '1');
run("UPDATE products SET stock=0,soon=1 WHERE slug='trissa-i-alm'");
insert('discounts', { code: 'VINTER15', kind: 'percent', value: 15, starts: '2020-01-01' });
await import('./server.js');
