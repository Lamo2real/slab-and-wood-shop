# Slab & Wood Shop

Web shop and admin app for Näfveqvarns Slab & Wood Shop. Swedish interface. No dependencies: only Node 24 or later.

| Folder | What it is |
| --- | --- |
| `app/` | The shop and the admin app |
| `design/` | The page designs that the shop's pages are generated from |

## Run it

```bash
cd app
npm start            # shop http://localhost:4180, admin http://admin.localhost:4180
node demo.js         # open demo shop with pretend payments, http://localhost:4181
npm test
```

The first visit to the admin app creates the first account. The shop opens to customers when Stripe has been connected there.

## Change how it looks

Edit `app/theme.css` or `app/make_views.py`, then run `python3 app/make_views.py`. The files in `app/views/` and `app/public/style.css` are generated, so never edit them directly.

## Private data

Accounts, orders, subscribers and keys live in `app/data/`, which is never committed.

Settings are environment variables: `PORT`, `DATA_DIR`, `SHOP_HOST`, `ADMIN_HOST`, `HTTPS`, `SECRET_KEY`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `MAIL_FROM`.
