# Maj Management CMMS: IT setup manual (beta hosting on Azure)

For: the IT person setting up the beta server
Owner: Project owner
Status: this manual describes steps that are planned. Items marked **Code change needed** are not in the software yet and must be done by the developer before the step can succeed. Do not start the server build until the code changes in Part 1 are merged.

Related documents in the repository: `docs/BETA_HOSTING.md` (architecture and cost), `docs/ENTRA_READINESS.md` (sign-in gaps), `docs/ENTRA_MIGRATION.md` (sign-in setup, to be written).

Never send passwords, secret keys or connection strings by email or chat. Store them only in Azure Key Vault (Part 2, step 4).

---

## Part 1: Code changes that must be done first (developer)

Complete these and run the test suite (`pytest`) before any server work begins.

- [ ] **1.1 Add a production web server.** Add `gunicorn` to `requirements.txt`. The app must run with one process and several threads, because the daily PM job runs inside each process. Startup command: `gunicorn -w 1 --threads 8 -b 0.0.0.0:8000 "app:create_app()"`.
- [ ] **1.2 Add a PostgreSQL driver.** Add `psycopg[binary]` to `requirements.txt`. Connection string format: `postgresql+psycopg://USER:PASSWORD@HOST:5432/mmb?sslmode=require`.
- [ ] **1.3 Test against PostgreSQL.** Run the full test suite with `DATABASE_URL` pointing at a PostgreSQL test database. Fix any failures before continuing.
- [ ] **1.4 Move uploads to durable storage.** Photos and documents are currently written to a local folder. Either the app writes to Azure Blob Storage, or Azure Files is mounted and the path is set in `MMB_UPLOADS`. The Azure Files option needs no code change beyond confirming the path is configurable.
- [ ] **1.5 Hosted mode.** `MMB_HOSTED=1` must refuse to start without a real secret key, use secure cookies, set 8-hour sessions, trust the proxy's headers, and turn off first-run local setup. Confirm each of these with a test.
- [ ] **1.6 Emergency administrator account.** Hosted mode needs one local recovery account named `admin` (see `docs/ENTRA_READINESS.md`, decision 3). **Code change needed**: the first-admin creation path for hosted mode is not yet defined. Without it, nobody can sign in until Entra sign-in is working.
- [ ] **1.7 Entra sign-in.** Not built yet. Required before any user other than the developer signs in. See `docs/ENTRA_MIGRATION.md` once written.
- [ ] **1.8 Release tag.** Tag the release that contains items 1.1 to 1.6 and confirm the Windows package still builds.

Do not deploy to the server until the developer confirms 1.1 to 1.6 are complete.

---

## Part 2: Azure setup (IT person)

Use one resource group and one region (East US) for everything. Name resources as shown so the rest of this manual matches. Use the Azure portal or Azure CLI; the portal steps are below.

**Step 1. Resource group**
1. Portal: *Resource groups* → *Create*.
2. Name: `rg-mmb-beta`. Region: `East US`.

**Step 2. PostgreSQL database**
1. *Azure Database for PostgreSQL flexible servers* → *Create*.
2. Server name: `psql-mmb-beta`. Region: East US. PostgreSQL version: 16 (or the newest offered).
3. Workload: *Development* or *Burstable B1ms*. Storage: 32 GB. Backup retention: 7 days.
4. Authentication: PostgreSQL authentication. Set an admin user name (not `admin` or `postgres`) and a long generated password. Save the password only in the password manager, then in Key Vault in step 4.
5. Networking: allow public access from Azure services. Do not allow all IP addresses.
6. After creation, create a database named `mmb`.
7. Confirm *Require SSL* is on.

**Step 3. Storage for uploads**
1. *Storage accounts* → *Create*. Name: `stmmbbeta` (lowercase, no dashes, globally unique; add digits if taken).
2. Redundancy: LRS. Access tier: Hot.
3. Create a file share named `uploads` (Azure Files, 50 GB quota) if the developer chose the Azure Files option in Part 1, item 1.4. Otherwise create a blob container named `uploads`.

