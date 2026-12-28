addEventListener('dragstart', e => { if (e.target.closest?.('a,img')) e.preventDefault(); }); // dragging a link or picture would change the pointer
// Where the page is. Measured when something changes size, never while scrolling, and told once per frame.
const page = (() => {
  const hd = document.querySelector('.hd'), mark = document.createElement('div'), f = []; hd?.before(mark); let top = 0, max = 0, on = false;
  const p = { stick: 0, max: () => max, y: () => Math.max(Math.min(0, scrollY), Math.min(max, scrollY)), at: () => top - scrollY, on: fn => f.push(fn) };
  const tell = () => { on = false; f.forEach(fn => fn()); }, ask = () => { if (!on) { on = true; requestAnimationFrame(tell); } };
  const size = () => { top = mark.getBoundingClientRect().top + scrollY; max = document.documentElement.scrollHeight - innerHeight; p.stick = hd ? parseFloat(getComputedStyle(hd).top) || 0 : 0; };
  size(); addEventListener('scroll', ask, { passive: true }); addEventListener('resize', () => { size(); ask(); });
  if (window.ResizeObserver) new ResizeObserver(() => { size(); ask(); }).observe(document.body);
  return p;
})();
// Gentle scrolling: rings that grow like a tree as you read, and content that settles into place.
(() => {
  const still = matchMedia('(prefers-reduced-motion:reduce)').matches, root = document.documentElement;
  const R = [[4, 2.4], [8.500, 6.2], [13.500, 10.700], [18.500, 15.8], [23.500, 20.8]].map(p => p[0]), wob = r => { let d = ''; for (let i = 0; i <= 20; i++) { const a = i / 20 * 2 * Math.PI - Math.PI / 2, q = r + (i % 20 ? Math.sin(i * 2.3 + r) * r * .035 : 0); d += (i ? 'L' : 'M') + (29 + Math.cos(a) * q).toFixed(2) + ' ' + (29 + Math.sin(a) * q).toFixed(2); } return d; };
  const b = document.createElement('a'); b.href = '#top'; b.className = 'rings'; b.setAttribute('aria-label', 'Till toppen');
  b.innerHTML = '<svg viewBox="0 0 58 58" aria-hidden="true">' + R.map(r => `<path class="bg" d="${wob(r)}"/>`).join('') + R.map(r => `<path class="fg" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1" d="${wob(r)}"/>`).join('') + '</svg>';
  document.body.append(b); const fg = [...b.querySelectorAll('.fg')], was = [];
  const draw = () => { const max = page.max(), p = max > 0 ? Math.min(1, scrollY / max) : 0; b.classList.toggle('on', scrollY > innerHeight * .5 && max > innerHeight); fg.forEach((f, i) => { const v = Math.max(0, Math.min(1, p * R.length - i)); if (v === was[i]) return; was[i] = v; f.style.strokeDashoffset = 1 - v; f.style.opacity = v ? 1 : 0; }); };
  page.on(draw); draw();
  if (still || !('IntersectionObserver' in window)) return;
  const el = [...document.querySelectorAll('main .head,main .card,main .store,main .pair,main .home figure,main .post,main .sp,main .fin .tx,.twig')].filter(e => e.getBoundingClientRect().top > innerHeight * .92); // what is already visible never moves
  root.classList.add('js');
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); } }), { rootMargin: '0px 0px -7% 0px' });
  el.forEach(e => { e.style.setProperty('--d', (e.parentElement ? [...e.parentElement.children].indexOf(e) % 4 : 0) * 40 + 'ms'); if (!e.matches('.twig')) e.classList.add('rv'); io.observe(e); });
  document.querySelectorAll('.twig').forEach(e => { if (!el.includes(e)) e.classList.add('in'); });
})();
// A second press on "Betala" while the first one is on its way does nothing. Coming back makes the button work again.
(() => {
  const f = document.querySelector('.kassa form'); if (!f) return; const b = f.querySelector('.btn.xl'), again = () => { delete f.dataset.sent; b.removeAttribute('aria-busy'); };
  f.addEventListener('submit', e => { if (f.dataset.sent) return e.preventDefault(); f.dataset.sent = '1'; b.setAttribute('aria-busy', 'true'); setTimeout(again, 20000); }); // not disabled: a pressed button that is disabled is left out of the form
  addEventListener('pageshow', again);
})();
// The welcome offer: appears once the visitor has looked around, and stays away for 30 days when closed.
(() => {
  const p = document.querySelector('.pop'); if (!p) return;
  const K = 'erbjudande'; let until = 0; try { until = Number(localStorage.getItem(K)) || 0; } catch {}
  if (Date.now() < until) return;
  const rest = days => { try { localStorage.setItem(K, Date.now() + days * 864e5); } catch {} };
  let shown = false; const show = () => { if (shown) return; shown = true; p.hidden = false; requestAnimationFrame(() => requestAnimationFrame(() => p.classList.add('in'))); };
  const hide = () => { p.classList.remove('in'); setTimeout(() => p.hidden = true, 500); };
  setTimeout(show, 15000); page.on(() => { if (scrollY > page.max() * .4) show(); });
  p.querySelector('.stang').onclick = () => { rest(30); hide(); }; addEventListener('keydown', e => { if (e.key === 'Escape' && shown && !p.hidden) { rest(30); hide(); } });
  const f = p.querySelector('form'); f.onsubmit = async e => { e.preventDefault(); const b = f.querySelector('.btn'); b.disabled = true; b.setAttribute('aria-busy', 'true'); try { const r = await fetch('/nyhetsbrev', { method: 'POST', body: new URLSearchParams(new FormData(f)) }); if (!r.ok) throw 0; rest(3650); p.querySelector('.pv').hidden = true; p.querySelector('.pt').hidden = false; } catch { f.submit(); } b.disabled = false; b.removeAttribute('aria-busy'); };
})();
// Product photos open whole, over the page. Without this the links still lead to the pictures.
(() => {
  const a = [...document.querySelectorAll('a.zoom')]; if (!a.length || !window.HTMLDialogElement) return;
  const d = document.createElement('dialog'); d.className = 'bild'; d.setAttribute('aria-label', 'Bilder');
  d.innerHTML = '<img alt=""><button type="button" class="stang" aria-label="Stäng">×</button>' + (a.length > 1 ? '<button type="button" class="bak" aria-label="Förra bilden">←</button><button type="button" class="fram" aria-label="Nästa bild">→</button>' : '');
  document.body.append(d); const im = d.querySelector('img'); let i = 0;
  const show = n => { i = (n + a.length) % a.length; im.src = a[i].href; im.alt = a[i].querySelector('img').alt; };
  a.forEach((e, n) => e.addEventListener('click', ev => { if (ev.metaKey || ev.ctrlKey || ev.shiftKey) return; ev.preventDefault(); show(n); d.showModal(); }));
  d.addEventListener('click', e => { const b = e.target.closest('.bak,.fram'); if (b) show(i + (b.className === 'fram' ? 1 : -1)); else d.close(); });
  d.addEventListener('keydown', e => { e.stopPropagation(); if (e.key === 'ArrowLeft') show(i - 1); if (e.key === 'ArrowRight') show(i + 1); }); // Escape closes the picture and leaves the offer below alone
})();
// The top bar slims down once it starts following along. "Stäng" on the menu page returns to where the visitor was.
(() => {
  const hd = document.querySelector('.hd'); if (!hd) return;
  const set = () => hd.classList.toggle('fast', page.at() < Math.min(-1, page.stick)); page.on(set); set();
  // A field or link that gets focus never stays hidden under the bar.
  addEventListener('focusin', e => { const t = e.target; if (!t.closest?.('main,.ft') || !t.matches(':focus-visible')) return; requestAnimationFrame(() => { const r = t.getBoundingClientRect(), d = r.top - Math.max(0, hd.getBoundingClientRect().bottom) - 32, low = document.documentElement.classList.contains('docked') ? r.bottom - innerHeight + 96 : 0; if (r.height > innerHeight / 2 || t.matches('.hp,[type=radio]')) return; if (d < 0) scrollBy(0, d); else if (low > 0) scrollBy(0, low); }); });
  const x = location.pathname === '/meny' && hd.querySelector('.menu'); if (!x) return;
  let u; try { u = new URL(document.referrer); } catch { return; }
  if (u.origin !== location.origin || /^\/(meny|bekrafta|fraga|nyhetsbrev|avsluta|bevaka|kassa)(\/|$)/.test(u.pathname)) return; // answers to a form are never reopened: "Stäng" leads to the start page
  x.href = u.pathname + u.search; // works everywhere; going back also keeps the place on the page
  x.addEventListener('click', e => { if (e.metaKey || e.ctrlKey || e.shiftKey || !window.navigation?.canGoBack) return; e.preventDefault(); history.back(); });
})();
// The buy and menu buttons fly down beside the tree stamp when the visitor scrolls, and back up into the bar near the top.
// The position is measured once per flight. The browser's compositor then does the whole move, also while the page is busy.
(() => {
  const root = document.documentElement, hd = document.querySelector('.hd'), nb = hd?.querySelector('.nav .btn'), bs = hd?.querySelector('.buy-s'), mn = hd?.querySelector(':scope > .menu');
  if (!nb || !bs || !mn || location.pathname === '/meny') return;
  const calm = matchMedia('(prefers-reduced-motion:reduce)'), T = { duration: 240, easing: 'cubic-bezier(.35,0,.1,1)' };
  const d = document.createElement('nav'); d.className = 'dock'; d.setAttribute('aria-label', 'Köp och meny');
  const buy = bs.cloneNode(true), menu = mn.cloneNode(true); buy.className = 'btn'; d.append(buy, menu); document.body.append(d); root.classList.add('lift');
  const src = [nb, bs, mn], pair = [[nb, buy], [bs, buy], [mn, menu]], vis = e => e.offsetWidth > 0;
  let to = 0, fly = null, held = 0, last = page.y(), run = 0;
  const size = () => root.classList.toggle('slim', vis(mn)); size(); // whether the bar shows its menu button or the full list of links
  const bar = () => Math.max(page.stick, page.at()) + (page.at() < page.stick ? -page.stick / 2 : 0); // how far down the bar's content is
  const home = () => { // from the dock's own place to the bar's buttons
    const s = src.filter(vis), b = s[0], e = s.at(-1), k = b.offsetHeight / buy.offsetHeight, pad = 6 + (vis(menu) ? 14 : 0);
    let down = b.offsetHeight / 2; for (let n = b; n && n !== hd; n = n.offsetParent) down += n.offsetTop; // without the bar's own moves
    const x = e.getBoundingClientRect().right + pad * k - d.offsetLeft - d.offsetWidth, y = bar() + down - d.offsetTop - d.offsetHeight / 2;
    return new DOMMatrix([k, 0, 0, k, x, y]);
  };
  const rest = () => { fly?.cancel(); fly = null; d.style.translate = ''; d.classList.toggle('on', to === 1); src.forEach(e => e.classList.toggle('away', to === 1)); };
  const go = (n, jump) => {
    if (n === to && !jump) return; const f = document.activeElement, now = fly && new DOMMatrix(getComputedStyle(d).transform); if (now) now.f += bar() - held; // turns around from where it is
    const up = home(); to = n; rest(); root.classList.toggle('docked', n === 1);
    if (!jump && !calm.matches && d.animate) {
      d.classList.add('on'); held = bar();
      const a = now || (n ? up : new DOMMatrix()), b = n ? new DOMMatrix() : up;
      fly = d.animate(n ? { transform: [a, b].map(String) } : [{ transform: String(a), opacity: 1 }, { opacity: 1, offset: .93 }, { transform: String(b), opacity: 0 }], T); fly.onfinish = rest;
      if (!n) src.filter(vis).forEach(e => e.animate([{ opacity: 0 }, { opacity: 0, offset: .5 }, { opacity: 1 }], { duration: T.duration }));
    }
    const p = !n && pair.find(p => p[1] === f && vis(p[0])); if (p) p[0].focus({ preventScroll: true }); // on the way down the keyboard keeps its place in the page
  };
  const look = jump => {
    const y = page.y(), t = page.at(), dy = y - last; last = y; run = Math.sign(dy) === Math.sign(run) ? run + dy : dy;
    if (jump === true) return go(t < -40 ? 1 : 0, true);
    if (!to && t < -40 && (run > 6 || t < -240)) go(1); else if (to && (t > -6 || (run < -6 && t > -240))) go(0); // on the way up it starts a little before the top, so it is home when the visitor is
    else if (fly && !to) d.style.translate = `0 ${bar() - held}px`; // the bar still moves with the page
  };
  page.on(look); addEventListener('resize', () => { size(); if (fly) rest(); }); look(true); addEventListener('pageshow', e => e.persisted && look(true));
})();
