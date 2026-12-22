# Versioning

Tether follows [Semantic Versioning 2.0.0](https://semver.org/). Release numbers look like `MAJOR.MINOR.PATCH`,
for example `1.4.2`.

## What the version covers

For a self-hosted tool, the "public interface" is what an operator relies on when they upgrade. The version
number is a promise about these things:

| Interface | Examples |
|---|---|
| **Configuration** | Environment variables in `.env` and the compose file (`SECRET_KEY`, `PUBLIC_URL`, `ADMIN_ALLOWED_CIDRS`, `ENTRA_*`, …): their names, meanings and defaults. |
| **Data** | The SQLite database and the data volume: a release opens the data of any earlier release with the same major version. |
| **Deployment** | `deploy/install.sh`, the Dockerfile, the compose file, the container port, and what the reverse proxy needs (paths, headers, backend TLS). |
| **Connect-back** | The connect command (`irm https://<host>/c/<code> \| iex`), the connect script, and the `/ws/agent` protocol between them. |
| **Security behaviour** | Roles and what each can do, approval modes, protected patterns, sign-in methods. |

The HTTP API under `/api/` serves Tether's own web UI. It isn't a public interface yet, and it can change in
any release.

## Which number goes up

- **MAJOR** (`2.0.0`): an upgrade needs action from the operator, or can't be undone by restoring a backup of the
  same major version. Examples:
  - a setting is renamed or removed, or its default changes in a way that breaks existing setups;
  - the database changes in a way older releases can't read;
  - the proxy configuration or the connect command has to change;
  - a role loses a permission people rely on.
- **MINOR** (`1.1.0`): new features that keep existing setups working. Examples:
  - new settings, with defaults that keep today's behaviour;
  - new model providers, tools or pages;
  - database changes that are only additions and apply themselves at start-up.
- **PATCH** (`1.0.1`): bug fixes and security fixes, with no new features. A security fix may tighten behaviour,
  for example refusing something that used to be allowed, or signing everyone out once. When it does, the
  changelog says so under **Upgrade notes**.

Pre-releases add a suffix: `1.1.0-rc.1`, `1.1.0-rc.2`, then `1.1.0`. A pre-release can change before the
final release and isn't meant for production.

## Where the version lives

- `backend/app/__init__.py`: `__version__`. This is the source of truth.
- `frontend/package.json` and `frontend/package-lock.json`: the `version` field (set with
  `npm version X.Y.Z --no-git-tag-version`).
- CI fails if the two differ. On a release tag, it also fails if the tag isn't `v` plus that version.

**Where you can see it:**
- in the app, at the bottom of the sidebar;
- at `GET /api/version`, for signed-in users.

`/api/health` is public, so it doesn't report the version.

Between releases, `main` keeps the last released number. The next number is chosen when the release is cut.

## Tags, releases and the changelog

1. Every release is an annotated git tag `vX.Y.Z` on a commit on `main`, with a GitHub release of the same
   name.
2. `CHANGELOG.md` follows [Keep a Changelog](https://keepachangelog.com/). New work is listed under
   **Unreleased**, and that section is renamed to the version, with the date, when the release is cut.
3. The release notes on GitHub are that changelog section.
4. Before tagging, work through [RELEASE-CHECKLIST.md](RELEASE-CHECKLIST.md).

## Supported versions and upgrades

- Fixes go into the latest minor release of the current major version. Security fixes are released as a patch
  as soon as they're ready. See [SECURITY.md](../SECURITY.md).
- Admins see a notice in the sidebar when a newer release is out, with the commands to install it under
  **Admin > Updates**.
- **To upgrade:**
  1. Back up the data volume.
  2. Check out the new tag: `git fetch --tags && git checkout vX.Y.Z`.
  3. Run `bash deploy/install.sh` again. It keeps `.env`, the certificate and the database. Database changes
     apply themselves at start-up.
- **Downgrading** isn't supported once a newer release has started on your data. To go back, restore the backup
  you took before upgrading.
