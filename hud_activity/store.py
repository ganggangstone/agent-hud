"""Local, bounded SQLite implementation of the activity store."""
from contextlib import contextmanager
from dataclasses import astuple
from pathlib import Path
import sqlite3
import time

from .model import Event, Stage, replay_key

RETENTION_SECONDS = 24 * 60 * 60
MAX_EVENTS = 2000  # events only; stage declarations are kept for the whole retention period


def _create_stages(db):
    # Databases created before stage declarations existed lack this table.
    db.execute("""CREATE TABLE IF NOT EXISTS stages(
        provider TEXT, project TEXT, session TEXT, child TEXT, stage TEXT, task TEXT, at REAL, call TEXT,
        UNIQUE(provider, project, session, child, stage, task, at, call))""")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS stage_calls ON stages(provider, project, session, call) "
               "WHERE call != ''")


class Store:
    def __init__(self, home):
        self.directory = Path(home).absolute() / "activity"
        self.path = self.directory / "events.sqlite3"

    @contextmanager
    def connect(self, *, create=False):
        if create:
            self.directory.mkdir(mode=0o700, exist_ok=True)
        db = sqlite3.connect(self.path.as_uri() + ("?mode=rwc" if create else "?mode=rw"),
                             uri=True, timeout=0.06)
        try:
            with db:
                yield db
        finally:
            db.close()

    def set_enabled(self, project, provider, enabled):
        with self.connect(create=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS enabled(project TEXT, provider TEXT, PRIMARY KEY(project, provider))")
            db.execute("""CREATE TABLE IF NOT EXISTS events(
                provider TEXT, project TEXT, session TEXT, kind TEXT, at REAL,
                turn TEXT, child TEXT, subject TEXT,
                UNIQUE(provider, project, session, kind, at, turn, child, subject))""")
            db.execute("CREATE INDEX IF NOT EXISTS session_events ON events(provider, project, session)")
            _create_stages(db)
            if enabled:
                db.execute("INSERT OR IGNORE INTO enabled VALUES (?, ?)", (project, provider))
            else:
                db.execute("DELETE FROM enabled WHERE project=? AND provider=?", (project, provider))
                db.execute("DELETE FROM events WHERE project=? AND provider=?", (project, provider))
                db.execute("DELETE FROM stages WHERE project=? AND provider=?", (project, provider))

    def append(self, events):
        if not self.path.is_file():
            return
        with self.connect() as db:
            # Serialize replay detection and insert across concurrently running hooks.
            db.execute("BEGIN IMMEDIATE")
            _create_stages(db)
            for event in events:
                if isinstance(event, Stage):
                    db.execute("""INSERT OR IGNORE INTO stages SELECT ?, ?, ?, ?, ?, ?, ?, ?
                                  WHERE EXISTS(SELECT 1 FROM enabled WHERE project=? AND provider=?)""",
                               (*astuple(event), event.project, event.provider))
                    continue
                stable = replay_key(event)
                if stable:
                    candidates = db.execute("SELECT * FROM events WHERE provider=? AND project=? "
                                            "AND session=? AND kind=?", stable[:4])
                    if any(replay_key(Event(*row)) == stable for row in candidates):
                        continue
                db.execute(
                    """INSERT OR IGNORE INTO events
                       SELECT ?, ?, ?, ?, ?, ?, ?, ?
                       WHERE EXISTS(SELECT 1 FROM enabled WHERE project=? AND provider=?)""",
                    (*astuple(event), event.project, event.provider),
                )
            self.prune(db, time.time())

    @staticmethod
    def prune(db, now):
        db.execute("DELETE FROM events WHERE at < ?", (now - RETENTION_SECONDS,))
        db.execute("DELETE FROM stages WHERE at < ?", (now - RETENTION_SECONDS,))
        db.execute("""DELETE FROM events WHERE rowid IN
                      (SELECT rowid FROM events ORDER BY at DESC, rowid DESC LIMIT -1 OFFSET ?)""",
                   (MAX_EVENTS,))

    def read(self, project, now):
        if not self.path.is_file():
            return [], [], []
        with self.connect() as db:
            enabled = [row[0] for row in db.execute("SELECT provider FROM enabled WHERE project=?", (project,))]
            rows = list(db.execute("""SELECT events.* FROM events JOIN enabled USING(project, provider)
                                     WHERE project=? AND at>=? ORDER BY events.at, events.rowid""",
                                   (project, now - RETENTION_SECONDS)))
            stages = []
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stages'").fetchone():
                stages = [Stage(*row) for row in db.execute(
                    """SELECT stages.* FROM stages JOIN enabled USING(project, provider)
                       WHERE project=? AND at>=? ORDER BY stages.at, stages.rowid""",
                    (project, now - RETENTION_SECONDS))]
        return enabled, [Event(*row) for row in rows], stages
