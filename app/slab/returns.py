"""After the purchase: the shop's terms, "Ångra avtalet här", complaints, and what staff do with them.

The rules come from distansavtalslagen (2005:59) and konsumentköplagen (2022:260), read in December 2026. The shop can be
kinder than the law in the admin app, never stricter: there is no setting that shortens a legal time or adds a fee."""
from __future__ import annotations

import re
from datetime import date, timedelta

from slab import js, mail, orders, refunds
from slab.check import Bad, text, whole
from slab.conf import log
from slab.letters import esc
from slab.orders import CANCELLED, FETCHED, WAITING
from slab.store import job, key, put, update
from slab.wire import ApiResult, Page, Query

PHONE, MAIL = "070-781 80 46", "info@slabandwoodshop.se"
ARN = "Allmänna reklamationsnämnden (ARN), Box 174, 101 23 Stockholm, www.arn.se"
UNDO, CLAIM = refunds.UNDO, "Reklamation"
NEW, DONE, NO = "Ny", "Klar", "Nekad"
SELF = "Kunden"                            # who wrote the message; otherwise the name of the staff
WISHES = ("Laga varan", "Byta varan", "Lägre pris", "Pengarna tillbaka", "Vet inte än")
PAGES = ("/kopvillkor", "/angra", "/reklamera")
MAILS = ("case", "case_shop", "case_answer", "refund", "refund_failed")
HOUR = 3_600_000
ADDRESS = re.compile(f"[^{js.WS}@]+@[^{js.WS}@]+\\.[^{js.WS}@]+")

# ---------- the terms ----------
FACTS = {"company": 100, "orgnr": 20, "vat": 20, "seat": 60, "address": 160, "ready": 200, "freight": 200, "extra": 2000}
DEFAULT = {**dict.fromkeys(FACTS, ""), "days": 14, "free": 0, "arn": ""}
FORM = ("Fyll i och skicka tillbaka formuläret bara om du vill ångra köpet.",
        "Jag/Vi* meddelar härmed att jag/vi* frånträder mitt/vårt* köpeavtal avseende följande varor*:",
        "Beställdes den*/mottogs den*:", "Konsumentens/konsumenternas namn:", "Konsumentens/konsumenternas adress:",
        "Konsumentens/konsumenternas namnteckning (bara om formuläret skickas på papper):", "Datum:", "* Stryk det som inte är tillämpligt.")


def terms(x, o: dict | None = None) -> dict:
    """With an order: what was promised when it was bought, also if the shop has changed its terms since."""
    row = x.conf("terms")
    return {k: row.get(k, v) for k, v in DEFAULT.items()} | ({"days": o["days"], "free": o["free"]} if o and o.get("days") else {})


def _save_terms(x, b: dict) -> None:
    t = {k: text(b.get(k), "Texten", most) for k, most in FACTS.items()}
    t["days"] = whole(b.get("days"), "Antal dagar", 365)
    if t["days"] < 14:
        raise Bad("Lagen ger kunden minst 14 dagar")
    if b.get("arn") not in ("", "ja", "nej", None):
        raise Bad("Ogiltigt val")
    t |= {"free": 1 if js.truthy(b.get("free")) else 0, "arn": b.get("arn") or ""}
    x.store.write(put("SETTING", "terms", {"name": "terms", **t}, cond=""))


def _stores(x) -> str:
    return "; ".join(f"{s['name']}, {s['address']}" for s in sorted(x.rows("STORE"), key=lambda s: s["id"]) if not s["booking"])


def _freight(t: dict) -> str:
    return "Vi betalar returen." if t["free"] else "Lämnar du varan i butiken kostar det inget. Skickar du den betalar du frakten själv." + (
        f" {t['freight']}" if t["freight"] else "")


def short(x) -> str:
    """What must be said right before the customer pays."""
    t = terms(x)
    return (f'Du har {t["days"]} dagars ångerrätt från dagen du hämtar varan. Ångra köpet med länken <b class="b">Ångra avtalet här</b> längst ned på butikens sidor. '
            f'{esc(_freight(t))} <a class="u" href="/kopvillkor">Alla villkor och ångerblankett</a>')


