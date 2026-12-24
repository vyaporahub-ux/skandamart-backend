# SkandaMart backend

Django 5.2 and Django REST Framework. It runs the API for the website and mobile app, and the admin panel at `/admin/`.

## Run it on your computer

```bash
cd skandamart-backend
source venv/bin/activate
pip install -r requirements.txt
cd skandamart
python manage.py migrate
python manage.py createsuperuser
python manage.py load_samples      # optional: sample products and orders
python manage.py runserver 0.0.0.0:8000
```

These steps use whichever database `.env` names. For MySQL, follow the next section first.

If there is no `.env` file in the `skandamart` folder, copy `.env.example` to `.env`, set `DEBUG=True` and give `SECRET_KEY` a long random value.

- Admin panel: http://localhost:8000/admin/
- API docs, while `DEBUG` is on: http://localhost:8000/api/docs/

Until WhatsApp and email are connected, login codes are printed in this terminal.

### MySQL

You need MySQL 8.0 or newer, running. Put these in `.env`, with the password in single quotes:

```bash
MYSQL_DATABASE=skandamart
MYSQL_USER=root
MYSQL_PASSWORD='your password'
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
```

Then, in the `skandamart` folder:

```bash
python manage.py create_mysql_database
python manage.py migrate
python manage.py copy_from_sqlite      # optional: brings over the data from skandamart.sqlite3
```

To go back to SQLite, empty `MYSQL_DATABASE`. Use `root` only on your own computer. A live server needs its own MySQL user that can reach only this database.

## Admin panel

Login takes an email and password, then a code sent to that email. The **superuser** is the owner and can do everything. **Managers**, added under Team, can't open Team or Settings.

Turn on online payment and cash on delivery under **Settings**. Both start off.

## Web addresses

Each product has its own web address, such as `/product/cotton-kurta`. It is made from the name, and you can change it on the product's page in the admin panel. Old addresses keep leading to the product, also from saved carts and wishlists.

`/sitemap.xml` lists every category and product for search engines. After you go live, add it once in Google Search Console.


## Descriptions, blog and search engines

Products and articles use the same text editor: headings, lists, links, quotes and pictures. The HTML is cleaned on the server by `catalog/richtext.py`, so only that formatting is ever stored.

**Blog** in the admin panel has drafts, a publish date in the future (the article then appears by itself), a main picture, and a preview of the search result. The website shows a Blog link once one article is published. Old addresses of articles keep working.

On a live server, nginx sends `/product/…`, `/category/…` and `/blog/…` to Django. Django fills the website's `index.html` with the page's title, tags, text and links, so search engines, WhatsApp and Facebook can read it without running code. Missing pages answer with a real 404, and old addresses with a permanent redirect. For this, set `WEB_DIST` in `.env` to the folder that `npm run build` made, and `SITE_URL` to the live address.

In development, Vite serves these pages instead. To see what a search engine gets, run `npm run build` in the website folder, then:

```bash
curl http://localhost:8000/product/cotton-kurta
```

## Live chat

Logged-in customers can chat from every page of the website. Everyone who can use the admin panel answers under **Chats**. Every admin page shows how many chats are waiting. To write to a customer first, open the customer or their order.

- Messages are saved in the database and arrive over a WebSocket. If a connection drops, the browser connects again, fetches what it missed and sends what was waiting, once.
- The website says **Online now** while someone has the admin panel open in front of them.
- If a customer has left the shop, your first unread reply is also emailed to them, if they added an email address.
- If nobody has the admin panel open, the owner gets an email about the first unread message.

`runserver` answers WebSockets by itself. On a live server, Daphne does (see **Go live**).

**For the app:** connect to `/api/v1/chat/ws/` with the header `Authorization: Bearer <token>`. Every frame is JSON.

| You send | You get |
| --- | --- |
| nothing, on connecting | `ready` with `messages`, `more`, `unread`, `seen`, `online` |
| `{"type": "send", "ref": "<random text, 8 to 40 characters>", "text": "…"}` | `message`, or `problem` with the same `ref`. Send again with the same `ref` if no answer comes |
| `{"type": "read"}` when the chat is on screen | `read` |
| `{"type": "older", "before": <message id>}` | `older` with `messages` and `more` |
| `{"type": "typing"}` | nothing |
| `{"type": "ping"}` every 25 seconds | `pong` with `online` |

`message`, `typing` and `seen` also arrive by themselves. Close code 4401 means: log in again.

## Invoices and parcel stickers

1. Under **Settings > Your business**, add your registered name, address, state and, if you have one, GSTIN.
2. If you have a GSTIN, add the HSN code and GST rate to every product. The dashboard lists the ones without.
3. Set `SITE_URL` in `.env` to the shop's live address. The QR code on each parcel and the links in emails use it.

