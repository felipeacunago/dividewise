# DivideWise

A Splitwise-style app for sharing expenses with friends. The web UI is in Spanish; the backend code is in English.
It also exposes an **MCP server** so an assistant like Claude can add expenses and check balances for you.

- **Backend:** Python, FastAPI (`app/`), Supabase Postgres via PostgREST with the secret key
- **Auth:** Supabase Auth (email + password); the API verifies access tokens with the project's JWKS
- **Frontend:** plain HTML/CSS/JS in `static/` (no build step), supabase-js from a CDN
- **MCP:** streamable HTTP at `/mcp`, authenticated with personal API tokens (`dw_...`) created in *Ajustes*
- **Deploy:** Cloud Build trigger `dividewise-deploy` → Cloud Run service `dividewise` (us-central1) on every push to `main`

## One-time setup

1. **Database:** open the Supabase SQL editor and run [`supabase/schema.sql`](supabase/schema.sql).
2. **Auth redirect:** in Supabase → Authentication → URL Configuration, set the Site URL (and add a redirect URL)
   to the Cloud Run URL, so confirmation and password-reset emails link back to the app.

## Configuration

The service reads these environment variables. In Cloud Run they come from Secret Manager, wired in by the
deploy step of `cloudbuild.yaml`:

| Env var | Secret |
| --- | --- |
| `SUPABASE_URL` | `dividewise-supabase-url` |
| `SUPABASE_PUBLISHABLE_KEY` | `dividewise-supabase-publishable-key` |
| `SUPABASE_SECRET_KEY` | `dividewise-supabase-secret-key` |
| `SUPABASE_JWKS_URL` | `dividewise-supabase-jwks-url` |

To rotate a value: `printf '%s' NEW_VALUE | gcloud secrets versions add <secret> --data-file=-`, then redeploy.

## Deploy pipeline

Push to `main` → the trigger runs as `amigosecreto-deployer@portafolio-407913.iam.gserviceaccount.com`:
sanity check → docker build → push to Artifact Registry (`dividewise` repo) → `gcloud run deploy` with the
secrets → `/health` check. The service runs as `dividewise-run@…`, which is the only identity allowed to read the secrets.

## Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export SUPABASE_URL=... SUPABASE_PUBLISHABLE_KEY=... SUPABASE_SECRET_KEY=... SUPABASE_JWKS_URL=...
.venv/bin/uvicorn app.main:app --reload --port 8080
```

## Connecting Claude (MCP)

In the app, go to **Ajustes → Conectar con Claude**, create a token, then:

```bash
claude mcp add --transport http dividewise https://<service-url>/mcp --header "Authorization: Bearer dw_..."
```

Clients that only accept a URL can use `https://<service-url>/mcp?token=dw_...`.

Tools: `list_groups`, `get_group`, `create_group`, `add_member`, `add_expense`, `list_expenses`,
`update_expense`, `delete_expense`, `record_payment`. Groups and people can be named loosely
(case- and accent-insensitive), and `"me"` means the token's owner.
