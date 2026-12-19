# Wanzam marketplace

A multivendor e-commerce marketplace built with Django. Customers shop from many independent stores in one cart; vendors run their own store from a dashboard; admins approve vendors and oversee orders.

All code and design in this repository are original.

## Features

**Customers**
- Browse by category, search, filter (price, in stock, on sale) and sort
- Product pages with reviews and star ratings
- Session cart, checkout with delivery details (Ghana regions)
- Coupon codes, delivery fees by region, and a wishlist (heart on every product)
- Pay by **cash on delivery** or online through **Paystack** (MTN MoMo, Telecel Cash, AT Money, cards)
- Account page, order history, order tracking per item, cancel while pending
- Forgotten password reset by email (one-time link, expires in 3 days) and password change

**Vendors**
- Apply to open a store → admin approves
- Dashboard: earnings after commission, items to fulfil, low-stock alerts
- Payouts page: money ready to pay out, on hold and on the way, payout history with a statement per payout
- Add / edit / unlist products with a main photo and up to 8 more, sale prices and stock
- Options such as size or colour, each with its own stock and (optionally) its own price
- See only their own items in each order; move items Pending → Processing → Shipped → Delivered (or cancel, which restocks)

**Admins** (`/admin/`)
- Approve or suspend stores (suspending hides their products)
- Feature or unlist products, manage categories
- Orders with all items, mark cash orders as paid, cancel and restock
- Payment log for every Paystack attempt
- Vendor balances and payouts: see who is owed what, record each payout with its reference

**Built-in safety**
- Stock is locked while an order is placed, so the last unit can't be sold twice
- Prices always come from the database, never from the browser
- An order is marked paid only after Paystack's verify endpoint confirms it, never on the customer's return link alone
- Vendors can't see or change other vendors' products or orders

## Run it locally (Windows)

```powershell
cd C:\Users\yahaya\Documents\wanzam-store
.venv\Scripts\activate
copy .env.example .env          # then edit .env
python manage.py migrate
python manage.py createcachetable   # stores sign-in attempt counters
python manage.py seed_demo      # optional demo stores and products
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:8001
```

Open http://127.0.0.1:8001 (shop) and http://127.0.0.1:8001/admin/ (admin).

Setting up from scratch on another machine: `py -3.14 -m venv .venv`, then `.venv\Scripts\pip install -r requirements.txt`.

### Demo accounts (from `seed_demo`)

Password for all: `wanzam-demo-2026`. **Remove the demo before going live:** `python manage.py remove_demo` shows
what would go (demo accounts, stores, products, photos, banners, hubs, coupons and every order or parcel linked to
them); `python manage.py remove_demo --yes` removes it. Real data stays. See [DEPLOY-NAMECHEAP.md](DEPLOY-NAMECHEAP.md).

| Email | Role |
|---|---|
| customer@wanzam.com | Shopper |
| gadgets@wanzam.com | Vendor: Accra Gadget Hub |
| threads@wanzam.com | Vendor: Adinkra Threads |
| basket@wanzam.com | Vendor: Fresh Basket |
| glow@wanzam.com | Vendor: Glow Naturals |
| rider@wanzam.com | Delivery rider (Wanzam Parcels) |

## Order emails

| When | Customer | Vendor (their items only) | Team (`ORDER_NOTIFICATION_EMAILS`) |
|---|---|---|---|
| Cash-on-delivery order placed | Confirmation | New order | Copy |
| Online payment confirmed | Payment receipt | New paid order, ready to ship | Copy |
| Vendor marks an item shipped / delivered / cancelled | Update | – | – |
| Order cancelled (customer or admin) | Cancellation | Do not ship | – |

Online (Paystack) orders send nothing until payment is confirmed, so vendors never ship unpaid orders, and a payment confirmed twice (return page and scheduled check) emails once. Vendor emails go to the store's email, or the owner's if the store has none.

**In development** emails are saved as files in `sent_emails/` instead of being sent; open them in a text editor. **To really send**, set the SMTP values in `.env` (`EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`) from your email provider, and set `SITE_URL` to your public address so links in emails work. A failed send is logged and never blocks an order.

