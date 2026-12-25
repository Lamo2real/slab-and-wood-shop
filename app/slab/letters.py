"""The branded email. Tables and inline styles, because mail apps ignore most modern CSS."""
from __future__ import annotations

import re

from slab.js import WS, cut, string, sv_date, trim

_D = "'Slab Facett',Futura,'Century Gothic','Avenir Next',Helvetica,Arial,sans-serif"
_B = "Inter,Helvetica,Arial,sans-serif"
_TABLE = '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="'
_STYLE = (
    "@media(max-width:620px){.px{padding-left:22px!important;padding-right:22px!important}.h{font-size:30px!important}"
    ".code{font-size:27px!important;letter-spacing:2px!important}.hero{height:auto!important}}"
)


def esc(v) -> str:
    return re.sub("[&<>\"']", lambda m: f"&#{ord(m[0])};", string(v))


def worth(d: dict) -> str:
    return f"{d['value']} % rabatt" if d["kind"] == "percent" else f"{d['value']} kr rabatt"


def terms(d: dict) -> str:
    uses = d.get("max_uses")
    lines = [
        f"Gäller till och med {sv_date(d['ends'])}" if d.get("ends") else "",
        "Kan användas en gång" if d.get("subscriber_id") else "Kan bara användas en gång, först till kvarn" if uses == 1
        else f"Gäller de {uses} första köpen" if uses else "",
        "Gäller ditt första köp" if d.get("first_order") else "",
    ]
    return " ".join(s + "." for s in lines if s)


def _row(html: str, pad: str) -> str:
    return f'<tr><td class="px" style="padding:{pad}">{html}</td></tr>'


def _code(d: dict) -> str:
    return (
        f'{_TABLE}background:#F3E6CF;border:2px dashed #6B4226;border-radius:12px"><tr><td align="center" style="padding:24px 16px">'
        '<div style="font-weight:600">Din rabattkod</div>'
        "<div class=\"code\" style=\"font-family:Menlo,Consolas,'Courier New',monospace;font-weight:700;font-size:34px;line-height:1.3;"
        f'letter-spacing:3px;color:#6B4226;padding:6px 0">{esc(d["code"])}</div><div style="font-weight:600">{esc(worth(d))}</div>'
        f'<div style="font-size:14px;color:#665C4C;padding-top:4px">{esc(terms(d))}</div></td></tr></table>'
    )


def _button(b: dict, discount: dict | None) -> str:
    hint = (
        '<div style="text-align:center;font-size:14px;color:#665C4C;padding-top:10px">'
        "Rabatten läggs in åt dig i kassan när du går via knappen.</div>"
    )
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%"><tr><td align="center" bgcolor="#6B4226" '
        f'style="border-radius:8px"><a href="{esc(b["url"])}" style="display:block;padding:17px 24px;color:#FFF9F0;font-family:{_B};'
        f'font-weight:600;font-size:17px;text-decoration:none">{esc(b["t"])}</a></td></tr></table>{hint if discount else ""}'
    )


def _product(p: dict, src) -> str:
    price = esc(p["price"])
    if p.get("was"):  # sale price: the 30-day price struck through, the new one on a dark wooden tag
        price = (
            '<span style="display:inline-block;margin-top:4px;background:#6B4226;border-radius:6px;padding:5px 11px;color:#FFFFFF;font-size:19px">'
            f'<span style="color:#F0E2CB;font-size:13px;font-weight:400">30-dagarspris <s>{esc(p["was"])}</s></span><br>{price}</span>'
        )
    return (
        f'{_TABLE}border-top:1px solid #DDD2C0"><tr><td width="104" style="padding:14px 0"><a href="{esc(p["url"])}">'
        # Outlook for Windows cannot crop: with a height it would squash the picture.
        f'<!--[if mso]><img src="{src(p["image"])}" width="92" alt="" style="display:block;border:0"><![endif]--><!--[if !mso]><!-->'
        f'<img src="{src(p["image"])}" width="92" height="92" alt="" style="display:block;border:0;border-radius:8px;object-fit:cover"><!--<![endif]--></a></td>'
        f'<td style="padding:14px 0 14px 8px"><a href="{esc(p["url"])}" style="color:#2B211A;text-decoration:none;font-family:{_D};font-size:19px">'
        f'{esc(p["name"])}</a><div style="font-size:14px;color:#665C4C">{esc(p["size"])}</div><div style="font-weight:600">{price}</div></td></tr></table>'
    )


