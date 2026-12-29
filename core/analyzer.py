"""Stockfish analyzer with persistent FEN cache and selective deep verification."""
from __future__ import annotations

import hashlib
import io
import chess
import chess.pgn
import chess.engine


class StockfishAnalyzer:
    VERSION = "v2"

    def __init__(self, path: str, depth: int = 12, time_limit: float = 0.1,
                 threads: int = 2, hash_mb: int = 128, move_overhead_ms: int = 20,
                 mistake_cpl: int = 100, blunder_cpl: int = 200,
                 critical_depth: int = 16, critical_time_limit: float = 0.35,
                 db=None):
        self.path, self.depth, self.time_limit = path, int(depth), float(time_limit)
        self.threads, self.hash_mb = max(1, int(threads)), max(16, int(hash_mb))
        self.move_overhead_ms = int(move_overhead_ms)
        self.mistake_cpl, self.blunder_cpl = int(mistake_cpl), int(blunder_cpl)
        self.critical_depth = max(self.depth, int(critical_depth))
        self.critical_time_limit = max(self.time_limit, float(critical_time_limit))
        self.db = db
        self.engine = None
        self.local_cache: dict[str, int] = {}

    def __enter__(self):
        self.engine = chess.engine.SimpleEngine.popen_uci(self.path)
        options = self.engine.options
        settings = {}
        if "Threads" in options: settings["Threads"] = self.threads
        if "Hash" in options: settings["Hash"] = self.hash_mb
        if "Move Overhead" in options: settings["Move Overhead"] = self.move_overhead_ms
        if settings: self.engine.configure(settings)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.engine:
            self.engine.quit()
            self.engine = None

    def _key(self, board: chess.Board, pov: chess.Color, depth: int, critical: bool) -> str:
        raw = f"{self.VERSION}|{board.fen()}|{int(pov)}|{depth}|{int(critical)}"
        return hashlib.sha1(raw.encode()).hexdigest()

    def _evaluate(self, board: chess.Board, pov: chess.Color, critical: bool = False) -> int:
        depth = self.critical_depth if critical else self.depth
        key = self._key(board, pov, depth, critical)
        if key in self.local_cache:
            return self.local_cache[key]
        if self.db:
            cached = self.db.get_cached_eval(key)
            if cached is not None:
                self.local_cache[key] = cached
                return cached
        limit = chess.engine.Limit(
            depth=depth,
            time=self.critical_time_limit if critical else self.time_limit
        )
        info = self.engine.analyse(board, limit)
        score = info["score"].pov(pov).score(mate_score=100000)
        score = int(score or 0)
        self.local_cache[key] = score
        if self.db:
            self.db.cache_eval(key, score)
        return score

    @staticmethod
    def _phase(board: chess.Board) -> str:
        pieces = sum(len(board.pieces(pt, c)) for pt in
                     (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
                     for c in (chess.WHITE, chess.BLACK))
        return "abertura" if board.fullmove_number <= 12 else ("final" if pieces <= 6 else "meio-jogo")

    @staticmethod
    def _tags(board: chess.Board, move: chess.Move) -> list[str]:
        tags = []
        mover = board.turn
        piece = board.piece_at(move.from_square)
        if piece and piece.piece_type in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
            if not board.attackers(not mover, move.from_square):
                tags.append("PECA_POTENCIALMENTE_SEM_DEFESA")
        if board.fullmove_number <= 12:
            if piece and piece.piece_type == chess.KING and not board.is_castling(move):
                tags.append("REI_NO_CENTRO")
            if piece and piece.piece_type in (chess.KNIGHT, chess.BISHOP) and move.from_square in (chess.E1, chess.E8):
                tags.append("DESENVOLVIMENTO_INCOMPLETO")
        if board.is_check():
            tags.append("REI_SOB_PRESSAO")
        if not tags:
            tags.append("ERRO_DE_CALCULO_OU_AVALIACAO")
        return tags

    def analyze_game(self, pgn_text: str, player_color: str) -> list[dict]:
        game = chess.pgn.read_game(io.StringIO(pgn_text))
        if game is None:
            raise ValueError("PGN vazio ou inválido")
        pov = chess.WHITE if player_color == "white" else chess.BLACK
        board = game.board()
        mistakes = []
        for ply, move in enumerate(game.mainline_moves(), start=1):
            is_player_move = board.turn == pov
            before_fen = board.fen()
            phase = self._phase(board)
            before = self._evaluate(board, pov) if is_player_move else None
            board.push(move)
            if not is_player_move:
                continue
            after = self._evaluate(board, pov)
            cpl = max(0, int(before - after))
            if cpl >= self.mistake_cpl:
                # Only expensive deep verification for moves already flagged by the fast pass.
                deep_before = self._evaluate(chess.Board(before_fen), pov, critical=True)
                deep_after = self._evaluate(board, pov, critical=True)
                deep_cpl = max(0, int(deep_before - deep_after))
                cpl = deep_cpl
                if cpl >= self.mistake_cpl:
                    severity = "blunder" if cpl >= self.blunder_cpl else "mistake"
                    tags = self._tags(chess.Board(before_fen), move)
                    mistakes.append({
                        "ply": ply, "move_number": (ply + 1) // 2,
                        "phase": phase, "cpl": cpl, "severity": severity,
                        "tags": tags, "fen": before_fen,
                    })
        return mistakes