## Site settings (name, logo, contact, footer)

Admin → **Site settings** (also a button on the admin dashboard). One page holds:

- **Website name**: used in the header, footer, page titles, emails, text messages and payment descriptions.
  The `SITE_NAME` environment variable is only the starting value.
- **Logo**: upload a square PNG. It replaces the letter mark everywhere (shop, dashboards, sign-in, admin)
  and becomes the browser tab icon. Untick "show the name next to the logo" if the logo already has the name.
- **Contact**: email, WhatsApp number, address and opening hours (shown on the Contact page and in the footer).
- **Footer**: the "rights reserved" line and an optional "Designed by" credit with a link.
- **Contact phone numbers** (at the bottom of the page): each has a label such as "Customer care".
  They take turns in the top bar on every shop page and appear as a carousel on the Contact page.
  Tick "also on WhatsApp" to add a WhatsApp button. Untick "show" to hide a number without deleting it.

## Home page banners (slider)

Admin > Core > Banners. Each banner has:
- **Words:** a small label, a title and a subtitle.
- **Images:** a wide image (about 1600 x 600, with the text on the left) and an optional phone image (about 800 x 800).
- **Buttons:** up to two. Links must be a site path like `/shop/` or a full `https://` address.
- **Display:** an order number, an on/off switch, and optional "show from / show until" dates for campaigns.

If an image already has its own text on it, untick "show text": the whole banner then links to the button's address, and the title is read out to screen readers.

**How the slider behaves:**
- Changes slide every 6 seconds and pauses while the mouse is over it or it has keyboard focus.
- Arrows, dots, a pause button, swipe on phones and the arrow keys all work.
- Doesn't move by itself for visitors who turn off motion in their device settings.
- Without JavaScript, the first banner shows.
- With no banners, the original hero is shown.

## Product options and photos

On the product form vendors can add **options** (e.g. Size: S, M, L), each with its own stock and, if it costs
more or less, its own price.

- Customers must pick an option on the product page (sold-out options are shown crossed out). Product cards
  say "Choose size" instead of "Add to cart", and show "From ..." when options have different prices.
- The product's stock is the total of its available options, so listings, filters and stock badges keep working.
- Each option is a separate cart line ("Tee - M") and order item, its stock is locked at checkout like any product,
  and cancelling puts the units back on that option.
- A flash sale covers every option of the product at the sale price, and the options share its units.
- If a vendor removes or switches off an option that's in someone's cart, it drops out with a note.

**Photos:** a main photo plus up to 8 more, uploaded several at once; tick "Remove" to delete one. Each is limited to 4 MB.

## Coupons

Admin > Orders > Coupons. Customers type the code in the cart.

- **Kinds:** percent off items (with an optional "largest discount" cap), an amount off items, or free delivery.
- **Rules:** minimum spend, valid from / until, total uses, uses per customer (default 1), first order only.
- **Who pays:** the marketplace. Vendors' earnings and commission are worked out on the full item price, as before.
- **Checks:** the code is checked in the cart, again on the checkout page, and a last time when the order is placed
  (with the coupon locked, so a limited code can't be used more times than allowed). If it stopped working in between,
  the order is not placed and the customer is sent back to the cart: nobody pays more than the total they saw.
- A code that needs a bigger cart is kept and applies by itself once the minimum is reached.
- Cancelled orders give their use back. The order, its emails and the admin show the code and the discount.

## Delivery fees by region

Delivery is priced by region **and weight**. Every product has a weight (kg, set by the seller; 0.5 kg if left
empty) and the whole cart is weighed together.

Admin > Orders > Delivery rates: one row per region with a base fee, the kg included in it, a charge per extra
kg (each part of a kg counts as a whole one), an optional "free delivery from" amount and the usual delivery
time. Example: base 40, 2 kg included, 6 per extra kg: a 0.5 kg phone costs 40, a 9.5 kg microwave 40 + 8 x 6 = 88.
Regions without a row use `SHIPPING_FLAT_FEE` up to `SHIPPING_INCLUDED_KG`, then `SHIPPING_PER_EXTRA_KG`,
and `FREE_SHIPPING_OVER`. The region is required at checkout and the fee and total update as soon as it is chosen.
The cart shows the fee for the customer's last delivery region (or the default) as an estimate. The product page
shows the fee and likely delivery dates for one item (or the quantity chosen) once a region is picked.

## Wishlist

A heart on every product card and product page saves it to the customer's wishlist (`/wishlist/`, also in
the header and the account menu). Visitors who aren't signed in are asked to sign in first. Products that
are unlisted or whose store is suspended disappear from wishlists until they are back.

