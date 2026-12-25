// One process, two addresses: SHOP_HOST for customers, ADMIN_HOST for staff.
import http from 'node:http';
import { readFile, writeFile } from 'node:fs/promises';
import { join, extname, normalize } from 'node:path';
import { randomBytes } from 'node:crypto';
import { DATA } from './db.js';
import { shopGet, shopPost, closed, dress } from './shop.js';
import { leave } from './market.js';
import { PORT, SECURE, SHOP, ADMIN, siteOpen, goodTicket, ticket, webhook } from './stripe.js';
import { api, whoami } from './admin.js';

const HERE = import.meta.dirname;
const MIME = { '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.jpg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.webmanifest': 'application/manifest+json' };
const HEAD = { 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'same-origin', 'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; object-src 'none'; base-uri 'none'; form-action 'self' https://checkout.stripe.com; frame-ancestors 'none'", ...(SECURE ? { 'Strict-Transport-Security': 'max-age=31536000' } : {}) };

const send = (res, code, body, type = MIME['.html'], extra = {}) => { res.writeHead(code, { ...HEAD, 'Content-Type': type, 'Cache-Control': 'no-store', ...extra }); res.end(body); };
async function file(res, root, path, cache, extra = {}) {
  const f = normalize(join(root, path)); if (!f.startsWith(root + '/')) return false;
  try { const b = await readFile(f); send(res, 200, b, MIME[extname(f)] || 'application/octet-stream', { 'Cache-Control': cache, ...extra }); return true; } catch { return false; }
}
function body(req, max) {
  return new Promise((ok, no) => { const c = []; let n = 0; req.on('data', d => { n += d.length; if (n > max) { no(Object.assign(new Error('För stor fil'), { code: 413 })); req.pause(); } else c.push(d); }); req.on('end', () => ok(Buffer.concat(c))); req.on('error', no); });
}
const kind = b => b.subarray(0, 3).equals(Buffer.from([255, 216, 255])) ? 'jpg' : b.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])) ? 'png' : b.subarray(0, 4).toString() === 'RIFF' && b.subarray(8, 12).toString() === 'WEBP' ? 'webp' : null;

