"""The database file, shared by the service (app.py) and the command line (admin.py)."""
import os
import sqlite3
from contextlib import contextmanager

PATH = os.getenv("SCORES_DB", "/app/data/scores.db")


@contextmanager
def connect():
    """One transaction: saved if all went well, undone if not."""
    db = sqlite3.connect(PATH, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def setup():
    with connect() as db:
        # one row per run started; the last five stay empty if the player left before the end
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE, player TEXT NOT NULL,
            name TEXT NOT NULL, map INTEGER NOT NULL, started REAL NOT NULL,
            ended REAL, xp INTEGER, seconds INTEGER, kills INTEGER, level INTEGER)""")
        # seasons: a big change to the game's rules starts a new board, and the old scores are kept
        if "season" not in [c["name"] for c in db.execute("PRAGMA table_info(runs)")]:
            db.execute("ALTER TABLE runs ADD COLUMN season INTEGER NOT NULL DEFAULT 1")
        # one row per finished co-op game
        db.execute("""CREATE TABLE IF NOT EXISTS coop (
            id INTEGER PRIMARY KEY, map INTEGER NOT NULL, season INTEGER NOT NULL, ended REAL NOT NULL,
            name1 TEXT NOT NULL, name2 TEXT NOT NULL, player1 TEXT NOT NULL, player2 TEXT NOT NULL,
            xp INTEGER NOT NULL, seconds INTEGER NOT NULL, kills INTEGER NOT NULL,
            level INTEGER NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS runs_by_score ON runs (map, xp)")
