import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # python-dotenv is optional: environment variables still work without it.
    pass


BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:

    # Set SECRET_KEY in your .env file (and keep .env out of Git).
    # The fallback below is only for local development.
    SECRET_KEY = os.getenv("SECRET_KEY") or "dev-only-secret-key-change-me"
    USING_DEFAULT_SECRET_KEY = not os.getenv("SECRET_KEY")

    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

    # Absolute path, so it does not depend on the folder you start the app from.
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")

    # Total size of ONE upload request (all resumes together).
    MAX_CONTENT_LENGTH = 20 * 1024 * 1024