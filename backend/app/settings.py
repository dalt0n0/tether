"""Environment-driven settings. Everything secret comes from env vars (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    hatz_api_key: str = field(default_factory=lambda: os.environ.get("HATZ_API_KEY", ""))
    hatz_base_url: str = field(default_factory=lambda: os.environ.get("HATZ_BASE_URL", "https://ai.hatz.ai/v1").rstrip("/"))
    # Optional; normally an admin picks the default under Agent settings. Empty: the first model of the first connection.
    default_model: str = field(default_factory=lambda: os.environ.get("DEFAULT_MODEL", ""))
    # A SearXNG server for the agent's web searches; an admin can also set one up under Agent settings.
    searxng_url: str = field(default_factory=lambda: os.environ.get("SEARXNG_URL", "").strip().rstrip("/"))
    max_tokens: int = field(default_factory=lambda: int(os.environ.get("MAX_TOKENS", "8192")))
    secret_key: str = field(default_factory=lambda: os.environ.get("SECRET_KEY", ""))
    admin_username: str = field(default_factory=lambda: os.environ.get("ADMIN_USERNAME", "admin"))
    admin_password: str = field(default_factory=lambda: os.environ.get("ADMIN_PASSWORD", ""))
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("DATA_DIR", "./data")).resolve())
    # Where backups go (see backup.py). The container sets /backups, which compose maps to BACKUP_PATH on the host.
    backup_dir: Path | None = field(default_factory=lambda: Path(os.environ["BACKUP_DIR"]).resolve() if os.environ.get("BACKUP_DIR") else None)
    backup_path: str = field(default_factory=lambda: os.environ.get("BACKUP_PATH", "").strip())  # the host's name for it
    # Public base URL of this app (e.g. https://ops.example.com): the port-forwarded address that
    # servers connect back to, and the base of OAuth redirect URIs. Required in production.
    public_url: str = field(default_factory=lambda: os.environ.get("PUBLIC_URL", "").rstrip("/"))
    cookie_secure: bool = field(default_factory=lambda: _bool("COOKIE_SECURE", True))
    session_hours: int = field(default_factory=lambda: int(os.environ.get("SESSION_HOURS", "12")))
    # Admin UI/API are only served to these networks (space/comma separated CIDRs). The connect
    # endpoints (/c/<code>, /ws/agent) are always reachable. Empty = no restriction (not recommended).
    admin_allowed_cidrs: str = field(default_factory=lambda: os.environ.get(
        "ADMIN_ALLOWED_CIDRS", "127.0.0.1/32 ::1/128 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 fd00::/8"))
    # Remote sessions
    remote_idle_minutes: int = field(default_factory=lambda: int(os.environ.get("REMOTE_IDLE_MINUTES", "30")))
    session_max_hours: int = field(default_factory=lambda: int(os.environ.get("SESSION_MAX_HOURS", "8")))
    join_code_minutes: int = field(default_factory=lambda: int(os.environ.get("JOIN_CODE_MINUTES", "10")))
    max_sessions: int = field(default_factory=lambda: int(os.environ.get("MAX_SESSIONS", "25")))
    require_elevation: bool = field(default_factory=lambda: _bool("REQUIRE_ELEVATION", True))
    # Development only: lets the connect script use http:// (no TLS). Never enable in production.
    allow_insecure_agent: bool = field(default_factory=lambda: _bool("ALLOW_INSECURE_AGENT", False))
    require_mfa: bool = field(default_factory=lambda: _bool("REQUIRE_MFA", False))
    # Microsoft Entra ID single sign-on (all three set = enabled). See README "Single sign-on".
    entra_tenant_id: str = field(default_factory=lambda: os.environ.get("ENTRA_TENANT_ID", "").strip())
    entra_client_id: str = field(default_factory=lambda: os.environ.get("ENTRA_CLIENT_ID", "").strip())
    entra_client_secret: str = field(default_factory=lambda: os.environ.get("ENTRA_CLIENT_SECRET", "").strip())
    entra_authority: str = field(default_factory=lambda: os.environ.get(
        "ENTRA_AUTHORITY", "https://login.microsoftonline.com").rstrip("/"))
    # Who may still sign in with a Tether password: "all", or "admins" (break-glass only, once SSO works).
    password_login: str = field(default_factory=lambda: os.environ.get("PASSWORD_LOGIN", "all").strip().lower())
    # Workflows (saved playbooks) are switched off for now; set true to bring the page back.
    workflows_enabled: bool = field(default_factory=lambda: _bool("WORKFLOWS_ENABLED", False))
    static_dir: Path = field(default_factory=lambda: Path(os.environ.get("STATIC_DIR", str(Path(__file__).resolve().parent.parent / "static"))))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "tether.db"

    def validate(self) -> None:
        if len(self.secret_key) < 32:
            raise SystemExit("SECRET_KEY must be set to a random string of at least 32 characters "
                             "(python -c \"import secrets;print(secrets.token_urlsafe(48))\")")
        if self.public_url and not self.public_url.startswith("https://") and not self.allow_insecure_agent:
            raise SystemExit("PUBLIC_URL must be https:// (connect-back sessions require TLS).")
        if self.password_login not in ("all", "admins"):
            raise SystemExit("PASSWORD_LOGIN must be 'all' or 'admins'.")
        if self.entra_tenant_id and self.entra_tenant_id.lower() in ("common", "organizations", "consumers"):
            raise SystemExit("ENTRA_TENANT_ID must be your tenant's ID (a GUID), not a multi-tenant alias.")
        if self.entra_authority and not self.entra_authority.startswith("https://") and not self.allow_insecure_agent:
            raise SystemExit("ENTRA_AUTHORITY must be https://.")
        if len(self.admin_password) and len(self.admin_password) < 12:
            raise SystemExit("ADMIN_PASSWORD must be at least 12 characters.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        old = self.data_dir / "hatz-ops.db"  # database name before the rename to Tether
        if old.exists() and not self.db_path.exists():
            for suffix in ("", "-wal", "-shm"):
                src = self.data_dir / f"hatz-ops.db{suffix}"
                if src.exists():
                    src.rename(self.data_dir / f"tether.db{suffix}")

    def admin_networks(self) -> list:
        import ipaddress
        return [ipaddress.ip_network(c.strip(), strict=False)
                for c in self.admin_allowed_cidrs.replace(",", " ").split() if c.strip()]


settings = Settings()
