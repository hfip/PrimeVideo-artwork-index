from pathlib import Path


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "update-index.yml"
HEALTH_GATE = "steps.health.outcome == 'success'"


def _workflow_steps(text: str) -> dict[str, dict[str, str]]:
    steps: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        if raw.startswith("      - name: "):
            name = raw.split(":", 1)[1].strip()
            current = {}
            steps[name] = current
            continue
        if current is None:
            continue
        if raw.startswith("      - "):
            current = None
            continue
        stripped = raw.strip()
        if stripped.startswith("id: "):
            current["id"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("if: "):
            current["if"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("continue-on-error:"):
            current["continue-on-error"] = stripped.split(":", 1)[1].strip()
    return steps


def test_commit_and_release_require_successful_health_outcome():
    steps = _workflow_steps(WORKFLOW.read_text(encoding="utf-8"))
    health = steps["Check index health"]
    commit = steps["Commit meaningful catalog changes"]
    publish = steps["Publish SQLite and title release assets"]
    report = steps["Report index health"]
    text = WORKFLOW.read_text(encoding="utf-8")

    assert health["id"] == "health"
    assert health["continue-on-error"] == "true"
    assert HEALTH_GATE in commit["if"]
    assert HEALTH_GATE in publish["if"]
    assert "steps.publish.outcome == 'success'" in publish["if"]
    assert text.index("Commit meaningful catalog changes") < text.index("Publish SQLite and title release assets")
    assert "restore-titles" in text
    assert "verify-release" in text
    assert "git rm -r --cached --ignore-unmatch data/titles" in text
    assert "git rm --cached --ignore-unmatch data/catalog.json" in text
    assert "data/release/catalog.json.gz" in text
    assert "data/release/state-bulk.json.gz" in text
    assert "Closed health issue" in text
    assert "group: update-index" in text
    assert "cancel-in-progress: false" in text
    assert "steps.health.conclusion" not in commit["if"]
    assert "steps.health.conclusion" not in publish["if"]
    assert "steps.health.outcome" in WORKFLOW.read_text(encoding="utf-8")
    assert report["if"] == "${{ always() }}"
    assert "gh workflow run deploy-pages.yml --ref main" in text
    assert text.index("Publish SQLite and title release assets") < text.index("Redeploy dashboard")
