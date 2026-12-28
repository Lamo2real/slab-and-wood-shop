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

Nothing here talks to AWS. The first visit to the admin app creates the first account. The shop is open from the start; until Stripe is connected the checkout is in test mode.

Settings are environment variables: `PORT`, `DATA_DIR`, `SHOP_HOST`, `ADMIN_HOST`, `HTTPS`, `SECRET_KEY`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `MAIL_FROM`.

## Change how it looks

Edit `app/theme.css` or `app/make_views.py`, then run `python3 app/make_views.py`. The files in `app/views/` and `app/public/style.css` are generated, so never edit them directly.

## Sales and discounts

`app/slab/sale.py` handles sale prices on one, several or all products. The struck-through price is the lowest one from the 30 days before the sale, as Swedish law requires, so price changes are logged. Discount codes live in `app/slab/market.py` and are taken off the sale price.

## Orders that wait for payment

An order keeps the plank off the shelf while the customer pays, for about half an hour. The cookie `kop` lets the same browser find its own unfinished order again. Staff can end one with Avsluta köpet under Beställningar: Stripe decides if it was paid. If the key is dead and an hour has passed since the payment page closed, staff look up the order at Stripe and choose themselves.

## Returns, complaints and refunds

`app/slab/returns.py` holds the terms, the customer pages `/angra`, `/reklamera` and `/kopvillkor`, and the cases staff answer. `app/slab/refunds.py` sends money back through Stripe. The rules follow distansavtalslagen (2005:59), with the withdrawal function required since 19 June 2026, and konsumentköplagen (2022:260). The shop sets its own terms under Villkor och returer and can only be kinder than the law. Company details left empty there are missing on the page.

A refund is written down before Stripe is asked, and always asked for with the same key, so a lost answer or a second press never pays twice. The worker checks unsettled refunds. The Stripe key needs Charges and Refunds: Write.

This part exists only in Python. The Node files lack it, and `app/tests/parity.py` cuts the terms out of the order mail before it compares.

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
3. Add the mailbox as the SecureString `/slabwood/prod/smtp`: `{"host":"","port":465,"user":"","pass":"","from":""}`. Until then no mail is sent; mails about paid orders and questions wait up to 14 days, also when the mail server is down or refuses the login. The shop's own notices go to the address in `from`. Without a mailbox a forgotten password needs a colleague who makes a link under Konton. If the only owner is locked out: add this mailbox, then ask for a new link on the login page.
4. Connect Stripe in the admin app.

### Search engines, and the shop's own address

The shop is open from the first deploy. Until Stripe is connected the checkout is in test mode: it says so, and no money is taken. The shop can be closed and opened under Betalning in the admin app, and disconnecting Stripe closes it. Connecting Stripe again does not open it: press Öppna butiken.

Change the `default` in `infra/variables.tf` through a pull request:

- `search_visible`: search engines may show the shop.
- `domain`: then add the records from the Terraform output `certificate_records` by hand where the DNS is. When the certificate is issued, set `domain_live`, and point the domain, `www` and `admin` to CloudFront.
- Links to the former site keep working: `OLD` in `app/slab/shop.py` leads each old address to the page that replaced it.
- `zone_id`: leave it empty. The pipeline has no rights in Route 53, so every deploy would fail. To use it, a person with admin access must first give the role in `infra/bootstrap` rights to that one zone.

### Restore the database

Needs a person with admin access, who works in AWS CloudShell. The worker runs every minute, so it must be stopped before it sees the old data.

1. Close the shop in the admin app. Through a pull request, set `state = "DISABLED"` on `aws_cloudwatch_event_rule.tick` in `infra/lambda.tf`. Turning it off by hand is undone by the next deploy.
2. Restore to a new table, for example `slabwood-prod-2`, from the last 35 days.
3. In `infra/bootstrap`, add the new table's name to the statements `Tables` and `NoCustomerData`, and apply it. The pipeline only has rights to the exact name `slabwood-prod`.
4. The restored table does not know that the shop was closed. Close it there before any deploy uses it:

   ```bash
   aws dynamodb update-item --table-name slabwood-prod-2 --key '{"pk":{"S":"SETTING"},"sk":{"S":"stripe"}}' \
     --update-expression 'SET #c = :one' --expression-attribute-names '{"#c":"closed"}' --expression-attribute-values '{":one":{"N":"1"}}'
   ```

5. In `infra/`, with no deploy running: `terraform init` as below, `terraform state rm aws_dynamodb_table.main`, `terraform import aws_dynamodb_table.main slabwood-prod-2`. Then merge a pull request that gives the table that name in `infra/data.tf`.
6. Right after that deploy, test the function `slabwood-prod-worker` with `{"job":"lockdown"}`. It closes the shop, signs everyone out, stops old login links, pauses campaigns and drops waiting mails.
7. Compare Stripe's payments with the orders. Everything after the restore point is lost, also who has unsubscribed: enter that again before a campaign is continued.
8. Remove `state = "DISABLED"` through a pull request, then open the shop.

### If a deploy stops halfway

Two errors come back in every later deploy until a person with admin access repairs Terraform's state in AWS CloudShell. First check that no deploy is running. In `infra/`:

```bash
terraform init -backend-config="bucket=<STATE_BUCKET>"
terraform untaint '<address>'       # "Instance cannot be destroyed": the resource was made, but a later step failed
terraform force-unlock <lock id>    # "Error acquiring the state lock": the deploy was cut off
```

Before `untaint`, check in the AWS console that the resource exists and works. Never remove `prevent_destroy`. Then start Deploy again.

## Private data

This repository is public. `scripts/secrets.sh` runs on every pull request and stops keys and private files. On AWS, secrets are kept in Systems Manager Parameter Store, never in the code, Terraform, the database or the logs.

On your computer, accounts, orders, subscribers and keys live in `app/data/`, which is never committed.
