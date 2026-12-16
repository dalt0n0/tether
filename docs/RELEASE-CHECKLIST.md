# Release checklist

Run this list before tagging a release. Each item names how it's checked. The results recorded below are from
**v1.0.0**; for later releases, copy the list into the release's tracking issue and tick it there.

## 1. Repository state

- [x] `main` is clean, and every commit for the release is pushed.
- [x] No open Dependabot PRs: each one is merged, or closed with a reason.
- [x] No open code-scanning alerts (GitHub > Security > Code scanning), or each is dismissed with a reason.
- [x] No open secret-scanning alerts.
- [x] No personal hostnames, addresses, keys or e-mail addresses in the tree (`git grep` for the deployment's own names).

## 2. Static checks

- [x] Backend lint: `ruff check app tests --select F,E9,B,PLE,ASYNC` has no real findings.
- [x] Backend security lint: `bandit -q -r app -lll` is clean.
- [x] Python dependencies: `pip-audit -r requirements.txt` finds no known vulnerabilities.
- [x] Frontend types: `npx tsc --noEmit` passes.
- [x] Frontend dependencies: `npm audit --omit=dev --audit-level=high` is clean.
- [x] Tests run with `-W always` show no deprecation warnings from Tether's own code.

## 3. Tests

All of these run in CI on every push.

- [x] `test_core`: approvals, command classifier, conversation runner, tools.
- [x] `test_users`: accounts, roles, MFA, lockout, sessions.
- [x] `test_multiuser`: per-user privacy, role checks, revocation of open sockets.
- [x] `test_sso`: Microsoft Entra sign-in, including replay, tampering and a different browser.
- [x] `test_fetch`: `fetch_url` blocks internal addresses and redirects to them.
- [x] `test_local_providers`: local, custom and Bedrock model connections.
- [x] `test_connect`: a real PowerShell window connects back, runs commands and logs them (Windows runner).
- [x] Container smoke test: the image builds, starts, serves the UI and accepts a sign-in.

## 4. Bug review

- [x] Agent turn loop: stop, cancel, step limit, crash recovery (`_repair`), empty input.
- [x] Remote sessions: connect, idle timeout, maximum lifetime, disconnect, reconnect with the same host name.
- [x] Model providers: errors are shown to the right people, and there are no unbounded retries.
- [x] Frontend: every page loads with no console errors; chat streaming, approvals and stop all work.

## 5. Security review

- [x] Authentication: password, MFA, SSO, cookie attributes (`__Host-`, `Secure`, `HttpOnly`, `SameSite=Strict`).
- [x] Authorization: every route has a role check; owner checks cover conversations, hosts, providers and MCP servers.
- [x] Revocation: disabling, deleting or demoting a user, or resetting their password, ends their open sockets and running turns.
- [x] Request guards: admin-network check, cross-site refusal, body-size limit, CSP and security headers.
- [x] Connect-back: single-use join codes, the TLS requirement, the validated server URL, the locked log folder.
- [x] Agent safety: the command classifier, protected patterns, internal-URL fetches marked critical, read-only mode.
- [x] Secrets at rest: provider keys, MCP tokens and TOTP secrets are encrypted; nothing secret is logged.
- [x] Error messages: no stack traces, and no internal details for people who don't manage the failing connection.
- [x] Findings and fixes are written up in a private audit report (not kept in the public repository).

## 6. Release metadata

- [x] The version is set in `backend/app/__init__.py`, and `frontend/package.json` matches it (CI checks this, and checks that a release tag matches too).
- [x] `CHANGELOG.md` has a section for the version, with today's date.
- [x] The version is shown in the app (bottom of the sidebar) and by `GET /api/version` (signed-in users only).
- [x] `docs/VERSIONING.md` describes the scheme.
- [x] `SECURITY.md` lists the supported versions.

## 7. Publish

- [x] CI and CodeQL pass on the release commit.
- [x] Create the annotated tag `vX.Y.Z` on that commit and push it.
- [x] Create a GitHub release from the tag, with the changelog section as its notes.
- [ ] Deploy the tagged commit: back up the data volume first, then check health, sign-in and the version shown.