Marking an order as packed makes its invoice. Numbers look like `SM/26-27/000001`, run in sequence and start again each financial year. An issued invoice never changes. Each one shows CGST and SGST for buyers in your own state, and IGST for others. Prices, delivery and discounts are treated as including GST.

Credit notes for cancelled or returned orders are not made here. Ask your accountant how you should record them, and have them check your first invoices.

**Parcel stickers** open from an order, or from the order list for everything that still has to go out. They print on 100 × 150 mm labels or four to an A4 sheet.

## Connect the services

Put the keys in `.env` and restart Django. Settings in the admin panel shows what is connected.

### WhatsApp (Fast2SMS)

1. In Fast2SMS, connect your WhatsApp Business number and add money to the wallet.
2. Copy the key from **Account Setting > API Key** into `FAST2SMS_API_KEY`. Treat it like a password.
3. In the Fast2SMS panel, create these templates in English (US), wait for approval, and put their names in `.env`. For another kind of English, change `WHATSAPP_TEMPLATE_LANG` to match.

| Setting | Category | Text |
| --- | --- | --- |
| `WHATSAPP_TEMPLATE_OTP` | Authentication, with a Copy code button | WhatsApp writes this one |
| `WHATSAPP_TEMPLATE_ORDER_PLACED` | Utility | Hi {{1}}, your SkandaMart order {{2}} is placed. The total is {{3}}. |
| `WHATSAPP_TEMPLATE_ORDER_SHIPPED` | Utility | Hi {{1}}, your order {{2}} is on its way with {{3}}. The tracking number is {{4}}. |
| `WHATSAPP_TEMPLATE_ORDER_DELIVERED` | Utility | Hi {{1}}, your order {{2}} has been delivered. Thank you for shopping with us. |
| `WHATSAPP_TEMPLATE_ORDER_CANCELLED` | Utility | Hi {{1}}, your order {{2}} has been cancelled. Any payment you made will be refunded. |

4. Check everything:

   ```bash
   python manage.py check_whatsapp
   python manage.py check_whatsapp --to 9876543210   # also sends a real test code, which Fast2SMS charges for
   ```

   If `WHATSAPP_PHONE_NUMBER_ID` is empty, the first command lists your numbers so you can copy the right one.

5. For delivery reports, set `FAST2SMS_WEBHOOK_SECRET` to random text. Then, on the live server, run this once:

   ```bash
   python manage.py setup_whatsapp_reports https://www.example.in
   ```

   Use this command rather than the Fast2SMS panel. It adds the secret in a way that nginx and gunicorn let through.

If you turn on IP security in Fast2SMS, add your server's IP address there. If the wallet runs out, customers can't get login codes, so keep it topped up.

### Razorpay

1. Set `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET`. Start with test keys.
2. Add the webhook `https://your-domain/api/v1/webhooks/razorpay/` with a secret, put the same secret in `RAZORPAY_WEBHOOK_SECRET`, and choose the events `payment.authorized`, `payment.captured`, `order.paid`, `refund.processed` and `refund.failed`. This confirms an order even if the customer closes the page after paying.
3. Turn on online payment in the admin panel.

An online order holds its stock for 30 minutes. If it isn't paid by then, it is cancelled and the stock is released. If the money arrives later, the order is marked **Refund due**. Refund buttons in the admin panel send the money back through Razorpay.

**In the mobile app**, Razorpay opens on a page of this server (`/pay/…`): in the phone's browser for UPI, and inside the app for everything else. Checkout lists the ways to pay that your Razorpay account has turned on, and checks them again every hour. To add one, such as wallets or EMI, ask Razorpay to turn it on under **Account & Settings > Payment methods**. If Razorpay says the website isn't registered, add `https://api.skandamart.store` to your registered websites there as well.

### Cloudflare R2

1. Create a bucket and an API token with read and write access to it. Fill in the `R2_` values in `.env`.
2. In the bucket's **Settings**, turn on the Public Development URL (`pub-….r2.dev`) or connect your own domain, and put that address in `R2_PUBLIC_DOMAIN`. Use your own domain when live: Cloudflare limits how fast `r2.dev` addresses can be read.
3. Restart Django, then check that pictures arrive and can be seen:

   ```bash
   python manage.py check_r2
   python manage.py check_r2 --move   # also copies pictures added before R2 was on
   ```

Pictures can also be added as a link, for products, categories and subcategories. The server copies the picture, so it stays even if the other website removes it. `catalog/download.py` opens public addresses only.

### Firebase: notifications in the mobile app

