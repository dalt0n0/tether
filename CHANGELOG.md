# Changelog

All notable changes to Tether are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/),
and versions follow [Semantic Versioning](https://semver.org/). See [docs/VERSIONING.md](docs/VERSIONING.md) for
what each kind of version bump means.

## [Unreleased]

### Added

- **Daily backups**, encrypted with `SECRET_KEY` and checked after writing, under **Admin > Backups**. They are on by default and
  go to a Docker volume; set `BACKUP_PATH` in `.env` to keep them on another machine. Admins see a notice when one fails.
- **Restore** with one command, from the backup folder or from a downloaded file. See [Backups](README.md#backups).

### Changed

- Updated dependencies, including new major versions of the two fonts.

## [1.4.0] - 2026-12-30

### Added

- **Set the timeout per session**, when you create the connect command or while the session is open. The default and the
  hard limit are now under **Admin > Agent settings** instead of only in `.env`.
- **Persistent sessions**: no time limits, and they reconnect by themselves after a network drop or a Tether restart. They
  still live in one PowerShell window and install nothing. Off until an admin allows them. See
  [Timeouts and persistent sessions](README.md#timeouts-and-persistent-sessions).

### Fixed

- A command kept running to its end on the server when the connection dropped. It is now stopped.

## [1.3.0] - 2026-12-30

### Security

- **A command cut off by the model's length limit no longer runs.** The missing part could be the end of the script or
  the name of the server, in which case it ran on the chat's default server; in Auto mode without anyone looking. Such a
  call is now refused and the model is told to send it again in smaller steps.
- **An address approved as public can't turn into an internal one.** The page reader looked the name up a second time
  before fetching, so a name that had changed in between could reach an internal address without approval.
- An address the agent put together itself now needs approval in Approve and Read-only mode, because an address can carry
  data to the site it names. You can allow a site for the rest of the chat. Addresses you typed, search results and
  Microsoft's documentation sites still open at once, and Auto mode doesn't ask.
- Text from web pages and connected tools is marked as untrusted for the model.

### Added

- **Web search with every model provider**, through your own SearXNG server or a Brave Search key, under **Admin > Agent
  settings**. The default stays the provider's own search (Hatz AI and Anthropic).
- The agent can read PDFs from the web, and long pages part by part.
- Search results show as links in the chat.

### Changed

- Web pages reach the model as clean text: menus and footers left out, line breaks, lists and tables kept.
- With Anthropic, search results go back to the model complete, so it can quote them later in the chat.
- Chats with many commands per step reuse more of the provider's prompt cache.

### Fixed

- An answer that reached the length limit says so instead of just ending, and an empty answer is asked for once more and
  then reported, instead of ending the turn without a word.
- Malformed tool calls, and calls to tools that don't exist, go back to the model with the reason. Before, you could be
  asked to approve them.
- Searches that Anthropic pauses half-way are finished.
- Tool calls from local servers that number every call 0 or repeat the tool's name are read correctly.
- A chat with web search on says so when the chosen model can't search.
- A refused or rate-limited model call isn't sent a second time.

### Upgrading from 1.2.x

Upgrade soon: the first two security fixes concern every earlier version. No settings to change; web search works as
before until an admin picks an engine or `.env` names a SearXNG server (see "Web search" in the README). Update as
described in the README's "Versions and upgrades", including `docker-compose.yml` if you want SearXNG next to Tether. As
with any restart, open server sessions end and unused connect commands stop working.

## [1.2.1] - 2026-12-30

### Changed

- The connect command is less than half as long. It still runs nothing but Tether's own script; when something else
  answers, such as a web filter, it says so in one line instead of quoting the page.

### Upgrading from 1.2.0

No settings to change. Update as described in the README's "Versions and upgrades". As with any restart, open server
sessions end and unused connect commands stop working, so create new ones afterwards.

## [1.2.0] - 2026-12-30

### Added

- **Send messages while the agent works.** The message box stays open during commands and approvals. A message sent
  mid-task waits above it, where you can edit or remove it, and the agent reads it as soon as the current command
  finishes. Commands it had lined up after that one are skipped, so a correction is read before anything else runs.
  A message never approves a command. If you stop the agent, a turn fails or Tether restarts, waiting messages are
  kept and only go out when you press **Send now**.
- **Plan.** For longer work the agent keeps a short checklist above the message box, with the step it is on. It is a
  display only: every command still goes through the chat's approval mode.
- **Stop this command** ends the command that is running and lets the agent carry on. **Stop the agent** still ends
  the whole task. Running commands show their elapsed time.
- **See which chats need you.** The sidebar lists your chats on every page. **Needs you** comes first, longest wait at the
  top, with what the agent wants to do; then chats that are working, then the rest by day. The browser tab shows when an
  approval is waiting. **Settings > Account > Alerts on this browser**
  adds desktop alerts while Tether is open in a tab. No outside notification service is involved.
- **Prompt caching.** On Claude models (Anthropic, Bedrock, OpenRouter, and Hatz if it accepts it) Tether asks the provider
  to cache the conversation, so each step pays full price only for what is new. Details that change during a chat now
  come last, which also helps providers that cache by themselves, such as OpenAI. A provider that refuses is called
  without it. The chat and **Admin > Usage** show the cached share of the input.
- **Limits on token use**, under **Admin > Agent settings**: a chat is also compacted once the model reads 400,000 tokens
  per step, and the model gets at most 20,000 characters of one command's output (its start and end).
- Three or more read-only steps in a row fold into one line that says what they were for. Changes, failures and charts
  always stay visible.
- **What changes, and how to undo it.** The agent is asked to state the values now and after a change and how to roll it
  back; the approval card, the export and the ticket note use them. The exact command always stays on the card. If the
  agent gives no undo, the card says so.
- **Update notices.** Admins see "Update available" in the sidebar when a newer release is out. **Admin > Updates** has the
  release notes and the backup and install commands to paste on the host. Tether asks GitHub twice a day; that can be
  turned off there. It never installs anything itself.
- **Several servers in one chat.** Attach up to 20 servers when you start the chat, from the server menu under its title, or with `/connect`. The
  agent runs read-only checks on all of them at once, with each server's output under its name and an audit row
  per server. A change on several servers needs one approval; *Allow every command in this chat* covers
  each of them. `/detach` removes a server.
- **Preview before you approve.** The **Preview** button on an approval card runs the command, or your edited
  version, with `-WhatIf` on each target server and shows what it would change. On the server, Tether first parses
  the command and refuses the preview, saying why, when any step could act for real: programs, cmdlets without
  `-WhatIf`, .NET method calls, file redirection, or changes to `$WhatIfPreference`.
- **Tether Auto.** An admin pairs a fast and a strong model under *Agent settings*. *Tether Auto* is Tether's own
  switch, listed under its own heading and separate from Hatz's `auto` model. It starts quick questions
  on the fast model and diagnosis or change work on the strong one. It switches to the strong model when a
  command fails or is denied, after many steps, and before any change: if the fast model proposes one, its
  reply is set aside and the strong model makes that step. If one model errors, the other answers.
- **Long chats are compacted.** When a chat fills 70% of the model's context window (adjustable), the model
  summarises the older part: the request, findings, changes made and how to roll them back, denials, and open
  questions. The model then works from that summary and the recent messages. `/compact` does it on request. The
  whole chat stays visible.
- **Ticket box and ticket note.** Paste the ticket into a chat and the agent reads it as background. **Write ticket
  note** produces a plain-text internal note for the PSA (findings, actions with times, rollback, follow-up,
  time) from the chat and its audit log.
- **Export to PDF.** **More > Export as PDF** opens a print layout of the chat (ticket, note, every command and its output) to
  save as a PDF from the browser.
- **Scanned PDFs.** Pages with an image and almost no text are rendered at upload and sent as page images (up to
  20 per PDF) to providers that receive PDFs as text, Hatz included.

### Changed

- **Redesigned chat.** The approval card sits on the line at the step that is waiting, instead of in a panel at the bottom.
  Each step leads with what it is for, with the command under it, and names its server only when it isn't the chat's own.
  The header shows the chat's title on up to two lines, with the server, model and ticket; web search, the console, export and compact moved to
  **More**.
- *Allow every command* moved from a button beside **Approve and run** into the card's **⋯** menu, with a sentence on what it
  does.
- **Starting a chat** needs no setup first. A single connected server is already picked, several are offered as buttons, and
  the chat is created when you send the first message, so no empty chats are left behind.
- Amber now only marks things waiting for a person, and red only faults: a failed command is red in the dashboard, and a
  missing second factor or an *off* setting is no longer coloured. Dashboard days read "Dec 16".
- **No more model aliases.** The model menu no longer lists `sonnet` / `opus` / `haiku` for Hatz, and new chats
  no longer fall back to `sonnet`. A new chat starts on the admin's default model, which is now saved together
  with its connection, or else on the first model of the first connection its person can use. `DEFAULT_MODEL`
  is now empty by default. Chats that already use an alias keep it until someone picks another model.
- Switching a chat from *Auto* to *Approve* or *Read-only* now applies to the very next command. Before, commands the
  agent had already lined up still ran under the old mode.
- The chat keeps up to 200,000 characters of a command's output for people to read; it used to cut the middle out at
  40,000. The model gets less than before.
- The agent sees when each message was sent instead of a clock in its instructions.
- Unsent text and files stay with the chat they were written in instead of following you to the next one.
- When you edit a command before approving it, the chat, the export and the ticket note show the command that
  ran, and the agent is told that it was edited. Before, they showed the agent's original command.

### Fixed

- After a dropped connection, the chat page catches up with everything it missed, including a half-written reply.
  Two tabs on the same chat show the same messages, and a message sent while disconnected goes out on reconnecting.
- Connections to Anthropic and Hatz are closed after each call instead of being left to the garbage collector.
- After **Stop the agent**, each command is recorded as what happened to it: finished, cut off part-way, or never
  started. Before, all commands of that step were stored as interrupted, even ones that had finished. The command that
  was cut off now also has an audit row, and a half-written answer is kept.
- The connect command now checks that it downloaded Tether's script before running it. When a web filter or proxy
  answers in Tether's place (a block or sign-in page), it runs nothing and shows what answered, instead of running
  the page as PowerShell and failing with parse errors.

### Dependencies

- Added `pypdfium2` to render scanned PDF pages. It ships its own PDFium build; no system packages are needed.

### Upgrading from 1.1.x

No breaking changes, and no settings you have to change. Back up the data volume, then update as described in the
README's "Versions and upgrades". New tables and columns are added on first start. The image now installs `pypdfium2`,
so rebuild it (`deploy/install.sh` does).

Worth knowing before you upgrade:

- Tether now asks GitHub twice a day whether a newer release is out. An admin can turn that off under
  **Admin > Updates**.
- `DEFAULT_MODEL` no longer falls back to `sonnet`. If you relied on that, pick a default under
  **Admin > Agent settings**.
- Long chats are now compacted, and the model gets at most 20,000 characters of one command's output. Both limits can
  be changed under **Admin > Agent settings**.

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

[Unreleased]: https://github.com/dalt0n0/tether/compare/v1.4.0...HEAD
[1.4.0]: https://github.com/dalt0n0/tether/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/dalt0n0/tether/compare/v1.2.1...v1.3.0
[1.2.1]: https://github.com/dalt0n0/tether/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/dalt0n0/tether/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/dalt0n0/tether/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/dalt0n0/tether/releases/tag/v1.0.0
