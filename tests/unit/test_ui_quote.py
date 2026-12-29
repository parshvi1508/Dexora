"""The UI must find every quote the server accepts, or a supported claim says "not found"."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dexora.server.engines.faithfulness import _locate, _normalise

QUOTE_JS = Path(__file__).parents[2] / "frontend" / "js" / "quote.js"

CASES = [  # document, quote, text to highlight (None: the UI must not find it)
    ("Refunds take 14 days of work.", "Refunds take 14 days.", "Refunds take 14 days"),
    ("The  Seller\npays all costs.", "the seller pays all costs", "The  Seller\npays all costs"),
    (
        "It\u2019s a buyer\u2013seller deal.",
        "It's a buyer-seller deal",
        "It\u2019s a buyer\u2013seller deal",
    ),
    (
        "Refunds are paid fast. No shipping costs.",
        "Refunds are paid fast ... No shipping costs",
        "Refunds are paid fast. No shipping costs",
    ),
    ("The fee is 15 euros for members.", "The fee is 1", None),
    ("Members pay 1,500 euros yearly.", "Members pay 1", None),
    ("Refunds take 14 days.", "Refunds take 60 days", None),
]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_ui_agrees_with_server(tmp_path):
    module = tmp_path / "quote.mjs"
    module.write_text(QUOTE_JS.read_text(encoding="utf-8"), encoding="utf-8")
    script = (
        f"import {{ findQuote }} from {json.dumps(module.as_uri())};"
        f"const cases = {json.dumps(CASES)};"
        "console.log(JSON.stringify(cases.map(([d, q]) => {"
        "const r = findQuote(d, q); return r && d.slice(...r); })));"
    )
    done = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, check=True, timeout=30
    )
    shown = json.loads(done.stdout)
    for (document, quote, expected), text in zip(CASES, shown, strict=True):
        assert text == expected, (document, quote)
        accepted = _locate(quote, quote, 0, [_normalise(document)]) is not None
        assert accepted == (expected is not None), (document, quote)
