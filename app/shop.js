// The customer site: design templates filled from the database.
import { readFileSync, readdirSync } from 'node:fs';
import { randomBytes } from 'node:crypto';
import { connected, live, payPage, settle, abandon, byToken, StripeError, LOCAL, SHOP_URL, mine, resume } from './stripe.js';
import { quote, subscribe, pending, confirm, leaving, leave, waitFor, welcome, off, usable, questionMail } from './market.js';
import { worth, terms } from './email.js';
import { mailReady } from './mail.js';
import { cost, offer, fresh } from './sale.js';
import { all, get, run, tx, insert, sha } from './db.js';

const dir = import.meta.dirname + '/views/';
const V = Object.fromEntries(readdirSync(dir).filter(f => f.endsWith('.html')).map(f => [f.slice(0, -5), readFileSync(dir + f, 'utf8')]));
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const kr = n => String(n).replace(/\B(?=(\d{3})+$)/g, '&nbsp;') + '&nbsp;kr';
const DAYS = ['Måndag', 'Tisdag', 'Onsdag', 'Torsdag', 'Fredag', 'Lördag', 'Söndag'];
const J = p => ({ ...p, specs: JSON.parse(p.specs), images: JSON.parse(p.images) });
const products = (cat) => all('SELECT * FROM products WHERE published=1 AND category=? ORDER BY sort,id', cat).map(J);
const later = p => p.soon && p.stock <= 0;
const im = (src, alt, p) => !src ? '' : p && later(p) ? `<span class="slut"><img src="${esc(src)}" alt="${esc(alt)}"><span class="band">${esc(p.soon_text)}</span></span>` : `<img src="${esc(src)}" alt="${esc(alt)}">`;
const href = p => '/produkt/' + p.slug;
const canBuy = p => p.buy_online && p.price > 0;
// Sale price: the 30-day price struck through, the new one larger, on a dark wooden tag.
const tag = (c, big) => `<span class="rea${big ? ' big' : ''}"><small>30-dagarspris <s>${kr(c.was)}</s></small> <b><span class="vh">Nu </span>${kr(c.price)}</b></span>`;
const price = p => { const c = canBuy(p) && (p.stock > 0 ? offer(p) : { price: p.price }); return c ? c.was ? tag(c) : kr(c.price) : plain(p); };
const plain = p => esc(p.price_text || (p.price ? '' : 'På förfrågan')).replace(/(?<=[0-9]) (?=[0-9]|kr)/g, '&nbsp;') || kr(p.price); // a typed price never breaks inside a number
const setting = k => get('SELECT val FROM settings WHERE key=?', k)?.val ?? '';
const spec = rows => `<ul class="spec" style="margin:24px 0">${rows.filter(r => r[1]).map(([l, v]) => `<li><span>${esc(l)}</span><b class="b">${v}</b></li>`).join('')}</ul>`;
const ask = p => '/kontakt?produkt=' + p.id;

function button(p) {
  if (later(p)) return `<a class="btn o" href="${href(p)}#bevaka">Meddela mig</a>`;
  if (!canBuy(p)) return `<a class="btn o" href="${ask(p)}">Fråga om priset</a>`;
  return p.stock > 0 ? `<a class="btn" href="${href(p)}">Köp för ${kr(cost(p).price)}</a>` : '<span class="btn sold">Såld</span>';
}
const onSale = p => canBuy(p) && p.stock > 0 && offer(p).was ? offer(p) : null;
const card = p => `<div class="card buy"><a class="im" href="${href(p)}">${im(p.images[0], p.name, p)}${onSale(p) ? tag(onSale(p)) : ''}</a><h3 class="d"><a href="${href(p)}">${esc(p.name)}</a></h3><p>${esc(p.fit || p.wood)}</p><p class="mut sm">${esc(p.size)}${canBuy(p) ? '' : `<br>${price(p)}`}</p>${button(p)}</div>`;
const buyBtn = p => later(p) ? `<a class="btn o" href="${href(p)}#bevaka">Meddela mig</a>` : canBuy(p) ? (p.stock > 0 ? `<a class="btn" href="/kassa/${p.slug}">Köp för ${kr(cost(p).price)}</a>` : '<span class="btn sold">Såld</span>') : `<a class="btn o" href="${ask(p)}">Fråga oss</a>`;
const rows = p => [['Träslag', esc(p.wood)], ['Mått', esc(p.size)], ...p.specs.map(s => [s.l, esc(s.v)])];

function store(s) {
  const h = JSON.parse(s.hours);
  return `<div class="store"><h3 class="d">${esc(s.name)}</h3><p class="mut">${esc(s.address)}</p><ul class="hrs">${DAYS.map((d, i) => h[i] ? `<li><span>${d}</span><span class="b">${esc(h[i])}</span></li>` : '').join('')}</ul>${s.booking ? '<a class="u b" href="/kontakt">Boka tid →</a>' : `<a class="u b" href="https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(s.address)}">Hitta hit →</a>`}</div>`;
}
const stores = () => `<div class="g4 one">${all('SELECT * FROM stores ORDER BY id').map(store).join('')}</div>`;
// Goes above the ordinary hours while other hours apply.
const unusual = () => { const t = setting('special_title'); return t ? `<p class="msg"><b class="b">Avvikande tider:</b> ${esc(t)}. <a class="u" href="/butiker#avvikande">Se tiderna →</a></p>` : ''; };
// Where goods can be collected: "A, B eller C".
const towns = () => { const a = pickup().map(s => esc(s.name)); return [a.slice(0, -1).join(', '), ...a.slice(-1)].filter(Boolean).join(' eller ') || 'butik'; };
const footerShops = () => all('SELECT * FROM stores ORDER BY id').map(s => { const m = s.address.match(/, *([^,0-9]+)$/); return `<li>${esc(s.name)}${s.booking ? ', bokad tid' : m ? ', ' + esc(m[1]) : ''}</li>`; }).join('');
function week() {
  const S = all('SELECT * FROM stores ORDER BY id').map(s => ({ n: esc(s.name), h: JSON.parse(s.hours) }));
  return `<div class="week"><div class="ln h mut sm"><span>Dag</span>${S.map(s => `<span>${s.n}</span>`).join('')}</div>${DAYS.map((d, i) => `<div class="ln"><span class="b">${d}</span>${S.map(s => s.h[i] ? `<span><span class="phone lb">${s.n}</span><span>${esc(s.h[i])}</span></span>` : '<span class="mut no">Stängt</span>').join('')}${S.some(s => s.h[i]) ? '' : '<span class="phone mut">Stängt</span>'}</div>`).join('')}</div>`;
}
const lines = t => esc(t).replace(/\n/g, '<br>');
const text = t => esc(t).split(/\n\s*\n/).map(p => `<p>${p.replace(/\n/g, '<br>')}</p>`).join('');
const date = d => new Date(d + 'T12:00:00Z').toLocaleDateString('sv-SE', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });

