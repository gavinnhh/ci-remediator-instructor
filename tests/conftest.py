import os

os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from app.db import init_db, reset_engine

reset_engine()
init_db()
