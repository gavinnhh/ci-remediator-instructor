"""Environment for processes that run inside the cloned repo.

Claude edits with skipped permissions, and the gate runs the repo's own
test code. Neither gets GITHUB_TOKEN, DATABASE_URL, or AWS credentials.
"""

import os

PASSTHROUGH = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TERM")


def sandbox_env(*extra: str) -> dict[str, str]:
    names = PASSTHROUGH + extra
    return {name: os.environ[name] for name in names if name in os.environ}
