"""Shared helpers: logging with secret redaction, safe Excel text, timed prompt."""
import datetime
import logging
import os
import re
import sys
import threading

_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_REDACT = [
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._\-~+/=]{8,}"), r"\1 <REDACTED>"),
    (re.compile(r"(?i)((?:access_)?token|secret|password|passwd|client_secret|api[_-]?key)"
                r"([\"']?\s*[=:]\s*[\"']?)[^\s,\"'&]+"), r"\1\2<REDACTED>"),
    (re.compile(r"(://)[^/@\s:]+:[^/@\s]+@"), r"\1<REDACTED>@"),
]


def redact(text):
    s = str(text)
    for pat, rep in _REDACT:
        s = pat.sub(rep, s)
    return s


class RedactingFilter(logging.Filter):
    def filter(self, record):
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:
            pass
        return True


def now_stamp():
    # no colon: Windows file names do not allow it
    return datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def setup_logging(log_dir, level="INFO"):
    os.makedirs(log_dir, exist_ok=True)
    path = os.path.join(log_dir, "run-%s.log" % now_stamp())
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    logger = logging.getLogger("archtool")
    logger.handlers.clear()
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for h in (logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        h.addFilter(RedactingFilter())
        logger.addHandler(h)
    return logger, path


def clean_text(value, limit=32000):
    """Text that is safe to put in an Excel cell (no illegal characters, length capped)."""
    if value is None:
        return ""
    s = _ILLEGAL.sub("", str(value))
    return s if len(s) <= limit else s[: limit - 20] + " ...[truncated]"


def set_cell(cell, value):
    """Write text so Excel never treats it as a formula (cells starting with = + - @)."""
    s = clean_text(value)
    cell.value = s
    if s[:1] in ("=", "+", "-", "@"):
        cell.data_type = "s"
    return cell


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def timed_input(prompt, seconds):
    """Ask on the console; return None when nobody answers in time (or no console)."""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return None
    except Exception:
        return None
    box = []

    def _ask():
        try:
            box.append(input(prompt))
        except Exception:
            pass

    t = threading.Thread(target=_ask, daemon=True)
    t.start()
    t.join(seconds)
    return box[0].strip() if box else None
