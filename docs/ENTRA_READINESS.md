# Maj Management CMMS: Entra sign-in readiness plan

Status: planning only. No sign-in code has changed. Based on Alpha 0.10 (tag v0.10).

## 1. What already helps

- `User.entra_object_id` exists (`app/models.py`, marked for phase two) but nothing reads or writes it yet.
- `User.email` exists and can be used to match a person on first sign-in.
- Sign-in is already gated for every page except public request forms (`PUBLIC_ENDPOINTS` in `app/routes.py`), so a new login method plugs into one place.
- Inactive users are already refused at each request (`app/__init__.py`).
- Per-property roles (`user_properties.role`) and the audit trail (`actor_id`) are independent of how a person signs in, so they carry over unchanged.
- The development "Working as" switcher is off unless `MMB_DEV_SWITCHER=1`.

## 2. Gaps for a hosted version

| # | Gap | Where | Why it matters when hosted |
|---|---|---|---|
| 1 | The session secret falls back to `dev-only-change-me` if `MMB_SECRET_KEY` is missing. | `app/__init__.py` | Anyone who knows the default could forge a session. The hosted app must refuse to start without a real secret. |
| 2 | Session cookies have no `Secure`, `HttpOnly` or `SameSite` settings, and there is no session timeout. | `app/__init__.py` | Needed for HTTPS. Sessions should expire. |
| 3 | First-run setup is allowed from `127.0.0.1` or `::1`, based on `request.remote_addr`. | `app/routes.py` (`login`) | Behind a reverse proxy, every request appears to come from the proxy's address. Without proxy-header handling, the check would be wrong. Setup must be turned off entirely when hosted. |
| 4 | Local passwords are the only sign-in method. | `login`, `authenticate`, `set_sign_in` | Hosted sign-in should use Entra only, except for an optional emergency account (decision 3). |
| 5 | Nothing links a Microsoft identity to a person. | `User` model | Needs the stable Entra object ID (`oid`) plus the tenant ID (`tid`), not the email address. Email is only a first-link fallback. |
| 6 | Role mapping is not defined. | `User.role` | Global roles (Administrator, Manager, Technician, Viewer) would come from Entra. Property roles stay in the app. |
| 7 | Sign-out only clears the local session. | `logout` | Hosted sign-out should also end the Entra session. |
| 8 | No automated tests for an identity provider. | `tests/` | Tests need signed sample tokens and a fake provider. |
| 9 | The database is SQLite. | `DATABASE_URL` | SQLite is for one user on one machine. A shared hosted version needs a server database (for example PostgreSQL). This is separate from sign-in but affects the same release. |
| 10 | No HTTPS or hosting setup. | Deployment | Needs a domain, a TLS certificate, a reverse proxy, and an Entra app registration with the redirect address. |

## 3. Proposed build order

1. **Hosted mode switch** (`MMB_HOSTED=1`): refuse to start without a real secret, use secure cookies, set a session timeout, handle proxy headers, and turn off first-run local setup. Local sign-in stays available only for the emergency administrator.
2. **Sign-in provider seam**: one function returns the signed-in person. Local and Entra implementations sit behind it.
3. **Entra sign-in** (OpenID Connect, authorization code with PKCE, using the Microsoft Authentication Library for Python, MSAL). It checks the signature, issuer, audience, tenant allow-list, expiry and the anti-replay nonce. It then finds the person by `oid`, or by a verified email if the policy allows.
4. **Role sync**: map Entra app roles to the global role on each sign-in. Deactivated people stay blocked.
5. **Tests**: signed sample tokens, a fake provider, and tests for refused tenants, expired tokens, unknown people and deactivated people.
6. **Migration**: a unique index on `entra_object_id`, added as a new versioned migration.
7. **Manual test** in a test Entra tenant before any real use.

Local password sign-in remains available for development and tests. Hosted mode can turn it off, or keep it for one emergency account.

## 4. Decisions (answered)

1. **Tenant:** accept sign-ins only from these organization domains: `mmbcontractors.com`, `majmgmt.com`, `majhotel.com`. More domains may be added later, so the allow-list must be a configuration list, not code. Entra tenant IDs for each domain are still needed. Several domains may map to one tenant, or to separate tenants.
2. **New people:** pre-create each person in the app and match them to their Entra sign-in by email. Nobody gets an account automatically.
3. **Local passwords when hosted:** keep one emergency administrator account for recovery. All other people sign in with Entra only.
4. **Roles:** Entra security groups set the global role (Administrator, Manager, Technician, Viewer). Property roles stay in the app.
5. **Hosted database:** still open. Not answered yet.

Design consequences:
- Sign-in identity is matched by Entra `oid` plus `tid`, with email used only to link a pre-created person on first sign-in. Email alone is never trusted.
- Mapping from security groups to roles is configuration (group object IDs to roles), not code.
- The emergency account is a local account, hidden from normal sign-in when Entra is active, and its use is recorded in the audit log.

## 4a. Access rule (planning only; local alpha installs are not affected)

Whether a person can use the hosted app is decided by their Microsoft 365 / Entra account:

- **Account active in Entra:** the person can sign in with their company account, subject to the checks below.
- **Account disabled or deleted in Entra:** the person cannot sign in. Entra refuses the sign-in before the app is reached. A deleted account is held for a short recovery period and is still refused.
- **Local passwords** do not give access to the hosted app, except the emergency administrator account (decision 3).

Points the rule depends on:

1. **Any active account in the tenant can try to sign in.** Holding a Microsoft 365 account is not enough to use the app. To limit this, the Entra enterprise app can require assignment, so only people or groups listed on it get in. Recommended, but a decision (see 4b).
2. **Disabling an account stops new sign-ins at once, but not a session already open.** The app keeps a session cookie. To close that gap, sessions must be short, and the app must re-check with Entra when a session renews. Session length is a decision (see 4b).
3. **The app keeps its own record for each person** (for audit history). A disabled Entra account makes the person inactive in the app as well, so their name stays on past work but they can't do new work.
4. **Public request forms stay public.** Tenants submit requests without signing in, as now.
5. **Local alpha is unchanged.** Nothing in this rule applies to installs run from the Windows package or from source.

## 4b. Decisions to confirm

1. **Require assignment on the Entra app: confirmed.** Only the groups assigned on the app can sign in, not every account in the tenant.
2. **Session length when hosted: confirmed at 8 hours,** with a re-check with Entra on each renewal.
3. **Emergency administrator account: confirmed.** A local account with the sign-in name `admin`, the only sign-in that does not depend on Microsoft 365. It is for hosted recovery only, its password meets the app's rules and is held outside the repo and these documents, and any use of it is recorded in the audit log.

## 5. Out of scope for this step

- Microsoft 365 integration beyond sign-in.
- AppFolio sync.
- Password reset and lockout for local accounts (not needed once Entra is in use).
