"""Post the saved failure at DATABASE_URL and print the runs row.

The database must already be up. README section "Local Postgres" starts
and removes the container. pytest does not run this file.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import init_db, session_scope
from app.main import app
from app.models import Run

EXAMPLE = ROOT / "examples" / "workflow_run.completed.failure.json"


def main() -> None:
    init_db()
    payload = json.loads(EXAMPLE.read_text())
    client = TestClient(app)
    first = client.post("/webhook", json=payload)
    second = client.post("/webhook", json=payload)
    print("first", first.status_code, first.json())
    print("second", second.status_code, second.json())
    with session_scope() as session:
        rows = session.scalars(select(Run)).all()
        print("row_count", len(rows))
        for row in rows:
            print(
                {
                    "full_name": row.full_name,
                    "github_run_id": row.github_run_id,
                    "clone_url": row.clone_url,
                    "logs_url": row.logs_url,
                    "conclusion": row.conclusion,
                    "status": row.status,
                    "log_s3_key": row.log_s3_key,
                }
            )


if __name__ == "__main__":
    main()
