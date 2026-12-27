"""The website's own files: every picture and icon that the page asks for must exist."""

import re

from app.main import WEB
from tests.dataset import DISHES

HTML = (WEB / "index.html").read_text(encoding="utf-8")
CODE = (WEB / "static" / "app.js").read_text(encoding="utf-8")


def symbols(name: str) -> set[str]:
    text = (WEB / "static" / f"{name}.svg").read_text(encoding="utf-8")
    return set(re.findall(r'<symbol id="([^"]+)"', text))


def test_every_dish_has_a_picture():
    names = {re.sub(r" \(.*\)$", "", d["name"]).lower().replace(" ", "-") for d in DISHES}
    assert names == symbols("food")


def test_every_icon_exists():
    steps = re.search(r"const STEP_ICONS = \{(.*?)\};", CODE, re.DOTALL)[1]
    used = set(re.findall(r"icons\.svg#(\w+)", HTML + CODE))
    used |= set(re.findall(r'\bicon\("(\w+)"\)', CODE)) | set(re.findall(r': "(\w+)"', steps))
    assert used <= symbols("icons")


def test_every_id_the_code_uses_is_on_the_page():
    ids = re.findall(r'\bid="([^"]+)"', HTML)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'\$\("([\w-]+)"\)', CODE)) <= set(ids)
    assert not {"start", "restaurants", "review", "genie-page"} & set(ids), "the browser would jump"
