import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    supabase_url: str
    supabase_publishable_key: str
    supabase_secret_key: str
    supabase_jwks_url: str


def load_settings() -> Settings:
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    return Settings(
        supabase_url=url,
        supabase_publishable_key=os.environ.get("SUPABASE_PUBLISHABLE_KEY", ""),
        supabase_secret_key=os.environ.get("SUPABASE_SECRET_KEY", ""),
        supabase_jwks_url=os.environ.get("SUPABASE_JWKS_URL", f"{url}/auth/v1/.well-known/jwks.json"),
    )


settings = load_settings()
