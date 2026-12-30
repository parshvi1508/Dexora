"""Docs and code must not point at decisions that do not exist, or at hosts we do not use."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
RECORDS = ROOT / "decisions-tradeoffs"


def test_code_and_docs_refer_to_records_that_exist() -> None:
    known = {p.name[:7] for p in RECORDS.glob("ADR-*.md")}
    files = [*ROOT.glob("*.md"), *RECORDS.glob("ADR-*.md"), *(ROOT / "dexora").rglob("*.py")]
    files += [*(ROOT / "SPECS").glob("2[4-9]_*.md")]
    for path in files:
        missing = set(re.findall(r"ADR-\d{3}", path.read_text("utf-8"))) - known
        assert not missing, (path.name, missing)


def test_the_index_lists_every_record() -> None:
    index = (RECORDS / "README.md").read_text("utf-8")
    for path in RECORDS.glob("ADR-*.md"):
        assert f"({path.name})" in index, path.name


def test_records_about_other_hosts_say_what_replaced_them() -> None:
    for path in [*RECORDS.glob("ADR-*.md"), *(ROOT / "SPECS").glob("*.md")]:
        text = path.read_text("utf-8")
        if re.search(r"supabase|railway|hugging face spaces", text, re.IGNORECASE):
            assert "ADR-070" in text, path.name
