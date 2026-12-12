"""config.yaml: loading, defaults, and a few checks that save a confusing first run."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"

MODES = ("tag", "schedule", "veto")

DEFAULTS = {
    "mode": "tag",
    "paused": False,
    "settle_minutes": 10,
    "exclude_dirs": [],
    "about_file": "about.txt",
    "imprint_file": "",
    "withdrawn_file": "withdrawn.txt",
    "claude": True,
    "claude_oauth_token": "",
    "site": {},
    "schedule": {},
    "veto": {},
    "email": {},
    "sftp": {},
}

SITE_DEFAULTS = {
    "name": "my blog",
    "language": "en",
    "links": [],
    "footer": "",
    "contact_email": "",
    "list_count": 10,
}

SCHEDULE_DEFAULTS = {
    "days": ["wed"],
    "hour": 12,
    "per_day": 1,
}

VETO_DEFAULTS = {
    "hours": 4,
    "from": "tagged",      # tagged | all
    "min_words": 300,      # only for from: all
    "witness": "",
}

EMAIL_DEFAULTS = {
    "smtp_host": "smtp.gmail.com",
    "smtp_port": 587,
    "imap_host": "imap.gmail.com",
    "imap_port": 993,
}


class ConfigError(Exception):
    pass


def load(path=None):
    path = Path(path) if path else CONFIG_PATH
    if not path.exists():
        raise ConfigError(
            f"There's no {path.name} yet. Copy config.example.yaml to config.yaml and fill it in."
        )
    with open(path) as f:
        cfg = yaml.safe_load(f) or {}
    return normalize(cfg)


def normalize(cfg):
    """Fill in defaults and expand ~ in paths. Also used by the tests."""
    for key, value in DEFAULTS.items():
        if cfg.get(key) is None:
            cfg[key] = value.copy() if isinstance(value, (dict, list)) else value
    for key, defaults in (("site", SITE_DEFAULTS), ("schedule", SCHEDULE_DEFAULTS),
                          ("veto", VETO_DEFAULTS), ("email", EMAIL_DEFAULTS)):
        for k, v in defaults.items():
            if cfg[key].get(k) is None:
                cfg[key][k] = v

    for key in ("drafts_path", "site_path"):
        if not cfg.get(key):
            raise ConfigError(f"config.yaml needs {key}.")
        cfg[key] = str(Path(cfg[key]).expanduser())
    cfg["site_url"] = (cfg.get("site_url") or "").rstrip("/")

    if cfg["mode"] not in MODES:
        raise ConfigError(f"mode is {cfg['mode']!r}; it has to be one of: {', '.join(MODES)}.")
    if cfg["veto"]["from"] not in ("tagged", "all"):
        raise ConfigError("veto.from has to be 'tagged' or 'all'.")
    return cfg


def email_on(cfg):
    """True when there's enough in config.yaml to send email."""
    e = cfg["email"]
    return bool(e.get("from_address") and e.get("password") and e.get("to"))


def upload_on(cfg):
    """True when there's an SFTP server to upload to. Without one the site is
    only built locally, in site_path."""
    return bool(cfg["sftp"].get("host"))
