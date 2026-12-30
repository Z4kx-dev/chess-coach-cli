"""SQLite persistence, resumable game processing and evaluation cache."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any


class ChessDatabase:
    def __init__(self, path: str):
        self.path = str(Path(path).expanduser())
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def initialize(self) -> None:
        with self._connect() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS games (
                game_id TEXT PRIMARY KEY, pgn TEXT NOT NULL,
                player_color TEXT NOT NULL, result TEXT, time_class TEXT,
                eco TEXT, end_time INTEGER NOT NULL,
                analyzed_at INTEGER, analysis_version INTEGER NOT NULL DEFAULT 1
            );
            CREATE INDEX IF NOT EXISTS idx_games_pending
                ON games(analyzed_at, end_time);
            CREATE TABLE IF NOT EXISTS mistakes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id TEXT NOT NULL, ply INTEGER NOT NULL,
                move_number INTEGER NOT NULL, phase TEXT NOT NULL,
                cpl INTEGER NOT NULL, severity TEXT NOT NULL,
                tags TEXT NOT NULL, fen TEXT,
                UNIQUE(game_id, ply),
                FOREIGN KEY(game_id) REFERENCES games(game_id)
            );
            CREATE INDEX IF NOT EXISTS idx_mistakes_game ON mistakes(game_id);
            CREATE TABLE IF NOT EXISTS evaluation_cache (
                cache_key TEXT PRIMARY KEY, score_cp INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY, value TEXT NOT NULL
            );
            """)

    def latest_end_time(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COALESCE(MAX(end_time),0) FROM games").fetchone()
            return int(row[0])

    def insert_games(self, games: list[dict[str, Any]]) -> int:
        inserted = 0
        with self._connect() as conn:
            for game in games:
                cur = conn.execute("""
                    INSERT OR IGNORE INTO games
                    (game_id,pgn,player_color,result,time_class,eco,end_time)
                    VALUES (?,?,?,?,?,?,?)
                """, (game["game_id"], game["pgn"], game["player_color"],
                      game.get("result"), game.get("time_class"), game.get("eco"),
                      int(game["end_time"])))
                inserted += cur.rowcount
        return inserted

    def pending_games(self, limit: int = 0) -> list[sqlite3.Row]:
        sql = """SELECT game_id,pgn,player_color FROM games
                 WHERE analyzed_at IS NULL ORDER BY end_time"""
        args: tuple[Any, ...] = ()
        if limit > 0:
            sql += " LIMIT ?"
            args = (limit,)
        with self._connect() as conn:
            return conn.execute(sql, args).fetchall()

    def add_mistakes(self, game_id: str, mistakes: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM mistakes WHERE game_id=?", (game_id,))
            conn.executemany("""
                INSERT OR REPLACE INTO mistakes
                (game_id,ply,move_number,phase,cpl,severity,tags,fen)
                VALUES (?,?,?,?,?,?,?,?)
            """, [(game_id, m["ply"], m["move_number"], m["phase"], m["cpl"],
                   m["severity"], json.dumps(m["tags"], ensure_ascii=False), m.get("fen"))
                  for m in mistakes])

    def mark_analyzed(self, game_id: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE games SET analyzed_at=? WHERE game_id=?",
                         (int(time.time()), game_id))

    def get_cached_eval(self, key: str) -> int | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT score_cp FROM evaluation_cache WHERE cache_key=?", (key,)
            ).fetchone()
            return int(row[0]) if row else None

    def cache_eval(self, key: str, score_cp: int) -> None:
        with self._connect() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO evaluation_cache(cache_key,score_cp,created_at)
                VALUES (?,?,?)
            """, (key, int(score_cp), int(time.time())))

    def player_profile(self) -> dict[str, Any]:
        with self._connect() as conn:
            games = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
            analyzed = conn.execute(
                "SELECT COUNT(*) FROM games WHERE analyzed_at IS NOT NULL"
            ).fetchone()[0]
            mistakes = conn.execute("SELECT COUNT(*),COALESCE(SUM(cpl),0) FROM mistakes").fetchone()
            def top(where: str = "", params: tuple = ()):
                rows = conn.execute(f"""
                    SELECT json_each.value AS tag,COUNT(*) AS count FROM mistakes,
                    json_each(mistakes.tags) WHERE 1=1 {where}
                    GROUP BY tag ORDER BY count DESC LIMIT 3
                """, params).fetchall()
                return [{"tag": r["tag"], "count": r["count"]} for r in rows]
            phases = conn.execute("""
                SELECT phase,SUM(cpl) total_cpl,COUNT(*) occurrences
                FROM mistakes GROUP BY phase ORDER BY total_cpl DESC
            """).fetchall()
            white = conn.execute("""
                SELECT COUNT(*) FROM mistakes m JOIN games g USING(game_id)
                WHERE g.player_color='white'
            """).fetchone()[0]
            black = conn.execute("""
                SELECT COUNT(*) FROM mistakes m JOIN games g USING(game_id)
                WHERE g.player_color='black'
            """).fetchone()[0]
            return {
                "games_downloaded": games, "games_analyzed": analyzed,
                "mistakes_count": mistakes[0], "total_cpl": mistakes[1],
                "top_overall": top(),
                "top_white": top("AND game_id IN (SELECT game_id FROM games WHERE player_color='white')"),
                "top_black": top("AND game_id IN (SELECT game_id FROM games WHERE player_color='black')"),
                "phase_losses": [dict(r) for r in phases],
                "pending_games": games - analyzed,
            }

    def last_game_report(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            game = conn.execute("""
                SELECT * FROM games WHERE analyzed_at IS NOT NULL
                ORDER BY end_time DESC LIMIT 1
            """).fetchone()
            if not game:
                return None
            rows = conn.execute("""
                SELECT ply,move_number,phase,cpl,severity,tags
                FROM mistakes WHERE game_id=? ORDER BY ply
            """, (game["game_id"],)).fetchall()
            return {"game": dict(game), "mistakes": [
                {**dict(r), "tags": json.loads(r["tags"])} for r in rows
            ]}