const forSale = () => products('bordsplankor').filter(p => canBuy(p) && p.stock > 0).map(p => cost(p).price);
const SLOT = {
  NOTICE: () => { const n = setting('notice'); return n ? `<div class="note"><span>${esc(n)}</span><a class="u far" href="/butiker">Se öppettider →</a></div>` : ''; },
  STORES: () => unusual() + stores(), PICKUP: towns, SHOPS: footerShops, BASE: () => SHOP_URL, WEEK: week,
  FEATURED: () => { const P = products('bordsplankor'); const A = P.filter(p => canBuy(p) && p.stock > 0); return `<div class="g3 one">${(A.length ? A : P).slice(0, 3).map(card).join('') || '<p>Nya plankor är på väg in. Ring oss gärna.</p>'}</div>`; },
  HEROPRICE: () => { const m = Math.min(...forSale()); return m < Infinity ? `Från ${kr(m)}. Hämta i butik.` : 'Ring oss så hjälper vi dig'; },
  RANGE: () => { const A = forSale(), n = A.length; return n ? `${n} ${n === 1 ? 'planka' : 'plankor och trissor'} att köpa direkt, från ${kr(Math.min(...A))}.` : 'Ring oss, så berättar vi vad som är på väg in.'; },
  CHIPS: c => { const w = [...new Set(products('bordsplankor').map(p => p.wood).filter(Boolean))]; const on = c.q.get('tra') || ''; return `<div class="chips scroll" style="margin-bottom:36px"><a class="chip ${on ? '' : 'on'}" href="/bordsplankor">Alla</a>${w.map(x => `<a class="chip ${x === on ? 'on' : ''}" href="/bordsplankor?tra=${encodeURIComponent(x)}">${esc(x)}</a>`).join('')}</div>`; },
  PLANKS: c => { const on = c.q.get('tra'); return `<div class="g3">${products('bordsplankor').filter(p => !on || p.wood === on).map(card).join('')}<a class="cta" href="/kontakt"><h3 class="d">Hittar du inte rätt planka?</h3><p>Berätta vilka mått och träslag du söker.<br><span class="u b">Fråga oss →</span></p></a></div>`; },
  FURNITURE: () => { const P = products('mobler'); return P.length ? `<section class="pad"><div class="head"><h2 class="d">Möbler till salu</h2></div><div class="g2 one">${P.map(p => `<div id="${p.slug}"><div class="g2" style="gap:12px">${p.images.slice(0, 2).map(i => `<div style="aspect-ratio:4/5;overflow:hidden">${im(i, p.name, p)}</div>`).join('')}</div><h2 class="d" style="font-size:34px;margin:22px 0 8px">${esc(p.name)}</h2><p class="mut">${lines(p.descr)}</p>${spec([['Storlek', esc(p.size)], ...p.specs.map(s => [s.l, esc(s.v)]), ['Pris', price(p)]])}${buyBtn(p)}</div>`).join('')}</div></section>` : ''; },
  TOPS: () => products('bordsskivor').map((p, i) => `<section class="sec" id="${i ? p.slug : 'bordsskivor'}"><div class="row" style="align-items:center"><div class="c5" style="aspect-ratio:3/4;overflow:hidden">${im(p.images[0], p.name, p)}</div><div class="s7"><h2 class="d">${esc(p.name)}</h2><p class="lead" style="margin:20px 0 28px">${lines(p.descr)}</p>${spec([['Storlek', esc(p.size)], ...p.specs.map(s => [s.l, esc(s.v)]), ['Pris', price(p)]])}${buyBtn(p)}</div></div></section>`).join(''),
  SPECCHIPS: () => products('specialtra').map(p => `<a class="chip" href="#${p.slug}">${esc(p.name)}</a>`).join(''),
  SPECIAL: () => products('specialtra').map((p, i) => `<section class="pad" id="${p.slug}" style="padding-bottom:88px"><div class="row" style="align-items:center"><div class="${i % 2 ? 's7 flip' : 'c6'}" style="aspect-ratio:6/5;overflow:hidden">${im(p.images[0], p.name, p)}</div><div class="${i % 2 ? 'c5 first' : 's8'}"><h2 class="d">${esc(p.name)}</h2><p style="margin-top:16px">${lines(p.descr)}</p>${spec([['Storlek', esc(p.size)], ['Pris', price(p)], ...p.specs.map(s => [s.l, esc(s.v)])])}${buyBtn(p)}</div></div></section>`).join(''),
  PCHIPS: () => species().map(([t]) => `<a class="chip" style="background:var(--paper);border-color:var(--paper)" href="#${esc(t)}">${esc(t)}</a>`).join(''),
  PRICES: () => species().map(([t, R]) => `<div class="sp" id="${esc(t)}"><h3 class="d">${esc(t)}</h3><div class="rows">${R.map(r => `<div class="pl"><span>${esc(r.label)}</span><span>${esc(r.dim)}</span><span>${r.amount == null || r.unit === 'På förfrågan' ? 'På förfrågan' : kr(r.amount).replace(/kr$/, '') + esc(r.unit)}</span></div>`).join('')}</div></div>`).join(''),
  POSTS: () => all('SELECT * FROM posts WHERE published=1 ORDER BY date DESC,id DESC').map(p => { const I = JSON.parse(p.images); return `<article class="post"><div class="row"><div class="c4"><p class="mut">${date(p.date)}</p><h2 class="d" style="font-size:34px;margin-top:8px">${esc(p.title)}</h2></div><div class="s6">${text(p.body)}${I.length ? `<div class="g2" style="gap:12px;margin-top:24px">${I.map(i => `<div style="aspect-ratio:4/5;overflow:hidden">${im(i, p.title)}</div>`).join('')}</div>` : ''}</div></div></article>`; }).join(''),
  SPECIAL_HOURS: () => { const t = setting('special_title'); if (!t) return ''; const R = setting('special_rows').split('\n').filter(Boolean).map(l => { const i = l.search(/(?<!\d):|:(?!\d)/); return i < 0 ? [l, ''] : [l.slice(0, i), l.slice(i + 1).trim()]; }); return `<section class="pad" id="avvikande" style="padding-top:72px;padding-bottom:88px"><div class="sage row panel"><div class="c5"><h2 class="d">${esc(t)}</h2><p style="margin-top:16px;max-width:380px">${esc(setting('special_text'))}</p></div><div class="s7"><ul class="spec" style="--line:#141514">${R.map(r => `<li><span>${esc(r[0])}</span><b class="b">${esc(r[1])}</b></li>`).join('')}</ul></div></div></section>`; },
};
function species() { const m = new Map(); for (const r of all('SELECT * FROM prices ORDER BY id')) { if (!m.has(r.species)) m.set(r.species, []); m.get(r.species).push(r); } return [...m].sort((a, b) => a[0].localeCompare(b[0], 'sv')); }
const ICON = { leaf: 'M5 20C4 11 10 4 20 4c0 10-5 16-13 16M4 21 14 10M9 15.500V11M9 15.500h4.500', tree: 'M12 21v-5M12 3 7 9.500h2.500L5 16h14l-4.500-6.500H17z', table: 'M2.500 9h19l-2.500-3.500H5zM5 9v10.500M19 9v10.500M8 9v2.500h8V9', plank: 'M3.500 16.500 15 3.500l5.500 4L9 20.500zM8 15.500l6.500-7.500M11 17l3-3.500' };
export const icon = n => `<svg class="wi wi-${n}" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICON[n]}"/></svg>`;
const wood = h => h.replace(/<(a|button) ([^>]*class="btn[^>]*)>([\s\S]*?)<\/\1>/g, (_, t, a, c) => `<${t} ${a}>${icon(/Köp planka|Köp<span|Välj din/.test(c) ? 'plank' : /Köp|Betala/.test(c) ? 'table' : /Fråg|Meddela|Skicka|Ring|Mejla|Tillbaka/.test(c) ? 'leaf' : 'tree')}${c.replace(/ ?<span>→<\/span>/, '')}</${t}>`);
const render = (v, c = {}) => wood(V[v].replace(/\{\{([A-Z_]+)\}\}/g, (_, k) => c[k] ?? SLOT[k]?.(c) ?? ''));
const note = m => m ? `<p class="msg" id="svar" tabindex="-1" role="status">${esc(m)}</p>` : '';
// What a link to the product shows in a chat or on Facebook.
function share(p) {
  const c = !canBuy(p) ? plain(p) : p.stock > 0 ? kr(cost(p).price) : '', d = [c, esc(p.descr || p.size)].filter(Boolean).join('. ') || esc(p.name);
  return `<meta name="description" content="${d}"><meta property="og:title" content="${esc(p.name)}"><meta property="og:description" content="${d}"><meta property="og:image" content="${SHOP_URL}${esc(p.images[0] || '/img/hero.jpg')}">`;
}
const zoom = (src, n, html) => src ? `<a class="im zoom" href="${esc(src)}" aria-label="Förstora bild ${n}">${html}</a>` : '';

function productPage(p, waiting, own) {
  const back = { bordsplankor: 'Bordsplankor', mobler: 'Möbler', bordsskivor: 'Bordsskivor', specialtra: 'Specialträ' }[p.category], url = p.category === 'bordsskivor' ? 'mobler' : p.category;
  const box = later(p) && !(own && canBuy(p)) ? `<div id="bevaka"><p class="soon">Slut just nu</p><h2 class="d" style="font-size:30px">${esc(p.soon_text)}</h2>${p.price ? `<p class="mut" style="margin-top:4px">${price(p)}</p>` : ''}${!mailReady() && !LOCAL ? '<p style="margin-top:14px"><a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a> om du undrar när den finns igen.</p>' : waiting ? '<p class="msg" role="status" style="margin-top:18px">Tack! Vi mejlar dig när den finns igen.</p>' : `<p style="margin:14px 0 18px">Skriv din e-post, så får du ett mejl när den går att köpa.</p><form method="post" action="/bevaka"><input type="hidden" name="produkt" value="${p.id}"><input class="hp" name="webb" tabindex="-1" autocomplete="off" aria-hidden="true"><label class="fld"><span>E-post</span><input type="email" name="epost" required maxlength="200" autocomplete="email"></label><button class="btn xl" style="margin-top:14px">Meddela mig</button></form><p class="mut sm" style="margin-top:12px">Du får ett enda mejl. Sedan tar vi bort din adress.</p>`}</div>` : canBuy(p) ? `<p class="price">${onSale(p) ? tag(onSale(p), 1) : kr(p.stock > 0 ? cost(p).price : p.price)}</p><p class="mut" style="margin-bottom:20px">${esc(p.price_note)}</p>${p.stock > 0 ? `<a class="btn xl" href="/kassa/${p.slug}">Köp nu <span>→</span></a>` : own ? `<a class="btn xl" href="/kassa/${p.slug}">Fortsätt ditt köp <span>→</span></a>` : '<span class="btn xl sold">Såld</span>'}<ul class="ok"><li>Hämta i ${towns()}</li><li>14 dagars ångerrätt när du köper online</li><li>Osäker på måtten? <a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a></li></ul>`
    : `<p class="price">${price(p)}</p><p class="mut" style="margin-bottom:20px">${esc(p.price_note)}</p><a class="btn xl" href="${ask(p)}">Fråga oss <span>→</span></a>`;
  const more = products('bordsplankor').filter(x => x.id !== p.id && x.stock > 0).slice(0, 3);
  return `<div class="crumb"><a href="/sortiment">Sortiment</a>  /  <a href="/${url}">${back}</a>  /  ${esc(p.name)}</div><section class="pad" style="padding-top:28px"><div class="row"><div class="c7"><div style="aspect-ratio:4/5;overflow:hidden">${zoom(p.images[0], 1, im(p.images[0], p.name, p))}</div>${p.images.length > 1 ? `<div class="thumbs">${p.images.slice(1).map((i, n) => `<div>${zoom(i, n + 2, im(i, p.name))}</div>`).join('')}</div>` : ''}</div><div class="c5"><h1 class="d" style="font-size:clamp(44px,5.6cqw,72px)">${esc(p.name)}</h1><p style="margin:16px 0 28px">${lines(p.descr)}</p><div class="box">${box}</div>${spec(rows(p))}</div></div></section>${more.length ? `<section class="sec"><div class="head"><h2 class="d">Fler bordsplankor</h2><a class="u" href="/bordsplankor">Alla bordsplankor →</a></div><div class="g3 one">${more.map(card).join('')}</div></section>` : ''}`;
}
// On a product that can be bought, the button in the top bar buys that product.
const barBuys = (p, html) => canBuy(p) && !later(p) && p.stock > 0 ? html.replace(/<header[\s\S]*?<\/header>/, h => h.replaceAll('href="/bordsplankor"', `href="/kassa/${p.slug}"`).replace('Köp planka</a>', 'Köp nu</a>').replace('&nbsp;planka</span>', '&nbsp;nu</span>')) : html;
const pickup = () => all('SELECT * FROM stores WHERE booking=0 ORDER BY id');
function checkout(p, f = {}, err = '', own) {
  const c = quote(p, f.kod, f.epost, own), now = offer(p);
  const S = pickup(), pays = connected(), real = live(), told = 'kvar' in f ? 'Du har redan börjat betala. Tryck på Betala för att fortsätta, eller ändra dina uppgifter först.' : f.igen ? 'Du har redan köpt den här varan. Betalar du igen köper du en till.' : '', fel = 'namn' in f && !('kvar' in f) ? ' data-fel' : '', opt = (n, v, sub, on) => `<label class="opt"><input type="radio" name="${n}" value="${esc(v)}" required ${on ? 'checked' : ''}><i class="rd"></i><div><b class="b">${esc(v)}</b><p class="mut sm">${esc(sub)}</p></div></label>`;
  const fld = (l, n, t, ac, max) => `<label class="fld"><span>${l}</span><input type="${t}" name="${n}" value="${esc(f[n])}" required maxlength="${max}" autocomplete="${ac}"></label>`;
  const body = `<main class="kassa"><form class="l" method="post" action="/kassa/${p.slug}#fel"><h1 class="d">Kassa</h1>${real ? '' : `<p class="msg" style="margin:20px 0 0"><b class="b">Testläge.</b> Inga pengar dras. Inget beställs eller reserveras.</p>`}${told ? `<p class="msg" role="status" style="margin:12px 0 0">${told}</p>` : ''}${err ? `<p class="msg" id="fel" tabindex="-1" role="alert"${fel} style="margin:12px 0 0">${esc(err)}</p>` : ''}<button class="hp" tabindex="-1" aria-hidden="true">Betala</button><input type="hidden" name="pris" value="${c.total}"><input type="hidden" name="visatfel" value="${c.err ? esc(c.code) : ''}"><input type="hidden" name="test" value="${real ? 0 : 1}">${f.igen ? '<input type="hidden" name="igen" value="1">' : ''}<h2 class="d">1. Var vill du hämta?</h2><div class="opts">${S.map((s, i) => opt('butik', s.name, s.address, f.butik ? f.butik === s.name : !i)).join('')}</div><h2 class="d">2. Dina uppgifter</h2><div class="g2 one" style="gap:20px">${fld('Namn', 'namn', 'text', 'name', 100)}${fld('Telefon', 'telefon', 'tel', 'tel', 30)}</div><div class="g2 one" style="gap:20px;margin-top:20px">${fld('E-post', 'epost', 'email', 'email', 200)}${fld('Ort', 'ort', 'text', 'address-level2', 60)}</div><h2 class="d" id="rabatt">3. Rabattkod</h2><div class="kod${c.off ? ' ja' : ''}"><label class="fld"><span>Har du en kod? Skriv den här</span><input name="kod" value="${esc(c.code)}" maxlength="30" autocomplete="off" autocapitalize="characters" spellcheck="false"></label><button class="btn o" name="anvand" value="1" formnovalidate formaction="/kassa/${p.slug}#rabatt">Använd</button>${c.err ? `<p class="kfel" role="alert"${fel}>${esc(c.err)}</p>` : c.off ? `<p class="kja" role="status">Koden är inlagd. Du sparar ${kr(c.off)}.</p>` : ''}</div><h2 class="d">4. Betalning</h2><p>${pays ? 'Du betalar tryggt hos Stripe i nästa steg.' : 'I testläget hoppar vi över betalningen.'}</p><button class="btn xl">Betala ${kr(c.total)}</button><p class="mut sm" style="margin-top:16px">Du har 14 dagars ångerrätt från dagen du hämtar varan. Ångra köpet med länken <b class="b">Ångra avtalet här</b> längst ned på butikens sidor. Lämnar du varan i butiken kostar det inget. Skickar du den betalar du frakten själv. <a class="u" href="/kopvillkor">Alla villkor och ångerblankett</a>${real ? ' Vi hör av oss när allt är klart att hämta.' : ''}</p></form><aside class="r"><div class="it"><div class="im">${im(p.images[0], p.name, p)}</div><div><h3 class="d">${esc(p.name)}</h3><p class="sm" style="margin-top:6px">${esc(p.size)}</p></div></div><ul class="spec" style="--line:#141514">${now.was ? `<li><span>30-dagarspris</span><b class="b"><s>${kr(now.was)}</s></b></li>` : ''}<li><span>${now.was ? 'Reapris' : 'Pris'}</span><b class="b">${kr(now.price)}</b></li><li><span>Hämta i butik</span><b class="b">0 kr</b></li>${c.off ? `<li><span>Rabatt ${esc(c.code)}</span><b class="b">−${kr(c.off)}</b></li>` : ''}<li class="tot"><span>Att betala inkl. moms</span><b class="b">${kr(c.total)}</b></li></ul><p class="sm" style="margin-top:20px">Frågor? <a class="u nb" href="tel:0707818046">070-781 80 46</a></p></aside></main>`;
  return render('kassa', { BACK: `<a class="u" href="${href(p)}">Tillbaka</a>`, BODY: body });
}
const simple = (t, h, p, code = 200) => ({ code, html: render('tom', { TITLE: t, BODY: `<div class="title"><h1 class="d">${h}</h1><div class="row"><div class="c7">${p}</div></div></div>` }) });
const find = slug => { const p = get('SELECT * FROM products WHERE slug=? AND published=1', slug); return p && J(p); };
const ref = () => 'NS-' + randomBytes(4).toString('hex').toUpperCase();
const mail = s => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(s);

// 'SE-118 20  STOCKHOLM', 'Stockholm, 118 20' and 'stockholm.' are the same town in the statistics. Empty if there is no letter in it.
const town = v => { const s = v.normalize('NFC').replace(/\s+/g, ' ').trim().replace(/^(SE?[ -]?)?\d{3} ?\d{2}(?!\d)|[ ,]+(SE?[ -]?)?\d{3} ?\d{2}$/gi, '').replace(/^[ .,;:-]+|[ .,;:-]+$/g, '').toLowerCase(); return /\p{L}/u.test(s) ? s.replace(/(^|[ -])(\p{L})/gu, (_, a, b) => a + b.toUpperCase()) : ''; };
const place = n => { const s = all('SELECT * FROM stores ORDER BY id').find(s => s.name === n); return s ? unusual() + store(s) : ''; };
const thanks = o => o.test ? simple('Testköp', 'Testköpet är klart', `<p class="lead">Det här var ett test. Inga pengar har dragits, och ${esc(o.product_name)} är inte reserverad.</p><p style="margin-top:20px">Ordernummer: <b class="b">${o.ref}</b></p><p style="margin-top:20px">Vill du köpa på riktigt? <a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a></p>`) : simple('Tack', 'Tack för din beställning', `<p class="lead">${esc(o.product_name)} är reserverad åt dig. Hämtas i ${esc(o.store)}.</p>${o.status === 'Ny' ? '<p style="margin-top:20px"><b class="b">Vänta tills vi hör av oss innan du åker.</b></p>' : ''}<p style="margin-top:20px">Ordernummer: <b class="b">${o.ref}</b></p>${o.amount ? `<p>Betalt: <b class="b">${kr(o.amount)}</b></p>` : ''}<p style="margin:20px 0 40px">Frågor? <a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a></p>${place(o.store)}`);
const ownPage = o => `/tack?o=${o.ref}&t=${o.token}`, bought = o => !!(o && o.paid && !o.test);
export const closed = () => V.kassa.replace('{{BACK}}', '').replace('<title>Kassa', '<title>Stängt just nu').replace('{{BODY}}', () => `<main><section class="h2o"><div class="tx"><h1 class="d">Webbshoppen är stängd just nu</h1><p class="lead">Vi öppnar igen snart. Under tiden är du varmt välkommen till våra butiker.</p><a class="btn xl" href="tel:0707818046">${icon('leaf')}Ring oss</a><p class="mut">070-781 80 46</p></div><div class="ph"><img src="/img/hero.jpg" alt="Runt matbord i massivt trä"></div></section>${SLOT.SPECIAL_HOURS().replace('padding-bottom:88px', 'padding-bottom:0')}<section class="sec" style="padding-bottom:var(--sec)"><div class="head"><h2 class="d">Besök oss</h2></div>${stores().replace(/<a class="u b" href="\/kontakt">.*?<\/a>/, '<a class="u b" href="tel:0707818046">Ring och boka →</a>')}</section></main>`);
const told = () => mailReady() || LOCAL ? ['Kolla din e-post', 'Bekräfta din adress där, så visar vi koden direkt.'] : ['Utskicken är inte igång än', 'Butiken är i testläge, så inget mejl skickas. Välkommen tillbaka när vi har öppnat på riktigt.']; // without a mailbox nobody is told to look for a mail
const signup = (id, w) => `<form method="post" action="/nyhetsbrev" class="sign"><input class="hp" name="webb" tabindex="-1" autocomplete="off" aria-hidden="true"><label class="fld"><span>E-post</span><input type="email" name="epost" required maxlength="200" autocomplete="email"></label><button class="btn">${w ? `Skicka min kod` : 'Anmäl mig'}</button><p class="mut sm">Du får erbjudanden och nyheter från oss via e-post. Avsluta när du vill.</p></form>`;
const codeBox = d => `<div class="biljett"><span>Din rabattkod</span><b>${esc(d.code)}</b><span>${esc(worth(d))}</span><span class="mut sm">${esc(terms(d))}</span></div>`;
// Adds the discount strip, sign-up popup and footer link to a finished page.
export function dress(path, html, kod) {
  if (path.startsWith('/kassa')) return html;
  let n = 0; html = html.replace(/<main[\s\S]*<\/main>/, m => m.replace(/<img /g, i => n++ < 2 ? i : '<img loading="lazy" decoding="async" ')); // only the pictures at the top are fetched at once
  html = html.replace(/(<footer[\s\S]*?href="\/om-oss">[^<]*<\/a><\/li>)/, '$1<li><a href="/nyhetsbrev">Nyhetsbrev</a></li>');
  const c = kod && quote({ price: 1e6 }, kod); if (c?.off) html = html.replace('<div class="page">', () => `<div class="page"><div class="kodrad">Din rabattkod <b>${esc(c.code)}</b> ger ${off(c.d)}. Den dras av i kassan.</div>`);
  const w = welcome(); if (w && !c?.off && /^\/($|bordsplankor|mobler|specialtra|sortiment|prislista|produkt\/)/.test(path)) html = html.replace('</body>', () => `<aside class="pop" hidden aria-label="Välkomsterbjudande"><button class="stang" type="button" aria-label="Stäng">×</button><div class="pv"><h2 class="d">${off(w)} på ditt första köp</h2><p>Anmäl dig till vårt nyhetsbrev, så får du en rabattkod via e-post.</p>${wood(signup('p', w))}</div><div class="pt" hidden role="status"><h2 class="d">${told()[0]}</h2><p>${told()[1]}</p></div></aside></body>`);
  return html;
}
// The addresses of the shop's former site, by the page that has taken their place.
const OLD = Object.fromEntries(Object.entries({
  '/butiker': 'oppetider',
  '/aktuellt': 'nyheter',
  '/mobler': 'mobler-till-salu',
  '/specialtra': 'specialtra-2 category/produkter/specialtra',
  '/prislista': 'bestallningssortiment category/produkter/bestallningsvaror',
  '/specialtra#gitarr': 'gitarramnen gitarrvirke category/produkter/gitarramnen',
  '/specialtra#kniv': 'knivamnen',
  '/mobler#bordsskivor': 'bordskiva-amerikansk-valnot category/produkter/bordsskivor',
  '/bordsplankor': 'breda-ekplankor alm-slab alm-slab-2 bookmatch-amerikansk-valnot bookmatch-bergsask bookmatch-bergsask-2 soffbord-planka-bergsask soffbord-planka-bergsask-2 category/produkter/bordsplankor',
  '/prislista#Alm': 'bergsalm-okantad',
  '/prislista#Ek': 'amerikansk-ek amerikansk-ek-2 ek-okantad-ab-kvalitet',
  '/prislista#K%C3%B6rsb%C3%A4r': 'amerikansk-black-cherry amerikansk-black-cherry-extra-prime',
  '/prislista#L%C3%B6nn': 'lonn-okantad',
  '/prislista#Mahogny': 'sapeli-kantad-okantad',
  '/prislista#Mappa%20Burl': 'mappa-burl',
  '/prislista#Saman': 'saman-monkey-pod-okantad',
  '/prislista#Valn%C3%B6t': 'amerikansk-valnot-okantad-extra-breda amerikansk-valnot-extra-prime-boules amerikansk-valnot-kantad-fas-f1',
  '/prislista#Wenge': 'wenge-kantad',
  '/prislista#Zebrano': 'zebrano-kantad',
  '/sortiment': 'category/produkter/lagersortiment',
}).flatMap(([to, old]) => old.split(' ').map(o => ['/' + o, to])));
// The new address of an old one, or of one that ends with a slash. Only plain paths, so nobody is sent to another site.
function moved(path) {
  const p = path.replace(/\/$/, ''); if (!/^(\/[a-z0-9_-]+)+$/.test(p)) return null;
  return OLD[p] || (p.startsWith('/tag/') ? '/prislista' : p !== path ? p : null);
}
export async function shopGet(path, q, kod, kop) {
  const to = moved(path); if (to) return { code: 301, to };
  fresh();
  if (path === '/nyhetsbrev' && q.has('tack') && !mailReady() && !LOCAL) return simple('Nyhetsbrev', told()[0], `<p class="lead">${told()[1]}</p>`);
  if (path === '/nyhetsbrev') { const w = welcome(); return simple('Nyhetsbrev', q.has('tack') ? 'Kolla din e-post' : w ? `${off(w)} på ditt första köp` : 'Nyhetsbrev', q.has('tack') ? '<p class="lead">Klicka på knappen i mejlet för att bekräfta din adress.</p><p style="margin-top:16px">Är du redan med får du inget nytt mejl.</p>' : `<p class="lead" style="margin-bottom:28px">${w ? 'Anmäl dig, så får du en rabattkod via e-post.' : 'Få veta när nya plankor kommer in.'}</p>${signup('s', w)}`); }
  if (path === '/bekrafta') { const s = pending(q.get('t')); return s ? simple('Bekräfta', 'Ett klick kvar', `<p class="lead">Bekräfta att du vill få nyheter och erbjudanden till ${esc(s.email)}.</p><form method="post" action="/bekrafta" style="margin-top:28px"><input type="hidden" name="t" value="${esc(q.get('t'))}"><button class="btn xl">${(s.discount_id ? usable(get('SELECT * FROM discounts WHERE id=?', s.discount_id)) : welcome()) ? 'Visa min kod' : 'Bekräfta'}</button></form>`) : simple('Bekräfta', 'Länken fungerar inte', '<p class="lead">Anmäl dig igen, så skickar vi en ny.</p><a class="btn" style="margin-top:28px" href="/nyhetsbrev">Anmäl mig</a>', 404); }
  if (path === '/avsluta' && q.has('test')) return simple('Avsluta', 'Det här är ett testmejl', '<p class="lead">I kundernas mejl avslutar länken prenumerationen.</p>');
  if (path === '/avsluta') { const s = leaving(q.get('t')); return q.has('klart') ? simple('Avslutat', 'Du är avanmäld', '<p class="lead">Du får inga fler utskick från oss.</p>') : s ? simple('Avsluta', 'Vill du sluta få våra mejl?', `<p class="lead">Vi tar bort ${esc(s.email)} från utskicken.</p><form method="post" action="/avsluta?t=${encodeURIComponent(q.get('t'))}" style="margin-top:28px"><button class="btn">Avsluta prenumerationen</button></form>`) : simple('Avsluta', 'Länken fungerar inte', '<p class="lead">Använd länken längst ner i det senaste mejlet, eller ring oss.</p>', 404); }
  if (path === '/tack' || path === '/kassa-avbruten') {
    let o = byToken(q.get('o'), q.get('t')); if (!o) return shopGet('/404', q);
    if (o.pay === 'Test') return thanks(o);
    try { o = path === '/tack' ? await settle(o) : await abandon(o); } catch (e) { console.error('Betalningskontroll:', e.message); }
    if (o.paid && o.status === 'Avbruten') return simple('Avbruten', 'Beställningen är avbruten', `<p class="lead">Ordernummer: <b class="b">${o.ref}</b></p><p style="margin-top:20px">Har du frågor? <a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a></p>`); // cancelled by the shop, which also pays the money back by hand
    if (o.paid) return thanks(o);
    if (o.status !== 'Avbruten') return simple('Väntar', 'Vi väntar på betalningen', '<p class="lead">Det brukar ta några sekunder. Ladda om sidan om en stund.</p><p style="margin-top:20px">Betala inte en gång till.</p>');
    const p = get('SELECT * FROM products WHERE id=? AND published=1', o.product_id), back = p && canBuy(p) && p.stock > 0 ? [href(p), 'Tillbaka till varan'] : ['/bordsplankor', 'Se bordsplankor'];
    return simple('Avbrutet', 'Köpet avbröts', `<p class="lead">Inga pengar har dragits.</p><a class="btn" style="margin-top:28px" href="${back[0]}">${back[1]}</a>`);
  }
  const m = path.match(/^\/(produkt|kassa)\/([a-z0-9-]+)$/);
  if (m) {
    const p = find(m[2]), my = p && mine(kop, p.id), open = my?.status === 'Väntar på betalning' ? my : null;
    if (p && m[1] === 'produkt') return { code: 200, html: barBuys(p, render('tom', { TITLE: esc(p.name), META: share(p), BODY: productPage(p, q.has('bevakar'), open) })) };
    if (p && canBuy(p) && open) return { code: 200, html: checkout(p, { namn: open.name, telefon: open.phone, epost: open.email, ort: open.city, butik: open.store, kod: open.discount_code || kod, kvar: 1 }, '', open) }; // back from the payment page: their own details, and no "sold"
    if (p && canBuy(p) && bought(my) && p.stock <= 0) return { code: 303, to: ownPage(my) };
    if (p && canBuy(p)) return p.stock > 0 ? { code: 200, html: checkout(p, { kod, igen: bought(my) }) } : { code: 303, to: href(p) };
  }
  const v = path === '/' ? 'index' : path.slice(1);
  if (path === '/kontakt') { const p = J(get('SELECT * FROM products WHERE id=? AND published=1', Number(q.get('produkt')) || 0) || { specs: '[]', images: '[]' }); return { code: 200, html: render('kontakt', { FORMMSG: note(q.has('skickat') ? 'Tack! Ditt meddelande är skickat, vi svarar så snart vi kan.' : ''), ASKID: p.id || '', ASKTEXT: p.id ? esc(`Hej! Jag är intresserad av ${p.name}.`) : '' }) }; }
  if (Object.hasOwn(V, v) && !['tom', 'kassa'].includes(v)) return { code: 200, html: render(v, { q }) };
  return simple('Sidan finns inte', 'Sidan finns inte', '<p class="lead">Den kan ha flyttats eller tagits bort.</p><a class="btn" style="margin-top:28px" href="/bordsplankor">Se bordsplankor</a>', 404);
}
export async function shopPost(path, b, kop) {
  fresh();
  const t = (k, n) => String(b.get(k) ?? '').trim().slice(0, n);
  const f = { namn: t('namn', 100), telefon: t('telefon', 30), epost: t('epost', 200), ort: t('ort', 60), butik: t('butik', 60), kod: t('kod', 30) };
  if (path === '/fraga') {
    const msg = t('meddelande', 3000);
    if (b.get('webb')) return { code: 303, to: '/kontakt?skickat' };
    if (!f.namn || !mail(f.epost) || !msg) return { code: 400, html: render('kontakt', { FORMMSG: '<p class="msg" id="svar" tabindex="-1" role="alert" data-fel>Fyll i namn, en giltig e-postadress och ett meddelande.</p>', ASKID: esc(b.get('produkt')), ASKNAME: esc(f.namn), ASKMAIL: esc(f.epost), ASKTEXT: esc(msg) }) }; // with all that the customer wrote
    const p = get('SELECT id,name FROM products WHERE id=?', Number(b.get('produkt')) || 0);
    const id = insert('orders', { ref: ref(), kind: 'question', created: new Date().toISOString(), product_id: p?.id ?? null, product_name: p?.name ?? '', name: f.namn, email: f.epost, message: msg, status: 'Ny' });
    questionMail({ id, product_name: p?.name });
    return { code: 303, to: '/kontakt?skickat' };
  }
  if (path === '/nyhetsbrev') return b.get('webb') || subscribe(f.epost) ? { code: 303, to: '/nyhetsbrev?tack' } : simple('Nyhetsbrev', 'Adressen ser inte rätt ut', '<p class="lead">Kontrollera e-postadressen och försök igen.</p><a class="btn" style="margin-top:28px" href="/nyhetsbrev">Försök igen</a>', 400);
  if (path === '/bekrafta') { const r = confirm(b.get('t')); if (!r) return shopGet('/bekrafta', new URLSearchParams()); return { ...simple('Välkommen', 'Välkommen hem till oss', r.d ? `${codeBox(r.d)}<p style="margin:20px 0 28px">Koden läggs in åt dig i kassan. Vi har också mejlat den till dig.</p><a class="btn xl" href="/bordsplankor?kod=${esc(r.d.code)}">Välj din planka</a>` : '<p class="lead">Nu är du anmäld.</p><a class="btn" style="margin-top:28px" href="/bordsplankor">Se bordsplankor</a>'), kod: r.d?.code }; }
  if (path === '/avsluta') return leave(b.get('t')) ? { code: 303, to: '/avsluta?klart' } : shopGet('/avsluta', new URLSearchParams());
  if (path === '/bevaka') { const p = get('SELECT slug FROM products WHERE id=? AND published=1', Number(b.get('produkt')) || 0); if (!p) return shopGet('/404', b); return b.get('webb') || waitFor(b.get('produkt'), f.epost) ? { code: 303, to: `/produkt/${p.slug}?bevakar#bevaka` } : { code: 303, to: `/produkt/${p.slug}#bevaka` }; }
  const m = path.match(/^\/kassa\/([a-z0-9-]+)$/), p = m && find(m[1]);
  if (!p || !canBuy(p)) return shopGet('/404', b);
  const my = mine(kop, p.id); let open = my?.status === 'Väntar på betalning' ? my : null; f.igen = b.get('igen') === '1';
  const own = async keep => { // the customer's own unfinished order. Nothing: it is over now, and the plank is free again
    let o, url; try { [o, url] = await resume(my, keep); } catch (e) { console.error('Betalningskontroll:', e.message); return { code: 502, html: checkout(p, f, 'Du har redan ett köp av den här varan som väntar på betalning. Försök igen om en stund eller ring oss.', open) }; } // never a second order while the first may still be paid
    if (o && o.status !== 'Avbruten') return { code: 303, to: url || ownPage(o) };
  };
  if (b.get('anvand')) return { code: 200, html: checkout(p, f, '', open), kod: f.kod };
  if (!f.namn || !f.telefon || !f.ort || !mail(f.epost) || !pickup().some(s => s.name === f.butik)) return { code: 400, html: checkout(p, f, 'Kontrollera att alla uppgifter är rätt ifyllda.', open) };
  if (!town(f.ort)) return { code: 400, html: checkout(p, f, 'Skriv namnet på din ort, inte bara postnumret.', open) };
  if (my) {
    const K = f.kod.toUpperCase(), sent = b.get('visatfel') === K ? '' : K, same = [['name', f.namn], ['phone', f.telefon], ['city', town(f.ort)], ['email', f.epost], ['store', f.butik], ['discount_code', sent], ['amount', Number(b.get('pris'))]].every(([k, v]) => my[k] === v); // a refused code is left out, see below
    if (open && same) { const r = await own(true); if (r) return r; open = null; }
    if (bought(my) && !f.igen || my.pay === 'Test' && same && my.expires - Math.floor(Date.now() / 1000) > 1800) return { code: 303, to: ownPage(my) }; // a form from before the payment, or a double click on a test order, does not order once more
  }
  let c = quote(p, f.kod, f.epost, open); if (c.err && b.get('visatfel') === c.code) { f.kod = ''; c = quote(p); } // the error was shown and the customer chose full price
  if (c.err) return { code: 400, html: checkout(p, f, c.err, open) };
  if (Number(b.get('pris')) !== c.total && c.off) return { code: 409, html: checkout(p, f, 'Beloppet har ändrats. Kontrollera det nya beloppet och betala igen.', open) };
  if (Number(b.get('pris')) !== c.total) return { code: 409, html: checkout(p, f, 'Priset har ändrats sedan du öppnade sidan. Kontrollera det nya priset och försök igen.', open) };
  const test = live() ? 0 : 1, pay = connected(); // test orders never touch the real stock
  if (b.get('test') === '1' && !test) return { code: 409, html: checkout(p, f, 'Butiken tar nu emot riktiga betalningar. Kontrollera beloppet och betala igen.', open) }; // the page said that no money is taken, but Stripe has been connected since
  const o = { ref: ref(), kind: 'order', created: new Date().toISOString(), product_id: p.id, product_name: p.name, wood: p.wood, category: p.category, amount: c.total, rea: cost(p).off, discount: c.off, discount_code: c.off ? c.code : '', discount_id: c.d?.id ?? null, store: f.butik, pay: pay ? 'Stripe' : 'Test', name: f.namn, phone: f.telefon, city: town(f.ort), email: f.epost, status: pay ? 'Väntar på betalning' : 'Ny', test, token: randomBytes(18).toString('hex'), expires: Math.floor(Date.now() / 1000) + 1860, browser: kop ? sha(kop) : '' };
  if (open) { const r = await own(false); if (r) return r; open = null; } // with other details, so the old payment page is closed first
  const id = tx(() => {
    if (mine(kop, p.id)?.status === 'Väntar på betalning') return -2; // a double click: the first one was saved a moment ago
    if (quote(p, f.kod, f.epost).total !== c.total) return -1; // price and stock are re-checked in the same step, so one plank can't be sold twice
    if (test ? !get('SELECT 1 FROM products WHERE id=? AND stock>0 AND price=? AND published=1', p.id, p.price) : !run('UPDATE products SET stock=stock-1,version=version+1 WHERE id=? AND stock>0 AND price=? AND published=1', p.id, p.price).changes) return 0;
    if (!test && c.d) run('UPDATE discounts SET used=used+1 WHERE id=?', c.d.id);
    return insert('orders', o);
  });
  if (id === -2) return shopPost(path, b, kop);
  if (id < 0) return { code: 409, html: checkout(p, f, c.off ? 'Rabattkoden tog precis slut. Kontrollera beloppet innan du betalar.' : 'Priset har ändrats. Kontrollera beloppet innan du betalar.', open) };
  if (!id) return simple('Såld', 'Någon hann före', '<p class="lead">Produkten är såld eller håller på att köpas av någon annan. Du har inte betalat något.</p><a class="btn" style="margin-top:28px" href="/bordsplankor">Se fler plankor</a>', 409);
  if (!pay) return { code: 303, to: ownPage(o) }; // a page of its own, so a reload does not order again
  const row = get('SELECT * FROM orders WHERE id=?', id);
  try { return { code: 303, to: (await payPage(row)).url }; }
  catch (e) { if (!(e instanceof StripeError)) throw e; console.error('Betalning:', e.message); open = await settle(row).catch(() => row); if (open?.status !== 'Väntar på betalning') open = null; return { code: 502, html: checkout(p, f, 'Betalningen kunde inte startas. Inga pengar har dragits. Försök igen eller ring oss.', open) }; }
}
