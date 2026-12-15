# Tether

A self-hosted web app for running an AI operations agent on top of the **Hatz AI API**: a model picker,
agentic troubleshooting with approval modes, MCP tools (with OAuth), reusable workflows, charts, an audit log,
and **ephemeral, encrypted connect-back PowerShell sessions** to servers outside your network.

```
                 your LAN / VPN only                          internet (port-forwarded 443)
Engineer's browser ──HTTPS──┐                        ┌── Server: elevated PowerShell window
                            ▼                        ▼     irm https://tether.example.com/c/<one-time code> | iex
                    Caddy (TLS 1.2+, Let's Encrypt, path + IP filtering)
                            │  internal Docker network
                            ▼
                    Tether (FastAPI + React) ──► Hatz AI (ai.hatz.ai/v1/anthropic, any tenant model)
                      agent loop · approvals · audit (SQLite) · MCP (stdio / HTTP + OAuth)
```

## How remote sessions work

Nothing is installed on the servers and no server credentials are stored anywhere.

1. In **Sessions**, an engineer creates a connect command. It holds a one-time join code (128-bit random,
   10-minute expiry, only its SHA-256 is kept).
2. On the server, a technician opens **PowerShell as administrator** and pastes it. Over TLS the code is
   exchanged for the connect script with a fresh single-use session token (256-bit, 2-minute expiry). The code
   is spent at that moment.
3. The script opens an **outbound** WebSocket over TLS (`wss://…/ws/agent`) and presents the token. The server
   needs no inbound ports, and the token can't be reused.
4. Commands from the agent or the web console run in a PowerShell runspace **inside that window**, so state
   carries over between commands. Each command and a summary of its output are printed in the window
   (`[10:42:01] alice via Tether agent > Get-Service …`) and written to `%ProgramData%\Tether\sessions\*.log`.
5. The session ends, and nothing keeps running, when any of these happens:
   - 30 minutes with no commands (enforced by both sides);
   - the 8-hour hard limit is reached;
   - the window is closed or Ctrl+C is pressed;
   - an engineer clicks *End session*;
   - the same server connects again.

There is no persistence, service, scheduled task or stored secret on the server.

## What you get

| Area | Details |
|---|---|
| **Chat agent** | Streams answers. Calls tools in a loop until it's done. Model, approval mode and attached server can be changed per conversation. |
| **Model selector** | Lists your tenant's models from `GET /v1/chat/models`, grouped by developer and searchable. The aliases `sonnet` / `opus` / `haiku` also work. |
| **Approval modes** | **Approve**: anything that may change state waits for you (read-only commands run at once, which you can turn off). **Auto**: everything runs. **Read-only**: anything that may change state is refused. |
| **Protected patterns** | Regexes (reboot, `Format-Volume`, `Remove-Item -Recurse`, firewall/NIC changes, AD deletes…) that **always** need approval, even in Auto. You can edit the list in Settings. |
| **Approval cards** | Show the command, why it was flagged and the agent's stated purpose. Buttons: approve, edit then run, deny with a note to the agent, or allow every command on that server for the rest of the chat. |
| **Sessions** | One-click connect command with a copy button and expiry countdown. Live sessions show who started them, the source IP, whether the window is elevated, an idle countdown and the hard limit. Known servers keep notes and tags for the agent, but no credentials. |
| **Console** | An interactive web shell on a live session. Command history, Ctrl+C, and an audit entry for every command. |
| **Ctrl+K command bar** | `connect` creates a connect command. `ps dc01` opens a console. `fix web02 IIS returns 503` starts the agent on that server. `auto …` / `ro …` start it in other modes. `wf health-check dc01` runs a workflow. |
| **Workflows** | 10 built-in playbooks: health check, disk space, event log triage, service troubleshooter, Windows Update, AD health, network diagnostics, performance snapshot, security audit, pending reboot. You can add your own with `{args}`. |
| **Visualisation** | The agent can draw bar, line, area, pie, gauge and table charts inline (`render_chart`). The dashboard shows tokens per day and model, commands per day and host, approval decisions and live sessions. |
| **MCP** | Stdio servers (`npx` / `uvx`, run inside the container) or streamable HTTP servers. HTTP servers can use **OAuth with auto-discovery** (see below), API-key headers or no auth. Their tools appear to the agent as `mcp__server__tool`. Tools marked read-only skip approval. |
| **Audit log** | Every command and every session start and end: who, which server, from which IP, risk, decision, result, duration and output. Filterable, with CSV export. |

## Security model

**Network**
- Only Caddy is published. The app has no published port and trusts forwarded headers only from Caddy's
  fixed internal address.
- From the internet, only these answer: `/c/<code>`, `/ws/agent`, the MCP OAuth callback and `/api/health`.
- The web UI and API answer only `ADMIN_ALLOWED_CIDRS` (your LAN or VPN). This is enforced in Caddy *and* in
  the app. Everything else gets a 404.

