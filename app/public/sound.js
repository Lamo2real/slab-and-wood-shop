// Click sounds for the shop and the admin app. No sound files: the browser makes the sounds itself.
// One listener for the whole page decides what is heard, so no button needs code of its own.
const ClickSounds = (() => {
  const VOLUME = 0.35, KEY = 'ljud'; // modest; the choice is kept on this device
  const CLICKS = { 'Screen Tap': [{ w: 'sine', f: 1200, d: 0.035, g: 0.5 }, { w: 'noise', filter: 'bandpass', f: 3000, q: 2, d: 0.012, g: 0.3 }] };
  const FAILS = { 'Double Buzz': [{ w: 'square', f: 150, d: 0.08, g: 0.3 }, { w: 'square', f: 150, d: 0.1, g: 0.3, at: 0.11 }] };
  let ctx, off = false, waiting = 0, failed = 0;
  try { off = localStorage.getItem(KEY) === 'av'; } catch { } // storage can be blocked: then sound is on
  const wake = () => { const A = window.AudioContext || window.webkitAudioContext; if (!A) return; ctx = ctx || new A(); if (ctx.state !== 'running') ctx.resume().catch(() => { }); return ctx; };

  function play(layers, volume = VOLUME) {
    if (off || !wake()) return;
    for (const l of layers) {
      const t = ctx.currentTime + 0.01 + (l.at || 0), end = t + l.d, amp = ctx.createGain(); let src;
      amp.gain.setValueAtTime(0.0001, t); amp.gain.exponentialRampToValueAtTime(Math.max(l.g * volume, 0.0002), t + 0.002); amp.gain.exponentialRampToValueAtTime(0.0001, end); amp.connect(ctx.destination);
      if (l.w === 'noise') {
        const buf = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * l.d), ctx.sampleRate), data = buf.getChannelData(0), flt = ctx.createBiquadFilter();
        for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
        src = ctx.createBufferSource(); src.buffer = buf; flt.type = l.filter; flt.frequency.value = l.f; flt.Q.value = l.q; src.connect(flt); flt.connect(amp);
      } else { src = ctx.createOscillator(); src.type = l.w; src.frequency.setValueAtTime(l.f, t); if (l.to) src.frequency.exponentialRampToValueAtTime(l.to, end); src.connect(amp); }
      src.start(t); src.stop(end);
    }
  }
  const pick = (set, name) => set[name] || Object.values(set)[0];
  // A click waits until the page has reacted to it. If that already failed, only the fail sound is heard.
  const click = (name, volume) => { if (waiting || performance.now() - failed < 60) return; waiting = setTimeout(() => { waiting = 0; play(pick(CLICKS, name), volume); }); };
  const fail = (name, volume) => { clearTimeout(waiting); waiting = 0; if (performance.now() - failed < 60) return; failed = performance.now(); play(pick(FAILS, name), volume); };

  const WORKS = 'a[href],button,summary,[role=button],[role=tab],input[type=checkbox],input[type=radio],input[type=file],input[type=submit]', CLOSED = ':disabled,[aria-disabled=true],.sold:not(a)';
  addEventListener('pointerdown', () => off || wake(), true); // ready before the click, so the sound is not late
  addEventListener('click', e => { if (!e.isTrusted || !e.target.closest) return; if (e.target.closest(CLOSED)) fail(); else if (e.target.closest(WORKS)) click(); }, true);
  addEventListener('pointerup', e => { const el = document.elementFromPoint(e.clientX, e.clientY)?.closest(':disabled'); if (el && !el.matches('[aria-busy=true]') && e.button === 0) fail(); }, true); // a disabled button gets no click; one that is working is not refused
  addEventListener('change', e => { if (e.isTrusted && e.target.matches('select')) click(); }, true);
  addEventListener('invalid', () => fail(), true); // a field that is empty or wrong

  const api = {
    click, fail, clickNames: Object.keys(CLICKS), failNames: Object.keys(FAILS), muted: () => off,
    mute(on) { off = on; try { localStorage.setItem(KEY, on ? 'av' : 'på'); } catch { } label(); },
  };
  const label = () => document.querySelectorAll('.ljud').forEach(b => { b.hidden = false; b.setAttribute('aria-pressed', String(!off)); (b.querySelector('span') || b).textContent = off ? 'Ljud av' : 'Ljud på'; });
  addEventListener('click', e => { if (e.target.closest?.('.ljud')) api.mute(!off); });
  addEventListener('storage', e => { if (e.key === KEY) { off = e.newValue === 'av'; label(); } }); // changed in another tab
  addEventListener('DOMContentLoaded', () => { // the shop answers a rejected form with a new page
    label(); if (off || !document.querySelector('main [data-fel]')) return;
    const c = wake(); if (c) setTimeout(() => { if (c.state === 'running') fail(); else { c.close(); if (ctx === c) ctx = null; } }, 150); // not allowed yet: stay silent instead of playing late
  });
  api.label = label; return api;
})();
