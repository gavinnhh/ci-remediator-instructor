"""Clone and commit inside the sandbox. The token exists only in this process."""

import os
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from app.agent.github import github_token


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    # Do not stop on a credential prompt. A missing token should fail the git call.
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=_git_env(),
    )
    if completed.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {_redact(completed.stderr.strip())}")
    return completed


def _redact(text: str) -> str:
    # stderr can contain the tokenized remote.
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    return text.replace(token, "***") if token else text


def authed_clone_url(clone_url: str, token: str) -> str:
    parts = urlsplit(clone_url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("clone_url must be https")
    return urlunsplit(("https", f"x-access-token:{token}@{parts.hostname}", parts.path, "", ""))


def clone_at_sha(clone_url: str, head_sha: str, repo: Path) -> None:
    """Clone the stored URL and check out head_sha. The token is not returned."""
    repo.parent.mkdir(parents=True, exist_ok=True)
    authed = authed_clone_url(clone_url, github_token())
    git(repo.parent, "clone", "--quiet", authed, str(repo))
    # Claude reads this checkout. Do not leave the token in .git/config.
    git(repo, "remote", "set-url", "origin", clone_url)
    git(repo, "fetch", "--quiet", authed, head_sha)
    git(repo, "checkout", "--quiet", head_sha)


def push_branch(repo: Path, clone_url: str, branch: str) -> None:
    authed = authed_clone_url(clone_url, github_token())
    git(repo, "push", "--quiet", authed, f"HEAD:refs/heads/{branch}")
