# AnshAPI

API marketplace: React + Vite + TypeScript + Tailwind, FastAPI, PostgreSQL, Redis.

## Deploy (Ubuntu VPS)

1. Point DNS `A` records for `anshapi.tech` and `www` at the server. Install Docker (with Compose), Nginx and certbot.
2. Copy the project to `/opt/anshapi`, then `cp .env.example .env && chmod 600 .env` and fill every value.
3. `docker compose up -d --build` (migrations run on start). Check `curl http://127.0.0.1:4100/api/health`.
4. Get the certificate: `sudo systemctl stop nginx && sudo certbot certonly --standalone -d anshapi.tech -d www.anshapi.tech && sudo systemctl start nginx`.
   For renewals add `--pre-hook "systemctl stop nginx" --post-hook "systemctl start nginx"`.
5. `sudo cp nginx/anshapi.conf /etc/nginx/sites-available/anshapi.tech`, link it into `sites-enabled`, then `sudo nginx -t && sudo systemctl reload nginx`.
6. Open the firewall for 22, 80 and 443 only.
7. Sign up on the site, then `docker compose exec app python -m app.cli make-admin <username>`.
   Turn on two-factor sign-in (Dashboard > Profile and security); the admin panel requires it.
8. In ShreePay, create a merchant API key and put it in `SHREEPAY_API_KEY`.
9. Add the backup cron line from `scripts/backup.sh` and copy backups off the server.

If Cloudflare proxies the domain, configure Nginx `real_ip` for Cloudflare's ranges, or every visitor
shares Cloudflare's IP for rate limits and key allowlists.

## Before taking real money

- Pay Rs 10 end to end and confirm the wallet credit appears once.
- Publish one of your own APIs and call it through the gateway; search the response for your domain.
- Have someone qualified review the Terms, Privacy and Refund pages (they are drafts), and check the
  tax and payment rules that apply to holding buyers' wallet money and paying providers.

## Update and restore

    git pull && docker compose up -d --build
    docker compose stop app
    docker compose exec -T db pg_restore -U anshapi -d anshapi --clean --if-exists < db-STAMP.dump
    docker compose start app

## Develop and test

Needs local PostgreSQL and Redis. Create a database `anshapi_test`, then:

    cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
    DATABASE_URL=postgresql+asyncpg://USER:PASS@127.0.0.1:5432/anshapi_test pytest
    cd ../frontend && npm ci && npm run build

Tests drop and recreate every table in the test database and flush Redis database 15.

For `npm run dev`, run the API with `ENV=development PUBLIC_URL=http://localhost:5173 ENCRYPTION_KEY=...`
on port 4100. Session cookies are `Secure`; use Chrome or Firefox on `localhost`.

## How the parts work

| Concern | Where |
| --- | --- |
| Gateway: limits, quota, charging | `backend/app/services/gateway.py` |
| SSRF protection | `backend/app/services/ssrf.py` |
| Domain hiding | `backend/app/services/rewrite.py` |
| Ledger (integer paise, double entry) | `backend/app/services/ledger.py` |
| ShreePay credit, exactly once | `backend/app/services/payments.py` |

## Known limits

- Domain hiding rewrites text. A provider's domain drawn inside an image, or inside a compressed or
  encoded payload, cannot be detected. Domains the provider also owns under other names are not rewritten.
- Uptime and latency are measured from real gateway traffic; there is no synthetic monitoring.
- A provider cannot change the base URL or endpoints while anyone's paid period is running. Without paid
  subscribers, such a change takes the API offline until it is tested and reviewed again.
- Changing plan starts a new 30-day period with no pro-rating. Plans do not auto-renew.
- ShreePay allows 30 verifications a minute, so AnshAPI caps itself at 25. A large backlog of unpaid
  orders slows confirmation.
