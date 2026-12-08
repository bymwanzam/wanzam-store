# Wanzam marketplace

A multivendor e-commerce marketplace built with Django. Customers shop from many independent stores in one cart; vendors run their own store from a dashboard; admins approve vendors and oversee orders.

All code and design in this repository are original.

## Features

**Customers**
- Browse by category, search, filter (price, in stock, on sale) and sort
- Product pages with reviews and star ratings
- Session cart, checkout with delivery details (Ghana regions)
- Pay by **cash on delivery** or online through **PaySwitch** (MTN MoMo, Telecel Cash, AT Money, cards)
- Account page, order history, order tracking per item, cancel while pending
- Forgotten password reset by email (one-time link, expires in 3 days) and password change

**Vendors**
- Apply to open a store → admin approves
- Dashboard: earnings after commission, items to fulfil, low-stock alerts
- Add / edit / unlist products with images, sale prices and stock
- See only their own items in each order; move items Pending → Processing → Shipped → Delivered (or cancel, which restocks)

**Admins** (`/admin/`)
- Approve or suspend stores (suspending hides their products)
- Feature or unlist products, manage categories
- Orders with all items, mark cash orders as paid, cancel and restock
- Payment log for every PaySwitch attempt

**Built-in safety**
- Stock is locked while an order is placed, so the last unit can't be sold twice
- Prices always come from the database, never from the browser
- An order is marked paid only after PaySwitch's status endpoint confirms it, never on the customer's return link alone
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

Password for all: `wanzam-demo-2026`. **Delete these accounts before going live.**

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

