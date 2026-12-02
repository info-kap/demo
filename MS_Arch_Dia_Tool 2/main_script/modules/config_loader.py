"""Loads property files and credentials. Secrets: environment variables first, then credentials file."""
import os
import stat
import sys
from pathlib import Path

from . import yamlmini

PLACEHOLDER = "<<FILL_ME>>"


class ConfigError(Exception):
    pass


class Config:
    def __init__(self, data, root):
        self.data = data
        self.root = Path(root)

    def get(self, path, default=None):
        cur = self.data
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return default
        return default if cur is None else cur

    def path(self, key, default):
        return (self.root / str(self.get(key, default))).resolve()


def _read_yaml(path):
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as e:
        raise ConfigError("Cannot read %s: %s" % (path, e))
    try:
        return yamlmini.loads(text)
    except yamlmini.YamlMiniError as e:
        raise ConfigError("%s is not valid: %s" % (path, e))


def find_placeholders(node, prefix=""):
    """Return dotted keys whose value is still <<FILL_ME>>."""
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            out += find_placeholders(v, "%s.%s" % (prefix, k) if prefix else str(k))
    elif isinstance(node, str) and node.strip() == PLACEHOLDER:
        out.append(prefix)
    return out


def load_config(root, config_path=None):
    root = Path(root)
    main = Path(config_path) if config_path else root / "property" / "main_config.yml"
    data = _read_yaml(main)
    conn = _read_yaml(root / "property" / "connection.yml")
    data["connection"] = conn
    return Config(data, root)


def _usable(v):
    return v is not None and str(v).strip() not in ("", PLACEHOLDER)


def load_credentials(cfg, log=None):
    """Never logs values. Environment variables win over the credentials file."""
    file_vals = {}
    rel = cfg.get("credentials_file", "../credentials.yml")
    p = (cfg.root / rel).resolve()
    if p.is_file():
        try:
            mode = p.stat().st_mode
            if os.name == "posix" and mode & (stat.S_IRWXG | stat.S_IRWXO):
                if log:
                    log.warning("credentials file is readable by other users; run: chmod 600 <file>")
        except OSError:
            pass
        file_vals = _read_yaml(p) or {}

    def pick(env, key):
        v = os.environ.get(env)
        if _usable(v):
            return v
        v = file_vals.get(key)
        return v if _usable(v) else None

    creds = {
        "bitbucket_token": pick("BITBUCKET_TOKEN", "bitbucket_token"),
        "bitbucket_email": pick("BITBUCKET_EMAIL", "bitbucket_email"),
        "anypoint_client_id": pick("ANYPOINT_CLIENT_ID", "anypoint_client_id"),
        "anypoint_client_secret": pick("ANYPOINT_CLIENT_SECRET", "anypoint_client_secret"),
        "anypoint_org_id": pick("ANYPOINT_ORG_ID", "anypoint_org_id"),
        "env_ids": {
            "prod": pick("ANYPOINT_ENV_ID_PROD", "anypoint_env_id_prod"),
            "qa": pick("ANYPOINT_ENV_ID_QA", "anypoint_env_id_qa"),
            "dev": pick("ANYPOINT_ENV_ID_DEV", "anypoint_env_id_dev"),
        },
        "proxy_user": pick("PROXY_USER", "proxy_user"),
        "proxy_password": pick("PROXY_PASSWORD", "proxy_password"),
        "repo_tokens": {k: v for k, v in (file_vals.get("repo_tokens") or {}).items() if _usable(v)},
    }
    return creds


def check_python():
    if sys.version_info < (3, 11):
        raise ConfigError("Python 3.11 or newer is required (found %d.%d). "
                          "Older versions no longer receive security fixes." % sys.version_info[:2])
