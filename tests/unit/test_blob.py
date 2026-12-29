"""Blob store: offload decision, compression round-trip, SigV4 header shape."""

from __future__ import annotations

import datetime as dt

import pytest

from dexora.server.core.blob import (
    INLINE_THRESHOLD_BYTES,
    BlobStore,
    R2Config,
    _compress,
    _decompress,
    _sign_v4,
    should_offload,
)


def test_small_payload_stays_inline():
    offload, size = should_offload({"q": "hi"}, {"a": "hello"})
    assert offload is False
    assert size < INLINE_THRESHOLD_BYTES


def test_large_payload_offloads():
    big = {"text": "x" * (INLINE_THRESHOLD_BYTES + 100)}
    offload, size = should_offload(big, None)
    assert offload is True
    assert size > INLINE_THRESHOLD_BYTES


def test_none_payload_is_zero():
    offload, size = should_offload(None, None)
    assert offload is False
    assert size == 0


def test_compress_decompress_round_trip():
    raw = b"hello world " * 200
    body, ctype = _compress(raw)
    assert _decompress(body, ctype) == raw


def test_sigv4_header_shape():
    cfg = R2Config(
        account_id="acct",
        access_key_id="AKIA",
        secret_access_key="secret",
        bucket="dexora-blobs",
        region="auto",
    )
    headers = _sign_v4(cfg, "PUT", "spans/2026/12/abc.json.zst", b"body", "application/zstd")
    assert "Authorization" in headers
    assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIA/")
    assert "SignedHeaders=" in headers["Authorization"]
    assert headers["Content-Type"] == "application/zstd"


def test_key_for_span_shape():
    sid = "11111111-1111-1111-1111-111111111111"
    k = BlobStore.key_for_span(sid, dt.datetime(2026, 12, 25, tzinfo=dt.UTC))
    assert k == f"spans/2026/12/{sid}.json.zst"


def test_blob_store_disabled_when_config_empty():
    bs = BlobStore(R2Config(account_id="", access_key_id="", secret_access_key="", bucket=""))
    assert bs.available is False


def test_blob_store_enabled_when_all_set():
    bs = BlobStore(
        R2Config(
            account_id="a",
            access_key_id="b",
            secret_access_key="c",
            bucket="d",
        )
    )
    assert bs.available is True


@pytest.mark.asyncio
async def test_close_is_idempotent():
    bs = BlobStore(R2Config(account_id="", access_key_id="", secret_access_key="", bucket=""))
    await bs.close()
    await bs.close()
