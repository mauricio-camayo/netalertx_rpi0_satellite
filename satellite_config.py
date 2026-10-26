"""
Shared settings for the satellite's Python scripts, read from the repo's .env
(KEY=value lines, same file apply-satellite-config.sh reads). Real environment
variables win over .env, so a value can be overridden for a single run.

Everything has a default except the sync secrets, which only
apply-satellite-config.sh needs. See .env.example for what each key does.
"""

import os

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(REPO_DIR, ".env")


def _read_env_file(path):
    """KEY=value pairs from path; quotes around the value are stripped."""
    values = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    values[key.strip()] = value.strip().strip("'\"")
    except OSError:
        pass  # no .env (yet): defaults apply
    return values


_FILE = _read_env_file(ENV_FILE)


def get(key, default=""):
    """Value of key from the environment, then .env, then default."""
    value = os.environ.get(key, _FILE.get(key, ""))
    return value if value != "" else default


def get_bool(key, default=False):
    """True for 1/true/yes/on (any case)."""
    value = get(key)
    return default if value == "" else value.lower() in ("1", "true", "yes", "on")


# Account that runs the cron jobs and the web UI (owns the e-ink venv).
SATELLITE_USER = get("SATELLITE_USER", "pi")
# The e-ink venv lives in that user's home; expanded with ~user so it also
# resolves from battery_guard.py, which runs as root.
EINK_PYTHON = get("EINK_PYTHON", os.path.expanduser(f"~{SATELLITE_USER}/.venvs/eink/bin/python"))
