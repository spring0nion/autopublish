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
    "deploy_command": "",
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
            f"There's no {path.name} yet. Run: python -m autopublish init"
        )
    try:
        with open(path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" near line {mark.line + 1}" if mark else ""
        raise ConfigError(f"{path.name} can't be read{where}. Often it's a missing space after a colon, or "
                          "a password with special characters that needs 'single quotes' around it.")
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path.name} should be a list of `setting: value` lines, like config.example.yaml.")
    return normalize(cfg)


def normalize(cfg):
    """Fill in defaults and expand ~ in paths. Also used by the tests."""
    for key, value in DEFAULTS.items():
        if cfg.get(key) is None:
            cfg[key] = value.copy() if isinstance(value, (dict, list)) else value
        elif isinstance(value, dict) and not isinstance(cfg[key], dict):
            raise ConfigError(f"{key}: in config.yaml should have its settings indented under it.")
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
    if isinstance(cfg["exclude_dirs"], str):
        cfg["exclude_dirs"] = [cfg["exclude_dirs"]]
    _need_number(cfg, "settle_minutes", 0)
    _need_number(cfg["schedule"], "hour", 0, 23, "schedule.")
    _need_number(cfg["schedule"], "per_day", 1, name="schedule.")
    _need_number(cfg["veto"], "hours", 0, name="veto.")
    _need_number(cfg["veto"], "min_words", 0, name="veto.")
    return cfg


def _need_number(section, key, low, high=None, name=""):
    value = section[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < low \
            or (high is not None and value > high):
        limits = f"from {low} to {high}" if high is not None else f"of {low} or more"
        raise ConfigError(f"{name}{key} is {value!r}; it has to be a number {limits}.")


def email_on(cfg):
    """True when there's enough in config.yaml to send email."""
    e = cfg["email"]
    return bool(e.get("from_address") and e.get("password") and e.get("to"))


def upload_on(cfg):
    """True when there's an SFTP server to upload to. Without one the site is
    only built locally, in site_path."""
    return bool(cfg["sftp"].get("host"))


def goes_online(cfg):
    """True when a run puts pages online by itself (SFTP or deploy_command)."""
    return upload_on(cfg) or bool(cfg["deploy_command"])
