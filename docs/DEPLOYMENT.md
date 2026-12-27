# Deployment (Railway, one Docker service + PostgreSQL)

Status: **deployed** on 27 Dec 2026 at https://twiggy-genie-production-506e9502.up.railway.app, following exactly this guide. Railway built the Dockerfile, and the start sequence (migrate, dataset download and verify, seed, demo users, serve) ran as described. Live checks are in [DEPLOYMENT_VERIFICATION.md](DEPLOYMENT_VERIFICATION.md).

**Command-line route used for this deployment** (Railway CLI, after `railway login`): `railway init --name twiggy-genie`, `railway add --database postgres`, `railway add --service twiggy-genie --repo <owner>/twiggy-genie --branch main`, `railway domain --service twiggy-genie --port 8000`, then `railway variable set KEY=value --service twiggy-genie --skip-deploys` for each non-secret variable below. The three secrets were set with `scripts/set-railway-secrets.ps1`, which generates the HMAC key and admin token locally and reads the Groq key from a hidden prompt, so no secret is ever displayed. Finally `railway redeploy --service twiggy-genie`.

## What the container does

`docker/start.sh` stops at the first error. In order:

1. `alembic upgrade head` (0001 schema, 0002 session lease)
2. `scripts/fetch_dataset.py --download`: if `TWIGGY_DATA_DIR` (`/srv/data/source/original` in the image) has no dataset, it downloads the official ZIP. It then verifies SHA-256 `c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f` and the file list, and extracts the files. No local Windows path is involved.
3. `scripts/seed_database.py --if-empty` (idempotent)
4. `scripts/seed_demo_users.py`: the README test logins (idempotent; skip with `SEED_DEMO_USERS=false`)
5. `uvicorn app.main:app` on `$PORT` with proxy headers

One image serves REST, `/mcp` and the built web app. Node 22 builds `frontend/dist`, and Python 3.13-slim runs as non-root uid 10001.

## Railway, step by step

1. **Push the repository to GitHub** (public, created after the brief unlocked).
2. In Railway: **New Project → Deploy from GitHub repo**, and pick the repo. `railway.json` selects the Dockerfile and the `/readyz` health check (120 s timeout).
3. **Add PostgreSQL:** New → Database → PostgreSQL.
4. **Networking:** on the app service, open Settings → Networking → **Generate Domain**. Note `<app>.up.railway.app`.
5. **Variables** on the app service (the Variables tab; Railway stores them as secrets):

| Variable | Value |
|---|---|
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (a reference to the Postgres service; `postgresql://` is converted to the psycopg driver automatically) |
| `PORT` | `8000` |
| `PUBLIC_BASE_URL` | `https://<app>.up.railway.app` |
| `INTERNAL_MCP_URL` | `http://127.0.0.1:8000/mcp` |
| `ALLOWED_HOSTS` | `<app>.up.railway.app` (loopback is always allowed for Genie's internal MCP calls) |
| `ALLOWED_ORIGINS` | `https://<app>.up.railway.app` |
| `FORWARDED_ALLOW_IPS` | `*` |
| `CONFIRMATION_HMAC_KEYS` | `v1:<new base64 32 bytes>` (see below) |
| `CONFIRMATION_HMAC_ACTIVE_KID` | `v1` |
| `ADMIN_TOKEN` | `<new random token>` |
| `LLM_PROVIDER` | `groq` |
| `GROQ_API_KEY` | your key from https://console.groq.com/keys (never commit it) |
| `GROQ_MODEL` | `openai/gpt-oss-20b` |
| `LLM_TIMEOUT_SECONDS` | `15` |
| `LLM_MAX_RETRIES` | `0` (protects the free quota) |
| `LLM_FALLBACK_TO_RULES` | `true` |

Generate fresh secrets locally. Don't reuse the ones in your local `.env`.

```powershell
python -c "import os,base64;print('v1:'+base64.b64encode(os.urandom(32)).decode())"
python -c "import secrets;print(secrets.token_urlsafe(32))"
```

6. **Deploy.** The first start downloads and seeds the dataset, which takes about 1–2 minutes. The deployment turns healthy when `/readyz` reports 120 restaurants and 3,000 dishes.
7. **Verify:** work through [DEPLOYMENT_VERIFICATION.md](DEPLOYMENT_VERIFICATION.md), including the live Groq eval and MCP Inspector.

## Groq free tier

Limits are per model and per account; check them in the Groq console. On 26 Dec 2026 the response headers for `openai/gpt-oss-20b` on our free account reported **100 requests per day** and **8,000 tokens per minute**. One Genie turn uses about 900 tokens, so a judge's chat session costs one request per message that needs understanding: approvals ("yes") and quantities over 50 are handled without the model. Run the full live eval (about 41 requests) before the judging window, not during it. The adapter turns off SDK retries and never retries a 429. After a 429 it pauses Groq for the `retry-after` period (60 s if none is given); after an auth or unknown-model error it pauses for 10 minutes. While Groq is paused, Genie uses the rule-based extractor and the web app says so. The MCP tools never call the model, so external MCP clients are unaffected by Groq outages or quota limits.

## Docker Compose (local)

```bash
cp .env.example .env        # set POSTGRES_PASSWORD, CONFIRMATION_HMAC_KEYS, ADMIN_TOKEN (and GROQ_* if wanted)
docker compose up --build
```

If the container cannot reach the dataset URL, mount the extracted files at `/srv/data/source/original` (read-only is fine).

## Rotating the confirmation key

Add a new key and switch the active id: `CONFIRMATION_HMAC_KEYS=v1:<old>,v2:<new>` with `CONFIRMATION_HMAC_ACTIVE_KID=v2`. Outstanding `rc_v1_…` IDs stay verifiable until they expire (5 minutes). Then remove `v1`.

## Rollback

Railway keeps every deployment. A new deployment only receives traffic after `/healthz` passes, so a failed build or
start leaves the previous one serving. To roll back a bad but healthy release: Railway dashboard → service →
**Deployments** → the previous successful deployment → **Redeploy** (or `git revert <commit>` and push). Migrations are
additive only (no destructive migration exists), so the previous image runs against the current schema. New settings
added on 27 Dec (`CANCEL_WINDOW_SECONDS`) have safe defaults and need no variable.
