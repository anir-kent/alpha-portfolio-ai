"""Seam: the architecture document build command (`scripts/architecture_doc.py`), driven from the outside through its
`check`, `regenerate` and `build` modes. Assertions are on the exit status, the reported problems and the document text
or, for `build`, the text of the PDF. Edits are made on `tmp_path` copies of the document, so the real document is never
touched. To show that a generated region follows the live code, a test changes the code source itself for one test
(monkeypatching the module attribute the region is generated from: a prompt version, an event type, a default); an
edit to the document could not show that."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.architecture_doc import main

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "architecture"
# Mermaid rendering needs Node. CI renders it once, in the frontend job's `check` step, so the backend job sets
# SKIP_MERMAID_TESTS=1 rather than rendering again here.
needs_npx = pytest.mark.skipif(
    shutil.which("npx") is None or os.environ.get("SKIP_MERMAID_TESTS") == "1",
    reason="npx is unavailable or SKIP_MERMAID_TESTS=1, so Mermaid is not rendered here",
)


@pytest.fixture
def doc(tmp_path: Path) -> Path:
    """A copy of the architecture folder in a mirror of the repo, so its relative links still resolve."""
    mirror = tmp_path / "repo"
    (mirror / "docs").mkdir(parents=True)
    for entry in REPO.iterdir():
        if entry.name not in ("docs", ".git"):  # never let a test touch the real repository
            (mirror / entry.name).symlink_to(entry)
    for entry in (REPO / "docs").iterdir():
        if entry.name != "architecture":
            (mirror / "docs" / entry.name).symlink_to(entry)
    shutil.copytree(DOC, mirror / "docs" / "architecture")
    return mirror / "docs" / "architecture"


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = main(list(argv))
    return code, capsys.readouterr().out


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, f"{old!r} not in {path.name}"
    path.write_text(text.replace(old, new, 1))


def test_check_reports_a_generated_region_that_no_longer_matches_the_code(doc, capsys):
    edit(doc / "08-crosscutting-concepts.md", "| `audit:read` |", "| `audit:read:everything` |")

    code, out = run(capsys, "check", "--doc-dir", str(doc), "--no-mermaid")

    assert code == 1
    assert "08-crosscutting-concepts.md" in out
    assert "stale generated region 'rbac-matrix'" in out


def test_check_reports_a_broken_relative_link_with_its_file_and_line(doc, capsys):
    edit(doc / "09-architecture-decisions.md", "../adr/0001-deterministic", "../adr/0099-deterministic")

    code, out = run(capsys, "check", "--doc-dir", str(doc), "--no-mermaid")

    assert code == 1
    assert "09-architecture-decisions.md:7: broken link '../adr/0099-deterministic-engine-owns-numbers.md'" in out


def test_check_reports_a_link_to_a_heading_that_does_not_exist(doc, capsys):
    edit(doc / "13-roadmap.md", "#103-non-goals", "#103-goals-we-dropped")

    code, out = run(capsys, "check", "--doc-dir", str(doc), "--no-mermaid")

    assert code == 1
    assert "broken anchor '10-quality-requirements.md#103-goals-we-dropped'" in out


def test_check_reports_a_missing_section_file_and_a_missing_required_heading(doc, capsys):
    (doc / "11-risks-and-technical-debt.md").unlink()
    edit(doc / "06-runtime-view.md", "## 6.2 Tiered Decisions", "## 6.2 Approvals")

    code, out = run(capsys, "check", "--doc-dir", str(doc), "--no-mermaid")

    assert code == 1
    assert "11-risks-and-technical-debt.md:0: missing section file" in out
    assert "06-runtime-view.md:0: missing required heading '6.2 Tiered Decisions'" in out


def test_check_reports_an_index_that_skips_a_section(doc, capsys):
    edit(doc / "index.md", "7. [6. Runtime View](06-runtime-view.md)\n", "")

    code, out = run(capsys, "check", "--doc-dir", str(doc), "--no-mermaid")

    assert code == 1
    assert "index does not link section '06-runtime-view.md'" in out


@needs_npx
def test_check_reports_a_mermaid_block_that_does_not_render(doc, capsys):
    edit(doc / "03-context-and-scope.md", "  class platform system", "  platform -->|unclosed llm ((")

    code, out = run(capsys, "check", "--doc-dir", str(doc))

    assert code == 1
    assert "03-context-and-scope.md:9: Mermaid block does not render" in out
    assert "unclosed llm ((" in out  # names the offending diagram source, not just a line number


def test_check_reports_a_mistyped_marker_instead_of_silently_ignoring_the_region(doc, capsys):
    edit(
        doc / "08-crosscutting-concepts.md", "<!-- END GENERATED: rbac-matrix -->", "<!-- END GENERATED rbac-matrix -->"
    )

    code, out = run(capsys, "check", "--doc-dir", str(doc), "--no-mermaid")

    assert code == 1
    assert "malformed generated-region marker '<!-- END GENERATED rbac-matrix -->'" in out
    assert "generated region 'rbac-matrix' is not closed" in out


def git(repo: Path, *args: str) -> str:
    command = ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def committed_doc(doc: Path) -> Path:
    """The `doc` copy, committed as the only commit of a fresh repository, so its working tree is clean."""
    # Release metadata belongs to the fixture: publishing a new real export must not change these scenarios.
    index = doc / "index.md"
    text = re.sub(r"^\| Status \|.*$", "| Status | Draft |", index.read_text(), flags=re.MULTILINE)
    before, history = text.split("### Version history", 1)
    _, contents = history.split("## Contents", 1)
    index.write_text(
        before + "### Version history\n\n"
        "| Version | Date | Commit | Status | Change |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 0.0 | 2026-11-07 | (this export) | Draft | Test baseline |\n\n"
        "## Contents" + contents
    )
    repo = doc.parents[1]
    git(repo, "init", "--quiet")
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "-m", "baseline")
    return doc


def test_build_refuses_a_dirty_working_tree_so_the_stamped_sha_matches_the_content(committed_doc, tmp_path, capsys):
    section = committed_doc / "04-solution-strategy.md"
    section.write_text(section.read_text() + "\nAn uncommitted edit.\n")

    code, out = run(capsys, "build", "--doc-dir", str(committed_doc), "--out", str(tmp_path / "out"))

    assert code == 1
    assert "working tree is dirty" in out
    assert "docs/architecture/04-solution-strategy.md" in out
    assert not (tmp_path / "out").exists()


# ---- the architecture rule: the agent chooses, the engine computes and validates ----

OLD_RULE = re.compile(
    r"(computes every Trade Line|never produces one|LLM never produces|owns every number, Trade Line)", re.I
)


def test_no_architecture_section_states_the_old_engine_only_rule():
    stale = [f.name for f in sorted(DOC.glob("*.md")) if OLD_RULE.search(f.read_text())]
    assert stale == []


def test_the_architecture_doc_states_the_new_rule_and_shows_the_rebalancing_agent_graph():
    from scripts.architecture_doc import render_region

    crosscutting = (DOC / "08-crosscutting-concepts.md").read_text()
    assert "The Rebalancing Agent makes the choices; the engine computes every number and validates" in crosscutting
    building = (DOC / "05-building-block-view.md").read_text()
    assert render_region("rebalancing-agent-graph") in building  # regenerate with `scripts.architecture_doc regenerate`
    runtime = (DOC / "06-runtime-view.md").read_text()
    assert "Rebalancing agents" in runtime
