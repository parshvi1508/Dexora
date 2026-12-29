"""R2 blob store for offloaded span payloads.

Cloudflare R2 speaks S3. We use httpx + SigV4 to avoid pulling boto3 (~70 MB).
zstd compression (level 3) ~4x for LLM text at ~1 ms per 8 KB.

See SPECS/18_TIERED_STORAGE.md, ADR-042, ADR-043.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import logging
from dataclasses import dataclass
from urllib.parse import quote

import httpx
import orjson

try:
    import zstandard as zstd  # type: ignore

    _zstd_available = True
except ImportError:
    _zstd_available = False

log = logging.getLogger(__name__)

INLINE_THRESHOLD_BYTES = 8192
ZSTD_LEVEL = 3
HTTP_TIMEOUT = 10.0


@dataclass(slots=True)
class R2Config:
    account_id: str
    access_key_id: str
    secret_access_key: str
    bucket: str
    region: str = "auto"

    @property
    def endpoint(self) -> str:
        return f"https://{self.account_id}.r2.cloudflarestorage.com"

    @property
    def enabled(self) -> bool:
        return bool(
            self.account_id and self.access_key_id and self.secret_access_key and self.bucket
        )


def _sign_v4(
    cfg: R2Config, method: str, key: str, body: bytes, content_type: str
) -> dict[str, str]:
    """Minimal SigV4 for R2. Returns headers for a single-shot request."""
    host = f"{cfg.account_id}.r2.cloudflarestorage.com"
    service = "s3"
    region = cfg.region
    now = _dt.datetime.now(_dt.UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    canonical_uri = f"/{cfg.bucket}/{quote(key, safe='/')}"
    payload_hash = hashlib.sha256(body).hexdigest()

    headers_lower = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if method == "PUT":
        headers_lower["content-type"] = content_type
    signed_headers = ";".join(sorted(headers_lower.keys()))
    canonical_headers = "".join(f"{k}:{headers_lower[k]}\n" for k in sorted(headers_lower.keys()))
    canonical_request = "\n".join(
        [
            method,
            canonical_uri,
            "",
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )

    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        ]
    )

    def _hmac(key_: bytes, msg: str) -> bytes:
        return hmac.new(key_, msg.encode(), hashlib.sha256).digest()

    k_date = _hmac(("AWS4" + cfg.secret_access_key).encode(), date_stamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, service)
    k_signing = _hmac(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()

    auth = (
        f"AWS4-HMAC-SHA256 Credential={cfg.access_key_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    out = {
        "Authorization": auth,
        "X-Amz-Date": amz_date,
        "X-Amz-Content-Sha256": payload_hash,
    }
    if method == "PUT":
        out["Content-Type"] = content_type
    return out


def _compress(data: bytes) -> tuple[bytes, str]:
    if _zstd_available:
        return zstd.ZstdCompressor(level=ZSTD_LEVEL).compress(data), "application/zstd"
    return data, "application/json"


def _decompress(data: bytes, content_type: str) -> bytes:
    if content_type == "application/zstd" and _zstd_available:
        return zstd.ZstdDecompressor().decompress(data)
    return data


class BlobStore:
    """Thin R2 client; no retries (caller handles via _with_retry)."""

    def __init__(self, cfg: R2Config) -> None:
        self.cfg = cfg
        self._client: httpx.AsyncClient | None = None

    @property
    def available(self) -> bool:
        return self.cfg.enabled

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=HTTP_TIMEOUT)
        return self._client

    @staticmethod
    def key_for_span(span_id: str, started_at: _dt.datetime) -> str:
        y, m = started_at.year, started_at.month
        return f"spans/{y:04d}/{m:02d}/{span_id}.json.zst"

    async def put_payload(self, key: str, payload: dict) -> int:
        """Serialize, compress, upload. Returns uncompressed size."""
        raw = orjson.dumps(payload)
        body, ctype = _compress(raw)
        url = f"{self.cfg.endpoint}/{self.cfg.bucket}/{quote(key, safe='/')}"
        headers = _sign_v4(self.cfg, "PUT", key, body, ctype)
        r = await self._http().put(url, content=body, headers=headers)
        r.raise_for_status()
        return len(raw)

    async def get_payload(self, key: str) -> dict:
        url = f"{self.cfg.endpoint}/{self.cfg.bucket}/{quote(key, safe='/')}"
        headers = _sign_v4(self.cfg, "GET", key, b"", "")
        r = await self._http().get(url, headers=headers)
        r.raise_for_status()
        ctype = r.headers.get("content-type", "application/octet-stream")
        raw = _decompress(r.content, ctype)
        return orjson.loads(raw)

    async def delete_payload(self, key: str) -> None:
        """Delete an object. Deleting a missing object succeeds."""
        url = f"{self.cfg.endpoint}/{self.cfg.bucket}/{quote(key, safe='/')}"
        headers = _sign_v4(self.cfg, "DELETE", key, b"", "")
        r = await self._http().delete(url, headers=headers)
        if r.status_code != 404:
            r.raise_for_status()

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def should_offload(input_data: dict | None, output_data: dict | None) -> tuple[bool, int]:
    """Decide inline vs R2 based on combined serialized size."""
    size = 0
    if input_data is not None:
        size += len(orjson.dumps(input_data))
    if output_data is not None:
        size += len(orjson.dumps(output_data))
    return size > INLINE_THRESHOLD_BYTES, size
