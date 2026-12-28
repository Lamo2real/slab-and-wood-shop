// Money back, cases from customers, and the shop's terms. d: the helpers of app.js.
const day = s => new Date(s.length === 10 ? s + 'T12:00' : s).toLocaleDateString('sv-SE', { day: 'numeric', month: 'long', year: 'numeric' });
const STATE = { asked: ['', 'Väntar på Stripe'], pending: ['', 'På väg'], requires_action: ['', 'Väntar på kunden'], succeeded: ['.ok', 'Skickad'], failed: ['.no', 'Misslyckades'], canceled: ['.no', 'Stoppad'] };
const WHY = { insufficient_funds: 'Det finns för lite pengar på ert Stripe-konto. Återbetalningen går iväg när det kommer in mer.', never_arrived: 'Stripe tog aldrig emot den. Inga pengar har skickats, så du kan försöka igen.' };

function dialog({ h, toast }, title, body, yes, send) { // stays open until send() has worked, so no text is lost
  return new Promise(ok => {
    let on = false; const save = async e => { e.preventDefault(); if (on) return; on = true; const b = [...d.querySelectorAll('.bar button')].pop(); b.disabled = true; try { await send(); d.close(); } catch (x) { toast(x.message, true); } finally { on = false; b.disabled = false; } };
    const d = h('dialog', { 'aria-label': title, onclose: () => { d.remove(); ok(); } }, h('form', { onsubmit: save }, h('h2', {}, title), body, h('div.bar', {}, h('button.btn.o', { type: 'button', onclick: () => d.close() }, 'Avbryt'), h('button.btn', { value: 'y' }, yes))));
    document.body.append(d); d.showModal();
  });
}

async function refund(o, r, d, sum = r.left) {
  const { h, kr, api, toast, go } = d, amount = h('input', { name: 'amount', value: String(sum), inputmode: 'numeric', required: true, maxlength: 12 }), restock = h('input', { type: 'checkbox', checked: o.status !== 'Hämtad' }), all = h('label.sw', { style: 'margin-top:14px' }, restock, h('span', {}, 'Avsluta beställningen och lägg varan till salu igen'));
  const num = () => Number(amount.value.replace(/\s/g, '')), yes = () => { const n = num(), b = all.closest('form')?.querySelector('.bar .btn:last-child'); if (b) b.textContent = n > 0 ? 'Betala tillbaka ' + kr(n) : 'Betala tillbaka'; all.hidden = n !== r.left || o.status === 'Avbruten'; };
  amount.addEventListener('input', yes); all.hidden = sum !== r.left || o.status === 'Avbruten';
  const give = async () => { const a = await api(`returns/${o.id}/refund`, 'POST', { amount: amount.value, restock: !all.hidden && restock.checked, seen: r.refunded }); toast(a.status === 'failed' ? 'Återbetalningen misslyckades' : a.status === 'asked' ? 'Stripe har inte svarat än. Vi kontrollerar igen automatiskt.' : r.test ? 'Klart. Inga riktiga pengar flyttades.' : 'Pengarna är på väg till kunden', a.status === 'failed'); };
  await dialog(d, 'Återbetala', [h('p', {}, r.test ? 'Det här är en testorder. Inga pengar flyttas.' : `Pengarna går till samma kort eller konto som ${o.name || 'kunden'} betalade med. Det går inte att ångra.`), h('label.l', { style: 'margin-top:14px' }, h('span', {}, 'Belopp i kronor'), amount, h('small', {}, `Högst ${kr(r.left)}. Ändra om kunden bara ska få tillbaka en del.`)), all], 'Betala tillbaka ' + kr(sum), give); await go();
}

async function reply(o, c, status, d) {
  const { h, api, toast, go } = d, no = status === 'Nekad', undo = c.kind === 'Ångrat köp', words = h('textarea', { required: no, maxlength: 2000, style: 'min-height:130px;width:100%' });
  await dialog(d, no ? 'Säg nej till kunden' : 'Avsluta ärendet', [h('p', {}, no ? 'Skriv varför. Kunden får svaret i ett mejl, med uppgifter om var beslutet kan prövas.' + (undo ? ' Tänk på att kunden har rätt att ångra köpet utan att säga varför.' : '') : 'Skriv gärna vad ni har kommit överens om. Kunden får texten i ett mejl. Lämna tomt om du redan har svarat.'), h('label.l', { style: 'margin-top:14px' }, h('span', {}, 'Svar till kunden'), words)], no ? 'Skicka' : 'Avsluta', async () => { const answer = words.value.trim(); await api(`returns/${o.id}/case`, 'PUT', { id: c.id, status, answer }); toast(o.test && answer ? 'Sparat. Testorder, så inget mejl skickas.' : 'Sparat'); }); await go();
}