## Flash sales

Admin > Catalog > Flash sales: choose a product, a sale price (must be below its normal price), start and end times, and how many units are offered at that price. While a sale is running and has units left:

- **Where it shows:** the home page shows a **Flash sale** card with a live countdown to the soonest-ending sale and a "sold" bar for each product. Before a sale starts it shows "Starts in". Product cards and product pages show the sale price, the normal price crossed out, and a countdown. The shop has a "Flash sale" filter (`/shop/?flash=1`).
- **What's charged:** the cart and checkout charge the sale price. A cart line only gets it if the whole quantity fits in the units left; otherwise that line pays the normal price and the cart says how many are left at the sale price. The last units are locked at checkout, so they can't be sold twice.
- **Price changes during checkout:** if the price changes between the checkout page and "Place order" (the sale ended or sold out), nothing is charged and the customer is sent back to the cart to review.
- **Cancellations:** cancelling an order or item puts its units back into the sale.
- **Admin list:** shows each sale's state (upcoming / live with units left / sold out / ended). "Sold" is counted from real orders only.
- **Overlaps:** a product can't have two sales running at the same time.

## Wanzam Parcels (courier service)

Anyone with an account can send a parcel anywhere in Ghana at `/parcels/`, whether or not it was bought on Wanzam.

- **Price checker and booking** with a live price: route (same town / same region / another region) x weight, a minimum charged weight for bulky sizes, +GHS 10 for doorstep pickup (free when dropped at a hub), optional insurance (1.5% of the value, at least GHS 5). Prices are always recalculated on the server.
- **Payment:** Mobile Money/card through Paystack (booked once paid), cash from the sender at collection, or cash from the receiver on delivery. Cash is marked paid when the rider records the pickup or delivery, and the rider's page totals the cash they're holding.
- **Tracking:** public page at `/parcels/track/<number>/` with a progress bar and history. It shows towns and the receiver's first name only, no phones or addresses. Tracking numbers look like `WP7K3MZQ2A` (no 0/O or 1/I, so they're easy to read out on the phone).
- **Texts and emails** to the sender and receiver at booking, collection, out for delivery (with the rider's number and any cash to have ready), failed attempt, delivery, return and cancellation.
- **Dispatch desk** (`/parcels/dispatch/`) for staff: counts, filters and search; assign riders; move parcels along. **Riders** (`/parcels/rider/`) see only their own jobs and record delivery with the receiver's name and an optional photo. Steps can't be skipped or undone.
- **Printable 10x15 cm label** with the tracking number, a QR code (opens the tracking page) and a Code 128 barcode for scanners, and any cash to collect.
- **Shop link:** on a vendor's order page, **Ship with Wanzam Parcels** books a pickup for that vendor's accepted items, prefilled from the order. Delivery is covered by the order, so the vendor pays nothing. If the customer chose cash on delivery, the rider collects the order amount for those items (shown on the label and the rider page) and the order is marked paid once all its cash is in. When the rider collects it, the items become *Shipped*; when it's delivered, *Delivered*. The customer gets the normal order texts and sees the tracking number on their order.

**Setting up:**
- **Prices:** Admin > Parcel services > Rates (editable in the list).
- **Hubs:** Admin > Hubs.
- **Riders:** create a user account, then add it under Admin > Riders.
- **Dispatchers:** staff users with the "Can use the parcel dispatch desk" permission (superusers have it).
- **Fees and limits:** `PARCEL_*` values in `.env`.
- **Cancelling:** status changes go through the dispatch desk so every step is recorded. Booked parcels can be cancelled from the admin list. A sender who paid online can't cancel by themselves: staff cancel and refund from the Paystack dashboard.

### Tracking map

The tracking page, the customer's parcel page and the dispatch/rider page show a map: pickup (teal ring),
destination (pink), the path so far and a truck where the parcel is now (a green tick once delivered).

- Positions come from the town typed in each status update (a built-in list of Ghana towns in
  `parcels/places.py`; unknown towns fall back to the region capital). No address is sent to any outside service.
- Riders can tap **Add my location to the map** when updating a status to attach their phone's GPS position.
- Hubs can have exact coordinates (Admin → Hubs → latitude/longitude).
- The public tracking page only gets positions rounded to about 1 km; the exact ones show only to the sender and staff.
- Map tiles come from OpenStreetMap by default, which is fine for light use. For a busy live site, sign up with a
  tile provider (MapTiler, Stadia Maps, Thunderforest…) and set `MAP_TILE_URL` and `MAP_TILE_ATTRIBUTION`.
- The map library (Leaflet 1.9.4, BSD licence) is stored in `static/vendor/leaflet/`, no CDN needed.

### Rider money: cash hand-ins and rider pay

Each rider has a pay rate per pickup and per delivery (Admin > Riders, default GHS 5 and GHS 10). A step
earns pay only when the rider records it themselves. The rider page shows the cash they hold and the pay they're owed.

Admin > Riders > **Cash and pay** lists every rider holding cash or owed pay. Open a rider to:
- record a **cash hand-in** when they hand over the cash they collected (it covers exactly the parcels shown), and
- record a **payout** when you pay them (it covers exactly the jobs shown).

Each parcel or job can only be in one hand-in or payout, so nothing is counted twice.

### Live rider location

On their jobs page a rider can switch on **Share my live location**. While the page is open, their phone sends its position
every so often, and the tracking map shows a moving rider marker for parcels that are out for delivery (it updates
every 30 seconds and disappears after 10 minutes without news). Switching it off removes the position at once.
The public tracking page gets the position rounded to about 1 km.

### Business accounts and monthly invoices

Businesses apply at `/parcels/business/`. Staff approve (or suspend) them in Admin > Business accounts and can set a
credit limit and payment terms (days). Members of an approved account can choose **Bill my business account** when
booking: the parcel is booked straight away and nothing is collected. Booking is refused if it would go over the credit limit.

On the 1st of each month an invoice is made for each account covering last month's billable parcels (cancelled ones
are left out) and emailed to the account. Invoiced parcels can't be cancelled. Members see their invoices at
`/parcels/business/`; staff use Admin > Invoices to **mark paid** (which marks its parcels paid) or resend.
To make invoices by hand: `python manage.py make_invoices` (last month) or `--month 2026-11`. Running it twice doesn't make duplicates.

