# Cracken API runbook

Two Fly.io apps in London (`lhr`), each with its own Managed Postgres cluster and secrets:

| | Staging | Production |
| --- | --- | --- |
| Fly app | `cracken-staging` | `cracken-production` |
| Config | `fly.staging.toml` | `fly.production.toml` |
| URL | https://staging-api.shayodonnell.com | https://api.shayodonnell.com |
| Database | `cracken-staging-db` | `cracken-production-db` |
| Machines | 2, stop when idle | 2, always on |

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
  EMAIL_FROM='Cracken <signin@mail.shayodonnell.com>'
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

Managed Postgres backs up at least daily (also after some events, such as the first deploy). A
restore goes into a **new** cluster; the old one is left as it was. Tested 17 December 2026: an
empty database took about 75 seconds.

```bash
fly mpg list                                   # cluster ids
fly mpg backup list <cluster-id> --all         # backup ids
fly mpg restore <cluster-id> --backup-id <id> -n cracken-production-restore
fly mpg status <new-cluster-id>                # wait until ready

# Check it without installing psql
fly mpg connect <new-cluster-id> -d fly-db -c "select version_num from alembic_version;"
```

To point the app at it (`fly mpg attach` refuses while the app already has `DATABASE_URL`):

```bash
fly secrets unset DATABASE_URL --stage -a cracken-production
fly mpg attach <new-cluster-id> -a cracken-production
# Direct URL: credentials.database_url (the "direct." host) in
#   fly mpg status <new-cluster-id> --json
fly secrets set -a cracken-production DIRECT_DATABASE_URL='postgres://...'
```

Then check `/health`. Delete the old cluster only once you're sure.

Point-in-time restore (`--pitr-time`) needs a paid plan above Developer.

## Custom domain and HTTPS

```bash
fly certs add api.shayodonnell.com -a cracken-production
```

It prints the DNS records to add. shayodonnell.com's DNS is in Cloudflare: `api` and
`staging-api` have A/AAAA records to each app's Fly IPs plus an `_acme-challenge` CNAME, all
**DNS only** (grey cloud; Cloudflare's proxy stops Fly's certificate validating). Sign-in email
goes from `mail.shayodonnell.com`, verified in Resend with its own records there. Fly issues and renews the Let's Encrypt
certificate itself; `fly certs check api.shayodonnell.com -a cracken-production` shows when it's
ready. Then set the iOS app's Release `CRACKEN_API_BASE_URL` to `https://api.shayodonnell.com`.

## Uptime alerts

Fly's own `/health` check (in `fly.*.toml`) stops traffic to a broken machine but doesn't alert
anyone. Alerts come from a [Better Stack Uptime](https://betterstack.com/uptime) monitor (free
plan, checks every 3 minutes), set up 17 December 2026:

- URL `https://api.shayodonnell.com/health`, alert when it doesn't return 2xx (it returns 503 when
  the database is unreachable).
- Alert by email and the Better Stack phone app.

Don't monitor staging: it sleeps when idle, by design.

## Launch checklist

- [x] Both apps, databases and secrets set up (above); `/health` healthy on both
- [x] GitHub environments, deploy tokens and production reviewer set
- [x] A merge to `main` deployed to staging and, after approval, production
- [ ] Domain verified in Resend; a sign-in code email arrives from production
- [x] `api.shayodonnell.com` serves the API with a valid certificate
- [x] Uptime monitor alerting on production `/health`
- [x] Backup restore tested once into a scratch cluster (then deleted)
- [ ] Rollback tried once on staging
- [ ] Sentry DSN set on production (optional)
