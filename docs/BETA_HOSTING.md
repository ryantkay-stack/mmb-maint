# Beta hosting: server, installation, configuration and promotion

Status: planning document for beta 1.0. Nothing in this file has been deployed or tested on Azure yet. Items marked **Gap** are not yet in the code.

Read this with [ENTRA_MIGRATION.md](ENTRA_MIGRATION.md), which covers sign-in.

## 1. Recommended server

Host on **Microsoft Azure**. Your company mail is Microsoft 365, so Entra ID (formerly Azure AD) is already the identity provider for the majmgmt.com tenant. Azure keeps sign-in, billing and administration in one place.

| Part | Choice | Why |
|---|---|---|
| Web app | Azure App Service, Linux, Python 3.12, Standard tier (S1) | Managed HTTPS, custom domain, deployment slots. Slots are not available on the Basic tier |
| Database | Azure Database for PostgreSQL, Flexible Server, Burstable tier | Multi-user, backed up, survives app restarts. SQLite is not suitable for a hosted site |
| Uploads (photos, documents) | Azure Blob Storage (**Gap**: app writes to a local folder today) | App Service local disk is not durable |
| Secrets | Azure Key Vault, referenced from App Service settings | Keeps the secret key and database password out of config screens and files |
| Sign-in | Entra ID app registration (see ENTRA_MIGRATION.md) | Only people with majmgmt.com accounts can sign in |
| Region | Same region for all parts (East US or East US 2 suggested) | Lower latency and cost |

Estimated cost for up to 5 users, running around the clock, in USD per month (pay-as-you-go, East US; estimates from published list prices, confirm in the Azure pricing calculator before committing):

| Item | Setting | About per month |
|---|---|---|
| App Service plan | Linux, Standard S1 (needed for the beta and production slots) | $70 to $75 |
| PostgreSQL Flexible Server | Burstable B1ms, 32 GB storage, 7-day backup | $15 to $20 |
| Blob Storage (uploads) | Locally redundant, under 5 GB | $1 to $3 |
| Key Vault | Standard, a few hundred operations a month | under $1 |
| HTTPS certificate and custom domain | App Service managed certificate | $0 (the domain registration is extra, about $12 to $20 a year) |
| Bandwidth and logs | Small team usage | $1 to $5 |
| **Total** | | **about $90 to $105** |

If the slots are not needed at the start, use App Service Basic B1 (about $13) and deploy to one site. That brings the total to about $35 to $45 a month, but promotion then needs a rebuild step instead of a swap.

Microsoft 365 and Entra ID: sign-in for your staff works on the Entra free tier. Conditional Access rules (for example, requiring a compliant device) need Entra ID P1, which is included in some Microsoft 365 business plans; check the plan your tenant has before assuming it is free.

Use two App Service deployment slots on the same plan: **beta** (the slot the team tests on) and **production** (the live site). Promotion is described in section 5.

Do not use AWS for this. It would work, but it would add a second cloud and a second identity setup without a benefit for your situation.

## 2. Things to fix before the first hosted install

These are required before the app runs well on App Service. They are not done yet.

1. **Production server.** `requirements.txt` has no WSGI server. Add `gunicorn` and start the app with it. Use **one worker process with threads** (for example `gunicorn -w 1 --threads 8 -b 0.0.0.0:8000 "app:create_app()"`). The daily PM job runs as a thread inside each process, so several workers would each generate the same work orders.
2. **PostgreSQL driver.** Add `psycopg[binary]` to requirements and test a run against PostgreSQL. The app is written on SQLAlchemy and should work, but this has never been run.
3. **Uploads.** Move uploads to Blob Storage, or mount an Azure Files share at the path set by `MMB_UPLOADS`. The second option is smaller work and is acceptable for beta.
4. **Migrations.** Startup creates new tables and runs data migrations. Confirm that a copy of the alpha database loads cleanly on PostgreSQL before any real data is moved.
5. **Hosted mode.** Set `MMB_HOSTED=1` (section 4). This turns on secure cookies, 8-hour sessions, proxy handling, and blocks first-run setup.

## 3. Installation on the server

These steps are for the first beta install. They are written as a checklist because the portal screens change often.

1. **Resource group.** Create `rg-mmb-beta` in the chosen region.
2. **PostgreSQL.** Create a Flexible Server. Allow access from Azure services only. Create a database named `mmb`. Store the admin password in Key Vault.
3. **Key Vault.** Create `kv-mmb-beta`. Add two secrets: `mmb-secret-key` (a random string of at least 32 characters, generated locally with `python -c "import secrets; print(secrets.token_urlsafe(48))"`) and `mmb-database-url` (the PostgreSQL connection string).
4. **App Service.** Create a Linux web app with Python 3.12. Create the **beta** slot. Enable a system-assigned managed identity and give it "Key Vault Secrets User" on the vault.
5. **App settings** (section 4). Reference the Key Vault secrets with `@Microsoft.KeyVault(SecretUri=...)`.
6. **Startup command.** Set the startup command to the gunicorn command in section 2.
7. **Deploy.** Deploy the tagged release zip or the Git tag to the beta slot (section 5 gives the commands). Confirm the app starts and the log shows no errors.
8. **Custom domain and HTTPS.** Map a domain such as `cmms-beta.majmgmt.com`, add the TLS certificate (App Service managed certificate is fine for beta), and force HTTPS.
9. **Entra sign-in.** Complete ENTRA_MIGRATION.md before inviting anyone.
10. **First admin.** The first-run setup is disabled in hosted mode. Create the first admin through the process in ENTRA_MIGRATION.md (**Gap**), not through the old first-run screen.
11. **Smoke test.** Sign in, open a work order, make a change, confirm it appears in Audit log, confirm a PM schedule shows its next run date.
12. **Backup.** Turn on PostgreSQL backup retention (7 days minimum) and confirm a restore to a new server works once before go-live.

