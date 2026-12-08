# Putting Wanzam on Namecheap shared hosting

These steps use cPanel's **Setup Python App**. Replace `yourdomain.com` with your domain and `cpuser` with your
cPanel username (shown at the top right of cPanel).

## Before you start

- **Python 3.12 or newer is required** (Django 6.1 needs it). In cPanel open **Setup Python App** >
  **Create Application** and look at the Python version list. If the highest is 3.11 or lower, this version of the
  site can't run on that plan: ask Namecheap support to move you to a server with Python 3.12, or use a VPS.
- **Terminal:** you'll type a few commands. Use cPanel > **Terminal**, or SSH (cPanel > SSH Access).
- The domain should already point to the hosting, with an SSL certificate (cPanel > **SSL/TLS Status** > Run AutoSSL).

## 1. Build the package (on your computer)

```
.venv\Scripts\python deploy\build_package.py
```

This makes `dist\wanzam-namecheap-<date>.zip`. Add `--with-media` the first time if you want to upload the photos
you already have in `media\`. Your `.env`, database and virtualenv are never put in the zip.

## 2. Make the database

cPanel > **MySQL Databases**:
1. Create a database, e.g. `wanzam` (cPanel names it `cpuser_wanzam`).
2. Create a user, e.g. `wanzam`, with a strong password (cPanel names it `cpuser_wanzam`).
3. **Add user to database** and tick **ALL PRIVILEGES**.

## 3. Make the email address

cPanel > **Email Accounts** > Create, e.g. `no-reply@yourdomain.com`. Note its password. The site sends order and
parcel emails from it.

## 4. Create the Python app

cPanel > **Setup Python App** > **Create Application**:

| Field | Value |
|---|---|
| Python version | 3.12 (or the highest 3.12+ listed) |
| Application root | `wanzam` |
| Application URL | `yourdomain.com` (leave the path empty) |
| Application startup file | `passenger_wsgi.py` |
| Application Entry point | `application` |
| Passenger log file | `/home/cpuser/wanzam/logs/passenger.log` |

Click **Create**. Then, under **Environment variables**, click **Add variable**: name `PYTHONUTF8`, value `1`, and
**Save** (cPanel starts Python with a plain-English text setting otherwise, and characters like ₵ can break things).
At the top of the app page cPanel shows a command starting with `source /home/cpuser/virtualenv/...`:
copy it, you need it below.

## 5. Upload the files

cPanel > **File Manager**, in your home folder (`/home/cpuser`, **not** public_html):
1. **Upload** the zip.
2. Right-click it > **Extract** into `/home/cpuser`. Say yes to overwriting `wanzam/passenger_wsgi.py`.
3. Delete the zip.
4. Open `wanzam/`. **First install only:** rename `env-template.txt` to `.env`. (To see `.env` later, use
   **Settings** > tick **Show Hidden Files**.)
5. Edit `.env` and fill in every `CHANGE` value: domain, database name/user/password, email password, LetsFish keys.
   The `SECRET_KEY` is already a fresh random one. Keep `PAYSWITCH_TEST_MODE=true` until you've tested a payment.

## 6. Install and set up (Terminal)

```
source /home/cpuser/virtualenv/wanzam/3.12/bin/activate && cd /home/cpuser/wanzam
pip install -r requirements.txt
python manage.py check --deploy
python manage.py migrate
python manage.py createcachetable
python manage.py collectstatic --noinput
python manage.py createsuperuser
```

(Use the exact `source` command cPanel showed you.) Optional, to fill an empty shop with demo products,
delivery fees and coupons: `python manage.py seed_demo`.

**Removing the demo later** (after showing it to clients and store owners):

```
python manage.py remove_demo          # shows what would be removed, removes nothing
python manage.py remove_demo --yes    # removes it
```

This removes the demo accounts (`...@wanzam.com`), their stores and products and photos, and every order and
parcel linked to them, including test orders real people placed on demo products (the preview lists these).
Demo banners, contact numbers, hubs and the WELCOME10/FREESHIP coupons go too. Real stores, products, customers and
orders stay. Categories and delivery fees stay because real stores use them; add `--categories` (removes only
those no product uses) or `--delivery-rates` to remove them as well. Back up the database first
(cPanel > phpMyAdmin > Export) in case something real was mixed in.

Then go back to **Setup Python App** and click **Restart**. Open `https://yourdomain.com`; the admin is at
`https://yourdomain.com/admin/`. In the admin set the store name, logo and contact details under Site settings.

