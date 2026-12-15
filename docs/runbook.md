# Cracken API runbook

Two Fly.io apps in London (`lhr`), each with its own Managed Postgres cluster and secrets:

| | Staging | Production |
| --- | --- | --- |
| Fly app | `cracken-staging` | `cracken-production` |
| Config | `fly.staging.toml` | `fly.production.toml` |
| URL | https://cracken-staging.fly.dev | `https://api.<your-domain>` (and https://cracken-production.fly.dev) |
| Database | `cracken-staging-db` | `cracken-production-db` |
| Machines | 1, stops when idle | 1, always on |

## One-time setup

Needs [flyctl](https://fly.io/docs/flyctl/install/) and `fly auth login`. If an app name is
taken on Fly, pick another and change `app =` in the matching `fly.*.toml` and the URLs in
`.github/workflows/deploy.yml`.

For each of `staging` and `production` (shown for staging):

```bash
# 1. App and database
fly apps create cracken-staging
fly mpg create -n cracken-staging-db -r lhr      # pick the cheapest plan offered
fly mpg attach <cluster-id> -a cracken-staging   # sets DATABASE_URL (pooled)

# 2. Direct (unpooled) URL for migrations: copy it from the cluster's
#    Connection tab in the Fly dashboard
fly secrets set -a cracken-staging --stage DIRECT_DATABASE_URL='postgres://...'

# 3. App secrets
fly secrets set -a cracken-staging --stage \
  SECRET_KEY="$(openssl rand -hex 32)" \
  APPLE_CLIENT_IDS=com.shayodonnell.Cracken \
  RESEND_API_KEY=re_... \
  EMAIL_FROM='Cracken <signin@<your-domain>>'
# Optional: SENTRY_DSN, APPLE_TEAM_ID, APPLE_KEY_ID, APPLE_PRIVATE_KEY

# 4. Deploy token for GitHub Actions (scoped to this one app)
fly tokens create deploy -a cracken-staging
```

Then in GitHub, **Settings > Environments**:

- Create `staging` and `production`. In each, add an environment secret `FLY_API_TOKEN` with
  that app's deploy token.
- In `production`, tick **Required reviewers** and add yourself. This is the approval step.

Use a separate `SECRET_KEY` per environment, so staging tokens don't work on production.

## Deploying

- **Normal:** merge to `main`. When CI passes, the **Deploy** workflow deploys to staging, then
  waits. Approve it in the Actions tab (Review deployments) to ship the same commit to production.
- **By hand:** Actions > Deploy > Run workflow (redeploys `main`), or locally
  `fly deploy --config fly.production.toml`.
- Migrations (`alembic upgrade head`) run before the new version starts. If they fail, the deploy
  stops and the old version keeps serving.
- Check: `curl https://cracken-staging.fly.dev/health` should return `{"status":"healthy",...}`.
  Logs: `fly logs -a cracken-staging`.

## Rolling back

```bash
fly releases -a cracken-production --image   # find the last good image
fly deploy --config fly.production.toml --image registry.fly.io/cracken-production:deployment-...
```

Or revert the bad commit on `main` and let it deploy. A rollback does not undo migrations: if the
bad release changed the schema, write a forward migration rather than downgrading.

## Restoring a backup

Managed Postgres takes a daily full backup. A restore goes into a **new** cluster; the old one is
left as it was.

```bash
fly mpg list                                   # cluster ids
fly mpg backup list <cluster-id> --all         # backup ids
fly mpg restore <cluster-id> --backup-id <id> -n cracken-production-restore
fly mpg status <new-cluster-id>                # wait until ready
```

Then point the app at it: `fly mpg attach <new-cluster-id> -a cracken-production` (rename or unset
the old `DATABASE_URL` first if asked), update `DIRECT_DATABASE_URL`, and check `/health`. Delete
the old cluster only once you're sure.

Point-in-time restore (`--pitr-time`) needs a paid plan above Developer.

## Custom domain and HTTPS

```bash
fly certs add api.<your-domain> -a cracken-production
```

It prints the DNS records to add at your registrar (a CNAME to `cracken-production.fly.dev`, or
A/AAAA records, plus an `_acme-challenge` CNAME). Fly issues and renews the Let's Encrypt
certificate itself; `fly certs check api.<your-domain> -a cracken-production` shows when it's
ready. Then set the iOS app's Release `CRACKEN_API_BASE_URL` to `https://api.<your-domain>`.

## Uptime alerts

Fly's own `/health` check (in `fly.*.toml`) stops traffic to a broken machine but doesn't alert
anyone. For alerts, add a monitor in [Better Stack Uptime](https://betterstack.com/uptime) (free
plan checks every 3 minutes):

- URL `https://api.<your-domain>/health`, alert when it doesn't return 2xx (it returns 503 when
  the database is unreachable).
- Alert by email and the Better Stack phone app.

Don't monitor staging: it sleeps when idle, by design.

## Launch checklist

- [ ] Both apps, databases and secrets set up (above); `/health` healthy on both
- [ ] GitHub environments, deploy tokens and production reviewer set
- [ ] A merge to `main` deployed to staging and, after approval, production
- [ ] Domain verified in Resend; a sign-in code email arrives from production
- [ ] `api.<your-domain>` serves the API with a valid certificate
- [ ] Uptime monitor alerting on production `/health`
- [ ] Backup restore tested once into a scratch cluster (then delete it)
- [ ] Rollback tried once on staging
- [ ] Sentry DSN set on production (optional)
