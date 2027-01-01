# Tether

A self-hosted web app for running an AI operations agent on the model provider of your choice (**Hatz AI,
the Anthropic API, the OpenAI API, OpenRouter, a ChatGPT Plus/Pro plan, AWS Bedrock, or a local model server such as Ollama or vLLM**): agentic troubleshooting with
approval modes, MCP tools (with OAuth), charts, an admin panel with an audit log and usage per person,
multiple users with roles and Entra ID sign-in, and **ephemeral, encrypted connect-back PowerShell sessions**
to servers outside your network.

![Tether chat: the agent's steps hang off one line, and a change waits for approval](docs/screenshots/chat-approval.png)

```
Engineer's browser ──HTTPS──┐                        ┌── Server: elevated PowerShell window
                            ▼                        ▼     irm https://tether.example.com/c/<one-time code> | iex
              your reverse proxy (Traefik, nginx...: TLS, public name, rate limits)
                            │  HTTPS with a pinned certificate (BACKEND_TLS=1) or HTTP on a trusted network
                            ▼
                    Tether (FastAPI + React, port 8000) ──► model provider (Hatz, Anthropic, OpenAI, OpenRouter, ChatGPT, Bedrock, local)
                      agent loop · approvals · audit (SQLite) · MCP (stdio / HTTP + OAuth) · users
```

Tether ships as one container. TLS, the public DNS name and the port forward are yours to run on a reverse
proxy; a complete Traefik guide is below.

## Screenshots

The screenshots use sample data: a demo instance with made-up servers and a local model.

**Chat.** Each step the agent takes is a point on one line: circles are read-only commands, squares are
changes, and an amber switch is a change waiting for you. Its card, at that point on the line, shows what would
change, how to undo it and the exact command. **Needs you** in the sidebar lists every chat waiting for a decision.

**Charts and tables in the answer.** The agent can draw a chart or table when numbers are easier to compare that way.

![A chat about a full disk on SQL01, with a bar chart of free space by volume](docs/screenshots/chat-chart.png)

**Sessions.** Servers you've connected with the one-line connect command, with how long until each closes.

![The Sessions page with three open sessions: WEB02, SQL01 and DC01](docs/screenshots/sessions.png)

**Dashboard.** Your tokens, commands and decisions over the last 7, 30 or 90 days.

![The dashboard with tokens per day and commands per day](docs/screenshots/dashboard.png)

**Admin: usage per person.** Tokens, model calls, chats and commands for each person, with their chats one click away.

![Admin > Usage with one person's chats expanded](docs/screenshots/admin-usage.png)

**Admin: model providers.** Shared connections everyone uses, or let each person bring their own. This one is a local Ollama server.

![Admin > Model providers with a shared Ollama connection](docs/screenshots/admin-providers.png)

**On a phone.** The same chat at phone width: the sidebar, with your chats, sits behind the menu button.

<img src="docs/screenshots/chat-phone.png" alt="The chat at phone width, with an approval card" width="320">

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
   (`[10:42:01] alice via Tether agent > Get-Service …`) and written to `%ProgramData%\Tether\sessions\*.log`,
   a folder only Administrators and SYSTEM can open (if that folder isn't safe to use, the log goes to your temp folder).
5. The session ends, and nothing keeps running, when any of these happens:
   - 30 minutes with no commands (enforced by both sides), or the timeout you picked for that session;
   - the 8-hour hard limit is reached;
   - the window is closed or Ctrl+C is pressed;
   - an engineer clicks *End session*;
   - the same server connects again.

There is no service, scheduled task or stored secret on the server.

### Timeouts and persistent sessions

Pick a session's timeout when you create its connect command, or change it later on its card in **Sessions**. Admins set the
default and the hard limit under **Admin > Agent settings > Server sessions** (`REMOTE_IDLE_MINUTES` and
`SESSION_MAX_HOURS` in `.env` give the first values).

For longer work an admin can allow **persistent sessions** there (off by default). Pick **Keep open until ended** and the
session has no time limits, and reconnects by itself after a network drop or a Tether restart, with its PowerShell
variables intact. A command that was running when the connection dropped is stopped, not repeated.

- It still lives in that one PowerShell window. Closing the window, signing out or restarting the server ends it.
- To reconnect, the window holds a random 256-bit key in memory; it isn't written to the server's disk by Tether, and Tether
  stores only its SHA-256. The key works only for that computer name and that person.
- The key stops working when anyone ends the session, a newer session from that server replaces it, its owner is disabled,
  deleted or made a viewer, an admin turns persistent sessions off, or after 3 days without a connection.
- For as long as it is open, whoever controls that person's Tether account can run commands on the server with the
  window's rights. End it when you're done. Every connection, loss and timeout change is in the audit log.
- Selecting text in a PowerShell window pauses it, and the session with it, until you press Esc.

## What you get

| Area | Details |
|---|---|
| **Chat agent** | Streams answers. Calls tools in a loop until it's done. Model, approval mode and attached servers can be changed per conversation. |
| **Several servers per chat** | Attach up to 20 servers to one chat. The agent runs a check on all of them at once and shows the result for each; a change on several servers needs one approval. See [Several servers in one chat](#several-servers-in-one-chat). |
| **Preview** | The **Preview** button on an approval card runs the command with `-WhatIf` first and shows what it would change, without changing anything. See [Preview](#preview-before-you-approve). |
| **Tickets** | Paste the ticket into a chat and the agent reads it as background. **Write ticket note** turns the chat into an internal note for your PSA: findings, actions with times, rollback, follow-up. |
| **Export** | **More > Export as PDF** opens a clean print layout of the chat (ticket, note, every command and its output); save it as a PDF from the browser's print dialog. |
| **Working alongside the agent** | Send messages while it works, stop one command without ending the task, and follow its plan and your other chats at a glance. See [Working alongside the agent](#working-alongside-the-agent). |
| **Long chats** | When a chat fills most of the model's context, Tether has the model summarise the older part and works from that summary. `/compact` does it on request. You still see the whole chat. |
| **Attachments** | Attach images, PDFs, Word, Excel, PowerPoint and text files (logs, scripts, CSV, `.reg` exports) with the paperclip, by pasting a screenshot, or by dropping them on the message box. See [Attaching files](#attaching-files). |
| **Model selector** | Lists the models of every connection you can use, grouped by connection and searchable. Each chat remembers its connection and model. New chats start on the default an admin picks under *Agent settings*, or else on the first model of the first connection you can use. |
| **Tether Auto** | An admin pairs a fast model with a strong one. **Tether Auto** (Tether's own switch, separate from a provider's `auto` model such as Hatz's) starts quick questions on the fast model and diagnosis or change work on the strong one, hands over to the strong model when a command fails or is denied and before any change, and falls back to the other model if one errors. |
| **Approval modes** | **Approve**: anything that may change state waits for you (read-only commands run at once, which you can turn off). **Auto**: everything runs. **Read-only**: anything that may change state is refused. |
| **Protected patterns** | Regexes (reboot, `Format-Volume`, `Remove-Item -Recurse`, firewall/NIC changes, AD deletes…) that **always** need approval, even in Auto. You can edit the list in Settings. |
| **Approval cards** | Show what the change is for, its values now and after, how to undo it, the exact command and why it was flagged. The description comes from the agent; the command is what runs. Buttons: approve, preview with `-WhatIf`, edit then run, or deny with a note to the agent. The **⋯** menu can allow every command on that server (or those servers) for the rest of the chat. |
| **Sessions** | One-click connect command with a copy button and expiry countdown. Live sessions show who started them, the source IP, whether the window is elevated, an idle countdown and the hard limit. Set the timeout per session, or keep one open until you end it. Only servers with a live session are shown. |
| **Console** | An interactive web shell on a live session. Command history, Ctrl+C, and an audit entry for every command. |
| **Ctrl+K command bar** | `connect` creates a connect command. `ps dc01` opens a console. `fix web02 IIS returns 503` starts the agent on that server. `auto …` / `ro …` start it in other modes. |
| **Users** | Viewer / operator / admin roles, one-time passwords, TOTP two-factor, optional Microsoft Entra ID sign-in. Each person's chats, sessions and personal MCP servers are their own. |
| **Admin panel** | Users, model providers, shared MCP servers, every active session (with *End session*), usage per person and model (with each person's chats), the audit log, Entra ID sign-in and agent settings, in one place. |
| **Visualisation** | The agent can draw bar, line, area, pie, gauge and table charts inline (`render_chart`). The dashboard shows tokens per day and model, commands per day and host, approval decisions and live sessions. |
| **MCP** | Stdio servers (`npx` / `uvx`, run inside the container) or streamable HTTP servers. HTTP servers can use **OAuth with auto-discovery** (see below), API-key headers or no auth. Their tools appear to the agent as `mcp__server__tool`. Tools marked read-only skip approval. |
| **Audit log** | Every command and every session start and end: who, which server, from which IP, risk, decision, result, duration and output. Filterable, with CSV export. |

## Security model

**Network**
- Port 8000 accepts connections only from your reverse proxy (`TRUSTED_PROXY`, enforced by an iptables rule the
  installer adds), and the app trusts `X-Forwarded-*` headers only from that address.
- The connect endpoints (`/c/<code>`, `/ws/agent`), the MCP OAuth callback and client metadata, and
  `/api/health` are always reachable. The web UI and API answer only `ADMIN_ALLOWED_CIDRS`; everything else
  gets a 404. Set it to `0.0.0.0/0 ::/0` to use the UI from anywhere (see "Using the UI without a VPN").

**Transport (hop by hop)**
- Server ↔ proxy (internet): TLS 1.2/1.3 only, AEAD/ECDHE cipher suites, HSTS, a public CA certificate.
- Proxy ↔ Tether: set `BACKEND_TLS=1` so this hop is HTTPS too, with Tether's own certificate pinned by the
  proxy (see "Reverse proxy with Traefik"). Without it, this hop is plain HTTP.
- Tether ↔ model providers, Entra ID and HTTP MCP servers: HTTPS with normal certificate validation.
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
- Login tokens are stored hashed, in httpOnly, `Secure`, `SameSite=Strict` cookies with the `__Host-` prefix, so another
  subdomain can't plant one. State-changing requests that a browser marks as cross-site are refused.
- Failed sign-ins are limited per address and per account, and every sign-in is audited with its source IP.
- TOTP two-factor uses any authenticator app, has replay protection, and can be required for everyone with
  `REQUIRE_MFA=true`.
- Changing a password signs out every other session.

**Browser**
- Strict CSP (no inline script), `X-Frame-Options: DENY`, `nosniff`, `no-referrer`, `no-store`.
- WebSockets check `Origin` against cross-site hijacking.
- The OpenAPI docs are turned off.

**Data at rest**
- Provider API keys and ChatGPT tokens, the Entra client secret, MCP env vars and headers, OAuth tokens and
  2FA secrets are encrypted with Fernet
  (AES-128-CBC + HMAC-SHA256), using a key derived from `SECRET_KEY`.
- Conversations and the audit log (including command output) are stored unencrypted in SQLite, readable by
  anyone with root on the host. Put the data volume on encrypted storage if that matters to you.
- Backups are encrypted as a whole with a key derived from `SECRET_KEY`, and a changed or shortened one doesn't open. Someone who
  takes over Tether can still delete what is in its backup folder, so let the share keep its own snapshots.

**Containers**
- Read-only root filesystem, all capabilities dropped, `no-new-privileges`, non-root user, PID and memory
  limits.

**Agent safety**
- Approval modes and protected patterns apply to everything the agent does.
- URL fetches to internal addresses need approval. Every redirect hop and the address actually connected
  to are checked, so a public page can't redirect the agent into your network (or DNS-rebind it there).
- An address the agent put together itself needs approval too, except in Auto mode, because an address can carry
  data to the site it names. Addresses you typed, search results and Microsoft's documentation open at once.
- Text from web pages and connected tools is marked as untrusted for the model, and the model is told not to follow
  instructions in it. That lowers the risk of prompt injection; it doesn't remove it. Approvals are the real barrier.
- A tool call that arrives cut off or malformed is never run; the model is told to send it again.
- Everything is audited.

**What it does not protect against**
- Anyone who can run commands in the elevated window on the server already controls that server. The
  elevation check in the script is a usability gate, not a security boundary.
- Command output goes to the model. A compromised server could try to steer the agent through its output.
  Use Approve or Read-only mode on servers you don't trust.

## Users and roles

The account from `ADMIN_USERNAME`/`ADMIN_PASSWORD` is the first admin. Admins add people under **Admin > Users**:

| Role | Can |
|---|---|
| viewer | Sign in and see their own dashboard. Runs nothing. |
| operator | Chat with the agent, approve commands, use the console, create connect commands, add their own MCP servers. |
| admin | Everything, plus the admin panel. |

What belongs to whom:
- **Chats** belong to the person who started them. Only they can send messages, approve commands or stop the
  agent in them. Admins can read anyone's chat (**Admin > Usage**, *View chats* on a person's row) but can't act
  in it. The owner or an admin can delete a chat; the deletion is recorded in the audit log, and the commands the
  chat ran stay there.
- **Sessions** belong to the person who created the connect command. Only they see the server, attach it to a
  chat or open its console. Admins see every live session under **Admin > Active sessions** and can end any.
- **MCP servers**: admins add shared servers everyone's agent can use. Operators can add their own remote
  (HTTPS) servers under **Settings > My MCP servers**, signed in with their own account; local (stdio) servers
  and internal addresses are admin-only, since they'd run in or reach from the Tether host.
- **Usage** (tokens, model calls, chats, commands, denials) is recorded per person; admins see it under **Admin > Usage**.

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
5. In Tether, **Admin > Sign-in**: enter the tenant ID, client ID and secret, tick *Show "Sign in with
   Microsoft"* and save. The page shows the exact redirect URI to register. The secret is stored encrypted.
6. Sign in with Microsoft once it works, then set *Password sign-in* to *Admins only* so only admins can still use
   a Tether password (keep one local admin with two-factor as break-glass).

Older installs that set `ENTRA_*` and `PASSWORD_LOGIN` in `.env` keep working: those values are used until an
admin saves the Sign-in page, after which the in-app settings win and the `.env` lines can be removed.

How accounts are matched:
- Each person is tied to their immutable Entra object ID. On their first Microsoft sign-in, an existing Tether
  account whose username equals their UPN is linked; otherwise one is created if they have a Tether app role.
- Their role is synced from the app role at every sign-in. People without a Tether app role can sign in only if
  an admin already added them under **Users** (by UPN).
- Only your tenant is accepted. Tokens are verified (signature, issuer, audience, expiry, nonce); the flow is
  single use and bound to the browser that started it.
- Enforce MFA for Tether with Entra Conditional Access; Tether's own TOTP isn't asked for Microsoft sign-ins.
- Disabling a user in Tether blocks them even if Entra still lets them in.

## Deploy

Tether installs on any Debian 12+/Ubuntu 22.04+ machine (VM, container with Docker support, or bare metal)
that your reverse proxy can reach. Providing that machine and its network is up to you.

```bash
# as root on the Debian machine
git clone https://github.com/dalt0n0/tether /opt/tether && cd /opt/tether
TETHER_DOMAIN=tether.example.com TRUSTED_PROXY=<proxy IP> BACKEND_TLS=1 bash deploy/install.sh
```

The installer:
- installs Docker Engine and the compose plugin from Docker's own repository, if missing;
- creates `.env` (mode 600) with a random `SECRET_KEY` and a random first admin password, and asks for the
  public name, the networks allowed to open the UI, the proxy's IP and the Hatz API key (optional, input
  hidden) when they aren't given;
- with `BACKEND_TLS=1`, creates Tether's backend certificate in `tls/` and prints its fingerprint;
- adds the `tether-firewall` service so port 8000 only accepts connections from `TRUSTED_PROXY`;
- builds, starts and waits until the app is healthy, then prints the first sign-in once.

Running it again (for example after `git pull`) keeps `.env`, the certificate and the database, and rebuilds.

**Versions and upgrades.** Releases are tagged `vX.Y.Z` ([Semantic Versioning](docs/VERSIONING.md)); what changed is in
[CHANGELOG.md](CHANGELOG.md). To upgrade, back up the data volume, `git fetch --tags && git checkout vX.Y.Z`, then run
`bash deploy/install.sh` again. The running version is shown at the bottom of the sidebar.

**Update notices.** When a newer release is out, admins see **Update available** in the sidebar. **Admin > Updates** shows
the release notes and the backup and install commands to paste on the host. Tether never installs an update itself: its
container can't change the host. The check asks GitHub for the latest release twice a day and sends nothing about your
server, though GitHub sees its public IP address, as with any request. You can turn it off on the same page and use
**Check now** instead.

Then:
1. **Set up your reverse proxy** (next section), public DNS for `tether.example.com` pointing at it, and
   the port forward of TCP 443 to it.
2. **Sign in** with the printed password. Set up two-factor (required by default), then change the password
   under Settings and remove `ADMIN_PASSWORD` from `.env`.

## Backups

Tether backs itself up once a day: users, chats, files, settings, stored credentials and the audit log. Admins set the time,
see the backups, download one or make one right away under **Admin > Backups**. If a backup fails, a red notice
appears in their sidebar.

**Before you rely on them**
1. **Save `SECRET_KEY` somewhere else**, such as your password manager. Backups are encrypted with it (AES-256-GCM), so they
   can sit on a file server without anyone there reading your chats. Without the key, no backup can be opened.
   `grep ^SECRET_KEY= /opt/tether/.env` shows it.
2. **Keep them on another machine.** By default they go to a Docker volume next to Tether's data. Mount a share on the host,
   set `BACKUP_PATH=/mnt/nas/tether` in `.env` and run `bash deploy/install.sh` again. User 1000 must be able to write there.

Each backup is read back and compared before it counts. Tether keeps everything from the last 24 hours, then the newest of each
day for 14 days (you can change that). Sign-ins aren't included. `.env`, `tls/` and your proxy's configuration aren't either.

**Restore**, as root on the machine that hosts Tether:
```bash
cd /opt/tether
docker compose exec tether python -m app.backup list
docker compose stop tether
docker compose run --rm --no-deps tether python -m app.backup restore <name from the list>
docker compose up -d
```
It checks the whole backup first and asks before it changes anything. Everything in Tether goes back to that moment, including
passwords and who has an account. Everyone signs in again, and servers need a new connect command. The database it replaced
stays in the data volume as `tether.db.before-restore-<time>`; delete it once you're happy with the result.

To restore a file you downloaded, use `restore - --yes < file.tbk` with `docker compose run -T`; the page shows the full command.

**On a new machine**, install the same version or a newer one as usual, put the old `SECRET_KEY` into `.env`, then restore.
`python -m app.backup verify <name>` checks a backup without changing anything. Do a trial restore on a spare machine now and then.

## Reverse proxy with Traefik

Tether expects the proxy to terminate TLS for the public name, pass WebSockets through and forward to port
8000. This guide uses Traefik v3 with the file provider; [deploy/traefik-tether.yaml](deploy/traefik-tether.yaml)
is a complete dynamic configuration to start from.

**1. Static configuration** (usually `/etc/traefik/traefik.yaml`). You need an HTTPS entrypoint with a
certificate for the name, an HTTP→HTTPS redirect, and the file provider:
```yaml
entryPoints:
  web:
    address: ":80"
    http:
      redirections:
        entryPoint: { to: websecure, scheme: https }
  websecure:
    address: ":443"
    http:
      tls:
        certResolver: letsencrypt        # or a wildcard certificate you already have
certificatesResolvers:
  letsencrypt:
    acme:
      email: you@example.com
      storage: /etc/traefik/acme.json
      tlsChallenge: {}
providers:
  file:
    directory: /etc/traefik/conf.d
    watch: true
```
Traefik's defaults are TLS 1.2+ with modern cipher suites, so nothing else is needed for TLS. Don't set
`forwardedHeaders.insecure`: Traefik must overwrite client-supplied `X-Forwarded-For`, because Tether's
allowlist, rate limits and audit log use the address Traefik reports.

**2. Backend certificate.** With `BACKEND_TLS=1`, copy Tether's certificate to the Traefik host and check the
fingerprint against the one the installer printed:
```bash
scp root@<tether host>:/opt/tether/tls/backend.crt /etc/traefik/certs/tether-backend.crt
openssl x509 -in /etc/traefik/certs/tether-backend.crt -noout -fingerprint -sha256
```
The certificate is issued for the Tether host's IP, so use that IP in the service URL. It's valid for 825
days; to renew, delete `tls/backend.*`, rerun the installer and copy the new one.

**3. Dynamic configuration.** Copy `deploy/traefik-tether.yaml` to `/etc/traefik/conf.d/tether.yaml` and
replace `tether.example.com` and `10.0.0.50`. It defines three routers on the same host name:

| Router | Matches | Middlewares | Purpose |
|---|---|---|---|
| `tether-public` (priority 1000) | `/c/*`, `/ws/agent`, `/api/mcp/oauth/callback`, `/api/mcp/oauth/client.json`, `/api/health` | headers, 20 req/s per IP | What servers and OAuth providers must reach |
| `tether-signin` (priority 500) | `/api/login`, `/api/auth/*` | headers, 10 req/min per IP | Slows password guessing |
| `tether-admin` (priority 10) | everything else (UI and API) | headers, 50 req/s per IP | The web UI. Add `tether-admin-nets` first to keep it on your networks |

The headers middleware adds HSTS (2 years), `X-Frame-Options: DENY`, `nosniff` and `no-referrer`. The service
points at `https://<tether IP>:8000` through the `tether-backend` serversTransport, which trusts exactly the
pinned certificate. Without backend TLS, use `http://<tether IP>:8000` and drop `serversTransport`.

WebSockets (`/ws/agent`, the console and chat) need no extra configuration in Traefik.

**4. Check it.**
```bash
curl -sI https://tether.example.com/api/health          # 200, with Strict-Transport-Security
curl -s  https://tether.example.com/api/mcp/oauth/client.json   # Tether's OAuth client metadata
curl -s -o /dev/null -w '%{http_code}\n' --tls-max 1.1 https://tether.example.com/api/health   # 000: refused
curl -s -o /dev/null -w '%{http_code}\n' http://<tether IP>:8000/api/health   # from any host but the proxy: times out
```
Then create a connect command in **Sessions** and run it on a server outside your network.

Other proxies work the same way: route the public paths above to Tether, pass WebSockets, set
`X-Forwarded-For`/`X-Forwarded-Proto`, and (for backend TLS) trust `tls/backend.crt` for the upstream.

**Using the UI without a VPN.** Set `ADMIN_ALLOWED_CIDRS="0.0.0.0/0 ::/0"` in `.env` and leave
`tether-admin-nets` off the `tether-admin` router (as in the template). Then:
- Keep `REQUIRE_MFA=true`: a password alone never signs anyone in. Better still, turn on Entra ID sign-in with
  Conditional Access and set `PASSWORD_LOGIN=admins`.
- Failed sign-ins are limited per address (10 per 15 minutes) and per account (20 per 15 minutes) in the app,
  on top of the proxy's 10 a minute per IP on the sign-in paths.
- Every sign-in, successful or not, is in the audit log with its source IP (filter the tool `sign-in`).

**Hardening checklist**
- [ ] `REQUIRE_MFA=true`, and every account has two-factor set up (or signs in with Entra ID).
- [ ] `BACKEND_TLS=1`, with the certificate pinned in the proxy.
- [ ] `ADMIN_ALLOWED_CIDRS` lists only your networks, unless you use the UI without a VPN as described above.
- [ ] A host or network firewall in front of the machine as well: allow 8000 from the proxy only. If you can, allow outbound only to your model providers (e.g. `ai.hatz.ai`, `api.anthropic.com`, `api.openai.com`, `openrouter.ai`, `auth.openai.com`), `login.microsoftonline.com` and your MCP servers.
- [ ] Keep the host and image up to date: `git pull && bash deploy/install.sh`.
- [ ] `BACKUP_PATH` points to another machine, and `SECRET_KEY` is saved somewhere else too (see "Backups").
- [ ] Optional: a geo-IP or CrowdSec middleware in front of the public routers.

## Connecting a server

1. Sessions → *Create connect command* (optionally give it a name), then *Copy*.
2. On the server: Start → right-click **Windows PowerShell** → **Run as administrator**, paste and press Enter.
3. The window shows *Connected to Tether*. Work from the web UI: Troubleshoot (agent) or Console.
4. When you're done, close the window, or click *End session*. Idle sessions close themselves after 30 minutes.

It works with Windows PowerShell 5.1 (Server 2012 R2 and later, with TLS 1.2) and PowerShell 7. The server
needs outbound HTTPS to your public name and nothing else.

## MCP servers with OAuth

Add the server with transport *Remote (streamable HTTP)*, its MCP URL and authentication *OAuth*. Then:

1. Tether calls the server and reads the `401 WWW-Authenticate` header and its
   `/.well-known/oauth-protected-resource` metadata (RFC 9728). This tells it the authorization server.
2. It reads that server's metadata (RFC 8414 / OpenID discovery). If the server supports Client ID Metadata
   Documents, Tether's client ID is `https://<PUBLIC_URL>/api/mcp/oauth/client.json`;
   otherwise it registers through dynamic client registration (RFC 7591) where allowed.
3. A sign-in tab opens. You approve access with the provider, which redirects to
   `https://<PUBLIC_URL>/api/mcp/oauth/callback`. Tokens are stored encrypted and refreshed automatically.

If the provider supports neither, create an OAuth client app in its admin console with the authorization-code grant
and the redirect URI shown in the dialog. Enter its client ID, and secret if it has one, under
*use your own client ID*. Scopes are optional; without them Tether asks for what the server advertises.
*Re-authenticate* clears tokens and signs in again.

## Model providers

An admin chooses, under **Admin > Model providers**, who supplies the models:

- **Shared connection**: the admin adds one or more connections (an API key, stored encrypted) and everyone uses
  them. Usage is billed to that key.
- **Each person brings their own**: people add their own connection under **Settings > Model provider**. The
  admin picks which providers are allowed. Shared connections aren't used in this mode.

| Provider | How Tether calls it | Notes |
|---|---|---|
| Hatz AI | Anthropic-compatible route `/v1/anthropic/v1/messages`; models from `/v1/chat/models` | Any model enabled for your tenant. Has its own web search. |
| Anthropic API | `api.anthropic.com/v1/messages`; models from `/v1/models` | Has its own web search. |
| OpenAI API | Chat Completions; models from `/v1/models` (chat models only) | |
| OpenRouter | Chat Completions at `openrouter.ai/api/v1` | Only models that support tool calls are listed. |
| ChatGPT plan | Responses API, signed in with OpenAI's *Sign in with ChatGPT* | Personal only. Needs Plus or Pro; usage counts against the person's plan. |
| Local / custom | Chat Completions at the address you enter (Ollama, vLLM, LM Studio, LiteLLM, llama.cpp, a gateway); models from its `/models`, or typed in | Shared only. `http://` and private addresses allowed; key optional. Set the context window to match the server. The model must support tool calls. |
| AWS Bedrock | Converse API at `bedrock-runtime.<region>.amazonaws.com`; models from `ListInferenceProfiles` and `ListFoundationModels`, or typed in | Shared only. A Bedrock API key, or an IAM access key (SigV4) allowed `bedrock:InvokeModel`, `bedrock:ListFoundationModels` and `bedrock:ListInferenceProfiles`. Replies arrive whole, not streamed. |

Shared connections can also take a base URL (a different region, or an OpenAI-compatible gateway); it must be
`https://`. Personal connections always use the provider's own address.

### Web search

Off in every chat until someone turns it on there (**More > Turn on web search**). An admin picks who does the searching
under **Admin > Agent settings**:

- **The model provider** (default): Hatz AI and Anthropic only.
- **SearXNG**: a search server you run yourself; free, no account, works with every provider. To run one next to Tether,
  put these in `.env` and run `docker compose up -d`:

  ```
  COMPOSE_PROFILES=search
  SEARXNG_SECRET=<output of: openssl rand -hex 32>
  SEARXNG_URL=http://searxng:8080
  ```
- **Brave Search**: works with every provider; needs an API key from Brave, stored encrypted.

Search words leave your network. The agent is told to keep client names and addresses out of them, but that is an
instruction to a model, not a guarantee.

**Local and Bedrock connections are admin-only.** They reach servers on your network or your AWS account, so only
an admin adds them, as shared connections; they aren't offered when each person brings their own. Tether's server
makes the requests, so a local model's address must be reachable from the Tether container: inside Docker,
`localhost` is the container itself, so use the model server's LAN name or IP.

**Signing in with a ChatGPT plan.** OpenAI only lets this sign-in return to `http://127.0.0.1:1455` on the
person's own computer, so: add a *ChatGPT plan* connection, click *Continue with ChatGPT*, approve Tether at
OpenAI, then copy the address of the tab that fails to load (`http://127.0.0.1:1455/auth/callback?code=…`)
and paste it back into Tether. Tether checks it belongs to that sign-in, stores the tokens encrypted and
refreshes them on its own.

**Claude.ai (Pro/Max) plans can't be used.** Anthropic doesn't allow third-party apps to sign in with Claude.ai
accounts or route requests through those plans. Use an Anthropic API key (or Hatz) for Claude models.

On first start after upgrading, an existing `HATZ_API_KEY` (or a key saved in the old Settings page) becomes a
shared Hatz connection automatically.

## Attaching files

Files go with a message: the paperclip in the message box, a pasted screenshot, or files dropped on the box.
Up to 10 per message. Tether works out what each file is from its contents, not its name, and stores it in the
database with the chat; deleting the chat deletes its files.

| File | Limit | What the model receives |
|---|---|---|
| Images (PNG, JPEG, GIF, WebP) | 3.75 MB | The image itself, on every provider. The model must support images: most current Claude, GPT and Gemini models do, many local models don't. |
| PDF | 20 MB, 100 pages | **Anthropic API:** the PDF itself, read as text and as page images. **Everyone else, Hatz included:** the text in it, page by page (Hatz refuses PDF documents), plus an image of each scanned page (a page with an image and almost no text), up to 20 pages. |
| Word, Excel, PowerPoint (`.docx`, `.xlsx`, `.pptx`) | 20 MB | The text: paragraphs, each sheet as tab-separated rows, each slide in order. Older `.doc` / `.xls` / `.ppt` files must be saved in the newer format first. |
| Text (logs, scripts, CSV, JSON, XML, `.reg`, config files…) | 2 MB | The text, as UTF-8, UTF-16 or Windows-1252. |

Text from one file is cut at 400,000 characters. Files sent in earlier messages go with each later request, so a
long chat that runs short of context leaves out the oldest files first (named, so the model knows they were
there); the files in your latest message always go. Images open full size from the chat; other files download.
Anyone who may read a chat (its owner, and admins) may open its files.

## Develop locally

```powershell
cd backend
python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
# dev-only flags: plain http on localhost, no elevation needed for the test window
$env:SECRET_KEY = "<48 random chars>"; $env:ADMIN_PASSWORD = "<12+ chars>"
$env:ALLOW_INSECURE_AGENT = "true"; $env:COOKIE_SECURE = "false"; $env:REQUIRE_ELEVATION = "false"
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
# frontend (another terminal)
cd frontend; npm install; npm run dev      # http://localhost:5173, proxies /api and /ws
```

Mocks and tests:
- Run without a real provider: start `uvicorn tests.mock_hatz:app --port 9000` and add a shared Hatz
  connection with base URL `http://127.0.0.1:9000/v1` (allowed with `ALLOW_INSECURE_AGENT=true`) and any key.
- OAuth MCP mock: `uvicorn tests.mock_oauth_mcp:app --port 9100`.
- Tests: `python tests/test_core.py`, `test_users.py`, `test_multiuser.py` (providers, privacy, admin), `test_sso.py` (mock Entra), `test_fetch.py`, `test_chat_flow.py`, `test_tokens.py`, `test_tools.py`.
- Connect-script integration test (Windows): `python tests/test_connect.py`.

## Working alongside the agent

**Messages while it works.** Type and send at any time. The message waits above the message box until the current
command finishes, then the agent reads it before doing anything else: commands it had lined up are skipped, and it
decides again with your message in hand. Until then you can edit or remove it. Up to 10 messages can wait.

- A message is never an approval. If a command is waiting for one, the message is read after you decide.
- After **Stop the agent**, an error or a restart of Tether, waiting messages are kept but not sent. **Send now** sends
  them.

**Stopping.** *Stop this command* cancels the running command on the server; the agent sees the output so far, is told
you stopped it, and carries on. *Stop the agent* cancels it and ends the task. A cancelled command may have done part of
its work, and the chat and the audit log say so.

**Plan.** For work of several steps the agent shows a checklist and ticks it off. It comes from the model, so treat it as
a progress note: the commands and their results in the chat are the record. Smaller models may keep it less carefully.

**Your chats.** The sidebar is on every page. **Needs you** comes first, longest wait at the top, with what the agent wants
to do. Then come chats that are working, and the rest by day.

**Alerts.** The browser tab also shows when an approval is waiting. Desktop alerts are off until you turn them on under **Settings > Account**, per browser. They need HTTPS and an open Tether tab,
and show only the chat's name.

## Several servers in one chat

Pick servers when you start a chat or in the server menu under its title, or type `/connect <server>` to add one (`/detach
<server>` removes it). The first one is the default: commands go there unless the agent names others.

- A **check** (read-only) runs on every server the agent names at once. The result shows each server's output
  under its name, and the audit log gets a row per server.
- A **change** on several servers shows one approval card listing them all. Approving runs it on each;
  *Allow every command in this chat*, in the card's **⋯** menu, covers each of them for the rest of the chat.
- A server that isn't attached, or whose session has ended, stops the whole command: nothing runs anywhere.

## Token use

Every step of a task sends the model the whole chat again, so Tether keeps that cheap:

- **Prompt caching.** On Claude models Tether marks the conversation for caching; the provider then charges a fraction of
  the price for the part it has already read (each provider sets its own rates, and a cache usually lasts a few minutes).
  OpenAI and many others do this by themselves. If a provider refuses the marks, Tether goes on without them.
- **Long output.** The model gets the start and the end of a long result, 20,000 characters in all; you can open the rest
  in the chat. The agent is told what was left out and can run a narrower command.
- **Compaction** starts at 70% of the model's context window or at 400,000 tokens per step, whichever comes first.

The last two are set under **Admin > Agent settings**. The chat and **Admin > Usage** show how much of the input was
cached. If it stays at zero, the provider isn't caching or doesn't report it.

## Preview before you approve

**Preview** on an approval card runs the command (or your edited version) with `-WhatIf` on each target server
and shows the "What if:" lines: which services would restart, which files would go, which settings would change.
Nothing is changed. The preview is written to the audit log.

Tether only previews a command when it can tell that nothing in it would act for real. On the server, before
running anything, it parses the command and refuses the preview, saying why, if any step:

- is a program (`.exe`) or a cmdlet or function without `-WhatIf`, other than read-only ones such as `Get-*`;
- calls a .NET method other than simple string and number helpers;
- writes output to a file, or changes `$WhatIfPreference` / `$ConfirmPreference`, or sets `-WhatIf:$false`;
- builds a command name at run time (`& $cmd`, `Invoke-Expression`).

The preview runs in a fresh PowerShell started by the session, so variables and modules from earlier commands
aren't loaded.

## Tickets and the ticket note

**Ticket** opens a box above the chat. Paste the ticket there: the client's description, earlier notes, anything
useful. The agent reads it as background information, not as instructions.

**Write ticket note** asks the chat's model (the strong one on Auto) for an internal note in plain text, ready to
paste into ConnectWise, Autotask or Halo: issue, findings, root cause, actions taken with times, rollback,
follow-up and time spent. It is written from the chat and its audit log; check it before you paste it.

**Export** opens a print layout of the chat with the ticket, the latest note and every command with its output.
Choose *Save as PDF* in the browser's print dialog.

## Layout

```
backend/app/
  main.py          REST + WebSocket API, join codes, agent socket, IP/header guard, static UI
  remote.py        connect-back sessions: enrollment (codes/tokens), session registry, idle reaper
  connect.ps1      the script a server runs (served per join code with its single-use token)
  agent.py         agent loop, tools, approval logic, system prompt, compaction
  routing.py       Auto model: picks the fast or strong model for each step
  preview.py       the -WhatIf preview script sent to a session
  summaries.py     transcript, compaction and ticket-note prompts
  backup.py        daily encrypted backups, and the restore command
  attachments.py   file uploads: type checks, text extraction, scanned-page rendering
  safety.py        read-only classifier + protected patterns
  mcp_manager.py   MCP clients (stdio + streamable HTTP)
  mcp_oauth.py     MCP OAuth: discovery, dynamic registration, encrypted token store, callback
  sso.py           Microsoft Entra ID sign-in (OpenID Connect)
  workflows.py     saved playbooks (off unless WORKFLOWS_ENABLED=true)
  providers.py     model providers: connections, model lists, Anthropic / Chat Completions / Responses
                   adapters, Sign in with ChatGPT
  security.py      passwords, hashed login sessions, TOTP, vault
frontend/src/      React UI (chat, sessions, console, dashboard, settings, admin panel)
deploy/            installer (Debian/Ubuntu), Traefik dynamic configuration
```

## Limits to know

- The read-only classifier is conservative, but it is still a heuristic: unknown commands count as changes. In Approve mode it decides what runs without asking, so on sensitive servers leave *auto-approve read-only* off or use Read-only mode.
- Interactive programs that wait for input (`Read-Host`, `pause`, editors) hang until the command timeout. Cancel stops them.
- Commands run one at a time per session (the agent and the console queue behind each other).
- A preview is only as good as each cmdlet's `-WhatIf` support. Built-in cmdlets honour it; some third-party
  modules declare `-WhatIf` and still make changes. Preview commands from modules you don't trust on a test
  server first.
- A ticket note and a compaction summary are written by the model. They can leave things out or get them wrong:
  the audit log is the record of what ran.
- Workflows (saved playbooks) are switched off while they're reworked; `WORKFLOWS_ENABLED=true` brings back
  the current version.