## 7. Scheduled jobs (cPanel > Cron Jobs)

Shared hosting can't keep a background worker running, so emails and texts are sent straight away during the
request (`BACKGROUND_TASKS=false`), and these jobs run from cron instead. Add each one as a cron job:

| How often | Command |
|---|---|
| Every 10 minutes (`*/10 * * * *`) | `bash /home/cpuser/wanzam/deploy/cron.sh check_payments` |
| Monthly, 1st at 06:00 (`0 6 1 * *`) | `bash /home/cpuser/wanzam/deploy/cron.sh make_invoices` |
| Daily at 03:00 (`0 3 * * *`) | `bash /home/cpuser/wanzam/deploy/cron.sh clearsessions` |

`check_payments` confirms Mobile Money payments whose customer closed the page before returning. `make_invoices`
bills business parcel accounts for last month. Output goes to `wanzam/logs/cron.log`. If your app uses a Python
other than 3.12, put `PY_VERSION=3.13 ` in front of `bash`. Cron uses the server's clock, which may not be Ghana time.

## 8. Payments

Give PaySwitch your live site and ask for live keys. The address customers come back to is
`https://yourdomain.com/payments/payswitch/return/`. Put the live keys in `.env`, set `PAYSWITCH_TEST_MODE=false`
and click **Restart**.

## Updating the site later

1. On your computer: `.venv\Scripts\python deploy\build_package.py`
2. Upload and extract it in `/home/cpuser` again, overwriting the files. Your `.env` and uploaded photos are kept
   (don't use `--with-media` for updates; it would overwrite photos with the same names).
3. In the Terminal:
   ```
   source /home/cpuser/virtualenv/wanzam/3.12/bin/activate && cd /home/cpuser/wanzam
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py collectstatic --noinput
   ```
4. **Restart** the app in Setup Python App.

After changing `.env`, always click **Restart**.

## Moving your existing data (optional)

To copy what's in your local database (products, stores, orders) instead of starting empty, run this on your computer:

```
.venv\Scripts\python manage.py dumpdata --natural-foreign --natural-primary -e contenttypes -e auth.permission -e admin.logentry -e sessions -e django_q -o data.json
```

Upload `data.json` to `/home/cpuser/wanzam/` and, after `migrate`, run `python manage.py loaddata data.json` in the
Terminal. Then delete `data.json` from the server (it contains customer details). Upload `media\` too
(`build_package.py --with-media`) so the photos match.

## If something goes wrong

- **"Internal Server Error" (plain page from the server):** the app didn't start. Read `wanzam/stderr.log`. A
  `UnicodeEncodeError` there means the `PYTHONUTF8=1` environment variable (step 4) is missing.
- **The site shows an error page:** read `wanzam/logs/passenger.log` (and `stderr.log` if there is one).
  Temporarily setting `DEBUG=true` + Restart shows the full error in the browser; turn it back off straight away.
- **"Bad Request (400)":** your domain is missing from `ALLOWED_HOSTS` in `.env`.
- **"CSRF verification failed" when signing in:** `CSRF_TRUSTED_ORIGINS` must list `https://yourdomain.com`
  (and the www version if you use it).
- **No styling:** run `python manage.py collectstatic --noinput` and Restart.
- **Photos missing:** `SERVE_MEDIA=true` in `.env`, and the files are in `wanzam/media/`.
- **Emails not arriving:** check the mailbox password and `EMAIL_HOST` (`mail.yourdomain.com`, port 465 with SSL).
  Add SPF/DKIM in cPanel > **Email Deliverability** so mail isn't marked as spam.
- **`pip install` fails on a package:** make sure the app uses Python 3.12+, then run the command again (shared
  servers sometimes time out).
