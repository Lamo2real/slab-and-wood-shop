// The statistics page. The easy part comes first; "Visa mer statistik" opens the rest.
const LONG = [['3m', 'Senaste 3 månaderna'], ['12m', 'Senaste 12 månaderna']];
let open = false, tab = 'wood', turn = 0;
const at = d => new Date(d + 'T12:00:00Z'), fmt = (d, o) => at(d).toLocaleDateString('sv-SE', { timeZone: 'UTC', ...o }).replace('.', '');
const short = d => fmt(d, { day: 'numeric', month: 'short' }), long = d => fmt(d, { day: 'numeric', month: 'long', ...(d.slice(0, 4) === new Date().toISOString().slice(0, 4) ? {} : { year: 'numeric' }) });
const span = (a, b) => a === b ? short(a) : a.slice(0, 7) === b.slice(0, 7) ? `${+a.slice(8)}–${short(b)}` : `${short(a)}–${short(b)}`;
const thisMonth = () => new Date().toLocaleDateString('sv-SE', { timeZone: 'Europe/Stockholm' }).slice(0, 7), step = (m, n) => { const [y, x] = m.split('-').map(Number); return new Date(Date.UTC(y, x - 1 + n, 1)).toISOString().slice(0, 7); };
const monthName = m => fmt(m + '-01', { month: 'long', year: 'numeric' }), inMonth = m => fmt(m + '-01', { month: 'long', ...(m.slice(0, 4) === thisMonth().slice(0, 4) ? {} : { year: 'numeric' }) });
const during = s => s.period === '3m' ? 'de senaste 3 månaderna' : s.period === '12m' ? 'de senaste 12 månaderna' : 'i ' + inMonth(s.period);
const many = (n, one, more) => `${n.toLocaleString('sv-SE')} ${n === 1 ? one : more}`, orders = n => many(n, 'beställning', 'beställningar'), days = n => many(n, 'dag', 'dagar');

