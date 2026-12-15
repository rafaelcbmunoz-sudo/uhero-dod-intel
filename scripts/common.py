"""
Shared utilities for UHERO DoD Intel scripts.

Provides:
- SSL context creation (with certifi when available)
- Environment / .env variable loading
- HTTPS-enforced HTTP JSON requests with retry/backoff
- Slack webhook URL validation and mrkdwn mention sanitization
- Atomic file and CSV writes (write-to-temp + os.replace)
"""

from __future__ import annotations

import csv
import json
import os
import re
import ssl
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CTX = ssl.create_default_context()

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
SLACK_WEBHOOK_HOSTS = {"hooks.slack.com", "hooks.slack-gov.com"}
MAX_RESPONSE_BYTES = 20 * 1024 * 1024  # 20 MB safety cap for API responses


def load_env_var(repo_root: Path, key: str, default: str = "") -> str:
    """Load an environment variable from process env or local .env file."""
    val = os.environ.get(key, "").strip()
    if val:
        return val
    env_path = repo_root / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    return default


def validate_https_url(url: str) -> str:
    """Ensure an outbound URL uses HTTPS and has a valid network location."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Refusing non-HTTPS or malformed URL: {parsed.scheme}://{parsed.netloc}")
    return url


def validate_slack_webhook_url(url: str) -> str:
    """Validate that a Slack webhook URL targets an official Slack webhook host over HTTPS."""
    parsed = urlparse(url.strip())
    if (
        parsed.scheme != "https"
        or parsed.hostname not in SLACK_WEBHOOK_HOSTS
        or not parsed.path.startswith("/services/")
    ):
        raise ValueError(
            "Invalid SLACK_WEBHOOK_URL: must be an https://hooks.slack.com/services/... URL."
        )
    return url.strip()


def sanitize_slack_text(text: str) -> str:
    """Neutralize Slack mass-mention tokens in external/untrusted text."""
    return re.sub(
        r"<!(channel|here|everyone|subteam\^[^>]+)>",
        lambda m: f"<\u200b!{m.group(1)}>",
        text or "",
    )


def http_json_request(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    max_retries: int = 3,
    backoff_base: float = 1.5,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> tuple[int, Any]:
    """Execute an HTTPS request with retries/exponential backoff and return (status, parsed_or_text)."""
    validate_https_url(url)
    req_headers = {"User-Agent": "uhero-dod-intel/0.3"}
    if headers:
        req_headers.update(headers)

    data_bytes: bytes | None = None
    if payload is not None:
        data_bytes = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = Request(url, data=data_bytes, headers=req_headers, method=method)

    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            with urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
                raw_bytes = resp.read(max_bytes + 1)
                if len(raw_bytes) > max_bytes:
                    raise ValueError(f"Response from {url} exceeded {max_bytes} byte limit")
                raw = raw_bytes.decode("utf-8", errors="replace")
                try:
                    return resp.status, json.loads(raw)
                except json.JSONDecodeError:
                    return resp.status, raw
        except HTTPError as exc:
            last_exc = exc
            if exc.code in RETRYABLE_STATUS_CODES and attempt < max_retries:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    delay = float(retry_after) if retry_after else backoff_base * (2 ** attempt)
                except ValueError:
                    delay = backoff_base * (2 ** attempt)
                time.sleep(min(delay, 30.0))
                continue
            raise
        except (URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(min(backoff_base * (2 ** attempt), 30.0))
                continue
            raise

    if last_exc:
        raise last_exc
    raise RuntimeError("Unexpected retry loop exit")


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Atomically write text to `path` using a same-directory temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(content)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    """Atomically write rows to CSV at `path` using a same-directory temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                writer.writerow({col: r.get(col, "") for col in fieldnames})
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def load_csv_rows(csv_path: Path) -> list[dict[str, str]]:
    """Load an existing CSV into a list of row dicts."""
    if not csv_path.exists():
        return []
    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_csv_dict(csv_path: Path, key_field: str) -> dict[str, dict[str, str]]:
    """Load an existing CSV into a dict keyed by `key_field`."""
    records: dict[str, dict[str, str]] = {}
    for row in load_csv_rows(csv_path):
        key = (row.get(key_field) or "").strip()
        if key:
            records[key] = row
    return records


def award_dedup_key(row: dict[str, Any]) -> str:
    """Return unique award key using USAspending internal ID when available, else award_id."""
    url = str(row.get("usaspending_url") or "").strip()
    if "/award/" in url:
        gid = url.rsplit("/award/", 1)[-1].strip()
        if gid:
            return gid
    return str(row.get("award_id") or "").strip()


NON_HI_AOR_MARKERS = (
    "kwajalein", "marshall islands", "republic of the marshall",
    "andersen afb", "andersen", "guam", "apra harbor", "tinian", "saipan",
    "mariana islands", "palau", "wake island", "diego garcia",
    "salt lake city", "okinawa", "kadena", "misawa", "yokota", "yokosuka",
    "sasebo", "iwakuni", "japan", "kunsan", "kuns", "osan", "korea",
    "conus", "australia", "raaf base", "philippines", "singapore",
)
HI_SITE_MARKERS = (
    "hawaii", "oahu", "oʻahu", "honolulu", "jbphh", "pearl harbor",
    "hickam", "schofield", "kaneohe", "mcbh", "pohakuloa", "tripler",
    "barking sands", "pmrf", "wheeler", "fort shafter", "maui",
    "kauai", "hilo", "kona",
)


def is_pacific_aor_non_hi(text: str) -> bool:
    """Detect awards/notices administered from HI whose text specifies work outside Hawaiʻi."""
    lowered = (text or "").lower()
    if not lowered:
        return False
    if not any(m in lowered for m in NON_HI_AOR_MARKERS):
        return False
    return not any(h in lowered for h in HI_SITE_MARKERS)