def rights(x, link: str = "", o: dict | None = None) -> list[tuple[str, list[str]]]:
    """Headings with paragraphs, for the page and for the order mail: the customer must also get them in writing."""
    t = terms(x, o)
    days = f"Du har {t['days']} dagars ångerrätt. " + ("Lagen ger dig 14 dagar, resten bjuder vi på. " if t["days"] > 14 else "")
    who = ", ".join(filter(None, [t["company"], t["address"]])) or "Näfveqvarns Slab & Wood Shop"
    return [
        ("Ångerrätt", [
            days + "Tiden räknas från dagen efter att du hämtade varan. Är sista dagen en lördag, söndag, helgdag, midsommarafton, julafton eller nyårsafton gäller nästa vardag. Du kan också ångra dig innan du har hämtat. Du behöver inte säga varför.",
            f"Ångra köpet med länken Ångra avtalet här längst ned på butikens sidor{': ' + link if link else '.'} Du får ett kvitto med tiden för ditt meddelande. "
            f"Du kan också ringa {PHONE}, mejla {MAIL}, säga till i butiken eller använda ångerblanketten längre ned.",
            "Det räcker att du hör av dig innan tiden har gått ut."]),
        ("Lämna tillbaka", [
            "Har du redan hämtat varan lämnar eller skickar du tillbaka den inom 14 dagar från att du ångrade dig. " + _freight(t),
            f"Lämna den i någon av våra butiker: {_stores(x)}." if _stores(x) else "Ring oss, så berättar vi var du lämnar den.",
            "Du får titta på och prova varan som i en butik. Har du sågat, borrat, oljat eller använt den kan vi dra av för att den har minskat i värde."]),
        ("Pengarna tillbaka", [
            "Du får tillbaka allt du har betalat, utan avgift och till samma betalsätt. Det sker senast 14 dagar efter att vi fick ditt meddelande. "
            "Har du hämtat varan får vi vänta tills vi har fått tillbaka den eller du har visat att den är skickad."]),
        ("Undantag", ["Ångerrätten gäller inte varor som vi tillverkar efter dina önskemål. Det säger vi till om innan du beställer."]),
        ("Fel på varan", [
            "Du kan reklamera i tre år från att du fick varan. Det gäller fel som fanns redan då. Hör av dig så snart du kan. Gör du det inom två månader från att du märkte felet är det alltid i tid.",
            f"Använd sidan Reklamera{': ' + link.split('/angra')[0] + '/reklamera' if link else ''}, ring {PHONE}, mejla {MAIL} eller kom till en butik. "
            f"Adress för reklamationer: {t['address'] or _stores(x)}.",
            "Är felet vårt ansvar kostar det dig inget. Vi lagar eller byter varan. Går inte det kan du få lägre pris eller pengarna tillbaka. Vi betalar även för transporten."]),
        ("Om vi inte kommer överens", [
            f"Du kan vända dig till {ARN}. " + {"ja": "Vi deltar i nämndens prövning.", "nej": "Vi deltar inte i nämndens prövning."}.get(t["arn"], "")]),
        ("Ångerblankett", [FORM[0], f"Till: {who}, {MAIL}", *FORM[1:]]),
    ]


def written(x, o: dict) -> str:
    """For the order mail. tests/parity.py knows the first line."""
    return "Villkor för ditt köp\n\n" + "\n\n".join(f"{h.upper()}\n" + "\n".join(p) for h, p in _intro(x) + rights(x, _own(x, "/angra", o), o))


def _own(x, path: str, o: dict) -> str:
    return f"{x.cfg.shop_url}{path}?o={o['ref']}&t={o['token']}"


def _intro(x) -> list[tuple[str, list[str]]]:
    t = terms(x)
    known = [("", t["company"] or "Näfveqvarns Slab & Wood Shop"), ("Organisationsnummer: ", t["orgnr"]), ("Momsnummer: ", t["vat"]), ("Säte: ", t["seat"]),
             ("Adress: ", t["address"]), ("Telefon: ", PHONE), ("E-post: ", MAIL)]
    return [("Kontakt", [a + b for a, b in known if b]),
            ("Köp och hämtning", [
                "Priserna i webbutikens kassa är i svenska kronor och inklusive moms. Du betalar med de betalsätt som visas hos Stripe.",
                "Varan hämtas i den butik du väljer. Vi levererar inte. " + (t["ready"] or "Vi hör av oss när den är klar att hämta.")
                + " Den ska vara klar senast 30 dagar efter köpet, om vi inte har kommit överens om något annat.", *filter(None, [t["extra"]])])]


# ---------- deadlines ----------
def _easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    n = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * n) // 451
    month, day = divmod(h + n - 7 * m + 114, 31)
    return date(y, month, day + 1)


