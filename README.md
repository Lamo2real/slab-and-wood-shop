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

## Sales and discounts

`app/sale.js` handles sale prices on one, several or all products. The struck-through price is the lowest one from the 30 days before the sale, as Swedish law requires, so price changes are logged. Discount codes live in `app/market.js` and are taken off the sale price.

## Statistics

`app/stats.js` calculates and `app/admin/stats.js` shows. Only real, paid orders that are not cancelled count. The page opens on the current month.

## AWS

Every change goes: branch, pull request, tests, merge. `main` only accepts pull requests that pass. GitHub signs in to AWS with short-lived tokens, so no AWS keys are stored. `infra/bootstrap` was run once to allow that.

## Private data

This repository is public. `scripts/secrets.sh` runs on every pull request and stops keys and private files. On AWS, secrets belong in Systems Manager Parameter Store, never in the code.


Accounts, orders, subscribers and keys live in `app/data/`, which is never committed.

Settings are environment variables: `PORT`, `DATA_DIR`, `SHOP_HOST`, `ADMIN_HOST`, `HTTPS`, `SECRET_KEY`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `MAIL_FROM`.
