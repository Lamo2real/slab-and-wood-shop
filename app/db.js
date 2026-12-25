// Database: one SQLite file shared by the shop and the admin app.
import { DatabaseSync } from 'node:sqlite';
import { scryptSync, randomBytes, timingSafeEqual, createHash } from 'node:crypto';
import { readFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';

const HERE = import.meta.dirname;
export const DATA = process.env.DATA_DIR || join(HERE, 'data');
mkdirSync(join(DATA, 'uploads'), { recursive: true });
export const db = new DatabaseSync(join(DATA, 'shop.db'));
db.exec(`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=3000;
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL, wood TEXT NOT NULL DEFAULT '', size TEXT NOT NULL DEFAULT '', fit TEXT NOT NULL DEFAULT '', descr TEXT NOT NULL DEFAULT '', price INTEGER, price_text TEXT NOT NULL DEFAULT '', price_note TEXT NOT NULL DEFAULT '', buy_online INTEGER NOT NULL, stock INTEGER NOT NULL CHECK(stock>=0), published INTEGER NOT NULL, sort INTEGER NOT NULL DEFAULT 0, specs TEXT NOT NULL DEFAULT '[]', images TEXT NOT NULL DEFAULT '[]', version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS prices(id INTEGER PRIMARY KEY, species TEXT NOT NULL, label TEXT NOT NULL, dim TEXT NOT NULL DEFAULT '', amount INTEGER, unit TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS stores(id INTEGER PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL, hours TEXT NOT NULL, booking INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY, date TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, images TEXT NOT NULL DEFAULT '[]', published INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, created TEXT NOT NULL, product_id INTEGER, product_name TEXT NOT NULL DEFAULT '', amount INTEGER, store TEXT NOT NULL DEFAULT '', pay TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL, message TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, test INTEGER NOT NULL DEFAULT 0, paid INTEGER NOT NULL DEFAULT 0, token TEXT NOT NULL DEFAULT '', session TEXT NOT NULL DEFAULT '', expires INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, val TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE, pass TEXT NOT NULL, email TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS links(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires INTEGER NOT NULL);`);
if (!db.prepare('PRAGMA table_info(users)').all().some(c => c.name === 'email')) db.exec("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''");
db.exec("CREATE UNIQUE INDEX IF NOT EXISTS user_email ON users(lower(email)) WHERE email<>''");

export const all = (q, ...a) => db.prepare(q).all(...a);
export const get = (q, ...a) => db.prepare(q).get(...a);
export const run = (q, ...a) => db.prepare(q).run(...a);
export function tx(fn) { db.exec('BEGIN IMMEDIATE'); try { const r = fn(); db.exec('COMMIT'); return r; } catch (e) { db.exec('ROLLBACK'); throw e; } }
export function insert(table, row) {
  const k = Object.keys(row);
  return Number(run(`INSERT INTO ${table}(${k.join(',')}) VALUES(${k.map(() => '?').join(',')})`, ...Object.values(row)).lastInsertRowid);
}

const N = { N: 32768, r: 8, p: 1, maxmem: 64 * 1024 * 1024 };
export function hash(pw) { const s = randomBytes(16); return s.toString('hex') + ':' + scryptSync(pw, s, 64, N).toString('hex'); }
export function verify(pw, stored) { const [s, h] = stored.split(':'); return timingSafeEqual(scryptSync(pw, Buffer.from(s, 'hex'), 64, N), Buffer.from(h, 'hex')); }
export const sha = t => createHash('sha256').update(t).digest('hex');

if (!get('SELECT 1 FROM settings')) tx(() => {
  const seed = JSON.parse(readFileSync(join(HERE, 'seed.json'), 'utf8'));
  for (const t of ['products', 'prices', 'stores', 'posts']) for (const r of seed[t])
    insert(t, Object.fromEntries(Object.entries(r).map(([k, v]) => [k, v && typeof v === 'object' ? JSON.stringify(v) : v])));
  for (const [k, v] of Object.entries(seed.settings)) run('INSERT INTO settings VALUES(?,?)', k, v);
});

// ---------- later additions; existing data is kept ----------
const column = (t, c, def) => { if (!db.prepare(`PRAGMA table_info(${t})`).all().some(x => x.name === c)) db.exec(`ALTER TABLE ${t} ADD COLUMN ${c} ${def}`); };
column('products', 'soon', 'INTEGER NOT NULL DEFAULT 0');
column('products', 'soon_text', "TEXT NOT NULL DEFAULT 'Kommer snart igen'");
column('orders', 'discount_id', 'INTEGER'); column('orders', 'discount_code', "TEXT NOT NULL DEFAULT ''"); column('orders', 'discount', 'INTEGER NOT NULL DEFAULT 0'); column('orders', 'rea', 'INTEGER NOT NULL DEFAULT 0');
column('orders', 'wood', "TEXT NOT NULL DEFAULT ''"); column('orders', 'category', "TEXT NOT NULL DEFAULT ''"); column('orders', 'browser', "TEXT NOT NULL DEFAULT ''"); column('orders', 'hidden', 'INTEGER NOT NULL DEFAULT 0'); column('orders', 'city', "TEXT NOT NULL DEFAULT ''");
column('products', 'created', "TEXT NOT NULL DEFAULT ''"); // unknown for products added before this column
db.exec("UPDATE orders SET wood=p.wood,category=p.category FROM products p WHERE p.id=orders.product_id AND orders.kind='order' AND orders.category=''"); // older orders get what the product says today
db.exec(`CREATE TABLE IF NOT EXISTS woods(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS templates(id INTEGER PRIMARY KEY, name TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS subscribers(id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL, confirmed TEXT, discount_id INTEGER);
CREATE TABLE IF NOT EXISTS discounts(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL COLLATE NOCASE, kind TEXT NOT NULL, value INTEGER NOT NULL, starts TEXT NOT NULL, ends TEXT, max_uses INTEGER, used INTEGER NOT NULL DEFAULT 0, first_order INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, subscriber_id INTEGER REFERENCES subscribers(id) ON DELETE CASCADE, version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS waits(id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE, email TEXT NOT NULL, created TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, next INTEGER NOT NULL DEFAULT 0, UNIQUE(product_id,email));
CREATE TABLE IF NOT EXISTS campaigns(id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, heading TEXT NOT NULL, body TEXT NOT NULL, image TEXT NOT NULL, discount_id INTEGER, link TEXT NOT NULL, button TEXT NOT NULL, products INTEGER NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL, started TEXT, error TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sends(campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE, subscriber_id INTEGER NOT NULL REFERENCES subscribers(id) ON DELETE CASCADE, status TEXT NOT NULL, PRIMARY KEY(campaign_id,subscriber_id));
CREATE TABLE IF NOT EXISTS maillog(at INTEGER NOT NULL);`);
if (!get("SELECT 1 FROM settings WHERE key='lists_ready'")) tx(() => { // fills the wood list and the first templates from what the shop already sells
  for (const w of all("SELECT wood n FROM products WHERE wood<>'' UNION SELECT species FROM prices")) insert('woods', { name: w.n });
  for (const [slug, name] of [['bookmatch-ek', 'Bookmatchade plankor'], ['trissa-i-alm', 'Trissa'], ['soffbord-europeisk-valnot', 'Soffbord'], ['bordsskiva-amerikansk-valnot', 'Bordsskiva']]) { const p = get('SELECT * FROM products WHERE slug=?', slug); if (p) insert('templates', { name, data: JSON.stringify({ ...Object.fromEntries(['name', 'category', 'wood', 'size', 'fit', 'descr', 'price', 'price_text', 'price_note', 'buy_online'].map(k => [k, p[k]])), specs: JSON.parse(p.specs) }) }); }
  insert('settings', { key: 'lists_ready', val: '1' });
});