Online (PaySwitch) orders send nothing until payment is confirmed, so vendors never ship unpaid orders, and a payment confirmed twice (return page and scheduled check) emails once. Vendor emails go to the store's email, or the owner's if the store has none.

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
- **Payment:** Mobile Money/card through PaySwitch (booked once paid), cash from the sender at collection, or cash from the receiver on delivery. Cash is marked paid when the rider records the pickup or delivery, and the rider's page totals the cash they're holding.
- **Tracking:** public page at `/parcels/track/<number>/` with a progress bar and history. It shows towns and the receiver's first name only, no phones or addresses. Tracking numbers look like `WP7K3MZQ2A` (no 0/O or 1/I, so they're easy to read out on the phone).
- **Texts and emails** to the sender and receiver at booking, collection, out for delivery (with the rider's number and any cash to have ready), failed attempt, delivery, return and cancellation.
- **Dispatch desk** (`/parcels/dispatch/`) for staff: counts, filters and search; assign riders; move parcels along. **Riders** (`/parcels/rider/`) see only their own jobs and record delivery with the receiver's name and an optional photo. Steps can't be skipped or undone.
- **Printable 10x15 cm label** with the tracking number and any cash to collect.
- **Shop link:** on a vendor's order page, **Ship with Wanzam Parcels** books a pickup for that vendor's accepted items, prefilled from the order. Delivery is covered by the order, so the vendor pays nothing. When the rider collects it, the items become *Shipped*; when it's delivered, *Delivered*. The customer gets the normal order texts and sees the tracking number on their order.

**Setting up:**
- **Prices:** Admin > Parcel services > Rates (editable in the list).
- **Hubs:** Admin > Hubs.
- **Riders:** create a user account, then add it under Admin > Riders.
- **Dispatchers:** staff users with the "Can use the parcel dispatch desk" permission (superusers have it).
- **Fees and limits:** `PARCEL_*` values in `.env`.
- **Cancelling:** status changes go through the dispatch desk so every step is recorded. Booked parcels can be cancelled from the admin list. A sender who paid online can't cancel by themselves: staff cancel and refund through PaySwitch.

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

## PaySwitch setup (online payments)

Online payments go through PaySwitch's theteller checkout: MTN MoMo, Telecel Cash, AT Money, Visa and Mastercard.

1. Get a merchant account from PaySwitch (payswitch.com.gh). They give you a **merchant ID**, an **API user** and an **API key**, with separate test ones.
2. Put them in `.env` as `PAYSWITCH_MERCHANT_ID`, `PAYSWITCH_API_USER` and `PAYSWITCH_API_KEY`, keep `PAYSWITCH_TEST_MODE=true`, and restart. "Mobile Money / card" appears at checkout and on parcel bookings. With any of the three missing, the site offers cash only.
3. Schedule the payment check every 10 minutes. It catches customers who approved the MoMo prompt but closed the page before coming back:
   ```powershell
   schtasks /Create /SC MINUTE /MO 10 /TN "Wanzam check payments" /TR "C:\Users\yahaya\Documents\wanzam-store\.venv\Scripts\python.exe C:\Users\yahaya\Documents\wanzam-store\manage.py check_payments"
   ```
4. Going live: swap in your live keys and set `PAYSWITCH_TEST_MODE=false`. **Ask PaySwitch to confirm the live addresses.** The defaults are `https://checkout.theteller.net/initiate` and `https://prod.theteller.net/v1.1/users/transactions/{transaction_id}/status`. If they give you different ones, set `PAYSWITCH_INITIATE_URL` and `PAYSWITCH_STATUS_URL`.

How it stays safe:
- Each attempt gets a fresh 12-digit transaction id, saved in the payment log (admin → Payments) before the customer leaves.
- The address PaySwitch sends the customer back to is never trusted. The site asks PaySwitch's status endpoint, and marks the order or parcel paid only for code `000`. If PaySwitch reports an amount, it must match what is owed. A mismatch is logged and left unpaid for staff to review.
- Anything unclear stays "waiting", not "failed". The order page shows **Check payment**, and **Pay now** first re-checks earlier attempts, so nobody is charged twice.
- Attempts still waiting after 48 hours are closed as abandoned.

## Tests

```powershell
python manage.py test
```

Covers checkout and stock reservation, cancelling and restocking, vendor isolation, order status rules, PaySwitch payments (faked return links, wrong amount, declines and retries, no double charge, the scheduled check, request format), order emails and texts (including provider failures), password reset, sign-in limits, flash sales (price charged, sold-out and ended sales, price changing mid-checkout, cancellations), and parcels (pricing, booking, payment, tracking privacy, who can see/move what, the full delivery journey, and the shop link).

## Project layout

| App | What it does |
|---|---|
| `accounts` | Email-based user accounts, sign up, profile |
| `stores` | Vendor stores and the vendor dashboard |
| `catalog` | Categories, products, reviews, shop/search pages |
| `cart` | Session cart |
| `orders` | Checkout, orders, per-vendor order items, commission |
| `payments` | PaySwitch client, return page, `check_payments` command, payment log (orders and parcels) |
| `parcels` | Wanzam Parcels: pricing, booking, tracking, dispatch desk, riders, labels |
| `core` | Home and info pages, template helpers, `seed_demo` |

## Going live checklist

- `DEBUG=false`, a long random `SECRET_KEY`, real `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`
- MySQL or PostgreSQL instead of SQLite (`DB_ENGINE=mysql` + `pip install mysqlclient`)
- `python manage.py collectstatic`; serve `staticfiles/` and `media/` from the web server
- Run with gunicorn/uvicorn (Linux) or waitress (Windows) behind HTTPS
- Real email backend (SMTP), PaySwitch live keys and the scheduled `check_payments` task

## Not built yet (next steps)

- Emails and texts are sent during the web request (fine to start; move to a task queue such as Celery or django-q at higher volume)
- Vendor payouts (tracking what each vendor is owed and paying them out)
- Product variants (size/colour), multiple images uploaded by vendors
- Coupons, wishlists, delivery fees by region
- Parcels: cash-on-delivery for shop orders collected by the rider, rider payouts and cash hand-in records, live GPS tracking, barcodes/QR on labels, business accounts with monthly invoices
