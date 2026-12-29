"""Incremental public Chess.com archive synchronizer."""
from __future__ import annotations

import requests


class ChessComFetcher:
    BASE = "https://api.chess.com/pub/player/{username}/games/archives"

    def __init__(self, username: str, db, user_agent: str, timeout: int = 30):
        self.username = username.strip()
        self.db = db
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self.timeout = timeout

    def sync(self, max_games: int = 0) -> dict[str, int]:
        url = self.BASE.format(username=self.username)
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        archives = response.json().get("archives", [])
        latest = self.db.latest_end_time()
        found: list[dict] = []
        scanned = 0
        for archive_url in reversed(archives):
            r = self.session.get(archive_url, timeout=self.timeout)
            r.raise_for_status()
            for raw in r.json().get("games", []):
                scanned += 1
                end_time = int(raw.get("end_time", 0))
                if end_time <= latest:
                    continue
                white = raw.get("white", {})
                black = raw.get("black", {})
                username = self.username.casefold()
                if white.get("username", "").casefold() == username:
                    color, result = "white", white.get("result")
                elif black.get("username", "").casefold() == username:
                    color, result = "black", black.get("result")
                else:
                    continue
                pgn = raw.get("pgn", "")
                if not pgn:
                    continue
                found.append({
                    "game_id": str(raw.get("url") or f"{end_time}:{len(found)}"),
                    "pgn": pgn, "player_color": color, "result": result,
                    "time_class": raw.get("time_class"), "eco": raw.get("eco"),
                    "end_time": end_time,
                })
                if max_games > 0 and len(found) >= max_games:
                    break
            if max_games > 0 and len(found) >= max_games:
                break
        inserted = self.db.insert_games(found)
        return {"downloaded": len(found), "inserted": inserted,
                "skipped": len(found) - inserted, "scanned": scanned}