def _free_day(d: date) -> bool:
    """Weekends, holidays, and the three eves that count as holidays (lag 1930:173)."""
    e = (d - _easter(d.year)).days
    return d.weekday() > 4 or (d.month, d.day) in ((1, 1), (1, 6), (5, 1), (6, 6), (12, 24), (12, 25), (12, 26), (12, 31)) or e in (-2, 1, 39) \
        or d.month == 6 and 19 <= d.day <= 25 and d.weekday() == 4


def last_day(from_ms: int, days: int) -> str:
    d = date.fromisoformat(js.today(from_ms)) + timedelta(days)
    while _free_day(d):
        d += timedelta(1)
    return d.isoformat()


def _over(x, o: dict | None, day: str) -> str:
    """The last day to undo, if the message came after it."""
    end = last_day(o["collected"], terms(x, o)["days"]) if o and o.get("collected") else ""
    return end if end and day > end else ""


def _clock(ms: int) -> str:
    """'28 december 2026 kl. 14:05:09' in Sweden."""
    s = ms // 1000 + js.offset(ms) * 3600
    return f"{js.sv_date(js.today(ms))} kl. {s // 3600 % 24:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


# ---------- cases ----------
def cases(x, order: int) -> list[dict]:
    return x.store.query("CASE", prefix=key(order) + "#")


def _flag(rows) -> str:
    """What the list of orders shows while somebody waits for an answer."""
    kinds = {c["kind"] for c in rows if c["status"] == NEW}
    return UNDO if UNDO in kinds else CLAIM if kinds else ""


def _tx(x, fn):
    try:
        return x.store.tx(fn)
    finally:
        x.forget()


def _mark(o: dict, flag: str):
    old = "#case = :old" if o.get("case") else "(attribute_not_exists(#case) OR #case = :old)"
    return update("ORDER", key(o["id"]), "SET #case = :flag", f"#hidden = :zero AND {old}", flag=flag, zero=0, old=o.get("case") or "")