**Transport (hop by hop)**
- Server ↔ proxy (internet): TLS 1.2/1.3 only, AEAD/ECDHE cipher suites, HSTS, a public CA certificate.
- Proxy ↔ Tether: in Caddy mode both run on one Docker host (internal bridge network). Behind an existing
  proxy on another machine, set `BACKEND_TLS=1` so this hop is HTTPS too, with Tether's own certificate pinned
  by the proxy (see "Behind an existing reverse proxy").
- Tether ↔ Hatz, Entra ID and HTTP MCP servers: HTTPS with normal certificate validation.
- The proxy terminates TLS, so it sees traffic in the clear: run it on a host you trust as much as Tether.
- The connect script uses .NET's normal certificate validation, which can't be turned off from the server.
- `PUBLIC_URL` must be `https://`. The app refuses to issue connect commands otherwise.

**Session secrets**
- Join codes and session tokens are single use, short-lived, random and stored only as hashes.
- Token comparison is constant time.
- Connect-script fetches are rate limited per IP, and the number of concurrent sessions is capped.

**Web sign-in**
- Optional Microsoft Entra ID single sign-on (OpenID Connect, code flow + PKCE; see "Single sign-on").
- Passwords are hashed with scrypt.
- Login tokens are stored hashed, in httpOnly, `Secure`, `SameSite=Strict` cookies.
- Sign-in is rate limited.
- TOTP two-factor uses any authenticator app, has replay protection, and can be required for everyone with
  `REQUIRE_MFA=true`.
- Changing a password signs out every other session.

**Browser**
- Strict CSP (no inline script), `X-Frame-Options: DENY`, `nosniff`, `no-referrer`, `no-store`.
- WebSockets check `Origin` against cross-site hijacking.
- The OpenAPI docs are turned off.

**Data at rest**
- MCP env vars and headers, OAuth tokens, 2FA secrets and the Hatz key override are encrypted with Fernet
  (AES-128-CBC + HMAC-SHA256), using a key derived from `SECRET_KEY`.
- Conversations and the audit log (including command output) are stored unencrypted in SQLite, readable by
  anyone with root on the host. Put the data volume on encrypted storage if that matters to you.

**Containers**
- Read-only root filesystem, all capabilities dropped, `no-new-privileges`, non-root user, PID and memory
  limits.

**Agent safety**
- Approval modes and protected patterns apply to everything the agent does.
- URL fetches to internal addresses need approval. Every redirect hop and the address actually connected
  to are checked, so a public page can't redirect the agent into your network (or DNS-rebind it there).
- Everything is audited.

**What it does not protect against**
- Anyone who can run commands in the elevated window on the server already controls that server. The
  elevation check in the script is a usability gate, not a security boundary.
- Command output goes to the model. A compromised server could try to steer the agent through its output.
  Use Approve or Read-only mode on servers you don't trust.

## Users and roles

The account from `ADMIN_USERNAME`/`ADMIN_PASSWORD` is the first admin. Admins add people under **Users**:

| Role | Can |
|---|---|
| viewer | See conversations, sessions, dashboards and the audit log. Runs nothing. |
| operator | Chat with the agent, approve commands, use the console, create connect commands, run workflows. |
| admin | Everything, plus users, server settings, MCP servers and workflow editing. |

- A new account gets a one-time password, shown once. At first sign-in the person must choose their own (12+ characters), then set up two-factor if `REQUIRE_MFA` is on.
- Reset password and reset two-factor sign the person out everywhere. Disabling an account signs it out and blocks sign-in; delete keeps their audit history.
- The last active admin can't be demoted, disabled or deleted.
- Every command, approval and user change is recorded in the audit log under the account that did it. Approvals are credited to whoever clicked, not whoever started the conversation.
- Roles are enforced by the server on every request and WebSocket; the UI only hides what a role can't use.
## Single sign-on (Microsoft Entra ID)

1. Entra admin center > **App registrations** > **New registration**. Name it Tether, *Accounts in this
   organizational directory only*, redirect URI type **Web**: `https://<your Tether name>/api/auth/entra/callback`.
2. **Certificates & secrets** > new client secret. Note it (and its expiry date).
3. **App roles** > create three, allowed member type *Users/Groups*, with these values:
   `Tether.Admin`, `Tether.Operator`, `Tether.Viewer`.
4. **Enterprise applications** > Tether > **Properties**: *Assignment required* = Yes. Then **Users and groups**:
   assign people or groups to a role.
5. Put the values in `.env` on the Tether host and rerun `bash deploy/install.sh`:
   ```
   ENTRA_TENANT_ID=<Directory (tenant) ID>
   ENTRA_CLIENT_ID=<Application (client) ID>
   ENTRA_CLIENT_SECRET=<the secret>
   ```
