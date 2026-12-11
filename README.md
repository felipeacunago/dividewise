# DivideWise

A Splitwise-style app for sharing expenses with friends. The web UI is in Spanish; the backend code is in English.
It also exposes an **MCP server** so an assistant like Claude can add expenses and check balances for you.

- **Backend:** Python, FastAPI (`app/`), Supabase Postgres via PostgREST with the secret key
- **Identity:** Google accounts through IAP. The web service verifies IAP's signed
  `x-goog-iap-jwt-assertion` header; users are keyed by email in the `users` table (no app login)
- **Frontend:** plain HTML/CSS/JS in `static/` (no build step)
- **MCP:** streamable HTTP at `/mcp` on a separate public service, authenticated with personal API tokens
  (`dw_...`) created in *Ajustes*
- **Deploy:** Cloud Build trigger `dividewise-deploy` → on every push to `main`, one image is deployed to two
  Cloud Run services in us-central1:

| Service | `APP_ROLE` | Access | Serves |
| --- | --- | --- | --- |
| `dividewise` | `web` | IAP (Google sign-in) | UI + `/api` |
| `dividewise-mcp` | `mcp` | public, `dw_` token required | `/mcp`, `/health` |

## One-time setup

1. **Database:** open the Supabase SQL editor and run [`supabase/schema.sql`](supabase/schema.sql) (already done).
2. **Who can use the app:** grant people IAP access to the web service:

   ```bash
   gcloud beta iap web add-iam-policy-binding --resource-type=cloud-run --service=dividewise \
     --region=us-central1 --member=user:someone@gmail.com --role=roles/iap.httpsResourceAccessor
   ```

   Add someone to a group by their Google email and the group appears for them on their first visit.

## Configuration

Secrets come from Secret Manager, wired in by the deploy steps of `cloudbuild.yaml`:

| Env var | Source |
| --- | --- |
| `SUPABASE_URL` | secret `dividewise-supabase-url` |
| `SUPABASE_SECRET_KEY` | secret `dividewise-supabase-secret-key` |
| `APP_ROLE` | `web` or `mcp`, set per service |
| `IAP_AUDIENCE` | web only: `/projects/<number>/locations/us-central1/services/dividewise` |
| `MCP_PUBLIC_URL` | web only: URL of `dividewise-mcp`, shown in *Ajustes* |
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

## Connecting Claude (MCP)

In the app, go to **Ajustes → Conectar con Claude**, create a token, then:

```bash
claude mcp add --transport http dividewise https://dividewise-mcp-316948282598.us-central1.run.app/mcp --header "Authorization: Bearer dw_..."
```

Tokens are accepted only in the `Authorization` header (never in the URL, which would end up in request logs).
They expire after 30 days, 90 days (default) or 1 year, or never, as chosen when creating them, and each request
is checked against the database, so revoking a token takes effect immediately. The database stores only a
SHA-256 hash of each token.

Tools: `list_groups`, `get_group`, `create_group`, `add_member`, `add_expense`, `list_expenses`,
`update_expense`, `delete_expense`, `record_payment`. Groups and people can be named loosely
(case- and accent-insensitive), and `"me"` means the token's owner.
