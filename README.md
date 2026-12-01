# Fuel & LPG Filling Station Management

Django + PostgreSQL system for a station that sells **petrol, octane, diesel** (from tanks, through pumps) and **LPG cylinders**.
Server-rendered pages (Django templates, Bootstrap 5), no separate frontend build.

## Run it

1. **Create the PostgreSQL database** (once):
   ```sql
   CREATE DATABASE fuel_station;
   ```
2. **Configure**: copy `.env.example` to `.env` and set `DB_USER`, `DB_PASSWORD` (and `DB_HOST` / `DB_PORT` if not local).
3. **Install and start**:
   ```
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py seed_demo          # optional: demo users and sample data
   python manage.py runserver 8765
   ```
   Open http://127.0.0.1:8765/ and sign in as `manager / manager123` or `cashier / cashier123` (demo logins: change them).
   Without demo data run `python manage.py seed_demo --roles-only`, then `python manage.py createsuperuser`; superusers have manager rights.

`python manage.py test` runs 90+ tests. They need a database the test user can create; to run them on SQLite instead set `DB_ENGINE=sqlite`.

## Modules

| Area | What it does |
|---|---|
| **Sales** | Fuel sold through a pump (draws down its tank) or LPG by the cylinder (with empty-cylinder exchange); cash / card / mobile / credit; printable receipt; void restores stock and customer balance. |
| **Customers** | Credit limits, balances, payments received. |
| **Stock** | Tanks, pumps, LPG counts, manual adjustments (evaporation, dip differences), price history. |
| **Ordering** | Fuel companies and what each says it can deliver (cheapest-first "Who can deliver?" finder), supply orders, paid from a station **bank account** (Islami Bank, AIBL, BRAC, IFIC and 30 other Bangladesh banks preloaded), delivery adds stock automatically. |
| **People** | Employees (role, NID, pay type, shift length), daily attendance with check-in/out, leave (casual, sick, annual, occasional, unpaid) with yearly quotas, payroll with overtime at 2x, payslips that post to Expenses. |
| **Resources** | Dispensers and tanks (created automatically), electric boards, meters, generators, compressors, fire safety, CCTV: details, service schedule, maintenance log with cost. |
| **Documents** | Licences, agreements, insurance, calibration certificates with file upload and expiry alerts. |
| **Reports** | Sales for a day (by hour), month (by day) or year (by month) with comparison to the previous period, CSV export, custom date range. |
| **AI** | Stock-out forecasts and order suggestions, 7-day sales forecast, anomaly / credit / margin alerts (computed locally), plus a chat assistant that answers questions about your data (needs an API key). |

Roles: **Manager** (everything) and **Cashier** (sales, customers, payments, stock view). Superusers count as managers.

## Things to know

- **Banking is a ledger, not a bank connection.** Payments are recorded against the station's account in this system and the bank's reference number is typed in. Nothing is sent to or read from a bank. Real online-banking integration needs each bank's API agreement and is not included.
- **Fuel company stock is entered by hand**, from what each depot confirms. It is not a live feed from the companies. Every row shows how old its figure is. The seeded companies, quantities and prices are **demo values**: replace them.
- **AI assistant** uses the Claude API (`claude-opus-5-5` by default). It is off until `ANTHROPIC_API_KEY` is set. When on, each question sends a text summary of station data (sales, stock, prices, bank balances without account numbers, top debtors' names) to Anthropic; phone numbers, IDs and account numbers are not sent. Questions are limited to 30 per user per hour. The forecasts and alerts need no key.
- Forecasts are simple statistics (recent averages and weekday patterns), meant to prompt a look, not to replace judgement.
- Payroll follows common Bangladesh practice (26 paid days a month, overtime at 2x the ordinary hourly rate, leave quotas from the Labour Act). Change `WORKING_DAYS_PER_MONTH`, `OVERTIME_MULTIPLIER` and `LEAVE_QUOTA` to match your policy, and have an accountant confirm before relying on it for real wages.
- Stock and money changes all go through `services.py` modules inside database transactions (no negative stock, no overdrawn bank account, credit limits, voids reverse everything).
- Set `DJANGO_DEBUG=0`, a real `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS` before putting it on a server, and serve `media/` (uploaded documents and photos) properly there.

## Not included

Pump meter-reading reconciliation, shift handover, VAT/discounts, SMS and receipt-printer integration, multi-station support, a REST API.