def render(m: dict, base: str) -> tuple[str, str]:
    """(html, text). base is "" in previews.

    m: subject, heading, body, image, discount, button {t, url}, products [{name, size, price, was, image, url}],
    address, unsub, why. All but heading and body may be missing.
    """
    def src(i: str) -> str:
        return esc(base + i if i.startswith("/") else i)

    d, button, products, unsub = m.get("discount"), m.get("button"), m.get("products") or [], m.get("unsub")
    address, why = m.get("address"), m.get("why")
    peek = f"{worth(d)} med koden {d['code']}. {terms(d)}" if d else cut(m["body"], 110)
    paragraphs = "".join(
        '<p style="margin:0 0 14px">' + esc(trim(p)).replace("\n", "<br>") + "</p>" for p in re.split(rf"\n[{WS}]*\n", m["body"])
    )
    logo = (
        f'<img src="{src("/img/seal.png")}" width="66" height="66" alt="" style="display:inline-block;border:0">'
        f'<div style="font-family:{_D};font-size:17px;padding-top:8px">Näfveqvarns Slab &amp; Wood Shop</div>'
    )
    hero = (
        f'<tr><td><img class="hero" src="{src(m["image"])}" width="600" alt="" '
        'style="display:block;width:100%;max-height:340px;object-fit:cover;border:0"></td></tr>'
    ) if m.get("image") else ""
    leave = f'<br><a href="{esc(unsub)}" style="color:#2B211A;font-weight:600">Avsluta prenumerationen</a>' if unsub else ""

    html = "\n".join([
        '<!DOCTYPE html><html lang="sv"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta name="color-scheme" content="light"><title>{esc(m.get("subject"))}</title>'
        f"<style>@font-face{{font-family:'Slab Facett';src:url({base}/font/SlabFacett.woff2) format('woff2');mso-font-alt:'Arial'}}{_STYLE}</style></head>",
        '<body style="margin:0;padding:0;background:#EFE7D8">'
        f'<div style="display:none;max-height:0;overflow:hidden">{esc(peek)}</div>',
        f'{_TABLE}background:#EFE7D8"><tr><td align="center" style="padding:24px 10px"><table role="presentation" width="600" cellpadding="0" '
        'cellspacing="0" style="width:100%;max-width:600px;background:#FFFDF8;border-radius:12px;overflow:hidden;color:#2B211A;'
        f'font-family:{_B};font-size:16px;line-height:1.6">',
        _row(logo, "30px 40px 24px").replace('style="padding', 'align="center" style="padding', 1),
        hero,
        _row(f'<h1 class="h" style="margin:0;font-family:{_D};font-weight:400;font-size:38px;line-height:1.15">{esc(m["heading"])}</h1>', "36px 40px 0"),
        _row(paragraphs, "16px 40px 6px"),
        _row(_code(d), "12px 40px 8px") if d else "",
        _row(_button(button, d), "18px 40px 34px") if button else "",
        _row("".join(_product(p, src) for p in products), "0 40px 26px") if products else "",
        '<tr><td class="px" align="center" style="background:#A3A992;padding:26px 40px;font-size:14px;line-height:1.6">'
        f"{esc(address)}<br>{esc(why)}{leave}</td></tr>",
        "</table></td></tr></table></body></html>",
    ])
    text = "\n\n".join(filter(None, [
        m["heading"],
        m["body"],
        f"DIN RABATTKOD: {d['code']}\n{worth(d)}. {terms(d)}" if d else "",
        f"{button['t']}: {button['url']}" if button else "",
        *(f"{p['name']}, " + (f"nu {p['price']} (30-dagarspris {p['was']})" if p.get("was") else p["price"]) + f"\n{p['url']}" for p in products),
        f"{string(address)}\n{string(why)}",
        f"Avsluta prenumerationen: {unsub}" if unsub else "",
    ]))
    return html, text
