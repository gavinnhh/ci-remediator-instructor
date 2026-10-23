from sqlalchemy import BigInteger, Boolean, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

STATUSES = ("queued", "processing", "succeeded", "failed", "needs_manual")


class Base(DeclarativeBase):
    pass


class Run(Base):
    """One failed CI. full_name is on this row; there is no separate repos table."""

    __tablename__ = "runs"
    # Redelivery of the same Actions run has a new delivery id and the same workflow_run.id.
    __table_args__ = (UniqueConstraint("full_name", "github_run_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # this is the SQS run_id
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    github_run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    head_sha: Mapped[str | None] = mapped_column(String(64))
    head_branch: Mapped[str | None] = mapped_column(String(255))
    clone_url: Mapped[str | None] = mapped_column(Text)
    html_url: Mapped[str | None] = mapped_column(Text)
    workflow_path: Mapped[str | None] = mapped_column(Text)
    conclusion: Mapped[str | None] = mapped_column(String(32))
    logs_url: Mapped[str | None] = mapped_column(Text)  # copied only; the API never GETs it
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    log_s3_key: Mapped[str | None] = mapped_column(Text)  # null until the worker uploads the zip
    pr_url: Mapped[str | None] = mapped_column(Text)
    sqs_message_id: Mapped[str | None] = mapped_column(String(128))  # set after SendMessage succeeds


class Attempt(Base):
    """One validate loop. A retry replaces n; it does not insert another row for that n."""

    __tablename__ = "attempts"
    __table_args__ = (UniqueConstraint("run_id", "n"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), nullable=False)
    n: Mapped[int] = mapped_column(nullable=False)
    test_output: Mapped[str | None] = mapped_column(Text)
    passed: Mapped[bool | None] = mapped_column(Boolean)