## Background tasks (emails, texts, schedules)

By default emails and texts are sent during the web request, which is fine to start. To send them in the background:

1. Set `BACKGROUND_TASKS=true` in `.env` (and optionally `QCLUSTER_WORKERS`, default 2).
2. Run the worker next to the web server: `python manage.py qcluster` (keep it running, e.g. as a service).

It uses django-q2 with the database as its queue, so there's nothing else to install. If the queue can't be reached,
messages are sent straight away instead. Failed tasks are retried up to 3 times; see Admin > Django Q.

The worker also runs these schedules (Admin > Django Q > Scheduled tasks):
- **Check waiting payments** every 10 minutes (same as `python manage.py check_payments`).
- **Monthly parcel invoices** on the 1st at 06:00.

## Vendor payouts

The site keeps track of what each vendor is owed. It doesn't send money itself: staff pay by Mobile Money or bank as
usual and record it.

**When money becomes payable:** an item's earning (sale minus commission) can be paid out once
- the item is **delivered**, at least `PAYOUT_HOLD_DAYS` days ago (default 3, time for returns and complaints),
- the order is **paid**: online payments are confirmed automatically; cash orders count once staff mark them paid
  (Admin > Orders > "Mark selected orders as paid"), meaning the cash has reached you,
- it isn't already in a payout.

