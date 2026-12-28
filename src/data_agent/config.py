"""Central place to read configuration from the environment.

Everything else in the app imports settings from here instead of calling
os.environ directly, so there is exactly one place to look when a setting
is missing or wrong.
"""

import os

from dotenv import load_dotenv

# Reads key=value pairs from a .env file (if present) into os.environ.
# Real environment variables win over .env, which is what you want in production.
load_dotenv()


def get(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or value == "":
        raise RuntimeError(f"Missing required setting {name!r}. Add it to your .env file.")
    return value
