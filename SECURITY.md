# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub: **Security > Report a vulnerability** on this
repository (private vulnerability reporting). Don't open a public issue for anything exploitable.
Include what you found, how to reproduce it and the version or commit. You'll get an answer within a
few days.

## Scope

Tether runs commands on servers, so the most sensitive areas are:

- the connect-back channel (`/c/<code>`, `/ws/agent`, `backend/app/connect.ps1`, `backend/app/remote.py`)
- authentication and roles (`backend/app/security.py`, `backend/app/sso.py`, the guard in `backend/app/main.py`)
- approval modes and the command classifier (`backend/app/safety.py`, `backend/app/agent.py`)
- secrets at rest (the vault in `security.py`)

The design and its limits are described under "Security model" in the README.

## Supported versions

| Version | Supported |
|---|---|
| 1.2.x (latest) | Yes |
| 1.0.x and 1.1.x | No: upgrade to 1.2 (no breaking changes) |
| Builds from before 1.0.0 | No: upgrade to the latest release |

Security fixes ship as a patch release (for example `1.2.2`) of the latest minor version. See
[docs/VERSIONING.md](docs/VERSIONING.md) for how versions and upgrades work.