**Paying vendors:** Admin > Stores > Payouts > **Balances / pay vendors** lists every store that is owed money,
with their Mobile Money or bank details. Send the money, then press **Record payout** and enter the transaction
reference. The payout covers exactly the items listed on that page (if anything changed while you were looking, it
asks you to check again), an item can never be paid twice, and the vendor gets an email and a text with the
statement. Payouts can't be deleted. Only staff with the "Can add payout" permission (and superusers) can record them.

**Vendors** add their payout details under Store settings, and see on **Payouts** what's ready, on hold, waiting
for the customer's payment and on the way, plus every payout with the items it covered.

An order with items that were already paid out can't be cancelled from the admin: refund the customer by hand and
agree the difference with the vendor.

## Order text messages (SMS)

Short texts go out at the same moments as the emails (which carry the full details):

| When | Customer | Vendor | Team (`ORDER_NOTIFICATION_PHONES`) |
|---|---|---|---|
| Cash-on-delivery order placed / online payment confirmed | Confirmation + link | Items, earnings + link | One line |
| Item shipped / delivered / cancelled by seller | Update | – | – |
| Order cancelled | Cancellation | "Do not ship" | – |

Customers are texted at the phone number they give at checkout (it must be a real, textable number). Vendors are texted at the store's phone, or the owner's account phone if the store has none; no phone, no text.

**In development** texts are saved to `sent_sms/sms.log` instead of being sent. **To really send**, choose a provider in `.env`:

- **LetsFish / Fish Africa** (Ghana): sign in at letsfish.africa, go to **Settings > Applications > Default App** and copy the **App ID** and **App Secret**. Register the sender ID `Wanzam` with them, then set `SMS_BACKEND=letsfish`, `LETSFISH_APP_ID` and `LETSFISH_APP_SECRET`. API reference: docs.letsfish.africa.
- **Arkesel** (Ghana, pay per text in cedis): sign up at arkesel.com, register the sender ID `Wanzam` (approval can take a day or two), then set `SMS_BACKEND=arkesel` and `ARKESEL_API_KEY`.
- **Twilio** (most countries): set `SMS_BACKEND=twilio`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_FROM` (your Twilio number).

`SMS_BACKEND=disabled` turns texts off. Numbers like `024 123 4567` are read as Ghanaian (`SMS_DEFAULT_COUNTRY_CODE=233`). Texts are kept to plain characters, because a single emoji or accented letter makes each text cost 2-3 times more. A failed text is logged and never blocks an order. Adding another provider (e.g. Hubtel, mNotify) is one small function in `core/sms.py`.

## Sign-in protection

Repeated wrong passwords are slowed down on the shop sign-in **and** the admin sign-in:

| What | Limit | Then |
|---|---|---|
| Wrong password for one email | 5 in 15 minutes | That account can't sign in from anywhere for 15 minutes, even with the right password |
| Wrong passwords from one address (IP) | 30 in 15 minutes | That address can't sign in for 15 minutes |
| Password-reset emails to one address | 3 per hour | Page looks the same, but no more emails are sent (so it reveals nothing) |
| Password-reset requests from one IP | 10 per hour | "Too many reset requests" |

A successful sign-in resets that account's count. If you lock yourself out, wait, or clear the counters with `python manage.py shell -c "from django.core.cache import cache; cache.clear()"`. Behind a proxy or load balancer, set `RATELIMIT_TRUST_X_FORWARDED_FOR=true` so the real visitor IP is used (only then, or visitors could fake it). Limits are in `accounts/ratelimit.py`.

## Sign in with Google

1. In Google Cloud Console, create a project, set up the **OAuth consent screen** (External; app name, support email, your domain), then **Credentials → Create credentials → OAuth client ID → Web application**.
2. Add the authorised redirect URI `<SITE_URL>/accounts/google/callback/`, e.g. `https://www.blessmarket.store/accounts/google/callback/`. It must match `SITE_URL` exactly (with or without `www`).
3. Put the client ID and secret in `.env` as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` and restart. "Continue with Google" then appears on the sign-in and sign-up pages.

A new Google user gets an account with no password (they can set one with "Forgot your password?"). If an account with the same email already exists, it is linked to that Google account, but only when Google says the email is verified. Linked accounts are found by their Google ID, so they still work if the person changes their email here.

## Paystack setup (online payments)

Online payments go through Paystack's checkout: MTN MoMo, Telecel Cash, AT Money, Visa and Mastercard.

1. Open a Paystack account for Ghana (paystack.com) and get it activated. In **Settings → API Keys & Webhooks** you'll find a test secret key (`sk_test_…`) and, once activated, a live one (`sk_live_…`).
2. Put the secret key in `.env` as `PAYSTACK_SECRET_KEY` and restart. "Mobile Money / card" appears at checkout and on parcel bookings. With no key, the site offers cash only. Test keys move no real money.
3. In the same Paystack page, set the **Webhook URL** to `https://<your-site>/payments/paystack/webhook/`. It lets Paystack tell the site about a payment even if the customer closes the page.
4. Keep the payment check running every 10 minutes as a backup (`python manage.py check_payments`).
5. Going live: replace the test key with the live key and restart.

