"""Paths, JSON I/O, hashing, time, text normalizing and sanitizing."""

import hashlib
import json
import os
import re
import stat
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]


class MxError(Exception):
    """A failure the caller can act on. The CLI prints it and exits 2."""


def mx_home() -> Path:
    return Path(os.environ.get("MX_HOME") or Path.home() / ".plaud-meeting-extract")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


_MISSING = object()


def read_json(path, default=_MISSING):
    path = Path(path)
    if not path.exists():
        if default is not _MISSING:
            return default
        raise MxError(f"missing file: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MxError(f"{path} is not valid JSON: {exc}") from exc


def write_json(path, obj, readonly=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not os.access(path, os.W_OK):
        raise MxError(f"{path} is pinned read-only and cannot be rewritten")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    if readonly:
        path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def write_text(path, text, readonly=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if readonly:
        path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def append_jsonl(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def slug_ok(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", value or ""))


# Text normalizing for quote checks. Only typography and spacing are folded;
# words, case, digits and punctuation must match the pinned raw text.

_TYPO = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"',
    "–": "-", "—": "-", "−": "-", " ": " ",
})


def norm_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").translate(_TYPO)
    return re.sub(r"\s+", " ", text).strip()


def loose_text(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", norm_text(text).lower())


def quote_matches(quote: str, raw: str) -> bool:
    """True when every fragment of the quote appears in order in the raw text.

    An ellipsis splits a quote into fragments.
    """
    source = norm_text(raw)
    pos = 0
    fragments = [f for f in re.split(r"\s*(?:\.\.\.|…)\s*", norm_text(quote)) if f]
    if not fragments:
        return False
    for fragment in fragments:
        found = source.find(fragment, pos)
        if found < 0:
            return False
        pos = found + len(fragment)
    return True


# Access material never belongs in a stored capture, a log or a deliverable.

SECRET_KEYS = {
    "presigned_url", "presignedurl", "signed_url", "download_url", "audio_url",
    "access_token", "refresh_token", "id_token", "token", "authorization",
    "cookie", "set-cookie", "api_key", "apikey", "secret", "password",
}

SECRET_PATTERNS = [
    ("signed_url", re.compile(r"https?://\S*(?:X-Amz-Signature|X-Amz-Credential|Signature=|sig=|se=\d|token=|Expires=\d)\S*", re.I)),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("bearer", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*")),
    ("api_key", re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
]


def scan_secrets(text: str):
    """Return (kind, excerpt) for each access-material pattern found."""
    hits = []
    for kind, pattern in SECRET_PATTERNS:
        for match in pattern.finditer(text or ""):
            hits.append((kind, match.group(0)[:24] + "..."))
    return hits


def sanitize(obj, removed=None):
    """Drop secret-bearing keys and redact secret-shaped strings, recursively."""
    removed = removed if removed is not None else []
    if isinstance(obj, dict):
        clean = {}
        for key, value in obj.items():
            if str(key).lower() in SECRET_KEYS:
                removed.append(str(key))
                continue
            clean[key] = sanitize(value, removed)
        return clean
    if isinstance(obj, list):
        return [sanitize(item, removed) for item in obj]
    if isinstance(obj, str):
        text = obj
        for kind, pattern in SECRET_PATTERNS:
            if pattern.search(text):
                removed.append(kind)
                text = pattern.sub(f"[REDACTED {kind}]", text)
        return text
    return obj


def fmt_ms(ms) -> str:
    if ms is None:
        return "--:--"
    total = int(ms) // 1000
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def wilson(successes: int, total: int, z: float = 1.96):
    """Wilson score interval. Returns (low, high), or (None, None) for total 0."""
    if total <= 0:
        return (None, None)
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))
