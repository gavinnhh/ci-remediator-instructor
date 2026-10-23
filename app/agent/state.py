"""In-memory state for one graph.invoke. No checkpointer.

SQS visibility restarts the whole job. The attempts table is the audit.
"""

from typing import TypedDict

# Three validate loops, then needs_manual. The limit is explicit so decide can stop.
MAX_ATTEMPTS = 3

# Claude sees the end of the log, where the failure is.
LOG_TAIL = 24_000


class AgentState(TypedDict, total=False):
    run_id: str
    full_name: str
    clone_url: str
    github_run_id: int
    head_sha: str
    head_branch: str | None
    workflow_path: str | None
    log_s3_key: str
    sandbox_path: str
    log_text: str
    n: int
    diagnosis: str
    test_output: str
    passed: bool
    route: str