6. Sign in with Microsoft once it works, then set `PASSWORD_LOGIN=admins` so only admins can still use a Tether
   password (keep one local admin with two-factor as break-glass).

How accounts are matched:
- Each person is tied to their immutable Entra object ID. On their first Microsoft sign-in, an existing Tether
  account whose username equals their UPN is linked; otherwise one is created if they have a Tether app role.
- Their role is synced from the app role at every sign-in. People without a Tether app role can sign in only if
  an admin already added them under **Users** (by UPN).
- Only your tenant is accepted. Tokens are verified (signature, issuer, audience, expiry, nonce); the flow is
  single use and bound to the browser that started it.
- Enforce MFA for Tether with Entra Conditional Access; Tether's own TOTP isn't asked for Microsoft sign-ins.
- Disabling a user in Tether blocks them even if Entra still lets them in.

## Deploy on Proxmox

1. **Create the container** (on the Proxmox host, as root). This makes an unprivileged Debian 12 LXC with
   nesting + keyctl for Docker, 2 cores, 4 GB RAM and 16 GB disk. It also gives the container a Proxmox
   firewall that only lets 80/443 in.
   ```bash
   bash deploy/create-lxc.sh 140 local-lvm vmbr0 dhcp        # or e.g. 192.168.1.60/24,gw=192.168.1.1
   ```
2. **Copy Tether in and install.**
   ```bash
   pct push 140 tether.tar.gz /root/tether.tar.gz
   pct enter 140
   mkdir -p /opt/tether && tar xzf /root/tether.tar.gz -C /opt/tether && cd /opt/tether
   bash deploy/install.sh
   ```
   The installer:
   - installs Docker from Docker's own repository;
   - creates `.env` (mode 600) with a random `SECRET_KEY` and a random first admin password;
   - asks for the public name, the networks allowed to open the UI and the Hatz API key (optional, input
     hidden);
   - checks DNS and validates the Caddyfile, then builds, starts and waits until the app is healthy;
   - prints the first sign-in once.

   It can also run without prompts:
   `TETHER_DOMAIN=tether.example.com ADMIN_ALLOWED_CIDRS="192.168.1.0/24" bash deploy/install.sh`.
   Running it again later keeps `.env` and the database, and rebuilds.
