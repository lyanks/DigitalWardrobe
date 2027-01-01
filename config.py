import os

# The folder this file lives in = the project root.
BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Only good enough on your own computer. The server refuses to start with it.
DEV_SECRET_KEY = "dev-only-change-me"


class Config:
    # Flask uses SECRET_KEY to sign cookies (sessions, login, CSRF).
    SECRET_KEY = os.environ.get("SECRET_KEY", DEV_SECRET_KEY)

    # Where the database lives. SQLite = one file in the project root.
    # Later, set DATABASE_URL to a PostgreSQL URL and nothing else changes.
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "wardrobe.db")
    )

    # User photos go to uploads/ (ignored by Git).
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
    # Reject any request bigger than 10 MB (Flask answers 413 by itself).
    # Phone photos are often 3-8 MB; they are shrunk when saved.
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024

    # "Sign in with Google". Get both values from Google Cloud Console and
    # put them in .env (never in this file). Empty = the button is hidden.
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET")

    # The one account that may open /admin: the account with this email.
    # Kept in .env, not here, so the address never ends up on GitHub.
    # Empty = nobody is admin.
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip().lower()

    # AI help (photo -> details, pin -> outfit). Two AIs can answer; the
    # rest of the app doesn't care which (app/services/ai.py).
    # AI_PROVIDER=gemini (default) or claude, in .env.
    AI_PROVIDER = os.environ.get("AI_PROVIDER", "gemini").strip().lower()
    # Gemini: get a key at aistudio.google.com ("Get API key"). The free
    # tier costs $0, but Google may use what we send to improve its
    # products. Empty = the AI buttons are hidden and nothing is sent.
    GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    # Claude: get a key at console.anthropic.com. The cheapest model is
    # plenty for tagging. To try a smarter one, set
    # AI_MODEL=claude-sonnet-5-5 in .env (about 20 times the price).
    ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    AI_MODEL = os.environ.get("AI_MODEL", "claude-haiku-5-5")
    # Requests per person per day, so nobody can run up the bill.
    AI_DAILY_LIMIT = int(os.environ.get("AI_DAILY_LIMIT", "30"))
    AI_GUEST_DAILY_LIMIT = 5

    # On a real server (PythonAnywhere) your phone talks HTTPS to a "proxy"
    # in front of the app, and the proxy passes the request on to Flask.
    # BEHIND_PROXY=1 in the server's .env tells Flask to believe the proxy's
    # note "this came in over https", so links Flask builds (like the Google
    # callback URL) start with https://. It also makes the browser send the
    # login cookie over https only. Leave it unset on your own computer.
    BEHIND_PROXY = os.environ.get("BEHIND_PROXY") == "1"
    SESSION_COOKIE_SECURE = BEHIND_PROXY

    # Feature switches (app/features.py). These parts of the app are hidden
    # for now and get tested later, one batch at a time. To switch one on,
    # delete its line here. On the server you can also add, for example,
    # FEATURES_ON=trips,ideas to .env: those names are switched on without
    # changing this file.
    FEATURES_OFF = {
        "google_login",   # Sign in with Google
        "guest_mode",     # Try it as a guest
        "photo_editor",   # Cut-out preview + brush editor
        "ai_details",     # AI fills in details from a photo
        "shop_autofill",  # Fill in a wish from a shop link
        "suggest_look",   # Suggest a look
        "ideas",          # Ideas: Pinterest pins
        "pin_ai",         # Make it with my clothes (AI for pins)
        "trips",          # Trips and packing a suitcase
        "data_export",    # Download my data
    } - {name.strip() for name in os.environ.get("FEATURES_ON", "").split(",")}


class TestConfig(Config):
    TESTING = True
    # ":memory:" = a brand-new empty database in RAM for every test.
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    # Tests post forms directly, without first loading the page that holds
    # the CSRF token, so switch the check off here (and only here).
    WTF_CSRF_ENABLED = False
    GOOGLE_CLIENT_ID = "test-client-id"
    GOOGLE_CLIENT_SECRET = "test-client-secret"
    ADMIN_EMAIL = "boss@example.com"
    # Tests never talk to the real AI: they swap ask_ai (or the SDK
    # client) for a fake. Most AI tests were written for Claude;
    # tests/test_gemini.py switches to Gemini itself.
    AI_PROVIDER = "claude"
    ANTHROPIC_API_KEY = "test-key"
    GEMINI_API_KEY = "test-key"
    # Tests check every feature, so all are on. tests/test_features.py
    # switches some off to check that they really disappear.
    FEATURES_OFF = set()
