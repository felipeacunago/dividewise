import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    supabase_url: str
    supabase_secret_key: str
    # "web": UI + REST API, identity from IAP. "mcp": only /mcp, identity from API tokens.
    app_role: str
    # Expected `aud` of the IAP JWT, e.g. /projects/<number>/locations/<region>/services/<service>
    iap_audience: str
    # Public URL of the MCP service: OAuth issuer, and shown in the settings page.
    mcp_public_url: str
    # Public URL of the web service (behind IAP), where the OAuth consent page lives.
    web_public_url: str
    # Timezone for "today", "this month", etc. in reports.
    timezone: str
    # Local development only: act as this email when there is no IAP header. Never set in Cloud Run.
    dev_user_email: str


def load_settings() -> Settings:
    return Settings(
        supabase_url=os.environ.get("SUPABASE_URL", "").rstrip("/"),
        supabase_secret_key=os.environ.get("SUPABASE_SECRET_KEY", ""),
        app_role=os.environ.get("APP_ROLE", "web").lower(),
        iap_audience=os.environ.get("IAP_AUDIENCE", ""),
        mcp_public_url=os.environ.get("MCP_PUBLIC_URL", "").rstrip("/"),
        web_public_url=os.environ.get("WEB_PUBLIC_URL", "").rstrip("/"),
        timezone=os.environ.get("APP_TIMEZONE", "America/Santiago"),
        dev_user_email=os.environ.get("DEV_USER_EMAIL", "").strip().lower(),
    )


settings = load_settings()