export async function statsPage(id, { h, frame, kr, api, CAT }) {
  let period = LONG.some(p => p[0] === id) || (/^20\d\d-(0[1-9]|1[0-2])$/.test(id || '') && id < thisMonth()) ? id : '', first = ''; // '' is the month we are in, which is where the page opens
  const choose = (p, push) => { period = p === thisMonth() ? '' : p; history[push ? 'pushState' : 'replaceState'](null, '', '#/stats' + (period && '/' + period)); picker(); return load(); };
  const body = h('div.stats'), cat = k => CAT[k] || 'Okänt';
  const arrow = (n, label, t) => h('button.btn.o', { type: 'button', 'aria-label': label, onclick: () => choose(step(period || thisMonth(), n)) }, t), prev = arrow(-1, 'Månaden innan', '‹'), next = arrow(1, 'Månaden efter', '›');
  const sel = h('select', { 'aria-label': 'Period', onchange: () => choose(sel.value) }), pick = h('div.periods', { role: 'group', 'aria-label': 'Välj period' }, prev, sel, next);
  const picker = () => { // back to the first sale, plus the month on screen if it is older than that
    const now = thisMonth(), months = [], rolling = LONG.some(p => p[0] === period), end = [first, rolling ? '' : period].filter(Boolean).sort()[0] || now; for (let m = step(now, -1); m >= end; m = step(m, -1)) months.push(m);
    sel.replaceChildren(...[['', 'Den här månaden'], ...months.map(m => [m, monthName(m)]), ...LONG].map(([v, t]) => h('option', { value: v, selected: v === period }, t)));
    prev.disabled = rolling || (period || now) <= (first || now); next.disabled = rolling || !period;
  }; picker();
  const year = () => h('button.btn.t', { type: 'button', onclick: async () => { await choose('12m'); sel.focus(); } }, 'Se de senaste 12 månaderna'), nothing = s => `Inget sålt ${during(s)}${s.period === s.today.slice(0, 7) ? ' än' : ''}`;
  const row = (a, b, sub) => h('div', {}, h('dt', {}, a, sub && h('small', {}, sub)), h('dd', {}, b)), list = rows => h('dl.dl', {}, rows), few = 'För få köp för att räkna ut än';
  const pane = (title, ...c) => h('section.pane', {}, h('h2', {}, title), c), text = (t, c = '') => h('p' + c, {}, t);

  function chart(s) {
    const monthly = s.period === '12m', daily = s.period.length === 7, B = s.bars, N = B.filter(b => b.from <= s.today).length, max = Math.max(...B.map(b => b.kr)), gap = (() => { const m = 10 ** Math.floor(Math.log10(max / 4 || 1)); return Math.max(1, [1, 2, 2.5, 5, 10].map(x => x * m).find(x => x * 4 >= max)); })(), top = Math.ceil(max / gap) * gap;
    const name = (b, i) => monthly ? fmt(b.from, { month: 'long', year: 'numeric' }) + (i === B.length - 1 ? ' hittills' : '') : span(b.from, b.to);
    const out = h('p.read', { role: 'status' }, monthly ? 'Välj en stapel för att öppna månaden.' : 'Välj en stapel för att se siffrorna.'), every = monthly ? 3 : 4, cols = B.map((b, i) => i >= N ? h('span.col') : h('button.col', { type: 'button', tabindex: i === N - 1 ? 0 : -1, 'aria-label': `${name(b, i)}: ${kr(b.kr)}, ${orders(b.n)}${monthly ? '. Öppna månaden' : ''}`, onfocus: () => show(i), onclick: async () => { if (!monthly) return show(i); await choose(b.from.slice(0, 7), true); sel.focus(); } }, b.kr > 0 && h('span.colbar', { style: `height:${b.kr / top * 100}%` })));
    let cur = -1; const show = i => { if (i === cur) return; cur = i; cols.forEach((c, j) => { c.classList.toggle('on', j === i); if (j < N) c.tabIndex = j === i ? 0 : -1; }); out.replaceChildren(h('b.b', {}, kr(B[i].kr)), ` ${name(B[i], i)}, ${orders(B[i].n)}`); };
    const near = e => { const r = plot.getBoundingClientRect(); show(Math.min(N - 1, Math.max(0, Math.floor((e.clientX - r.left) / r.width * B.length)))); };
    const plot = h('div.plot' + (daily ? '.daily' : ''), { role: 'group', 'aria-label': 'Försäljning. Byt stapel med piltangenterna.', onpointermove: near, onpointerdown: near, onkeydown: e => { const i = { ArrowLeft: Math.max(0, cur - 1), ArrowRight: Math.min(N - 1, cur + 1), Home: 0, End: N - 1 }[e.key]; if (i == null) return; e.preventDefault(); cols[i].focus(); } }, cols);
    const ticks = []; for (let v = 0; v <= top; v += gap) ticks.push(h('div.tick', { style: `bottom:${v / top * 100}%`, 'aria-hidden': 'true' }, h('span', {}, v.toLocaleString('sv-SE'))));
    const gut = `--gut:${top.toLocaleString('sv-SE').length + 1}ch`, x = h('div.xs', { style: gut, 'aria-hidden': 'true' }, B.map((b, i) => daily ? h('span', {}, i % 7 === 0 && h('i', {}, short(b.from))) : h('span' + ((B.length - 1 - i) % every ? '.wide' : ''), {}, h('i', {}, monthly ? fmt(b.from, { month: 'short' }) : short(b.from), monthly && i === B.length - 1 && [h('br'), 'hittills']))));
    return h('section.pane', {}, h('h2', {}, 'Så går försäljningen'), text(`Kronor per ${monthly ? 'månad' : daily ? 'dag' : 'vecka'}, inkl. moms`, '.mut.sm'), s.n ? [out, h('div.chart', { style: gut }, ticks, plot), x,
      h('details', {}, h('summary', {}, 'Visa som tabell'), h('table', {}, h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, monthly ? 'Månad' : daily ? 'Dag' : 'Vecka'), h('th', { scope: 'col' }, 'Antal'), h('th', { scope: 'col' }, 'Kronor'))), h('tbody', {}, B.slice(0, N).map((b, i) => h('tr', {}, h('th', { scope: 'row' }, name(b, i)), h('td', {}, String(b.n)), h('td', {}, b.kr.toLocaleString('sv-SE'))))))) ]
      : h('div.none', {}, text(nothing(s), '.b'), s.last && s.last < s.from && text(`Senaste beställningen: ${long(s.last)}`, '.mut'), s.last && (monthly ? h('button.btn.t', { type: 'button', onclick: async () => { await choose(s.last.slice(0, 7), true); sel.focus(); } }, 'Se ' + monthName(s.last.slice(0, 7))) : year())));
  }
  const rank = (R, count) => { const max = Math.max(...R.map(r => r.n)); return h('ul.rank', {}, R.map(r => h('li', {}, h('span', {}, r.name), h('span.mut.sm', {}, kr(r.kr)), h('div.track', {}, h('span.hbar', { style: `width:calc((100% - 72px)*${r.n / max})` }), h('b.b', {}, count(r.n)))))); };
  function towns(s) { // the town comes from the checkout, so it is where the buyer lives, not where the wood is collected
    if (!s.n) return pane('Var kunderna bor', text(nothing(s), '.mut'));
    const { rows, rest } = s.cities, known = rows.filter(r => r.name !== 'Okänd ort'), max = Math.max(0, ...known.map(r => r.n)), best = known.filter(r => r.n === max);
    return pane('Var kunderna bor', max > 1 && best.length === 1 && h('p.lead', {}, `Flest köp kommer från ${best[0].name}: ${max} av ${s.n}`), rank(rows, n => n + ' köp'), rest.n > 0 && text(`Övriga orter: ${rest.n} köp, ${kr(rest.kr)}`, '.mut.sm'), text('Orten som kunden skrev i kassan.', '.mut.sm'));
  }
  function sellers(s) {
    if (!s.n) return pane('Mest sålt', text(nothing(s), '.mut'), s.last && !(s.period === '12m') && year());
    if (s.list) return pane('Sålt under perioden', list(s.list.map(o => row(o.name, kr(o.kr), [o.wood, short(o.day)].filter(Boolean).join(', ')))));
    const T = [['wood', 'Träslag'], ['product', 'Produkt'], ['category', 'Kategori']], box = h('div');
    const draw = () => {
      const { rows, rest } = s.top[tab], R = rows.map(r => tab === 'category' ? { ...r, name: cat(r.name) } : r), max = Math.max(...R.map(r => r.n)), best = R.filter(r => r.n === max);
      const lead = best.some(r => r.name === 'Okänt') || max < 2 ? '' : best.length === 1 ? `${best[0].name} säljer mest: ${max} av ${s.n} sålda` : best.length === 2 ? `${best[0].name} och ${best[1].name} säljer mest: ${max} var` : '';
      box.replaceChildren(...[lead && h('p.lead', {}, lead), rank(R, n => many(n, 'såld', 'sålda')), rest.n > 0 && text(`Övriga: ${many(rest.n, 'såld', 'sålda')}, ${kr(rest.kr)}`, '.mut.sm')].filter(Boolean));
    }; draw();
    return pane('Mest sålt', h('div.seg', { role: 'group', 'aria-label': 'Visa per' }, T.map(([k, t]) => h('button', { type: 'button', 'aria-pressed': String(k === tab), onclick: e => { tab = k; e.target.parentElement.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b === e.target))); draw(); } }, t))), box);
  }
  function extra(s) {
    const figure = (t, sub) => [h('p.fig', {}, t), sub && text(sub, '.mut.sm')], none = t => text(t, '.mut');
    return h('div.grid', {},
      pane('Kunder väntar på', s.waits.length ? list(s.waits.map(w => row(h('a', { href: '#/products/' + w.id }, w.name), many(w.n, 'kund', 'kunder')))) : none('Ingen väntar på en vara just nu')),
      pane('Vanligt köp', s.typical ? figure(kr(s.typical.median), `Hälften av köpen är större, hälften mindre. Snittet är ${kr(s.typical.mean)}.`) : none(few)),
      pane('Tid till försäljning', s.time == null ? none(few) : figure(days(s.time), 'Vanlig tid från att varan läggs in tills den säljs. Senaste 12 månaderna.')),
      pane('Andel sålt', s.share.of ? figure(`${s.share.sold} av ${many(s.share.of, 'vara', 'varor')}`, 'Sålda de senaste 12 månaderna, av alla som sålts eller finns i lager.') : none('Inga varor till salu än')),
      pane('Per butik', s.stores.length ? [list(s.stores.map(x => row(x.name, kr(x.kr), orders(x.n)))), text('Visar var kunden hämtar, inte vilken butik som sålde.', '.mut.sm')] : none('Inget sålt under perioden')),
      pane('Rabatter', s.codes.length ? list(s.codes.map(x => row(x.name, '−' + kr(x.kr), orders(x.n)))) : none('Ingen rabattkod har använts under perioden')),
      pane('Återkommande kunder', s.repeat.of ? figure(`${s.repeat.n} av ${many(s.repeat.of, 'kund', 'kunder')}`, 'Har handlat minst två gånger. Borttagna kunder räknas inte.') : none('Inga kunder under perioden')),
      pane('Nyhetsbrev', figure(many(s.news.active, 'prenumerant', 'prenumeranter'), `${many(s.news.fresh, 'ny', 'nya')} ${during(s)}`)),
      pane('Avbokade', s.cancelled.n ? figure(orders(s.cancelled.n), `${kr(s.cancelled.kr)}. Räknas inte i försäljningen.`) : none('Inga avbokade under perioden')));
  }
  function draw(s) {
    if (!s.any) return body.replaceChildren(h('section.pane.first', {}, text('Inga betalda beställningar än.', '.b'), text('Testordrar räknas inte med. Här ser du försäljningen när den första betalda beställningen kommer in.'), h('a.btn', { href: '#/products' }, 'Se dina produkter')));
    const b = s.before, running = s.period === s.today.slice(0, 7), than = s.period === '12m' ? 'samma tid året innan' : s.period === '3m' ? 'de 3 månaderna innan' : running ? b && (b.from === b.to ? long(b.from) : `${+b.from.slice(8)}\u2060–\u2060${long(b.to).replace(' ', '\u00a0')}`) : 'hela ' + inMonth(step(s.period, -1)), diff = (a, b, f, more, less, same) => a === b ? `${same} som ${than}` : `${f(Math.abs(a - b))} ${a > b ? more : less} än ${than}`;
    const tile = (l, v, ...sub) => h('section.pane.kpi', {}, h('h2', {}, l), h('p.big', {}, v), sub.filter(Boolean).map(t => text(t, '.mut.sm')));
    const btn = h('button.btn.o', { type: 'button', 'aria-expanded': String(open), onclick: () => { open = !open; btn.setAttribute('aria-expanded', String(open)); btn.textContent = label(); more.hidden = !open; } }), label = () => open ? 'Visa mindre' : 'Visa mer statistik', more = extra(s); btn.textContent = label(); more.hidden = !open;
    body.replaceChildren(
      h('div.kpis', {}, tile('Försäljning', kr(s.total), `${kr(s.net)} utan moms`, s.before && diff(s.total, s.before.total, kr, 'mer', 'mindre', 'Lika mycket')), tile('Beställningar', s.n.toLocaleString('sv-SE'), s.before && diff(s.n, s.before.n, String, 'fler', 'färre', 'Lika många'))),
      ...(s.before ? [] : [text('Jämförelse visas när det finns tillräckligt med historik.', '.mut.sm.hint')]),
      chart(s),
      pane('Att göra', s.todo.n ? [text(`${orders(s.todo.n)} väntar på upphämtning`), list(s.todo.stores.map(x => row(x.name || 'Okänd butik', String(x.n)))), h('a.btn.t', { href: '#/orders' }, 'Se beställningarna')] : text('Allt är upphämtat', '.mut')),
      h('div.two', {}, sellers(s), towns(s)), pane('Har legat längst', s.oldest.length ? list(s.oldest.map(p => row(h('a', { href: '#/products/' + p.id }, p.name), days(p.days), kr(p.price)))) : text(s.undated ? 'Visas för varor som läggs in från och med nu.' : 'Inga varor till salu just nu', '.mut'), s.oldest.length > 0 && s.undated > 0 && text(`${many(s.undated, 'äldre vara', 'äldre varor')} saknar datum och visas inte.`, '.mut.sm')),
      btn, more, text('Visar betalda beställningar. Inte bokföring.', '.mut.sm.hint'));
  }
  async function load() {
    const mine = ++turn; body.setAttribute('aria-busy', 'true');
    try { const s = await api('stats' + (period && '/' + period)); if (mine === turn) { first = s.first.slice(0, 7); picker(); draw(s); } }
    catch { if (mine === turn) body.replaceChildren(h('section.pane.first', { role: 'alert' }, text('Kunde inte hämta siffrorna. Försök igen.'), h('button.btn', { type: 'button', onclick: load }, 'Försök igen'))); }
    if (mine === turn) body.removeAttribute('aria-busy');
  }
  body.append(h('div.kpis', { 'aria-hidden': 'true' }, h('div.pane.kpi.ghost'), h('div.pane.kpi.ghost')), h('div.pane.ghost.tall', { 'aria-hidden': 'true' }));
  frame('stats', h('div.top', {}, h('div', {}, h('h1', {}, 'Statistik'), text('Webbshoppen. Köp i butik räknas inte med.', '.mut.sm')), pick), body);
  await load();
}
