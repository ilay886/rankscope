"""App configuration, read from environment variables (or a .env file)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

DB_PATH = Path(os.getenv("DB_PATH", str(BASE_DIR / "data" / "rankscope.db")))
CACHE_TTL_HOURS = float(os.getenv("CACHE_TTL_HOURS", "24"))

DEFAULT_LOCATION_CODE = int(os.getenv("DEFAULT_LOCATION_CODE", "2840"))  # United States
DEFAULT_LANGUAGE_CODE = os.getenv("DEFAULT_LANGUAGE_CODE", "en")

# Site audit crawler
AUDIT_MAX_PAGES = int(os.getenv("AUDIT_MAX_PAGES", "200"))
AUDIT_CONCURRENCY = int(os.getenv("AUDIT_CONCURRENCY", "5"))
AUDIT_USER_AGENT = os.getenv(
    "AUDIT_USER_AGENT", "RankScopeBot/1.0 (+self-hosted SEO audit)"
)

# Rank tracking: how often each project is re-checked automatically. 0 = automatic: every week with DataForSEO
# (each keyword costs about a cent), every day with the free sources.
RANK_CHECK_INTERVAL_HOURS = float(os.getenv("RANK_CHECK_INTERVAL_HOURS") or 0)
RANK_TRACKING_ENABLED = os.getenv("RANK_TRACKING_ENABLED", "true").lower() == "true"

# Accounts: the first person to sign up becomes the admin. After that, new sign-ups are
# only allowed when ALLOW_SIGNUP=true (the admin can still add people from Settings).
ALLOW_SIGNUP = os.getenv("ALLOW_SIGNUP", "false").lower() == "true"
# The address people use to reach RankScope when it's online, e.g. https://seo.example.com
# (used for the Google sign-in redirect). Leave empty when running on your own computer.
PUBLIC_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")  # Render sets RENDER_EXTERNAL_URL itself
# Set to true when serving over HTTPS so the login cookie is only sent securely.
# (Automatically on when PUBLIC_URL starts with https://.)
SECURE_COOKIES = os.getenv("SECURE_COOKIES", "true" if PUBLIC_URL.startswith("https://") else "false").lower() == "true"
# Online only: a secret code needed to create the first (owner) account or restore a backup,
# so nobody else can claim a brand-new server before you do.
SETUP_CODE = os.getenv("SETUP_CODE", "").strip()
# Run the background jobs (Autopilot, rank checks, outreach…). Turn off on a second copy so
# the same work doesn't run twice.
JOBS_ENABLED = os.getenv("JOBS_ENABLED", "true").lower() == "true"
# Block fetching private/local network addresses (see app/netsafe.py). On by default online,
# off on your own computer. ALLOW_PRIVATE_URLS=true or false overrides it.
_allow_private = os.getenv("ALLOW_PRIVATE_URLS", "").strip().lower()
BLOCK_PRIVATE_URLS = (_allow_private != "true") if _allow_private in ("true", "false") else bool(PUBLIC_URL)
# Trust X-Forwarded-For only when a proxy you control sets it (Render does). Online: on.
TRUST_PROXY = os.getenv("TRUST_PROXY", "true" if os.getenv("RENDER") else "false").lower() == "true"