http.createServer(async (req, res) => {
  try {
    const host = (req.headers.host || '').toLowerCase(), scheme = SECURE ? 'https' : 'http';
    if (host !== SHOP && host !== ADMIN) return send(res, 421, 'Okänd adress', 'text/plain; charset=utf-8');
    const u = new URL(req.url, 'http://x'), path = decodeURIComponent(u.pathname), read = req.method === 'GET' || req.method === 'HEAD';
    if (host === SHOP && path === '/stripe/webhook' && req.method === 'POST') return send(res, await webhook((await body(req, 1e6)).toString(), req.headers['stripe-signature']), '');
    if (host === SHOP && path === '/avsluta' && req.method === 'POST' && leave(u.searchParams.get('t'))) return send(res, 303, '', undefined, { Location: '/avsluta?klart' }); // mail apps unsubscribe from outside; the link is signed
    // Changes are only accepted from pages on the same address.
    if (!read && req.headers.origin !== `${scheme}://${host}`) return send(res, 403, 'Nekad', 'text/plain; charset=utf-8');
    if (read && /^\/(img|font)\//.test(path) && await file(res, join(HERE, 'public'), path, 'public, max-age=3600', /^\/font/.test(path) ? { 'Access-Control-Allow-Origin': '*' } : {})) return;
    if (read && path.startsWith('/uploads/') && await file(res, join(DATA, 'uploads'), path.slice(8), 'public, max-age=31536000, immutable')) return;

    if (host === ADMIN) {
      if (path === '/api/upload' && req.method === 'POST') {
        if (!whoami(req)) return send(res, 401, '{"error":"Logga in igen"}', 'application/json');
        const b = await body(req, 8e6), k = kind(b); if (!k) return send(res, 400, '{"error":"Bilden måste vara JPG, PNG eller WebP"}', 'application/json');
        const name = randomBytes(12).toString('hex') + '.' + k; await writeFile(join(DATA, 'uploads', name), b); return send(res, 200, JSON.stringify({ url: '/uploads/' + name }), 'application/json');
      }
      if (read && path === '/sound.js' && await file(res, join(HERE, 'public'), path, 'no-cache')) return;
      if (path.startsWith('/api/')) {
        const data = read ? {} : JSON.parse((await body(req, 2e5)).toString() || '{}');
        const r = await api(req, path.slice(5), data, SECURE); return send(res, r.code || 200, JSON.stringify(r.body ?? {}), 'application/json', r.headers);
      }
      if (read && await file(res, join(HERE, 'admin'), path === '/' ? '/index.html' : path, 'no-cache')) return;
      return send(res, 404, 'Finns inte', 'text/plain; charset=utf-8');
    }
    if (['/style.css', '/motion.js', '/sound.js'].includes(path) && await file(res, join(HERE, 'public'), path, 'no-cache')) return;
    if (!read && req.method !== 'POST') return send(res, 405, '');
    if (read && path === '/forhandsvisa') return goodTicket('link', u.searchParams.get('t')) ? send(res, 303, '', undefined, { Location: '/', 'Set-Cookie': `pv=${ticket('preview', 288e5)}; HttpOnly; SameSite=Lax; Path=/; Max-Age=28800${SECURE ? '; Secure' : ''}` }) : send(res, 403, closed());
    const pv = goodTicket('preview', (req.headers.cookie || '').match(/(?:^|; )pv=([\w.-]+)/)?.[1]), after = ['/tack', '/kassa-avbruten', '/bekrafta', '/avsluta'].includes(path);
    if (!siteOpen() && !pv && !after) return send(res, 503, closed(), undefined, { 'Retry-After': '86400' });
    const okKod = v => /^[A-Za-z0-9-]{3,24}$/.test(v || '') ? v.toUpperCase() : '', fromLink = okKod(u.searchParams.get('kod')), kod = fromLink || okKod((req.headers.cookie || '').match(/(?:^|; )kod=([\w-]+)/)?.[1]);
    // Only this browser knows kop, so an unfinished order can be found again. Sent with the checkout page: a double click has it too.
    const till = path.startsWith('/kassa/'), kop = (req.headers.cookie || '').match(/(?:^|; )kop=([\w-]{32})(?![\w-])/)?.[1] || (till ? randomBytes(24).toString('base64url') : '');
    const r = read ? await shopGet(path, u.searchParams, kod, kop) : await shopPost(path, new URLSearchParams((await body(req, 2e4)).toString()), kop);
    const keep = okKod(r.kod) || fromLink, set = { 'Set-Cookie': [...(keep ? [`kod=${keep}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000${SECURE ? '; Secure' : ''}`] : []), ...(till ? [`kop=${kop}; HttpOnly; SameSite=Lax; Path=/; Max-Age=7200${SECURE ? '; Secure' : ''}`] : [])] };
    if (r.html) r.html = dress(path, r.html, okKod(r.kod) || kod);
    return r.to ? send(res, r.code, '', undefined, { Location: r.to, ...set }) : send(res, r.code, !siteOpen() && pv ? r.html.replace('<div class="page">', '<div class="pvb">Förhandsvisning. Butiken är inte öppen för kunder än.</div><div class="page">') : r.html, undefined, set);
  } catch (e) {
    const code = e.code === 413 ? 413 : e instanceof URIError || e instanceof SyntaxError ? 400 : 500; if (code === 500) console.error(e);
    if (!res.headersSent) send(res, code, JSON.stringify({ error: code === 413 ? 'Filen är för stor' : 'Något gick fel' }), 'application/json', { Connection: 'close' });
  }
}).listen(PORT, process.env.BIND || '127.0.0.1', () => console.log(`Butik: http://${SHOP}\nAdmin: http://${ADMIN}`));