3. **Set up DNS and the port forward.**
   - Create a public DNS record `tether.example.com` → your WAN IP.
   - Forward **TCP 443** and **TCP 80** (80 is only for the Let's Encrypt HTTP challenge and redirects) to
     the container.
   - Inside your network, either let the same name resolve to the container's LAN IP (split DNS) or rely on
     NAT hairpinning, so the browser uses the same `https://` name.
4. **Sign in** from your LAN with the printed password. Set up two-factor (required by default), then change
   the password under Settings.

**Behind an existing reverse proxy (Traefik, Zoraxy, nginx).** If another proxy already owns 443, run
Tether without its Caddy:

```bash
TETHER_DOMAIN=tether.example.com ADMIN_ALLOWED_CIDRS="10.0.0.0/8 192.168.1.0/24" TRUSTED_PROXY=<proxy IP> BACKEND_TLS=1 bash deploy/install.sh
```

- This uses `docker-compose.external-proxy.yml`, which publishes port 8000.
- It trusts `X-Forwarded-*` headers only from `TRUSTED_PROXY`.
- It installs a `tether-firewall` service, so port 8000 accepts connections from that IP only.
- For Traefik, put [deploy/traefik-tether.yaml](deploy/traefik-tether.yaml) in the file-provider
  directory. It opens only the connect paths to the internet, limits the UI to your ranges, adds HSTS and
  security headers, and rate-limits the public paths.
- `BACKEND_TLS=1` encrypts the proxy -> Tether hop: the installer creates a certificate in `tls/` (ECDSA P-256,
  for the container's IP) and Tether serves HTTPS on 8000. Copy `tls/backend.crt` to the proxy host and point
  the template's `serversTransport` at it, so the proxy trusts exactly that certificate. The installer prints
  its SHA-256 fingerprint.

**Hardening checklist**
- [ ] `ADMIN_ALLOWED_CIDRS` lists only your LAN/VPN ranges. From a phone on mobile data, `https://tether.example.com/` should return 404.
- [ ] `REQUIRE_MFA=true`, and every account has two-factor set up.
- [ ] Proxmox firewall on the container: allow 80/443 in, deny everything else. If you can, allow outbound only to `ai.hatz.ai`, Let's Encrypt and your MCP servers.
- [ ] Keep the host and images up to date: `docker compose pull && docker compose up -d --build`.
- [ ] Back up the `tether-data` volume **together with `.env`** (without the same `SECRET_KEY`, encrypted values can't be read).
- [ ] Optional: put a geo-IP or CrowdSec filter in front of `/c/*` and `/ws/agent` if you only support certain regions.

## Connecting a server

1. Sessions → *Create connect command* (optionally give it a name), then *Copy*.
2. On the server: Start → right-click **Windows PowerShell** → **Run as administrator**, paste and press Enter.
3. The window shows *Connected to Tether*. Work from the web UI: Troubleshoot (agent) or Console.
4. When you're done, close the window, or click *End session*. Idle sessions close themselves after 30 minutes.

It works with Windows PowerShell 5.1 (Server 2012 R2 and later, with TLS 1.2) and PowerShell 7. The server
needs outbound HTTPS to your public name and nothing else.

## MCP with OAuth (NinjaOne, Inforcer and other OAuth-protected MCP servers)

Add the server with transport *Remote (streamable HTTP)*, its MCP URL and authentication *OAuth*. Then:

1. Tether calls the server and reads the `401 WWW-Authenticate` header and its
   `/.well-known/oauth-protected-resource` metadata (RFC 9728). This tells it the authorization server.
2. It reads that server's metadata (RFC 8414 / OpenID discovery) and registers itself as a client through
   dynamic client registration (RFC 7591), when the provider allows it.
3. A sign-in tab opens. You approve access with the provider, which redirects to
   `https://<PUBLIC_URL>/api/mcp/oauth/callback`. Tokens are stored encrypted and refreshed automatically.

If the provider doesn't allow dynamic registration, create an API/OAuth app there (for NinjaOne: Administration
→ Apps → API → add a client app with the authorization-code grant). Use the redirect URI shown in the dialog,
then enter its client ID, and secret if it has one, under *use your own client ID*. Scopes are optional;
without them Tether asks for what the server advertises. *Re-authenticate* clears tokens and signs in again.

## How it talks to Hatz

Chat uses Hatz's **Anthropic-compatible route**, `POST https://ai.hatz.ai/v1/anthropic/v1/messages`. Per
Hatz's docs, that route takes any model enabled for your tenant and supports client-executed tools
(`tool_use` / `tool_result`), which an agent loop needs. The native `/v1/chat/completions` only runs Hatz's
server-side tools. Models come from `GET /v1/chat/models` with the `X-API-Key` header. If streaming fails for
a model, the app switches that model to non-streaming responses.

## Develop locally

```powershell
cd backend
python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
# dev-only flags: plain http on localhost, no elevation needed for the test window
$env:SECRET_KEY = "<48 random chars>"; $env:ADMIN_PASSWORD = "<12+ chars>"; $env:HATZ_API_KEY = "<key>"
$env:ALLOW_INSECURE_AGENT = "true"; $env:COOKIE_SECURE = "false"; $env:REQUIRE_ELEVATION = "false"
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
# frontend (another terminal)
cd frontend; npm install; npm run dev      # http://localhost:5173, proxies /api and /ws
```

Mocks and tests:
- Run without a Hatz key: start `uvicorn tests.mock_hatz:app --port 9000` and set
  `HATZ_BASE_URL=http://127.0.0.1:9000/v1`, `HATZ_API_KEY=mock`.
- OAuth MCP mock: `uvicorn tests.mock_oauth_mcp:app --port 9100`.
- Unit tests: `python tests/test_core.py`.
- Connect-script integration test (Windows): `python tests/test_connect.py`.

## Layout

```
backend/app/
  main.py          REST + WebSocket API, join codes, agent socket, IP/header guard, static UI
  remote.py        connect-back sessions: enrollment (codes/tokens), session registry, idle reaper
  connect.ps1      the script a server runs (served per join code with its single-use token)
  agent.py         agent loop, tools, approval logic, system prompt
  safety.py        read-only classifier + protected patterns
  mcp_manager.py   MCP clients (stdio + streamable HTTP)
  mcp_oauth.py     MCP OAuth: discovery, dynamic registration, encrypted token store, callback
  workflows.py     built-in playbooks
  hatz.py          Hatz client (Anthropic-compatible route + model list)
  security.py      passwords, hashed login sessions, TOTP, vault
frontend/src/      React UI (chat, sessions, console, workflows, MCP, audit, dashboard, settings)
deploy/            Caddyfile
```

## Limits to know

- The read-only classifier is conservative, but it is still a heuristic: unknown commands count as changes. In Approve mode it decides what runs without asking, so on sensitive servers leave *auto-approve read-only* off or use Read-only mode.
- Interactive programs that wait for input (`Read-Host`, `pause`, editors) hang until the command timeout. Cancel stops them.
- Commands run one at a time per session (the agent and the console queue behind each other).
- Single admin account for now. The schema has a users table, so roles and multiple users can be added.
