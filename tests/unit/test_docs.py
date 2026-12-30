"""Docs and code must not point at decisions that do not exist, or at hosts we do not use."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
RECORDS = ROOT / "decisions-tradeoffs"
PAGES = [
    *ROOT.glob("*.md"),
    *(ROOT / "docs").glob("*.md"),
    *(ROOT / "evals").glob("*.md"),
    *RECORDS.glob("*.md"),
]
REPO = "https://github.com/parshvi1508/Dexora/blob/master/"


def test_code_and_docs_refer_to_records_that_exist() -> None:
    known = {p.name[:7] for p in RECORDS.glob("ADR-*.md")}
    files = [*PAGES, *(ROOT / "dexora").rglob("*.py")]
    for path in files:
        missing = set(re.findall(r"ADR-\d{3}", path.read_text("utf-8"))) - known
        assert not missing, (path.name, missing)


def test_the_index_lists_every_record() -> None:
    index = (RECORDS / "README.md").read_text("utf-8")
    for path in RECORDS.glob("ADR-*.md"):
        assert f"({path.name})" in index, path.name


def test_records_about_other_hosts_say_what_replaced_them() -> None:
    for path in RECORDS.glob("ADR-*.md"):
        text = path.read_text("utf-8")
        if re.search(r"supabase|railway|hugging face spaces", text, re.IGNORECASE):
            assert "ADR-070" in text, path.name


def _anchors(path: Path) -> set[str]:
    """The names that GitHub gives to the headings of a page."""
    heads = re.findall(r"^#+ (.+)$", path.read_text("utf-8"), re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-") for h in heads}


def test_links_between_pages_work() -> None:
    for page in PAGES:
        for link in re.findall(r"\]\(([^)\s]+)\)", page.read_text("utf-8")):
            base = page.parent
            if link.startswith(REPO):
                link, base = link.removeprefix(REPO), ROOT
            if re.match(r"\w+:", link):
                continue
            name, _, anchor = link.partition("#")
            target = (base / name).resolve() if name else page
            assert target.exists(), (page.name, link)
            assert not anchor or anchor in _anchors(target), (page.name, link)


def test_texts_have_no_em_dash() -> None:
    texts = [p for p in (ROOT / "frontend").rglob("*") if p.suffix in (".html", ".js")]
    for path in [*PAGES, *texts]:
        assert "\u2014" not in path.read_text("utf-8"), path.name