How it stays safe:
- Each attempt gets a fresh reference (`BM…`), saved in the payment log (admin → Payments) before the customer leaves.
- The address Paystack sends the customer back to is never trusted, and neither is the webhook on its own (it must carry Paystack's signature, and even then the site asks Paystack). The order or parcel is marked paid only when Paystack's verify endpoint says `success`, in GHS, for exactly the amount owed. A mismatch is logged and left unpaid for staff to review.
- Anything unclear stays "waiting", not "failed". The order page shows **Check payment**, and **Pay now** first re-checks earlier attempts, so nobody is charged twice.
- Attempts still waiting after 48 hours are closed as abandoned.
- Refunds are made from the Paystack dashboard.

## Tests

```powershell
python manage.py test
```

Covers checkout and stock reservation, cancelling and restocking, vendor isolation, order status rules, Paystack payments (faked return links, signed webhooks, wrong amount or currency, declines and retries, no double charge, the scheduled check, request format), order emails and texts (including provider failures), password reset, sign-in limits, flash sales (price charged, sold-out and ended sales, price changing mid-checkout, cancellations), and parcels (pricing, booking, payment, tracking privacy, who can see/move what, the full delivery journey, and the shop link).

## Project layout

| App | What it does |
|---|---|
| `accounts` | Email-based user accounts, sign up, profile |
| `stores` | Vendor stores, the vendor dashboard and payouts |
| `catalog` | Categories, products, reviews, wishlist, shop/search pages |
| `cart` | Session cart and the coupon typed in it |
| `orders` | Checkout, orders, per-vendor order items, commission, coupons, delivery rates by region |
| `payments` | Paystack client, return page, webhook, `check_payments` command, payment log (orders and parcels) |
| `parcels` | Wanzam Parcels: pricing, booking, tracking, dispatch desk, riders, labels |
| `core` | Home and info pages, template helpers, `seed_demo` |

## Going live checklist

On Namecheap (or any cPanel) shared hosting, follow [DEPLOY-NAMECHEAP.md](DEPLOY-NAMECHEAP.md): `python deploy/build_package.py` makes the zip to upload.

- `DEBUG=false`, a long random `SECRET_KEY`, real `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`
- MySQL or PostgreSQL instead of SQLite (`DB_ENGINE=mysql` + `pip install mysqlclient`)
- `python manage.py collectstatic`; serve `staticfiles/` and `media/` from the web server
- Run with gunicorn/uvicorn (Linux) or waitress (Windows) behind HTTPS
- Real email backend (SMTP), LetsFish SMS keys and Paystack live secret key
- `BACKGROUND_TASKS=true` and `python manage.py qcluster` running as a service (sends messages and runs the payment check and monthly invoices)

## Not built yet (next steps)

- Paying vendors and riders through Paystack transfers automatically (payouts are recorded by staff for now)
- Online payment of business invoices (staff mark them paid)
