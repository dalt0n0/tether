# Changelog

All notable changes to Tether are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/),
and versions follow [Semantic Versioning](https://semver.org/). See [docs/VERSIONING.md](docs/VERSIONING.md) for
what each kind of version bump means.

## [Unreleased]

## [1.1.0] - 2026-12-16

### Added

- **File attachments in chat.** Images, PDFs, Word, Excel and PowerPoint files, and text files (logs, scripts,
  CSV, `.reg` exports) can go with a message: the paperclip button, a pasted screenshot, or files dropped on the
  message box. Up to 10 per message.
  - Images reach every provider as images. PDFs reach the Anthropic API as PDFs. For every other provider, Hatz
    included, Tether sends the text extracted from the PDF, since Hatz refuses PDF documents. Office and text
    files are sent as their text.
  - Files are checked from their contents, not their names. Only PNG, JPEG, GIF and WebP images are ever shown
    in the page; every other file downloads.
  - Files are stored with the chat and deleted with it. Uploads that are never sent are removed after a day.
  - When a long chat runs short of context, older files are left out before the current message's files.

### Security

- Request size limits now also apply to bodies sent without a `Content-Length` header (chunked uploads). Before,
  only the declared length was checked.

### Dependencies

- Added `pypdf` (pure Python) to read the text in PDFs.

## [1.0.0] - 2026-12-16

The first stable release.

### Features

- **Agent chat.** Answers stream as they're written. The agent calls tools in a loop until it's done. The model,
  approval mode and attached server can be set for each conversation. Chats can be deleted.
- **Approval modes:**
  - *Approve*: anything that may change state waits for the engineer.
  - *Auto*: commands run without asking.
  - *Read-only*: anything that may change state is refused.
- **Protected patterns** always need approval, even in Auto. Approval cards show the command, why it needs
  approval and the agent's stated purpose. The engineer can approve, edit then run, deny with a note, or allow
  that server for the rest of the chat.
- **Connect-back PowerShell sessions.** A one-time code starts an elevated PowerShell window on the server,
  which connects out over TLS. The session ends when it's idle, at a hard time limit, or when the window is
  closed. Each command is logged in the window.
- **Web console** on a live session, with command history and Ctrl+C.
- **Model providers:**
  - Hatz AI, the Anthropic API, the OpenAI API and OpenRouter;
  - a ChatGPT Plus/Pro plan;
  - AWS Bedrock;
  - local or custom OpenAI-compatible servers, such as Ollama and vLLM.

  Connections are either shared by an admin or personal to each user.
- **MCP servers:** stdio servers, and streamable HTTP servers using OAuth (with auto-discovery), API-key
  headers or no auth. Admins add shared servers; each person can add their own.
- **Users and sign-in:**
  - viewer, operator and admin roles;
  - TOTP two-factor;
  - Microsoft Entra ID single sign-on.

  Each person's chats, sessions and MCP servers are their own.
- **Admin panel:** users, providers, shared MCP servers, every live session, usage per person and model (with
  each person's chats), sign-in settings and agent settings.
- **Audit log** of every command and every session start and end, with filters and CSV export.
- **Charts:** inline charts from the agent, and a dashboard of tokens, commands, approval decisions and live
  sessions.
- **Ctrl+K command bar.**
- **Deployment:** one container, an installer for Debian/Ubuntu, a Traefik guide, and backend TLS with a
  pinned certificate.
- **The version** is shown at the bottom of the sidebar and at `GET /api/version`.

### Security

This release includes three internal security reviews. Their main results are below.

- **Command classifier.** Rewritten to treat unknown or composite commands as changes. `fetch_url` requests
  to internal addresses always need approval.
- **Cross-site requests.**
  - Browsers' cross-site requests that change state are refused.
  - The session cookie uses the `__Host-` prefix over HTTPS, so a sibling subdomain can't plant one.
- **Revocation and limits.**
  - Disabling, deleting or demoting a user, or resetting their password, ends their open chat and console
    connections, stops their running agent turns and closes their server sessions.
  - Microsoft sign-in keeps no server-side state per attempt, so it can't be exhausted.
  - Request bodies over 2 MB are refused, and passwords and chat messages have a maximum length.
- **Connect script.**
  - The session-log folder under ProgramData is used only when it's safe, and is then restricted to
    Administrators and SYSTEM.
  - The server URL placed in the script is validated.
- **Data handling.**
  - The audit CSV export neutralises spreadsheet formulas.
  - Error messages no longer show internal details to people who don't manage the failing connection.
- **Agent input checks.**
  - The agent runs exactly the command that was classified and shown for approval.
  - A critical approval can't be turned into "always allow".
  - Malformed approval messages are ignored.
- **Permissions and CI.**
  - Viewers can't add model connections.
  - CI runs every test suite, a container smoke test, `pip-audit`, `npm audit`, Bandit and CodeQL.

### Dependencies

- The container runs Python 3.15. The UI build stage uses Node 26, and the frontend builds with TypeScript 7 and
  Vite 8.
- Python packages updated: FastAPI 0.168, uvicorn 0.56, anthropic 2.20, mcp 2.3, cryptography 51, PyJWT 2.15.
- GitHub Actions updated: `checkout`, `setup-python` and `setup-node` v7. CI tests the backend on Python 3.12 and
  3.15.

### Upgrade notes

- If you ran a build from before 16 December 2026, everyone signs in again once: the session cookie was
  renamed.

[Unreleased]: https://github.com/dalt0n0/tether/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/dalt0n0/tether/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/dalt0n0/tether/releases/tag/v1.0.0
