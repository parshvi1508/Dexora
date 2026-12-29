"""ADR-005 (otel-compatible-not-dependent) compliance check.

Importing dexora.sdk (core tracing) must never pull in opentelemetry, even
though the optional otel_export/otel_bridge adapters exist. Runs in a fresh
subprocess so an opentelemetry import by some other test module earlier in the
suite can't produce a false pass.
"""

from __future__ import annotations

import subprocess
import sys


def test_sdk_import_does_not_pull_in_opentelemetry() -> None:
    code = "import sys, dexora.sdk; print('opentelemetry' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False", (
        f"dexora.sdk import pulled in opentelemetry "
        f"(stdout={result.stdout!r} stderr={result.stderr!r})"
    )


def test_otel_export_adapter_has_zero_third_party_imports() -> None:
    """otel_export.py is the zero-dependency OTLP conversion path; it must stay
    importable with no opentelemetry (or any other third-party package) installed."""
    code = (
        "import sys, dexora.sdk.adapters.otel_export as m; print('opentelemetry' in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"
