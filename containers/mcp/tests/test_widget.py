from pathlib import Path


def test_widget_uses_safe_dom_and_skill_contract():
    root = Path(__file__).resolve().parents[1]
    html = (root / "src/trustmerge_mcp/widget/company_card.html").read_text()
    for forbidden in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
    ):
        assert forbidden not in html
    assert "callServerTool" in html and "card_polls" in html and "isError" in html
    skill = (root / "skill/trustmerge-company-update/SKILL.md").read_text()
    assert "name: trustmerge-company-update" in skill
    assert all(tool in skill for tool in ("extract_company", "update_company", "get_update"))
    assert "plain `number`" in skill
