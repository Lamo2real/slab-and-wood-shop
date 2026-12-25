addEventListener('dragstart', e => { if (e.target.closest?.('a,img')) e.preventDefault(); }); // dragging a link or picture would change the pointer
// Gentle scrolling: rings that grow like a tree as you read, and content that settles into place.
(() => {
  const still = matchMedia('(prefers-reduced-motion:reduce)').matches, root = document.documentElement;
  const R = [[4, 2.4], [8.500, 6.2], [13.500, 10.700], [18.500, 15.8], [23.500, 20.8]].map(p => p[0]), wob = r => { let d = ''; for (let i = 0; i <= 20; i++) { const a = i / 20 * 2 * Math.PI - Math.PI / 2, q = r + (i % 20 ? Math.sin(i * 2.3 + r) * r * .035 : 0); d += (i ? 'L' : 'M') + (29 + Math.cos(a) * q).toFixed(2) + ' ' + (29 + Math.sin(a) * q).toFixed(2); } return d; };
  const b = document.createElement('a'); b.href = '#top'; b.className = 'rings'; b.setAttribute('aria-label', 'Till toppen');
  b.innerHTML = '<svg viewBox="0 0 58 58" aria-hidden="true">' + R.map(r => `<path class="bg" d="${wob(r)}"/>`).join('') + R.map(r => `<path class="fg" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1" d="${wob(r)}"/>`).join('') + '</svg>';
  document.body.append(b); const fg = [...b.querySelectorAll('.fg')]; let on = false;
  const draw = () => { on = false; const max = root.scrollHeight - innerHeight, p = max > 0 ? Math.min(1, scrollY / max) : 0; b.classList.toggle('on', scrollY > innerHeight * .5 && max > innerHeight); fg.forEach((f, i) => { const v = Math.max(0, Math.min(1, p * R.length - i)); f.style.strokeDashoffset = 1 - v; f.style.opacity = v ? 1 : 0; }); };
  addEventListener('scroll', () => { if (!on) { on = true; requestAnimationFrame(draw); } }, { passive: true }); addEventListener('resize', draw); draw();
  if (still || !('IntersectionObserver' in window)) return;
  const el = [...document.querySelectorAll('main .head,main .card,main .store,main .pair,main .home figure,main .post,main .sp,main .fin .tx,.twig')].filter(e => e.getBoundingClientRect().top > innerHeight * .92); // what is already visible never moves
  root.classList.add('js');
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); } }), { rootMargin: '0px 0px -7% 0px' });
  el.forEach(e => { e.style.setProperty('--d', (e.parentElement ? [...e.parentElement.children].indexOf(e) % 4 : 0) * 70 + 'ms'); if (!e.matches('.twig')) e.classList.add('rv'); io.observe(e); });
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
  setTimeout(show, 15000); addEventListener('scroll', () => { if (scrollY > (document.documentElement.scrollHeight - innerHeight) * .4) show(); }, { passive: true });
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
  const mark = document.createElement('div'); hd.before(mark); let on = false;
  const set = () => { on = false; hd.classList.toggle('fast', mark.getBoundingClientRect().top < -24); };
  addEventListener('scroll', () => { if (!on) { on = true; requestAnimationFrame(set); } }, { passive: true }); addEventListener('resize', set); set();
  // A field or link that gets focus never stays hidden under the bar.
  addEventListener('focusin', e => { const t = e.target; if (!t.closest?.('main,.ft') || !t.matches(':focus-visible')) return; requestAnimationFrame(() => { const r = t.getBoundingClientRect(), d = r.top - Math.max(0, hd.getBoundingClientRect().bottom) - 32, low = document.documentElement.classList.contains('docked') ? r.bottom - innerHeight + 96 : 0; if (r.height > innerHeight / 2 || t.matches('.hp,[type=radio]')) return; if (d < 0) scrollBy(0, d); else if (low > 0) scrollBy(0, low); }); });
  const x = location.pathname === '/meny' && hd.querySelector('.menu'); if (!x) return;
  let u; try { u = new URL(document.referrer); } catch { return; }
  if (u.origin !== location.origin || /^\/(meny|bekrafta|fraga|nyhetsbrev|avsluta|bevaka|kassa)(\/|$)/.test(u.pathname)) return; // answers to a form are never reopened: "Stäng" leads to the start page
  x.href = u.pathname + u.search; // works everywhere; going back also keeps the place on the page
  x.addEventListener('click', e => { if (e.metaKey || e.ctrlKey || e.shiftKey || !window.navigation?.canGoBack) return; e.preventDefault(); history.back(); });
})();
// The buy and menu buttons are pulled down beside the tree stamp when the visitor scrolls, and dragged back up into the bar at the top.
// One spring drives the whole move, so it can turn around halfway without a jump.
(() => {
  const root = document.documentElement, hd = document.querySelector('.hd'), nb = hd?.querySelector('.nav .btn'), bs = hd?.querySelector('.buy-s'), mn = hd?.querySelector(':scope > .menu');
  if (!nb || !bs || !mn || location.pathname === '/meny') return;
  const mark = hd.previousElementSibling, calm = matchMedia('(prefers-reduced-motion:reduce)');
  const d = document.createElement('nav'); d.className = 'dock'; d.setAttribute('aria-label', 'Köp och meny');
  const buy = bs.cloneNode(true), menu = mn.cloneNode(true); buy.className = 'btn'; d.append(buy, menu); document.body.append(d); root.classList.add('lift');
  const src = [nb, bs, mn], pair = [[nb, buy], [bs, buy], [mn, menu]], vis = e => e.offsetWidth > 0;
  let q = 0, v = 0, to = 0, raf = 0, last = 0;
  const from = () => { const r = src.filter(vis).map(e => e.getBoundingClientRect()); return { r: Math.max(...r.map(x => x.right)), y: (r[0].top + r[0].bottom) / 2 }; };
  const size = () => root.classList.toggle('slim', vis(mn)); size(); // whether the bar shows its menu button or the full list of links
  const paint = () => {
    const out = q > .002 || to === 1; d.classList.toggle('on', out); src.forEach(e => e.classList.toggle('away', out)); if (!out) return;
    const o = from(), w = d.offsetWidth, h = d.offsetHeight, cs = getComputedStyle(d), right = root.clientWidth - parseFloat(cs.right), y = innerHeight - parseFloat(cs.bottom) - h / 2, k = 1 - q;
    const pull = Math.max(-.12, Math.min(.12, v * .016)); // stretches a little while it is being pulled
    d.style.transform = `translate(${((o.r + 6 - right) * k).toFixed(2)}px,${((o.y - y) * k).toFixed(2)}px) scale(${(1 - Math.abs(pull) * .45).toFixed(4)},${(1 + Math.abs(pull)).toFixed(4)})`;
    d.style.setProperty('--q', Math.max(0, Math.min(1, q * 1.6 - .2)).toFixed(3));
  };
  const step = t => {
    let dt = Math.min(.05, (t - last) / 1000 || .016); last = t;
    for (; dt > 0; dt -= .004) { const s = Math.min(.004, dt); v += ((to - q) * 95 - v * 16) * s; q += v * s; }
    if (Math.abs(to - q) < .001 && Math.abs(v) < .01) { q = to; v = 0; raf = 0; paint(); return; }
    paint(); raf = requestAnimationFrame(step);
  };
  const go = (n, jump) => {
    if (n === to && !jump) return; const f = document.activeElement; to = n; root.classList.toggle('docked', n === 1);
    if (jump || calm.matches) { q = n; v = 0; paint(); } else { paint(); if (!raf) { last = performance.now(); raf = requestAnimationFrame(step); } }
    const p = !n && pair.find(p => p[1] === f && vis(p[0])); if (p) { q = 0; v = 0; paint(); p[0].focus({ preventScroll: true }); } // on the way down the keyboard keeps its place in the page
  };
  const look = jump => { const t = mark.getBoundingClientRect().top; if (t < -40) go(1, jump); else if (t > -6) go(0, jump); };
  let on = false; addEventListener('scroll', () => { if (!on) { on = true; requestAnimationFrame(() => { on = false; look(); }); } }, { passive: true });
  addEventListener('resize', () => { size(); if (!raf) paint(); }); look(true); addEventListener('pageshow', e => e.persisted && look(true));
})();
