"""The landing page: every picture it names exists, and the buttons the scripts need are there."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
PAGE = (ROOT / "frontend" / "index.html").read_text("utf-8")
SCRIPTS = [p.read_text("utf-8") for p in (ROOT / "frontend" / "js").glob("*.js")]


def test_every_asset_exists() -> None:
    names = set(re.findall(r"\.\./assets/([\w./-]+)", "".join([PAGE, *SCRIPTS])))
    assert "web/companion.mp4" in names
    for name in names:
        # The Docker image leaves out the large originals, so the page may use only assets/web.
        assert name.startswith("web/"), name
        assert (ROOT / "assets" / name).is_file(), name


def test_every_scroll_link_has_a_target() -> None:
    targets = set(re.findall(r'data-scroll="([\w-]+)"', PAGE))
    assert targets
    for target in targets:
        assert f'id="{target}"' in PAGE, target


def test_the_ids_the_scripts_ask_for_are_on_the_page() -> None:
    app = "".join(
        (ROOT / "frontend" / "js" / f).read_text("utf-8") for f in ("app.js", "landing.js")
    )
    for name in set(re.findall(r"byId\('([\w-]+)'\)", app)):
        assert f'id="{name}"' in PAGE, name


def test_all_files_carry_the_same_version() -> None:
    # Mixed versions would load old CSS with new scripts after a deploy.
    assert len(set(re.findall(r"\?v=(\d+)", PAGE))) == 1
