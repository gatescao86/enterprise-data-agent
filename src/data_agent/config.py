"""Settings read from the environment (and .env)."""

import os

from dotenv import load_dotenv

# Existing environment variables take precedence over .env.
load_dotenv()


def get(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or value == "":
        raise RuntimeError(f"Missing required setting {name!r}. Add it to your .env file.")
    return value