**Step 4. Key Vault**
1. *Key Vaults* → *Create*. Name: `kv-mmb-beta`. Permission model: Azure role-based access control.
2. Add two secrets:
   - `mmb-secret-key`: a random value of at least 32 characters. Generate it on any computer with: `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Do not share the output by email.
   - `mmb-database-url`: the PostgreSQL connection string from Part 1, item 1.2, with the real user, password and host.
3. Record the secret URIs. They are needed in step 7.

**Step 5. App Service plan and web app**
1. *App Services* → *Create* → *Web App*.
2. Name: `app-mmb-beta` (must be globally unique; the address becomes `app-mmb-beta.azurewebsites.net`).
3. Publish: Code. Runtime stack: Python 3.12. Operating system: Linux.
4. Region: East US. Pricing plan: **Standard S1**. Basic does not allow deployment slots.
5. Create the web app, then in *Deployment slots* add a slot named `beta`. The main site is the **production** slot; keep it stopped until go-live.

**Step 6. Managed identity and Key Vault access**
1. On the web app: *Identity* → *System assigned* → *On* → *Save*.
2. On `kv-mmb-beta`: *Access control (IAM)* → *Add role assignment* → *Key Vault Secrets User* → assign to the web app's managed identity.
3. Repeat for the `beta` slot's identity.

**Step 7. App settings**
On the web app (and on the `beta` slot, separately), open *Settings* → *Environment variables* → *App settings* and add:

| Name | Value |
|---|---|
| `MMB_HOSTED` | `1` |
| `MMB_SECRET_KEY` | `@Microsoft.KeyVault(SecretUri=<uri of mmb-secret-key>)` |
| `DATABASE_URL` | `@Microsoft.KeyVault(SecretUri=<uri of mmb-database-url>)` |
| `MMB_UPLOADS` | the upload path from step 3 (for example `/mnt/uploads`) |
| `MMB_TIMEZONE` | `America/New_York` |
| `MMB_SMTP_HOST` | company mail relay host |
| `MMB_SMTP_PORT` | `587` |
| `MMB_SMTP_USER` | mail account user |
| `MMB_SMTP_PASSWORD` | `@Microsoft.KeyVault(SecretUri=<uri of an SMTP secret>)` (add this secret to Key Vault) |
| `MMB_SMTP_FROM` | the sender address the company uses |

Do not add `MMB_DEV_SWITCHER`. Save and restart.

**Step 8. Startup command**
*Configuration* → *General settings* → *Startup command*:
`gunicorn -w 1 --threads 8 -b 0.0.0.0:8000 "app:create_app()"`

**Step 9. Files on the server**
Deploy the code from the tagged release (developer provides the tag name). Use the zip deploy or the GitHub deployment option. The build must install `requirements.txt`.

**Step 10. Custom domain and HTTPS**
1. Choose a name such as `cmms-beta.majmgmt.com`. Add a CNAME record at the DNS host pointing to `app-mmb-beta.azurewebsites.net`, and a TXT record Azure gives for verification.
2. On the beta slot: *Custom domains* → add the name → *Add managed certificate*.
3. *Settings* → *Configuration* → *General settings* → *HTTPS Only*: On.

**Step 11. Backups**
1. On `psql-mmb-beta`: confirm backup retention is 7 days.
2. Once, restore the server to a new server name and confirm the `mmb` database appears. Delete the test restore afterwards.

**Step 12. Cost controls**
1. *Cost Management* → *Budgets* on `rg-mmb-beta`: set a monthly budget of $150 with email alerts at 80% and 100%.

---

## Part 3: First start and checks (IT person with developer)

- [ ] Open the beta slot's address. The sign-in page loads over HTTPS with no certificate warning.
- [ ] The log stream shows no errors on startup, and tables are created in PostgreSQL.
- [ ] Sign in with the emergency `admin` account (Part 1, item 1.6). Change its password immediately.
- [ ] Create a test work order and check it appears in *Audit log*.
- [ ] Confirm a PM schedule shows a next-run date.
- [ ] Upload a photo to a work order and confirm it is still there after restarting the web app.
- [ ] Restart the web app and confirm data is intact.
- [ ] Send a test email (a request form or a notification) and confirm it arrives. If it lands in the outbox folder instead, the mail settings are wrong.
- [ ] Sign in with a non-admin test account (after Entra is working).

Do not invite staff until every item above passes on the beta slot.

---

## Part 4: Promoting a new release

Developer side: tag the release on `main`, run tests, and deploy to the `beta` slot.

IT side:
1. Confirm the beta deployment started in the deployment logs.
2. Run the Part 3 checks on the beta slot.
3. Take a PostgreSQL backup before any release that changes the database. Migrations run automatically at startup and cannot be reversed by a swap.
4. When beta passes, swap slots: *Deployment slots* → *Swap* → source `beta`, target `production`.
5. To roll back, swap again.

---

## Part 5: Open items for the project owner to decide

- Beta version numbering (1.0 or a different scheme).
- Who administers Entra ID for majmgmt.com.
- Who owns the Azure subscription and billing.
- Internal staff only, or external users as well.
- A repository owner and name, so the code can be published (GitHub access is not working yet).
