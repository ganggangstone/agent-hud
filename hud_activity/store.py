"""Local, bounded SQLite implementation of the activity store."""
from contextlib import contextmanager
from dataclasses import astuple
from pathlib import Path
import sqlite3
import time

from .model import OBSERVATIONS, Event, Place, Stage, replay_key

RETENTION_SECONDS = 24 * 60 * 60
MAX_EVENTS = 2000  # events only; subagent start/end, session start/end, read instructions/skills, stage declarations and places are kept for the whole retention period
UNCAPPED_KINDS = ("child_started", "child_finished", "session_started", "session_ended", *OBSERVATIONS)


def _create_stages(db):
    # Databases created before stage declarations and session places existed lack these tables.
    db.execute("""CREATE TABLE IF NOT EXISTS places(
        provider TEXT, project TEXT, session TEXT, worktree TEXT, branch TEXT, at REAL,
        PRIMARY KEY(provider, project, session))""")
    db.execute("""CREATE TABLE IF NOT EXISTS stages(
        provider TEXT, project TEXT, session TEXT, child TEXT, stage TEXT, task TEXT, at REAL, call TEXT,
        progress INTEGER, UNIQUE(provider, project, session, child, stage, task, at, call))""")
    # Stage tables made before progress existed get the column appended, matching Stage's field order.
    if "progress" not in {row[1] for row in db.execute("PRAGMA table_info(stages)")}:
        try:
            db.execute("ALTER TABLE stages ADD COLUMN progress INTEGER")
        except sqlite3.OperationalError as error:
            # Another process may add it between the check and here (set_enabled takes no write lock first).
            if "duplicate column" not in str(error):
                raise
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
                db.execute("DELETE FROM places WHERE project=? AND provider=?", (project, provider))

    def rekey(self, old, new):
        """Move rows v0.8.0 stored under a raw registered root to its project key."""
        # ponytail: hooks arriving after the upgrade but before the HUD or enable runs once are still dropped.
        if old == new or not self.path.is_file():
            return
        with self.connect() as db:
            # Reads call this on every refresh; take the write lock only while old rows remain.
            if db.execute("SELECT 1 FROM enabled WHERE project=?", (old,)).fetchone() is None:
                return
            db.execute("BEGIN IMMEDIATE")
            _create_stages(db)
            for table in ("enabled", "events", "stages", "places"):
                db.execute(f"UPDATE OR IGNORE {table} SET project=? WHERE project=?", (new, old))
                db.execute(f"DELETE FROM {table} WHERE project=?", (old,))

    def append(self, events):
        if not self.path.is_file():
            return
        with self.connect() as db:
            # Serialize replay detection and insert across concurrently running hooks.
            db.execute("BEGIN IMMEDIATE")
            _create_stages(db)
            for event in events:
                if isinstance(event, Place):
                    # An older hook delivered late must not overwrite a newer place.
                    db.execute("""INSERT INTO places SELECT ?, ?, ?, ?, ?, ?
                                  WHERE EXISTS(SELECT 1 FROM enabled WHERE project=? AND provider=?)
                                  ON CONFLICT(provider, project, session) DO UPDATE SET
                                  worktree=excluded.worktree, branch=excluded.branch, at=excluded.at
                                  WHERE excluded.at >= places.at""",
                               (*astuple(event), event.project, event.provider))
                    continue
                if isinstance(event, Stage):
                    db.execute("""INSERT OR IGNORE INTO stages SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?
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
        db.execute("DELETE FROM places WHERE at < ?", (now - RETENTION_SECONDS,))
        db.execute(f"""DELETE FROM events WHERE rowid IN
                      (SELECT rowid FROM events WHERE kind NOT IN ({",".join("?" * len(UNCAPPED_KINDS))})
                       ORDER BY at DESC, rowid DESC LIMIT -1 OFFSET ?)""",
                   (*UNCAPPED_KINDS, MAX_EVENTS))

    def is_enabled(self, project, provider):
        if not self.path.is_file():
            return False
        with self.connect() as db:
            return db.execute("SELECT 1 FROM enabled WHERE project=? AND provider=?",
                              (project, provider)).fetchone() is not None

    def read(self, project, now):
        if not self.path.is_file():
            return [], [], [], []
        with self.connect() as db:
            enabled = [row[0] for row in db.execute("SELECT provider FROM enabled WHERE project=?", (project,))]
            rows = list(db.execute("""SELECT events.* FROM events JOIN enabled USING(project, provider)
                                     WHERE project=? AND at>=? ORDER BY events.at, events.rowid""",
                                   (project, now - RETENTION_SECONDS)))
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            side = {}
            for table, kind in (("stages", Stage), ("places", Place)):
                side[table] = [kind(*row) for row in db.execute(
                    f"""SELECT {table}.* FROM {table} JOIN enabled USING(project, provider)
                        WHERE project=? AND at>=? ORDER BY {table}.at, {table}.rowid""",
                    (project, now - RETENTION_SECONDS))] if table in tables else []
        return enabled, [Event(*row) for row in rows], side["stages"], side["places"]
