# DivideWise

A Splitwise-style app for sharing expenses with friends. The web UI is in Spanish; the backend code is in English.
It also exposes an **MCP server** so an assistant like Claude can add expenses and check balances for you.

- **Backend:** Python, FastAPI (`app/`), Supabase Postgres via PostgREST with the secret key
- **Identity:** Google accounts through IAP. The web service verifies IAP's signed
  `x-goog-iap-jwt-assertion` header; users are keyed by email in the `users` table (no app login)
- **Frontend:** plain HTML/CSS/JS in `static/` (no build step)
- **MCP:** streamable HTTP at `/mcp` on a separate public service. Clients sign in with OAuth 2.1
  (dynamic client registration, consent screen on the IAP-protected web app, rotating refresh tokens);
  static API tokens (`dw_...`) from *Ajustes* also work
- **Deploy:** Cloud Build trigger `dividewise-deploy` → on every push to `main`, one image is deployed to two
  Cloud Run services in us-central1:

| Service | `APP_ROLE` | Access | Serves |
| --- | --- | --- | --- |
| `dividewise` | `web` | IAP (Google sign-in) | UI + `/api` |
| `dividewise-mcp` | `mcp` | public, OAuth or `dw_` token required | `/mcp`, OAuth endpoints, `/health` |

## One-time setup

1. **Database:** open the Supabase SQL editor and run [`supabase/schema.sql`](supabase/schema.sql) (already done).
   That file is the full current schema, for new databases. Changes to an existing one are in
   [`supabase/migrations/`](supabase/migrations): run the new files there, in order, **before** pushing the code that needs them.
2. **Who can use the app:** grant people IAP access to the web service:

   ```bash
   gcloud beta iap web add-iam-policy-binding --resource-type=cloud-run --service=dividewise \
     --region=us-central1 --member=user:someone@gmail.com --role=roles/iap.httpsResourceAccessor
   ```

   Add someone to a group by their Google email and the group appears for them on their first visit.

## Currencies and spending periods

Every expense and payment has its own currency; the group's currency is only the default for new ones.
Nothing is converted: balances, suggested payments and totals are kept per currency, and a payment only
settles debt in its own currency.

The home page shows your share of the spending per period. Periods open on the 19th and run to the 18th of
the next month (`BILLING_DAY` in `app/service.py`).

## Configuration

Secrets come from Secret Manager, wired in by the deploy steps of `cloudbuild.yaml`:

| Env var | Source |
| --- | --- |
| `SUPABASE_URL` | secret `dividewise-supabase-url` |
| `SUPABASE_SECRET_KEY` | secret `dividewise-supabase-secret-key` |
| `APP_ROLE` | `web` or `mcp`, set per service |
| `IAP_AUDIENCE` | web only: `/projects/<number>/locations/us-central1/services/dividewise` |
| `MCP_PUBLIC_URL` | URL of `dividewise-mcp`: OAuth issuer, shown in *Ajustes* |
| `WEB_PUBLIC_URL` | URL of `dividewise`: where the OAuth consent page lives |
| `DEV_USER_EMAIL` | local development only: act as this user without IAP. Never set in Cloud Run |

To rotate a value: `printf '%s' NEW_VALUE | gcloud secrets versions add <secret> --data-file=-`, then redeploy.

## Deploy pipeline

Push to `main` → the trigger runs as `amigosecreto-deployer@portafolio-407913.iam.gserviceaccount.com`:
sanity check → docker build → push to Artifact Registry (`dividewise` repo) → deploy `dividewise-mcp` →
deploy `dividewise` → health check. The service runs as `dividewise-run@…`, which is the only identity allowed to read the secrets.

## Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export SUPABASE_URL=... SUPABASE_SECRET_KEY=... DEV_USER_EMAIL=you@gmail.com
APP_ROLE=web .venv/bin/uvicorn app.main:app --reload --port 8080   # UI + API
APP_ROLE=mcp .venv/bin/uvicorn app.main:app --reload --port 8081   # MCP
```

## iPhone app

`ios/` is a small SwiftUI app (sign-in, groups and balances) that uses the same `/api` through IAP. It signs in
with its own OAuth client of type iOS (no secret) and asks Google for an ID token whose audience is the IAP web
client; IAP accepts it as `Authorization: Bearer`. People need the same IAP access as for the web app.
`scripts/iap_token_test.py` checks that flow from a terminal.

GitHub Actions (`.github/workflows/ios.yml`) builds and tests it. On `main` it publishes a release with an unsigned
`.ipa`, which [SideStore](https://docs.sidestore.io) signs and installs on the phone. Add this source in SideStore:

```
https://github.com/felipeacunago/dividewise/releases/latest/download/sidestore.json
```

## Connecting Claude (MCP)

MCP URL: `https://dividewise-mcp-316948282598.us-central1.run.app/mcp`

- **Claude (web/desktop):** Settings → Connectors → Add custom connector → paste the URL.
- **Claude Code:** `claude mcp add --transport http dividewise <MCP URL>`, then run `/mcp` to authorize.

Claude registers itself, opens the consent page (on the web app, so IAP identifies you) and receives a
1-hour access token plus a 30-day refresh token. Each refresh rotates both, so an active connection stays
signed in; one unused for 30 days expires. Connections are listed and can be disconnected in *Ajustes*.
Codes and tokens are stored only as SHA-256 hashes (`app/oauth.py`, `app/consent.py`).

Clients without OAuth support can use a static API token from *Ajustes* in the `Authorization` header
(never in the URL). Static tokens expire after 30 days, 90 days (default), 1 year or never.

Tools: `list_groups`, `get_group`, `create_group`, `add_member`, `add_expense`, `list_expenses`,
`update_expense`, `delete_expense`, `record_payment`, `search_expenses`, `spending_summary`.

`search_expenses` and `spending_summary` share one set of filters (groups, period or date range, text,
categories, who paid, who participated, amount range, only-mine). Filtering and totals run in Postgres
(`dw_*` functions in `supabase/schema.sql`, callable only with the secret key); totals are kept per
currency and report *my share*, *I paid* and the *group total*. Periods such as `this_month` use
`APP_TIMEZONE` (default `America/Santiago`). Groups and people can be named loosely
(case- and accent-insensitive), and `"me"` means the token's owner.