async function add(o, d) {
  const { h, api, toast, go } = d, kind = h('select', {}, h('option', { value: 'undo' }, 'Kunden ångrar köpet'), h('option', { value: 'claim' }, 'Kunden reklamerar ett fel')), what = h('textarea', { maxlength: 2000, style: 'min-height:100px;width:100%' }), today = new Date().toLocaleDateString('sv-SE'), day = h('input', { type: 'date', value: today, max: today, min: o.created.slice(0, 10), required: true });
  kind.addEventListener('change', () => { what.required = kind.value === 'claim'; });
  await dialog(d, 'Kunden har hört av sig', [h('p', {}, 'Har kunden ringt, mejlat eller kommit in gäller det lika mycket som på webbplatsen. Kunden får ett kvitto via e-post.'), h('label.l', { style: 'margin-top:14px' }, h('span', {}, 'Vad gäller det?'), kind), h('label.l', { style: 'margin-top:14px' }, h('span', {}, 'När hörde kunden av sig?'), day, h('small', {}, 'Dagen räknas, även om du sparar det senare')), h('label.l', { style: 'margin-top:14px' }, h('span', {}, 'Vad sa kunden?'), what, h('small', {}, 'Anteckningen stannar här och skickas inte till kunden'))], 'Spara', async () => { await api(`returns/${o.id}/case`, 'POST', { kind: kind.value, what: what.value.trim(), day: day.value }); toast('Sparat'); }); await go();
}

export function returnsPanel(o, r, d) {
  const { h, kr, when, act } = d, pay = (t = 'Återbetala', c = '') => r.left > 0 && h('button.btn' + c, { onclick: act(() => refund(o, r, d)) }, t);
  const card = c => { const undo = c.kind === 'Ångrat köp', open = c.status === 'Ny'; return h('div.case' + (open ? '.open' : ''), {}, h('div', {}, h('b.b', {}, c.kind), ' ', h('span.tag' + (open ? '.new' : c.status === 'Nekad' ? '.no' : '.ok'), {}, c.status)),
    h('p.sm.mut', {}, `${when(c.created)}, ${c.by === 'Kunden' ? 'från webbplatsen' : `${c.by} sparade det, kunden hörde av sig ${day(c.day)}`}`), c.what && h('p', { style: 'white-space:pre-wrap' }, c.what), c.note && h('p', { style: 'white-space:pre-wrap' }, 'Anteckning: ' + c.note), c.wish && h('p', {}, 'Önskar: ' + c.wish), c.email.toLowerCase() !== o.email.toLowerCase() && h('p', {}, 'Vill ha svar till ' + c.email),
    open && undo && h('p', {}, c.late ? `Meddelandet kom efter sista dagen, ${day(r.last)}. Ni bestämmer själva om ni vill ta emot returen.` : r.fetched ? `Betala tillbaka senast ${day(c.due)}. Ni får vänta tills varan är tillbaka eller kunden visar att den är skickad.${r.free ? ' Butiken betalar returfrakten.' : ''}` : `Varan är inte markerad som hämtad. Betala tillbaka hela beloppet, senast ${day(c.due)}.`),
    open && !undo && h('p', {}, 'Kunden kan välja mellan att få varan lagad eller utbytt. Går inget av det blir det lägre pris eller pengarna tillbaka. Svara inom fyra veckor.'),
    c.answer && h('p', { style: 'white-space:pre-wrap' }, 'Ert svar: ' + c.answer),
    open && h('div.acts', {}, pay(), h('button.btn.o', { onclick: act(() => reply(o, c, 'Klar', d)) }, 'Avsluta ärendet'), (!undo || c.late) && h('button.btn.o.red', { onclick: act(() => reply(o, c, 'Nekad', d)) }, 'Säg nej'))); };
  const asks = r.cases.some(c => c.status === 'Ny');
  return h('div.after', {}, h('h3', {}, 'Retur och återbetalning'),
    r.cases.slice().reverse().map(card),
    r.refunds.map(f => h('div.case', {}, h('div', {}, h('b.b', {}, 'Återbetalt ' + kr(f.amount)), ' ', h('span.tag' + (STATE[f.status] || [''])[0], {}, (STATE[f.status] || ['', f.status])[1])), h('p.sm.mut', {}, `${when(f.created)}, ${f.by === 'Stripe' ? 'gjort hos Stripe' : 'av ' + f.by}`), ['failed', 'canceled'].includes(f.status) ? h('p', {}, WHY[f.why] || 'Pengarna kom inte fram. Kom överens med kunden om ett annat sätt att betala.') : f.status === 'pending' && WHY[f.why] && h('p', {}, WHY[f.why]))),
    r.last && h('p', {}, `Hämtad ${day(new Date(r.collected).toISOString())}. Kunden kan ångra köpet till och med ${day(r.last)}.`), r.fetched && !r.last && h('p', {}, `Hämtad, men datumet saknas. Kunden kan ångra köpet i ${r.days} dagar från hämtningen.`),
    h('div.acts', {}, !asks && pay('Återbetala', '.o'), h('button.btn.t', { onclick: act(() => add(o, d)) }, 'Kunden har hört av sig')));
}

