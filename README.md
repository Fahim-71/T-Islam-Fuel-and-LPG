# Fuel & LPG Filling Station Management

Django + PostgreSQL system for filling stations that sell **petrol, octane, diesel** (from tanks, through pumps) and **LPG cylinders**.
Server-rendered pages (Django templates, Bootstrap 5) plus a JSON REST API. One installation can run **several stations**.

## Run it

1. **Create the PostgreSQL database** (once): `CREATE DATABASE fuel_station;`
2. **Configure**: copy `.env.example` to `.env` and set `DB_USER`, `DB_PASSWORD` (and `DB_HOST` / `DB_PORT` if not local).
3. **Install and start**:
   ```
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py seed_demo          # optional: demo users and two stations of sample data
   python manage.py runserver 8765
   ```
   Open http://127.0.0.1:8765/. Demo logins (change them): `owner / owner123` (every station), `manager / manager123` (both stations),
   `cashier / cashier123` (main station, sales only), `branch / branch123` (branch manager).
   Without demo data: `python manage.py seed_demo --roles-only`, then `python manage.py createsuperuser` (the owner).

`python manage.py test` runs ~200 tests (they need a database the test user can create; for SQLite set `DB_ENGINE=sqlite`).

## Modules

| Area | What it does |
|---|---|
| **Sales** | Fuel through a dispenser (draws down its tank) or LPG by the cylinder (empty-cylinder exchange); cash / card / mobile / credit; **discounts** (reason required, cashier cap) and **VAT**; void restores stock and balance. |
| **Receipts** | 80 mm print page, direct print to a network **ESC/POS thermal printer**, or an ESC/POS file for USB/Bluetooth printers. |
| **Shifts** | Open a shift with the till float, close it with a cash count; expected cash vs counted shows any shortage; **handover** opens the next person's shift with the cash left. Printable shift report. |
| **Dispenser meters** | Record each dispenser's litre counter; the system compares it with recorded sales between readings and flags differences (unrecorded sales, wrong dispenser, double entry). Also raised in the AI alerts. |
| **Customers & credit** | Credit limits, balances, payments received, optional SMS notices and reminders. |
| **SMS** | Credit-sale notices, payment receipts, low-stock alerts to managers, due reminders; every message logged. |
| **Stock** | Tanks, dispensers, LPG counts, manual adjustments, price history. |
| **Ordering** | Fuel companies and what each says it can deliver ("Who can deliver?"), supply orders paid from a station **bank account** (35 Bangladesh banks preloaded), delivery adds stock. |
| **People** | Employees, attendance, leave with yearly quotas, payroll with overtime, payslips posting to Expenses. |
| **Resources & documents** | Dispensers, tanks, electric boards, generators and other equipment with service schedules; licences with expiry alerts. |
| **Reports** | Sales by day / month / year with comparison, VAT and discount totals, custom date range. **Excel export** (a workbook with the sales rows plus Summary and By hour / day / month sheets built from formulas, so you can filter or edit rows and the totals recalculate) and CSV. |
| **AI** | Stock-out forecasts and order suggestions, sales forecast, alerts, plus a Claude chat assistant (needs a key). |
| **Multi-station** | Each station has its own stock, sales, staff, banks, equipment and documents. An owner sees all; others only the stations they are added to; a switcher and an all-stations overview. |
| **REST API** | Token login, the same roles and station scoping as the screens. Documentation at `/api/v1/`. |

Roles: **Manager** (everything at their stations), **Cashier** (sales, customers, payments, shifts, meters, stock view), **Owner** (a Django superuser: all stations, creates stations and assigns people).

## Multi-station

Every record belongs to one station and every query is limited to the station you are working on, so one station can never see or change another's data. The owner adds stations under **Stations & access** (and can copy another station's product list), then picks who may use each. API calls choose a station with the `X-Station: <code>` header. A person with no station can sign in but sees nothing.

## VAT and discounts

Each product has a **VAT rate**; set the real rates for your products (the demo values are illustrative). `PRICES_INCLUDE_VAT=1` (default) treats shelf prices as VAT-inclusive, so VAT is shown as part of the total; `0` adds VAT on top. The rate in force is saved on each sale. A cashier may discount up to `CASHIER_MAX_DISCOUNT_PERCENT` of a sale; managers have no cap. Every discount needs a reason and appears on the receipt and in reports. Put the station's VAT registration number (BIN) on the station record so it prints on receipts.

## SMS

By default `SMS_BACKEND=console`: messages are **recorded in the log but not sent**. To send real SMS, use your provider's HTTP API: set `SMS_BACKEND=http`, `SMS_HTTP_URL`, `SMS_API_KEY`, `SMS_SENDER_ID` and `SMS_HTTP_PARAMS` (a JSON object whose field names follow your provider's documentation; `{to}`, `{message}`, `{key}`, `{sender}` are filled in). Set `SMS_HTTP_SUCCESS_TEXT` if the provider replies with a success word. Numbers are normalised to Bangladesh mobile format. A failed SMS never blocks a sale. **Provider APIs differ and this has not been tested against a live gateway**: send a test message from the SMS page first.

## Receipt printer

Set `RECEIPT_PRINTER_HOST` (the printer's IP, port 9100) and use **Thermal printer** on a sale. For other printers use **Print receipt** (an 80 mm page for the browser's print dialog and any installed printer driver) or download the ESC/POS file. Receipts are plain ASCII ("Tk" for the taka sign) because thermal printers lack Bangla fonts. **Not tested on real printer hardware**; the output is verified against the ESC/POS command set and a network test.

## REST API

Get a key with `POST /api/v1/auth/token/` (username, password), then send `Authorization: Token <key>`. Endpoints cover products, tanks, dispensers, customers and payments, sales (create and void), shifts, meter readings and reconciliation, supplier availability, supply orders, employees and sales reports. Money is returned as strings. Lists are paged; 600 requests an hour per user. Full list at `/api/v1/` in the running app. Every action uses the same service code as the screens, so the API cannot do anything the screens cannot.

## Things to know

- **Banking is a ledger, not a bank connection.** Payments are recorded in this system and the bank's reference is typed in; nothing is sent to a bank.
- **Fuel company stock is entered by hand**, from what each depot confirms. The seeded companies, quantities and prices are demo values.
- **AI assistant** uses the Claude API (`claude-opus-5-5`), off until `ANTHROPIC_API_KEY` is set. Each question sends a text summary of the active station's data (sales, stock, prices, bank balances without account numbers, top debtors' names) to Anthropic; phone numbers, IDs and account numbers are not sent. 30 questions per user per hour.
- Payroll follows common Bangladesh practice (26 paid days, overtime at 2x, Labour Act leave quotas); have an accountant confirm before paying real wages.
- Stock and money changes all go through `services.py` modules inside database transactions.
- For a server: set `DJANGO_DEBUG=0`, a real `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS`, serve `media/` properly, and use HTTPS.

## Not included

Multi-currency, automated bank integration, fuel-company live stock feeds, mobile apps, per-station roles (a person has one role everywhere they are added).