1. In the [Firebase console](https://console.firebase.google.com), open the project **skanda-mart-bae6b**, the same one as the app's `google-services.json`.
2. Open **Project settings > Service accounts > Generate new private key**. A JSON file downloads. It works like a password: never commit it, share it or put it in the app.
3. Name it `firebase-key.json`, put it next to `manage.py`, and set this in `.env`:

   ```bash
   FIREBASE_CREDENTIALS=firebase-key.json
   ```

   Where you can't upload files, paste the text of the file as the value instead.
4. Restart Django and check it:

   ```bash
   python manage.py check_firebase
   python manage.py check_firebase --to 9876543210   # also sends a test to that customer's phones
   ```

Customers then get these by themselves, on every phone where they are logged in with notifications on:

| When | Notification |
| --- | --- |
| Order placed, or paid online | Your order is placed |
| Marked as packed | Your order is packed |
| Marked as shipped | Your order is on its way, with the courier and tracking number |
| Marked as delivered | Your order is delivered |
| Cancelled | Your order is cancelled, with the refund if one is due |
| Not paid in time | Your order wasn’t paid |
| Return asked for, received, approved or declined | One for each |
| Refund sent | Your refund is on its way |

**New products** go to everyone with the app, logged in or not, unless they turned them off. The product page has a switch, **Tell app customers**, which is on for new products. A product is announced once, when it is on the shop and in stock. If you add several, the newest takes the place of the one before on the phone, so customers don't collect a pile.

The words are in `notifications/push.py`. Each order's page in the admin panel shows what was sent. Failed ones are tried again by `send_whatsapp_messages`.

## Notifications page and product views

Every order update and new product is also kept on the customer's **Notifications** page, on the website and in the app, for 90 days. It works without Firebase and for customers who don't have the app.

**Product views** in the admin panel shows which customers looked at which products, how often, when, and whether they bought them. Each customer's own page has the same list. Only people who are logged in show by name. Everyone else is only counted.

This is personal data, so the shop tells customers about it: in the login window, in the privacy policy, and as **Recently viewed** on their home page. They can clear it or turn it off in their profile, and `clean_logins` deletes it after 90 days. If you change what is collected, change those texts too. The rules are in `catalog/views_log.py`.

## Logins and deleting an account

A login lasts until 30 days after the customer last used the shop, and a year at most. `accounts/models.py` renews it by itself. `POST auth/logout-all/` ends it on every device.

Customers delete their account in the app or at `/delete-account` on the website, with a WhatsApp code. `accounts/leave.py` has the rules:

- It waits until every order, return and refund is finished.
- Without orders, everything is deleted.
- With orders, the name, number, email, addresses, chat, notifications, viewed products and logins are deleted. Orders and invoices stay, because tax law requires it. Ask your accountant how long to keep them.

## Filling in an address from a location

When a customer taps **Use my current location** on the website, `accounts/places.py` looks up the PIN code, city and state in OpenStreetMap. It sends the position rounded to about 100 metres, without a name or number.

The free service allows one lookup a second for the whole shop and can be withdrawn at any time. If it doesn't answer, customers type their address as usual. A busy shop should put a paid service that works like Nominatim in `PLACES_URL`. An empty `PLACES_URL=` turns it off.

## Deliveries

**Deliveries** in the admin panel shows every new, packed and shipped order on a map and in a numbered list. It starts from the phone's own location, or from a place tapped on the map. Stops are listed nearest first, or as the shortest trip. Distances are in a straight line. Google Maps gives the roads.

- The location a customer shared with their address is used first. The shop can correct it on the order's page, which never changes what the customer sees.
- Without a shared location, the map shows the middle of the PIN code area with a dashed ring. Each PIN code is looked up once in OpenStreetMap, without the customer's name or address, and kept in the database.
- The start location stays in the browser. The server never gets it.
- The map pictures come from OpenStreetMap, which is free for a small team but can be withdrawn. `MAP_TILES_URL` switches to a paid service. The map itself is Leaflet, kept in `panel/static/panel/leaflet`.

## Test login for reviewers

Google Play and Razorpay can't receive our WhatsApp codes. With `REVIEW_PHONE` and `REVIEW_CODE` in `.env`, that one number logs in with that fixed code. It gets no messages. Its orders are marked **Sample order**, take no stock, and stay out of **Deliveries**. **Settings** in the admin panel removes them. Paid ones must be refunded first.

Anyone who knows the number and code can use that account, so remove both lines and restart after the review. That stops new logins. To end the open ones as well, block the customer in the admin panel.

## App problems

When a screen of the mobile app fails, it is listed in the admin panel under **App problems**, for the owner only. The same problem is counted, not repeated. Numbers and email addresses are removed, and `clean_logins` deletes it after 90 days.

## API

Everything is under `/api/v1/`. The app sends `Authorization: Bearer <token>`. The website uses a cookie that scripts can't read. Errors look like `{"error": "text to show", "fields": {...}}`.

| Address | What it does |
| --- | --- |
| `POST auth/otp/send/` | Send a WhatsApp code to `phone` |
| `POST auth/otp/verify/` | Log in with `phone`, `code`, and `client` (`web` or `app`). `isNew` means: ask for a name |
| `POST auth/logout/` | Log out this device |
| `GET, PATCH me/` | Read the account, or save the name |
| `POST me/email/`, `POST me/email/verify/`, `DELETE me/email/` | Send a code to an email address, save it, or remove it |
| `GET, POST me/notifications/` | The notifications page, or mark everything as seen |
| `GET, DELETE me/views/` | Products looked at last, or forget them. `PATCH me/` with `keepViews` turns this on or off |
| `POST products/<id>/seen/` | Count that a product was opened |
| `PUT me/device/` | Save this phone's Firebase `token`, so it gets order updates. Logging out removes it |
| `GET states/` | The state names that addresses can use |
| `GET, POST addresses/`, `PUT, PATCH, DELETE addresses/<id>/` | Addresses, with `latitude` and `longitude` |
| `GET catalog/` | The whole catalogue in one cached answer |
| `GET categories/`, `subcategories/`, `products/`, `products/<id>/` | The same, in parts. Products take `search`, `category`, `subcategory`, `max_price`, `featured`, `sort`, `page` |
| `GET blog/`, `GET blog/<id>/` | Published articles (`page`), and one article with its `body` |
| `POST cart/quote/` | Price a cart, with an optional coupon |
| `GET, POST orders/`, `GET orders/<id>/` | The customer's orders (`show`, `search`, `page`), or place one with `payment` set to `cod` or `razorpay` |
| `POST orders/<id>/pay/` | Pay for an unpaid online order |
| `POST orders/<id>/cancel/` | Cancel an order that has not been sent |
| `POST orders/<id>/return/` | Ask to return a delivered order |
| `POST payments/razorpay/done/` | Confirm a payment |

Prices, stock and totals are always worked out here, never taken from the website or app.

## Go live

At any time, this lists what is still missing and how to fix it. It never shows a secret:

```bash
python manage.py check_live
```

1. Use MySQL or PostgreSQL (`DATABASE_URL`, in UTF-8) and, if you run more than one server process, Redis (`REDIS_URL`) so they share the cached catalogue.
2. Set `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, and all keys. Django won't start live without WhatsApp and email.
3. Build and start:

   ```bash
   python manage.py migrate
   python manage.py collectstatic --noinput
   gunicorn skandamart.wsgi --bind 127.0.0.1:8000 --workers 3
   daphne -b 127.0.0.1 -p 8001 skandamart.asgi:application   # live chat
   ```

   Keep both running with systemd or a similar tool. One Daphne process is enough for the chat. If you ever run more, set `REDIS_URL`.

4. Put nginx in front, using `deploy/nginx.conf`, with HTTPS. Change the paths in it to yours, and set `TRUST_PROXY=True` and `WEB_DIST`. Without Cloudflare R2, nginx also serves the uploaded pictures from `media/`, so back that folder up.
5. Schedule these with cron:

   | Command | How often |
   | --- | --- |
   | `python manage.py release_unpaid_orders` | Every 5 minutes |
   | `python manage.py send_whatsapp_messages` | Every 5 minutes |
   | `python manage.py clean_logins` | Once a day |

6. Back up the database every day.

## Where things are

| Path | What it holds |
| --- | --- |
| `accounts/` | Users, addresses, login codes and tokens |
| `catalog/` | Categories, subcategories, products, photos, shop settings |
| `blog/` | Articles |
| `orders/` | Orders, payments, refunds, returns, coupons and invoices. `services.py` holds the rules |
| `notifications/` | WhatsApp messages, app notifications and emails |
| `support/` | Live chat. `services.py` holds the rules and `consumers.py` the sockets |
| `api/` | The API, webhooks, the app's payment page, and the pages for search engines (`pages.py`, `seo.py`) |
| `panel/` | The admin panel |
| `tests/` | Run with `python manage.py test tests` |

After changing the look of the admin panel, build its CSS again from `panel/assets`:

```bash
npm install --no-save tailwindcss@4 @tailwindcss/cli@4
npx @tailwindcss/cli -i panel.src.css -o ../static/panel/panel.css --minify
```

The text editor is TipTap, bundled into one file. After changing `panel/assets/editor.src.js`, build it from `panel/assets`:

```bash
npm install --no-save esbuild @tiptap/core@3 @tiptap/pm@3 @tiptap/starter-kit@3 @tiptap/extension-image@3 @tiptap/extensions@3
npx esbuild editor.src.js --bundle --minify --target=es2022 --outfile=../static/panel/editor.js
```