def register(x, o: dict, kind: str, name: str, email: str, what: str = "", wish: str = "", by: str = SELF, day: str = "") -> dict:
    """Saves the message before any mail is tried. Undoing the same purchase twice is one message.
    day: when the customer told the staff, if that was not today."""
    n, resend = x.store.next_id("case"), by == SELF and x.store.allow(f"r!{o['id']}", 10, HOUR, sliding=False)

    def fn():
        c = orders.by_id(x, o["id"])
        if not c or c.get("hidden") or c["kind"] != "order":
            raise Bad("Finns inte längre", 404)
        rows = cases(x, c["id"])
        old = next((r for r in rows if r["kind"] == kind and r["status"] == NEW and (kind == UNDO or (r["what"] if r["by"] == SELF else r["note"]) == what)), None)
        now = x.now()
        if old and by != SELF:             # staff add what they heard, and an earlier day counts
            note = old["note"] if what in old["note"] else "\n".join(filter(None, [old["note"], what]))
            first = min(old["day"], day or js.today(now))
            if (note, first) == (old["note"], old["day"]):
                return [], old
            in_time = kind == UNDO and _over(x, c, old["day"]) and not _over(x, c, first)  # the customer was told that it was too late
            return [update("CASE", f"{key(c['id'])}#{key(old['id'])}", "SET #note = :note, #day = :day", "#status = :ny", note=note, day=first, ny=NEW),
                    *([job(now, "case", 14, order=c["id"], case=old["id"])] if in_time and not c["test"] else [])], {**old, "note": note, "day": first}
        # A corrected address gets the receipt, and so does the customer's own message after one that staff wrote down.
        at = old and (old.get("at") or (now if old["by"] != SELF else 0))
        if old and resend and (old["name"], old["email"], old.get("at") or 0) != (name, email, at):
            return [update("CASE", f"{key(c['id'])}#{key(old['id'])}", "SET #name = :name, #email = :email, #at = :at", "#status = :ny", name=name, email=email, at=at, ny=NEW),
                    *([] if c["test"] else [job(now, "case", 14, order=c["id"], case=old["id"])])], {**old, "name": name, "email": email, "at": at}
        if old:
            return [], old
        r = {"id": n, "order": c["id"], "kind": kind, "created": now, "name": name, "email": email, "what": what, "wish": wish, "by": by, "status": NEW, "answer": "", "closed": 0,
             "note": what if by != SELF else "", "day": day or js.today(now)}
        if by != SELF:
            r["what"] = ""                 # what staff write down is for the staff
        more = {"ttl": now // 1000 + 30 * 86400} if c["test"] else {}
        ops = [put("CASE", f"{key(c['id'])}#{key(n)}", {**r, **more}), _mark(c, _flag([*rows, r]))]
        if not c["test"]:                  # never for a test order: anyone can write any address there
            ops += [job(now, k, 14, order=c["id"], case=n) for k in ("case", "case_shop")]
        return ops, r
    r = _tx(x, fn)
    x.kick()
    return r


def answer(x, order: int, n: int, status, words: str) -> None:
    if status not in (NEW, DONE, NO):
        raise Bad("Ogiltig status")
    if status == NO and not words:
        raise Bad("Skriv varför, så att kunden får veta")

    def fn():
        o, rows = orders.by_id(x, order), cases(x, order)
        r = next((r for r in rows if r["id"] == n), None)
        if not o or o.get("hidden") or not r:
            raise Bad("Finns inte längre", 404)
        if r["status"] == status:
            raise Bad("Någon annan har redan svarat. Ladda om sidan.", 409)
        if (status == NO or status == DONE and words and r["kind"] == CLAIM) and not terms(x)["arn"]:  # an answer to a claim can be a partial no
            raise Bad("Välj först under Villkor och returer om ni deltar i ARN:s prövning. Lagen kräver att kunden får veta det när ni säger nej, även delvis.")
        now = {**r, "status": status, "answer": words, "closed": 0 if status == NEW else x.now()}
        ops = [update("CASE", f"{key(order)}#{key(n)}", "SET #status = :status, #answer = :answer, #closed = :closed", "#status = :old",
                      status=status, answer=words, closed=now["closed"], old=r["status"]), _mark(o, _flag([now if c is r else c for c in rows]))]
        if words and not o["test"]:
            ops.append(job(x.now(), "case_answer", 14, order=order, case=n))
        return ops, None
    _tx(x, fn)
    x.kick()


# ---------- mails ----------
def _when(r: dict) -> str:
    at = r.get("at") or (r["created"] if r["by"] == SELF else 0)  # staff know the day, not the minute
    return _clock(at) + ", svensk tid" if at else js.sv_date(r["day"])


def _said(r: dict, ref: str) -> str:
    return "\n".join(filter(None, [f"Mottaget: {_when(r)}", f"Ordernummer: {ref}" if ref else "", f"Namn: {r['name']}" if r["name"] else "", f"E-post: {r['email']}",
                                   "Meddelande: Jag ångrar köpet." if r["kind"] == UNDO else "", f"Ditt meddelande: {r['what']}" if r["what"] else "", f"Önskemål: {r['wish']}" if r["wish"] else ""]))


def _next(x, o: dict | None, day: str) -> str:
    """What the customer does now. Staff may have forgotten to press Hämtad, so nobody is told that nothing was collected."""
    if end := _over(x, o, day):
        return f"Tiden för att ångra köpet gick ut den {js.sv_date(end)}. Vi läser ditt meddelande ändå och svarar om vi kan ta emot varan. Skicka inte tillbaka den innan dess."
    when = "inom 14 dagar från att du ångrade dig. Vi betalar tillbaka när vi har fått den eller du har visat att den är skickad."
    return f"Lämna eller skicka tillbaka varan {when}" if o and o["status"] == FETCHED else \
        f"Har du inte hämtat varan behöver du inte göra något mer. Har du hämtat den lämnar eller skickar du tillbaka den {when}"


def _due(day: str) -> str:
    return (date.fromisoformat(day) + timedelta(14)).isoformat()


def send(x, j: dict, o: dict, out) -> None:
    """out is market._mail. Mails about something that is gone are not sent."""
    kind, why = j["kind"], "Du får det här för att du har handlat i vår webbutik."
    link = {"t": "Öppna beställningen", "url": f"{x.cfg.admin_url}/#/orders/{o['id']}"}
    if kind.startswith("refund"):
        r = x.store.get("REFUND", f"{key(o['id'])}#{j['refund']}")
        if not r:
            return
        kr = js.thousands(r["amount"], " ") + " kr"
        if kind == "refund_failed":
            return out(x, mail.own(x), f"Återbetalningen misslyckades: {o['ref']}", {
                "heading": "Återbetalningen misslyckades", "image": "", "why": "Du får det här för att du sköter webbutiken.", **({} if o["hidden"] else {"button": link}),
                "body": f"{kr} till order {o['ref']} kom inte fram till kunden. Pengarna går tillbaka till ert Stripe-konto. Kom överens med kunden om ett annat sätt att betala."})
        return out(x, o["email"], f"Återbetalning för order {o['ref']}", {
            "heading": "Vi har skickat dina pengar", "why": why,
            "body": f"Vi har betalat tillbaka {kr} för {o['product_name']}, order {o['ref']}.\n\nPengarna går till samma betalsätt som du använde. Det brukar ta 5–10 bankdagar. "
                    "Har du nyss betalat kan köpet i stället försvinna från ditt kontoutdrag."})
    known = bool(j.get("case"))
    # Without a known order anybody may have typed this address, so nothing that was typed is sent to it, only a number of the right form.
    r = x.store.get("CASE", f"{key(o['id'])}#{key(j['case'])}") if known else {
        "kind": j["about"], "created": j["created"], "day": js.today(j["created"]), "by": SELF, "name": "", "email": o["email"], "what": "", "wish": ""}
    if not r:
        return
    if known and js.ascii_lower(r["email"]) != js.ascii_lower(o["email"]):
        r = {**r, "name": "", "what": "", "wish": ""}
    undo, ref = r["kind"] == UNDO, o["ref"] if known else j["said"]
    if kind == "case_shop" and not known:
        return out(x, mail.own(x), f"{r['kind']}: köpet hittades inte", {
            "heading": "En kund har ångrat ett köp" if undo else "En kund har reklamerat en vara", "image": "", "button": {**link, "t": "Öppna meddelandet"}, "why": "Du får det här för att du sköter webbutiken.",
            "body": f"Uppgifterna stämmer inte med någon beställning. Leta upp köpet och kontakta kunden.\n\nMottaget: {_when(r)}\n\n" +
                    (f"Meddelandet gäller ändå. Betala tillbaka senast {js.sv_date(_due(r['day']))}. Har kunden hämtat varan får ni vänta tills den är tillbaka." if undo else "Svara kunden så snart ni kan.")})
    if kind == "case_shop":
        end = _over(x, o, r["day"]) if undo else ""
        return out(x, mail.own(x), f"{r['kind']}: {o['product_name']}", {
            "heading": "En kund har ångrat sitt köp" if undo else "En kund har reklamerat en vara", "image": "", "button": link, "why": "Du får det här för att du sköter webbutiken.",
            "body": f"Ordernummer: {o['ref']}\nProdukt: {o['product_name']}\nMottaget: {_when(r)}\n\n" +
                    (f"Meddelandet kom efter sista dagen, {js.sv_date(end)}. Ni bestämmer själva om ni tar emot varan. Svara kunden." if end else
                     f"Betala tillbaka senast {js.sv_date(_due(r['day']))}. Har kunden hämtat varan får ni vänta tills den är tillbaka." if undo else "Svara kunden så snart ni kan.")})
    if kind == "case":
        return out(x, r["email"], f"Vi har fått ditt meddelande{' om order ' + ref if ref else ''}", {
            "heading": "Vi har fått ditt meddelande", "why": why,
            "body": f"Det här är ditt kvitto på att vi har tagit emot meddelandet.\n\n{_said(r, ref)}\n\n" +
                    (_next(x, o if known else None, r["day"]) if undo else "Vi svarar så snart vi kan. Skicka gärna bilder på felet genom att svara på det här mejlet.") +
                    f"\n\nFrågor? Ring {PHONE} eller mejla {MAIL}."})
    board = r["status"] == NO or not undo  # a claim can also be refused in part
    out(x, r["email"], f"Svar om order {o['ref']}", {
        "heading": "Svar från butiken", "why": why,
        "body": r["answer"] + (f"\n\nÄr du inte nöjd med beslutet kan du vända dig till {ARN}. " +
                               {"ja": "Vi deltar i nämndens prövning.", "nej": "Vi deltar inte i nämndens prövning."}.get(terms(x)["arn"], "") if board else "") +
                f"\n\nFrågor? Ring {PHONE} eller mejla {MAIL}."})


# ---------- the customer's pages ----------
def _field(label, name, value, kind="text", most=100, ac="", need=True) -> str:
    return (f'<label class="fld"><span>{label}</span><input type="{kind}" name="{name}" value="{esc(value)}" maxlength="{most}"'
            f'{" required" if need else ""}{f" autocomplete={ac}" if ac else ""}></label>')


CALL = f'<a class="u nb" href="tel:0707818046">{PHONE}</a>, <a class="u" href="mailto:{MAIL}">{MAIL}</a>'
ROBOT = '<div class="hp" aria-hidden="true"><label>Lämna tomt<input name="webb" tabindex="-1" autocomplete="off"></label></div>'


def _p(s: str) -> str:
    s = esc(s).replace(PHONE, f'<a class="u nb" href="tel:0707818046">{PHONE}</a>').replace(MAIL, f'<a class="u" href="mailto:{MAIL}">{MAIL}</a>')
    s = s.replace("Ångra avtalet här", '<a class="u" href="/angra">Ångra avtalet här</a>').replace("sidan Reklamera", 'sidan <a class="u" href="/reklamera">Reklamera</a>')
    return f"<p>{s.replace(chr(10), '<br>')}</p>"


def _terms_page(x, simple) -> Page:
    body = '<div class="btns val"><a class="btn" href="/angra">Ångra avtalet här</a><a class="btn o" href="/reklamera">Reklamera en vara</a></div>'
    return simple(x, "Köpvillkor", "Köpvillkor och returer", body + "".join(f'<section class="vk"><h2 class="d">{h}</h2>{"".join(map(_p, p))}</section>' for h, p in _intro(x) + rights(x)))


def _err(e: str) -> str:
    return f'<p class="msg" id="fel" tabindex="-1" role="alert" data-fel>{esc(e)}</p>' if e else ""


def _undo_form(x, simple, f: dict, err="", code=200, o: dict | None = None) -> Page:
    t = terms(x, o)
    return simple(x, "Ångra avtalet", "Ångra avtalet här", f'<p class="lead">Fyll i uppgifterna, så visar vi vad som gäller innan du bekräftar.</p>{_err(err)}'
                  f'<form class="arende" method="post" action="/angra#fel">{ROBOT}<input type="hidden" name="t" value="{esc(f["t"])}">'
                  f'{_field("Ordernummer", "order", f["order"], most=20, ac="off")}{_field("Namn", "namn", f["namn"], ac="name")}{_field("E-post för ditt kvitto", "epost", f["epost"], "email", 200, "email")}'
                  f'<button class="btn xl">Fortsätt</button></form><p class="mut">Ordernumret börjar med NS och står i mejlet om din beställning. Du har {t["days"]} dagars ångerrätt från dagen du hämtar varan. '
                  f'<a class="u" href="/kopvillkor">Läs villkoren</a></p><p class="mut">Hellre prata med oss? {CALL}</p>', code)


def _hidden(f: dict) -> str:
    return "".join(f'<input type="hidden" name="{k}" value="{esc(f[k])}">' for k in ("order", "namn", "epost", "t"))


def _undo_check(x, simple, f: dict, o: dict | None) -> Page:
    rows = [("Ordernummer", f["order"]), ("Vara", o["product_name"] if o else ""), ("Namn", f["namn"]), ("Kvittot skickas till", f["epost"])]
    note = "" if o else '<p class="msg">Vi hittar ingen beställning med det numret och den e-postadressen. Kontrollera uppgifterna. Stämmer de skickar du ändå, så letar vi upp köpet.</p>'
    return simple(x, "Ångra avtalet", "Vill du ångra köpet?", f'{note}<ul class="spec">{"".join(f"<li><span>{a}</span><b class=\"b\">{esc(b)}</b></li>" for a, b in rows if b)}</ul>'
                  f'<form class="arende" method="post" action="/angra">{ROBOT}{_hidden(f)}<button class="btn xl" name="bekrafta" value="1">Bekräfta att jag ångrar avtalet</button></form><p>{_next(x, o, js.today(x.now()))}</p>'
                  f'<form class="arende" method="post" action="/angra">{_hidden(f)}<button class="btn o" name="andra" value="1">Ändra uppgifterna</button></form>')


def _claim_form(x, simple, f: dict, err="", code=200) -> Page:
    wishes = "".join(f'<option{" selected" if f["vill"] == w else ""}>{w}</option>' for w in WISHES)
    return simple(x, "Reklamera", "Reklamera en vara", f'<p class="lead">Berätta vad som är fel, så hjälper vi dig.</p>{_err(err)}'
                  f'<form class="arende" method="post" action="/reklamera#fel">{ROBOT}<input type="hidden" name="t" value="{esc(f["t"])}">'
                  f'{_field("Ordernummer, om du har det", "order", f["order"], most=20, ac="off", need=False)}{_field("Namn", "namn", f["namn"], ac="name")}{_field("E-post", "epost", f["epost"], "email", 200, "email")}'
                  f'<label class="fld ta"><span>Vad är fel, och när märkte du det?</span><textarea name="fel" required maxlength="2000">{esc(f["fel"])}</textarea></label>'
                  f'<label class="fld"><span>Vad vill du helst?</span><select name="vill">{wishes}</select></label><button class="btn xl">Skicka reklamationen</button></form>'
                  f'<p class="mut">Du kan reklamera i tre år. <a class="u" href="/kopvillkor">Läs vad som gäller</a></p><p class="mut">Hellre prata med oss? {CALL}</p>', code)


def _receipt(x, simple, r: dict, ref: str, o: dict | None) -> Page:
    undo, silent = r["kind"] == UNDO, bool(o and o["test"])
    told = ("Det här är en testorder, så inget mejl skickas." if silent else "Spara den här sidan som kvitto." if not x.cfg.local and not x.conf("mail").get("ready")
            else f"Vi skickar ett kvitto till {r['email']}.")
    return simple(x, "Mottaget", "Vi har fått ditt meddelande", f'<p class="lead">{esc(told)}</p><p class="kvitto">{esc(_said(r, ref)).replace(chr(10), "<br>")}</p>'
                  f'<p>{_next(x, o, r["day"]) if undo else "Vi svarar så snart vi kan."}</p><p>Frågor? {CALL}</p>')


def _find(x, f: dict) -> dict | None:
    """Only for whoever knows the order's own link, or both its number and its address."""
    o = orders.by_token(x, f["order"], f["t"]) if f["t"] else None
    if not o and f["order"]:
        o = orders.by_ref(x, f["order"])
        if o and (not o["email"] or js.ascii_lower(o["email"]) != js.ascii_lower(f["epost"])):
            o = None
    return o if o and o["kind"] == "order" and not o.get("hidden") and o["status"] != WAITING else None


def _fields(b: Query) -> dict:
    f = {k: js.cut(js.trim(js.string(b.get(k))), n) for k, n in (("namn", 100), ("epost", 200), ("order", 20), ("t", 60), ("fel", 2000), ("vill", 30))}
    ref = re.sub(f"[{js.WS}]", "", f["order"]).upper()
    f["order"] = "NS-" + ref if re.fullmatch("[0-9A-F]{8}", ref) else ref
    return f


def get(x, path: str, q: Query, simple) -> Page:
    if path == "/kopvillkor":
        return _terms_page(x, simple)
    f = _fields(q)
    o = orders.by_token(x, q.get("o"), q.get("t"))
    if o:
        f |= {"order": o["ref"], "namn": o["name"], "epost": o["email"], "t": o["token"]}
    return _undo_form(x, simple, f, o=o) if path == "/angra" else _claim_form(x, simple, f)


def post(x, path: str, b: Query, simple, new_order) -> Page:
    f, undo = _fields(b), path == "/angra"
    form = _undo_form if undo else _claim_form
    if b.get("webb"):                      # only robots fill in the hidden field
        return Page(303, to=path)
    if undo and b.get("andra") == "1":
        return _undo_form(x, simple, f, o=_find(x, f))
    if not f["namn"] or not ADDRESS.fullmatch(f["epost"]) or (undo and not f["order"]) or (not undo and not f["fel"]):
        return form(x, simple, f, "Fyll i alla rutor och en giltig e-postadress.", 400)
    if "://" in f["namn"] or "www." in f["namn"].lower():  # the receipt goes to a typed address, so it may not carry a link
        return form(x, simple, f, "Kontrollera namnet.", 400)
    if f["vill"] not in WISHES:
        f["vill"] = WISHES[-1]
    o = _find(x, f)
    if undo and b.get("bekrafta") != "1":
        return _undo_check(x, simple, f, o)
    # A known customer may always undo. Strangers are counted together, but can never use up a known customer's tries.
    allow = lambda k, most: x.store.allow(k, most, HOUR, sliding=False)
    if not (undo or allow(f"r?{o['id']}", 10) if o else allow("r" + js.ascii_lower(f["epost"]), 5) and allow("r*undo" if undo else "r*claim", 40)):
        return form(x, simple, f, f"Vi har fått många meddelanden på kort tid. Ring {PHONE} eller mejla {MAIL}, det gäller lika mycket.", 429)
    kind = UNDO if undo else CLAIM
    if o:
        r = register(x, o, kind, f["namn"], f["epost"], "" if undo else f["fel"], "" if undo else f["vill"])
        return _receipt(x, simple, r, o["ref"], o)
    said = f"{kind.upper()}\nOrdernummer enligt kunden: {f['order'] or 'saknas'}" + ("\nJag ångrar köpet." if undo else f"\n{f['fel']}\nÖnskemål: {f['vill']}")
    if undo:
        said += f"\n\nStämmer köpet betalar ni tillbaka senast {js.sv_date(_due(js.today(x.now())))}."
    row = new_order(x, kind="question", name=f["namn"], email=f["epost"], message=said)
    number = f["order"] if re.fullmatch("NS-[0-9A-F]{8}", f["order"]) else ""
    orders.question(x, row, [job(x.now(), k, 14, order=row["id"], about=kind, said=number) for k in ("case", "case_shop")])
    log("INFO", "case_without_order", kind=kind)
    return _receipt(x, simple, {"kind": kind, "created": x.now(), "day": js.today(x.now()), "by": SELF, "name": f["namn"], "email": f["epost"], "what": "" if undo else f["fel"], "wish": "" if undo else f["vill"]}, f["order"] or "saknas", None)


# ---------- the admin app ----------
def _detail(x, o: dict) -> dict:
    t, got = terms(x, o), o.get("collected") or 0
    return {"left": refunds.left(o), "refunded": refunds.back(o), "test": o["pay"] == "Test", "collected": got, "fetched": bool(got) or o["status"] == FETCHED, "free": t["free"], "days": t["days"], "last": last_day(got, t["days"]) if got else "",
            "refunds": [{k: r[k] for k in ("id", "amount", "status", "created", "by", "why")} for r in sorted(refunds.rows(x, o["id"]), key=lambda r: r["created"])],
            "cases": [{**{k: c[k] for k in ("id", "kind", "created", "name", "email", "what", "wish", "by", "status", "answer", "closed", "note", "day")},
                       "due": _due(c["day"]), "late": c["kind"] == UNDO and bool(_over(x, o, c["day"]))} for c in cases(x, o["id"])]}


def manage(x, m: str, parts: list[str], b: dict, me: dict) -> ApiResult | None:
    if parts == ["terms"]:
        if m == "PUT":
            _save_terms(x, b)
            x.forget()
        if m in ("GET", "PUT"):
            return ApiResult(terms(x))
    if parts[0] != "returns" or len(parts) not in (2, 3):
        return None
    o, what = orders.by_id(x, js.ident(parts[1])), parts[2] if len(parts) == 3 else ""
    if not o or o.get("hidden") or o["kind"] != "order":
        raise Bad("Finns inte längre", 404)
    if m == "GET" and not what:
        if any(r["status"] == refunds.ASKED for r in refunds.rows(x, o["id"])):
            try:
                refunds.sync(x, o)
            except Exception as e:         # the order must open even when Stripe is down
                log("INFO", "refund_check_failed", ref=o["ref"], error=type(e).__name__)
            o = orders.by_id(x, o["id"]) or o
        return ApiResult(_detail(x, o))
    if m == "POST" and what == "refund":
        r = refunds.give(x, o, b.get("amount"), b.get("seen"), me["username"])
        o = orders.by_id(x, o["id"]) or o
        if r["status"] not in refunds.GONE and not refunds.left(o):
            if js.truthy(b.get("restock")) and o["status"] != CANCELLED:
                orders.set_status(x, o["id"], CANCELLED)
            for c in cases(x, o["id"]):    # all the money is on its way, so nobody waits for an answer about undoing
                if c["kind"] == UNDO and c["status"] == NEW:
                    answer(x, o["id"], c["id"], DONE, "")
        return ApiResult({"status": r["status"]})
    if m == "POST" and what == "case":     # by phone, by mail or in the shop: that counts just as much
        kind = {"undo": UNDO, "claim": CLAIM}.get(b.get("kind"))
        if not kind:
            raise Bad("Ogiltigt val")
        if o["status"] == WAITING:
            raise Bad("Kunden betalar just nu. Vänta tills betalningen är klar.")
        now = js.today(x.now())
        day = js.string(b.get("day")) or now
        try:
            ok = o["created"][:10] <= date.fromisoformat(day).isoformat() <= now
        except ValueError:
            ok = False
        if not ok:
            raise Bad("Välj en dag från köpet till och med i dag")
        register(x, o, kind, o["name"], o["email"], text(b.get("what"), "Texten", 2000, kind == CLAIM), by=me["username"], day=day)
        return ApiResult()
    if m == "PUT" and what == "case":
        answer(x, o["id"], js.ident(b.get("id")), b.get("status"), text(b.get("answer"), "Svaret", 2000))
        return ApiResult()
    raise Bad("Går inte", 405)
