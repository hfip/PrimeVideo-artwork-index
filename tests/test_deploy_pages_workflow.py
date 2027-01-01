from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "deploy-pages.yml"


def test_deploy_pages_rebuilds_dashboard_data_and_can_run_without_a_crawl():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "workflow_dispatch" in text
    assert "branches: [main]" in text
    assert "--mode restore-titles" in text
    assert "--mode build-pages" in text
    assert "actions/upload-pages-artifact@v4" in text
    assert "actions/deploy-pages@v4" in text
    assert "pages: write" in text
    assert "id-token: write" in text
    assert text.index("--mode build-pages") < text.index("actions/upload-pages-artifact@v4")