## 4. Configuration

Settings are read from environment variables. Set them in App Service Configuration, and keep secrets as Key Vault references.

| Variable | Required | Value for beta | Notes |
|---|---|---|---|
| `MMB_HOSTED` | Yes | `1` | Enables hosted mode. Refuses to start with the default secret |
| `MMB_SECRET_KEY` | Yes | Key Vault reference | At least 32 characters. Changing it signs everyone out |
| `DATABASE_URL` | Yes | Key Vault reference | `postgresql+psycopg://user:password@host:5432/mmb?sslmode=require` |
| `MMB_UPLOADS` | Yes | `/home/uploads` or the Azure Files mount path | Must be durable storage |
| `MMB_TIMEZONE` | Yes | `America/New_York` | Used for the midnight PM run |
| `MMB_SMTP_HOST`, `MMB_SMTP_PORT`, `MMB_SMTP_USER`, `MMB_SMTP_PASSWORD`, `MMB_SMTP_FROM` | Recommended | Company mail relay values | Without these, email goes to the outbox folder instead of being sent |
| `MMB_ONCALL_EMAIL`, `MMB_ONCALL_TEXT_GATEWAY` | Optional | As needed | On-call notifications |
| Entra settings (tenant ID, client ID, client secret or certificate, redirect URI) | Yes, after the Entra work | Defined in ENTRA_MIGRATION.md | **Gap** |

Do not set `MMB_DEV_SWITCHER`. It is for development only and lets a developer switch identities.

Keep the local test environment on its own settings. Never point a local copy at the beta database.

## 5. Promoting alpha builds to beta

Your local test environment is where alpha builds are tested. Beta is what the team and then production use. The promotion path is:

1. **Develop locally.** Work on `main` as now. Run the full test suite (`pytest`) before each commit.
2. **Commit and bump.** Commit with the version bump as now. Keep the alpha version number while work is still alpha.
3. **Tag the alpha release.** `git tag v0.15` and push the tag. The zip for the Windows package is built as now.
4. **Promote to beta when ready.** Create a beta release branch or tag, for example `beta/1.0`, from the same commit. Beta version numbers should not be the +1 per commit style; decide this before the first beta tag (see section 6).
5. **Deploy to the beta slot.** Use the App Service "Deploy from GitHub Actions" option, or `az webapp deploy --slot beta --src-path <zip>`. The deploy runs the test suite first in CI (**Gap**: a GitHub Actions workflow is not written yet).
6. **Smoke test on the beta slot.** Run the checklist in section 3, step 11, plus one sign-in by a non-admin user.
7. **Promote to production.** Use the slot swap: `az webapp deployment slot swap --resource-group rg-mmb-beta --name <app> --slot beta --target-slot production`. The previous production code stays in the beta slot, so a swap back is the rollback.
8. **Database changes.** Schema and data migrations run at startup, so a swap that adds a migration changes the production database. Take a PostgreSQL backup before each production swap that includes a migration. Migrations are one-way; rollback means restoring the backup.

Rule for every release: the local test copy is the first place a change is run, then beta, then production. Nothing goes to production that has not run on beta.

## 6. Decisions still open

- **Beta version number.** Beta 1.0 breaks the current rule that each commit bumps the version by one. Decide whether beta uses `1.0`, `1.0.1` and so on, with alpha continuing as `0.x`.
- **Repository.** GitHub publishing is blocked until a repository owner and name are provided and GitHub authentication is working (`gh auth login` or a valid token). Recommended: a private repository.
- **License.** No LICENSE file exists. For a private company tool, a "proprietary, all rights reserved" notice is usually the right choice.
- **Azure subscription owner and billing contact.**
- **Who administers Entra ID for majmgmt.com.**
- **Who can sign in.** Internal staff only is the simplest starting point.

## 7. Checklist before the beta invitation

- [ ] gunicorn and PostgreSQL driver added to requirements; tests pass against PostgreSQL
- [ ] Uploads on durable storage
- [ ] Key Vault secrets in place; no secrets in App Service plain-text settings
- [ ] Entra sign-in working (ENTRA_MIGRATION.md)
- [ ] Backup and restore tested
- [ ] Smoke test passed on the beta slot
- [ ] Data loaded from the alpha database only after a successful test copy
