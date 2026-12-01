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
    frontmatter = skill.split("---", 2)[1].strip().splitlines()
    assert frontmatter == [
        "name: trustmerge-company-update",
        "description: Use when the user gives information about a company (pasted web text or notes) "
        "and wants it checked against TrustMerge's sources and then saved to a CRM. Extracts values "
        "with evidence, gets the user's confirmation, runs a TrustMerge update, shows the fused record "
        "with confidence and conflicts, and only then writes to the CRM with the CRM's own tools.",
    ]
    assert all(tool in skill for tool in ("extract_company", "update_company", "get_update"))
    assert "plain `number`" in skill
