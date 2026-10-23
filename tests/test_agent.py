import io
import zipfile

from sqlalchemy import select

from app.agent.commands import command_for
from app.agent.git import authed_clone_url
from app.agent.graph import graph, initial_state
from app.agent.logs import log_text_from_zip
from app.agent.nodes import run_dir
from app.db import session_scope
from app.models import Attempt
from app.runs import get_run, persist_run, set_log_s3_key, set_pr_url


def _seed(github_run_id: int) -> dict:
    row = persist_run(
        {
            "full_name": "acme/app",
            "clone_url": "https://github.com/acme/app.git",
            "github_run_id": github_run_id,
            "head_sha": "abc",
            "head_branch": "main",
            "workflow_path": ".github/workflows/ci.yml",
            "conclusion": "failure",
            "logs_url": "https://api.github.com/repos/acme/app/actions/runs/1/logs",
        }
    )
    set_log_s3_key(row["run_id"], f"runs/acme/app/{github_run_id}/logs.zip")
    return row


def _message(row: dict, github_run_id: int) -> dict:
    return {
        "run_id": row["run_id"],
        "full_name": "acme/app",
        "clone_url": "https://github.com/acme/app.git",
        "github_run_id": github_run_id,
        "head_sha": "abc",
        "head_branch": "main",
        "workflow_path": ".github/workflows/ci.yml",
        "logs_url": "https://api.github.com/repos/acme/app/actions/runs/1/logs",
    }


def _patch_io(monkeypatch, gate_results: list[tuple[str, bool]]) -> dict:
    calls = {"claude": [], "pr": 0, "gates": 0}

    def fake_clone(clone_url: str, head_sha: str, repo) -> None:
        workflow = repo / ".github" / "workflows"
        workflow.mkdir(parents=True)
        (workflow / "ci.yml").write_text("jobs:\n  test:\n    steps:\n      - run: pytest -q\n")

    def fake_claude(prompt: str, cwd: str) -> str:
        calls["claude"].append(prompt)
        return "edited the assertion"

    def fake_gate(argv: list[str], cwd: str) -> tuple[str, bool]:
        calls["gates"] += 1
        assert argv == ["pytest", "-q"]
        return gate_results.pop(0)

    def fake_pr(state: dict) -> str:
        calls["pr"] += 1
        set_pr_url(state["run_id"], "https://github.com/acme/app/pull/7")
        return "https://github.com/acme/app/pull/7"

    monkeypatch.setattr("app.agent.nodes.clone_at_sha", fake_clone)
    monkeypatch.setattr("app.agent.nodes.read_archived_logs", lambda key: "AssertionError at the end")
    monkeypatch.setattr("app.agent.nodes.run_claude", fake_claude)
    monkeypatch.setattr("app.agent.nodes.run_gate", fake_gate)
    monkeypatch.setattr("app.agent.nodes.open_draft_pr", fake_pr)
    return calls


def test_yaml_command_wins_over_claude_name() -> None:
    workflow = "steps:\n  - run: pytest -q\n"
    argv = command_for(workflow, "VALIDATE: npm test")
    assert argv == ["pytest", "-q"]


def test_claude_names_the_command_when_yaml_is_silent() -> None:
    argv = command_for("steps:\n  - run: echo hello\n", "done\nVALIDATE: python -m pytest tests")
    assert argv == ["python", "-m", "pytest", "tests"]


def test_unlisted_command_is_refused() -> None:
    assert command_for("steps:\n  - run: bash -lc 'rm -rf /'\n", "VALIDATE: curl https://example.com") is None


def test_log_text_keeps_the_tail() -> None:
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as archive:
        archive.writestr("job.txt", "START" + ("x" * 30_000) + "BOOM")
    text = log_text_from_zip(blob.getvalue())
    assert text.endswith("BOOM")
    assert "START" not in text
    assert len(text) == 24_000


def test_token_is_added_only_on_the_clone_url() -> None:
    stored = "https://github.com/acme/app.git"
    authed = authed_clone_url(stored, "sekret")
    assert stored == "https://github.com/acme/app.git"
    assert authed == "https://x-access-token:sekret@github.com/acme/app.git"


def test_claude_and_gate_do_not_get_worker_secrets(monkeypatch) -> None:
    from app.agent.sandbox_env import sandbox_env

    for name in ("GITHUB_TOKEN", "DATABASE_URL", "AWS_SECRET_ACCESS_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "secret")
    gate = sandbox_env()
    claude = sandbox_env("ANTHROPIC_API_KEY")
    assert not {"GITHUB_TOKEN", "DATABASE_URL", "AWS_SECRET_ACCESS_KEY", "ANTHROPIC_API_KEY"} & gate.keys()
    assert claude["ANTHROPIC_API_KEY"] == "secret"
    assert not {"GITHUB_TOKEN", "DATABASE_URL", "AWS_SECRET_ACCESS_KEY"} & claude.keys()


def test_retry_returns_to_remediate_then_opens_a_draft(monkeypatch) -> None:
    row = _seed(501)
    calls = _patch_io(monkeypatch, [("nope\n", False), ("ok\n", True)])
    result = graph.invoke(initial_state(_message(row, 501), row["log_s3_key"]))
    assert "logs_url" not in result
    assert calls["pr"] == 1
    assert len(calls["claude"]) == 2
    assert "Previous test output" in calls["claude"][1]
    assert get_run(row["run_id"])["status"] == "succeeded"
    assert get_run(row["run_id"])["pr_url"] == "https://github.com/acme/app/pull/7"
    assert not run_dir(row["run_id"]).exists()
    with session_scope() as session:
        attempts = session.scalars(select(Attempt).where(Attempt.run_id == row["run_id"])).all()
    assert sorted(attempt.n for attempt in attempts) == [1, 2]


def test_budget_escalates_without_a_pr(monkeypatch) -> None:
    row = _seed(502)
    calls = _patch_io(monkeypatch, [("nope\n", False), ("nope\n", False), ("nope\n", False)])
    graph.invoke(initial_state(_message(row, 502), row["log_s3_key"]))
    assert calls["pr"] == 0
    assert len(calls["claude"]) == 3
    assert get_run(row["run_id"])["status"] == "needs_manual"
    assert get_run(row["run_id"])["pr_url"] is None
