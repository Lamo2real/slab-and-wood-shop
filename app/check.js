// Shared input checks.
export class Bad extends Error { constructor(m, code = 400) { super(m); this.http = code; } }
export const str = (v, n, max, need) => { const s = String(v ?? '').trim(); if (need && !s) throw new Bad(`${n} måste fyllas i`); if (s.length > max) throw new Bad(`${n} är för långt`); return s; };
// 12.000 and 12 000 both mean twelve thousand. Any other point is refused: 12.00 may be a slip for 12.000, and a price is never guessed low.
const number = v => typeof v !== 'string' ? Number(v) : /^\s*[1-9]\d{0,2}([.\s]\d{3})+\s*$/.test(v) ? Number(v.replace(/[.\s]/g, '')) : v.includes('.') ? NaN : Number(v);
export const int = (v, n, max = 1e8) => { const x = number(v); if (v === '' || v == null || !Number.isInteger(x) || x < 0 || x > max) throw new Bad(`${n} måste vara ett heltal, 0 eller mer`); return x; };
export const pics = v => { if (!Array.isArray(v) || v.length > 12 || v.some(i => !/^\/(img|uploads)\/[\w-]+\.(jpg|png|webp)$/.test(i))) throw new Bad('Ogiltig bild'); return JSON.stringify(v); };
export const mailOk = v => { const s = str(v, 'E-post', 200, 1).toLowerCase(); if (!/^[^\s@<>",;:]+@[^\s@<>",;:]+\.[^\s@<>",;:]+$/.test(s)) throw new Bad('Ange en giltig e-postadress'); return s; };
