"""Kill switches: stop work from outside the running code.

Targets are plain strings:
- "task:<task_id>"  one task (and its children)
- "scope:<name>"    every task tagged with that scope, e.g. "scope:tenant-acme"
- "global"          everything
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

GLOBAL = "global"


def task_target(task_id: str) -> str:
    return f"task:{task_id}"


def scope_target(scope: str) -> str:
    return f"scope:{scope}"


class KillSwitch(Protocol):
    def kill(self, target: str, reason: str = "") -> None: ...
    def revive(self, target: str) -> None: ...
    def check(self, targets: Iterable[str]) -> tuple[str, str] | None:
        """Return (target, reason) for the first killed target, or None."""
        ...


class InMemoryKillSwitch:
    """For tests and single-process use. State is lost when the process exits."""

    def __init__(self) -> None:
        self._killed: dict[str, str] = {}
        self._lock = threading.Lock()

    def kill(self, target: str, reason: str = "") -> None:
        with self._lock:
            self._killed[target] = reason

    def revive(self, target: str) -> None:
        with self._lock:
            self._killed.pop(target, None)

    def check(self, targets: Iterable[str]) -> tuple[str, str] | None:
        with self._lock:
            for t in targets:
                if t in self._killed:
                    return t, self._killed[t]
        return None


class SQLiteKillSwitch:
    """Durable kill switch. Survives restarts and works across processes on one host.

    Opens a short connection per call, so it is safe to share between threads.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS kills ("
                " target TEXT PRIMARY KEY, reason TEXT NOT NULL, killed_at REAL NOT NULL)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5.0)

    def kill(self, target: str, reason: str = "") -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO kills (target, reason, killed_at) VALUES (?, ?, ?)",
                    (target, reason, time.time()),
                )
        finally:
            conn.close()

    def revive(self, target: str) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute("DELETE FROM kills WHERE target = ?", (target,))
        finally:
            conn.close()

    def check(self, targets: Iterable[str]) -> tuple[str, str] | None:
        wanted = list(targets)
        if not wanted:
            return None
        marks = ",".join("?" for _ in wanted)
        conn = self._connect()
        try:
            rows = dict(
                conn.execute(
                    f"SELECT target, reason FROM kills WHERE target IN ({marks})", wanted
                ).fetchall()
            )
        finally:
            conn.close()
        for t in wanted:  # keep the caller's order: task before scope before global
            if t in rows:
                return t, rows[t]
        return None