export async function termsPage(d) {
  const { h, api, act, toast, frame, dirt } = d, [t, s] = await Promise.all([api('terms'), api('stripe')]);
  const f = (name, label, hint, max, tag = 'input') => h('label.l' + (tag === 'textarea' || max > 100 ? '.w' : ''), {}, h('span', {}, label), h(tag, { name, value: t[name], maxlength: max }), hint && h('small', {}, hint));
  const days = h('select', { name: 'days' }, [...new Set([14, 30, 60, 90, 365, t.days])].sort((a, b) => a - b).map(n => h('option', { value: String(n), selected: n === t.days }, n === 14 ? '14 dagar, som lagen säger' : n + ' dagar')));
  const free = h('select', { name: 'free' }, h('option', { value: '', selected: !t.free }, 'Kunden, om varan skickas'), h('option', { value: '1', selected: !!t.free }, 'Butiken'));
  const arn = h('select', { name: 'arn' }, [['', 'Inte bestämt'], ['ja', 'Ja, vi deltar'], ['nej', 'Nej, vi deltar inte']].map(([v, l]) => h('option', { value: v, selected: t.arn === v }, l)));
  const gaps = [['company', 'företagets namn'], ['orgnr', 'organisationsnummer'], ['vat', 'momsnummer'], ['seat', 'säte'], ['address', 'adress'], ['arn', 'svar om ARN'], !t.free && ['freight', 'ungefärlig returkostnad']].filter(g => g && !t[g[0]]).map(g => g[1]);
  const form = h('form.f.pane', { style: 'max-width:820px', oninput: () => dirt(true), onsubmit: act(async () => { await api('terms', 'PUT', Object.fromEntries(new FormData(form))); dirt(false); toast('Sparat'); await d.go(); }) },
    h('h2.w', {}, 'Returer'), h('label.l', {}, h('span', {}, 'Så länge får kunden ångra sig'), days, h('small', {}, 'Räknas från dagen efter att varan hämtades')), h('label.l', {}, h('span', {}, 'Vem betalar returfrakten?'), free, h('small', {}, 'Att lämna i butiken är alltid gratis')),
    f('freight', 'Ungefär vad returfrakten kostar', 'Behövs för varor som inte går att skicka med vanlig post. Till exempel: Frakt för en planka kostar ungefär 900–1 500 kr. Saknas det kan butiken få betala frakten.', 200),
    h('label.l', {}, h('span', {}, 'Deltar ni i ARN:s prövning?'), arn, h('small', {}, 'Allmänna reklamationsnämnden avgör tvister. Kunden får veta ert val om ni säger nej till en reklamation.')),
    h('h2.w', {}, 'Företaget'), f('company', 'Företagets namn', 'Som det är registrerat', 100), f('orgnr', 'Organisationsnummer', '', 20), f('vat', 'Momsnummer', 'Börjar med SE', 20), f('seat', 'Säte', 'Orten där styrelsen har sitt säte', 60), f('address', 'Adress', 'Gata, postnummer och ort. Dit skickar kunden post och reklamationer.', 160),
    h('h2.w', {}, 'Mer'), f('ready', 'När är varan klar att hämta?', 'Till exempel: Varan är klar inom tre vardagar.', 200), f('extra', 'Egna villkor', 'Får vara snällare än lagen, aldrig strängare', 2000, 'textarea'),
    h('div.bar', {}, h('a.btn.t', { href: s.shop + '/kopvillkor', target: '_blank', rel: 'noopener' }, 'Se sidan i butiken'), h('button.btn', {}, 'Spara')));
  frame('terms', h('div.top', {}, h('h1', {}, 'Villkor och returer')), h('p', { style: 'max-width:70ch;margin-bottom:16px' }, 'Lagens regler om ångerrätt, reklamation och återbetalning finns redan på sidan. Här fyller ni i det som är ert eget.'), gaps.length > 0 && h('p.gaps', { role: 'status' }, 'Saknas: ' + gaps.join(', ') + '.'), form);
}
