# Slab & Wood Shop

Web shop and admin app for Näfveqvarns Slab & Wood Shop. Swedish interface. Python with only the standard library and boto3, on AWS without servers.

| Folder | What it is |
| --- | --- |
| `app/slab/` | The shop and the admin app. The only Python code that runs on AWS |
| `app/dev/` | Runs the same code on your computer, with a pretend database |
| `app/admin/`, `app/public/`, `app/views/` | The admin app's pages, and the shop's files and pages |
| `app/tests/`, `app/app.test.js` | Tests |
| `infra/` | Everything on AWS, as Terraform |
| `tools/` | Used by the pipeline: build, CloudFront's key, check of the live site |
| `design/` | The page designs that the shop's pages are generated from |

## Run it

Needs Python 3.14 or later. The tests also need Node 24.

```bash
cd app
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt    # once
npm start            # shop http://localhost:4180, admin http://admin.localhost:4180
npm run demo         # open demo shop with pretend payments, http://localhost:4181
npm test
```

Nothing here talks to AWS. The first visit to the admin app creates the first account. The shop opens to customers when Stripe has been connected there.

Settings are environment variables: `PORT`, `DATA_DIR`, `SHOP_HOST`, `ADMIN_HOST`, `HTTPS`, `SECRET_KEY`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `MAIL_FROM`.

## Change how it looks

Edit `app/theme.css` or `app/make_views.py`, then run `python3 app/make_views.py`. The files in `app/views/` and `app/public/style.css` are generated, so never edit them directly.

## Sales and discounts

`app/slab/sale.py` handles sale prices on one, several or all products. The struck-through price is the lowest one from the 30 days before the sale, as Swedish law requires, so price changes are logged. Discount codes live in `app/slab/market.py` and are taken off the sale price.

## Statistics

`app/slab/stats.py` calculates and `app/admin/stats.js` shows. Only real, paid orders that are not cancelled count. The page opens on the current month.

## AWS

CloudFront receives every visit. Pictures, fonts and style come from S3, everything else from three Lambda functions: the shop, the admin app and a worker that runs every minute (payments and mail). All data is in one DynamoDB table.

Every change goes: branch, pull request, tests, merge. `main` only accepts pull requests that pass. A merge to `main` runs `.github/workflows/deploy.yml`: the same tests, build, Terraform, and last a check of the live site. To undo a change, revert its pull request. GitHub signs in to AWS with short-lived tokens, so no AWS keys are stored. `infra/bootstrap` was run once to allow that.

The pipeline uses the GitHub environment `production`:

| Name | Kind | What it is |
| --- | --- | --- |
| `AWS_ROLE_ARN`, `STATE_BUCKET` | variable | From `infra/bootstrap` |
| `ALERT_EMAIL` | secret | Gets the alarms. May be missing: then no alarm is mailed |

### After the first deploy

1. Confirm the email from AWS about alarms.
2. Open `/slabwood/prod/setup-link` in Systems Manager Parameter Store (region eu-north-1) and make the first account. The link is then deleted. For a new one, test the function `slabwood-prod-worker` in the AWS console with `{"job":"init","new_link":true}`.
3. Add the mailbox as the SecureString `/slabwood/prod/smtp`: `{"host":"","port":465,"user":"","pass":"","from":""}`. Until then no mail is sent.
4. Connect Stripe in the admin app.

### Opening the shop, and the shop's own address

Change the `default` in `infra/variables.tf` through a pull request:

- `launch_approved`: the shop can be opened in the admin app. Until then it is always closed.
- `search_visible`: search engines may show the shop.
- `domain`, and `zone_id` if its DNS is in Route 53. Otherwise add the records from the Terraform output `certificate_records` by hand. When the certificate is issued, set `domain_live`.

### Restore the database

Restore to a new table from the last 35 days, import it into Terraform as the main table, then run the worker with `{"job":"lockdown"}` before the shop uses it: that signs everyone out and stops old login links. Then compare Stripe's payments with the orders.

## Private data

This repository is public. `scripts/secrets.sh` runs on every pull request and stops keys and private files. On AWS, secrets are kept in Systems Manager Parameter Store, never in the code, Terraform, the database or the logs.

On your computer, accounts, orders, subscribers and keys live in `app/data/`, which is never committed.
