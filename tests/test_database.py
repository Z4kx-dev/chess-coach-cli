import tempfile
import unittest
from pathlib import Path

from core.database import ChessDatabase


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = ChessDatabase(str(Path(self.tmp.name) / "test.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_insert_is_idempotent_and_pending_resumes(self):
        game = {
            "game_id": "game-1", "pgn": '[Event "test"]\n\n1. e4 *',
            "player_color": "white", "result": "*", "time_class": "blitz",
            "eco": "C20", "end_time": 100,
        }
        self.assertEqual(self.db.insert_games([game]), 1)
        self.assertEqual(self.db.insert_games([game]), 0)
        self.assertEqual(len(self.db.pending_games()), 1)
        self.db.mark_analyzed("game-1")
        self.assertEqual(len(self.db.pending_games()), 0)

    def test_cache_round_trip(self):
        self.assertIsNone(self.db.get_cached_eval("fen-key"))
        self.db.cache_eval("fen-key", 37)
        self.assertEqual(self.db.get_cached_eval("fen-key"), 37)

    def test_mistakes_and_profile(self):
        game = {
            "game_id": "game-2", "pgn": "1. e4 *", "player_color": "white",
            "result": "1-0", "time_class": "rapid", "eco": "C20", "end_time": 200,
        }
        self.db.insert_games([game])
        self.db.add_mistakes("game-2", [{
            "ply": 1, "move_number": 1, "phase": "abertura", "cpl": 120,
            "severity": "mistake", "tags": ["DESENVOLVIMENTO_INCOMPLETO"],
            "fen": "startpos",
        }])
        profile = self.db.player_profile()
        self.assertEqual(profile["mistakes_count"], 1)
        self.assertEqual(profile["total_cpl"], 120)
        self.assertEqual(profile["top_overall"][0]["tag"], "DESENVOLVIMENTO_INCOMPLETO")


if __name__ == "__main__":
    unittest.main()
