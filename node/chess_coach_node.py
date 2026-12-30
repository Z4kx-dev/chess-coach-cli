#!/usr/bin/env python3
"""Android/Termux bridge: Render websocket -> local SQLite profile -> Ollama."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

import requests
import websockets
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.database import ChessDatabase
from core.fetcher import ChessComFetcher
from core.analyzer import StockfishAnalyzer

SERVER = os.environ["CHESS_COACH_SERVER"].rstrip("/")
TOKEN = os.environ["CHESS_COACH_NODE_TOKEN"]
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/chat")
MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
TIMEOUT = int(os.environ.get("OLLAMA_TIMEOUT", "240"))


def load_player_context() -> dict:
    """Read only aggregate coaching data from the phone's existing SQLite DB."""
    config_path = Path(os.environ.get("CHESS_COACH_CONFIG", ROOT / "config.yaml"))
    with config_path.open(encoding="utf-8") as handle:
        cfg = yaml.safe_load(handle) or {}
    db_path = Path(cfg.get("database_path", "chess_coach.db")).expanduser()
    if not db_path.is_absolute():
        db_path = ROOT / db_path
    username = str(cfg.get("chesscom_username", "")).strip()
    if not db_path.exists():
        return {
            "profile_status": "database_not_found",
            "chesscom_username": username or None,
            "message": "Ainda não há banco SQLite neste dispositivo. Oriente o jogador a configurar e sincronizar o perfil.",
        }
    profile = ChessDatabase(str(db_path)).player_profile()
    profile["chesscom_username"] = username or None
    profile["profile_status"] = "ready" if profile.get("games_analyzed", 0) else "no_analyzed_games"
    # A cautious trend indicator: average detected errors per analyzed game,
    # comparing two consecutive groups of up to ten games.
    with sqlite3.connect(str(db_path), timeout=10) as conn:
        rows = conn.execute(
            """
            SELECT g.game_id, COUNT(m.id) AS errors
            FROM games g LEFT JOIN mistakes m ON m.game_id = g.game_id
            WHERE g.analyzed_at IS NOT NULL
            GROUP BY g.game_id
            ORDER BY g.end_time DESC
            LIMIT 20
            """
        ).fetchall()
    recent = [int(row[1]) for row in rows[:10]]
    previous = [int(row[1]) for row in rows[10:20]]
    if recent and previous:
        recent_avg = sum(recent) / len(recent)
        previous_avg = sum(previous) / len(previous)
        delta = recent_avg - previous_avg
        profile["recent_error_trend"] = {
            "recent_games": len(recent),
            "previous_games": len(previous),
            "recent_errors_per_game": round(recent_avg, 2),
            "previous_errors_per_game": round(previous_avg, 2),
            "direction": "fewer_detected_errors" if delta < -0.05 else (
                "more_detected_errors" if delta > 0.05 else "stable"
            ),
            "caution": "Indicador aproximado baseado apenas em erros detectados pelo analisador atual; não é uma medida completa de força ou precisão."
        }
    else:
        profile["recent_error_trend"] = None
    profile["accuracy_percent"] = None
    profile["accuracy_note"] = (
        "A precisão percentual ainda não é calculável: a versão atual do banco "
        "armazena erros sinalizados, mas não a perda de avaliação de todos os lances."
    )
    profile["improvement_note"] = (
        "Para medir evolução com rigor, comparar erros por partida em períodos "
        "equivalentes e registrar todos os lances avaliados. Não conclua melhora "
        "ou piora apenas pelo total bruto de erros."
    )
    profile["weekly_study_plan"] = [
        {"priority": index + 1, "pattern": item["tag"], "based_on_errors": item["count"]}
        for index, item in enumerate(profile.get("top_overall", [])[:3])
    ]
    return profile



def load_config() -> dict:
    path = Path(os.environ.get("CHESS_COACH_CONFIG", ROOT / "config.yaml"))
    with path.open(encoding="utf-8") as handle:
        cfg = yaml.safe_load(handle) or {}
    required = ("chesscom_username", "database_path", "stockfish", "analysis")
    missing = [key for key in required if key not in cfg]
    if missing:
        raise ValueError("Configuração ausente: " + ", ".join(missing))
    username = str(cfg["chesscom_username"]).strip()
    if not username or username == "SEU_USUARIO_CHESS_COM":
        raise ValueError("Configure chesscom_username no config.yaml do celular.")
    db_path = Path(cfg["database_path"]).expanduser()
    if not db_path.is_absolute():
        db_path = ROOT / db_path
    cfg["_database_path"] = str(db_path)
    return cfg


def perform_sync(emit) -> None:
    cfg = load_config()
    db = ChessDatabase(cfg["_database_path"])
    ac = cfg["analysis"]
    emit("1/3 · Conectando ao Chess.com…\n")
    fetcher = ChessComFetcher(cfg["chesscom_username"], db,
        ac.get("user_agent", "ChessCoachCLI/2.0"),
        int(ac.get("request_timeout_seconds", 30)))
    result = fetcher.sync(int(ac.get("max_games_per_sync", 0)))
    emit(f"Sincronização: {result['downloaded']} encontradas, {result['inserted']} novas.\n")
    pending = db.pending_games()
    emit(f"2/3 · {len(pending)} partidas pendentes.\n")
    analyzed_now = failed = 0
    if pending:
        sf = cfg["stockfish"]
        emit("3/3 · Iniciando Stockfish local no Android…\n")
        with StockfishAnalyzer(sf["path"], sf.get("depth", 12), sf.get("time_limit", 0.1),
            sf.get("threads", 2), sf.get("hash_mb", 128), sf.get("move_overhead_ms", 20),
            ac.get("mistake_cpl", 100), ac.get("blunder_cpl", 200),
            sf.get("critical_depth", 16), sf.get("critical_time_limit", 0.35), db=db) as engine:
            total = len(pending)
            for index, game in enumerate(pending, 1):
                try:
                    mistakes = engine.analyze_game(game["pgn"], game["player_color"])
                    db.add_mistakes(game["game_id"], mistakes)
                    db.mark_analyzed(game["game_id"])
                    analyzed_now += 1
                except Exception as exc:
                    failed += 1
                    emit(f"Partida {index}/{total}: falha ({type(exc).__name__}).\n")
                if index == total or index % max(1, min(5, total // 10 or 1)) == 0:
                    emit(f"Progresso: {index}/{total} · {analyzed_now} analisadas · {failed} falhas.\n")
    p = db.player_profile()
    emit(f"\nConcluído.\nPartidas no banco: {p['games_downloaded']}\nPartidas analisadas: {p['games_analyzed']}\nPendentes: {p['pending_games']}\nNesta execução: {analyzed_now} analisadas, {failed} falhas.\n")


def perform_stats(emit) -> None:
    cfg = load_config()
    p = ChessDatabase(cfg["_database_path"]).player_profile()
    emit(f"Estatísticas atuais\nPartidas baixadas: {p['games_downloaded']}\nPartidas analisadas: {p['games_analyzed']}\nPendentes: {p['pending_games']}\nErros detectados: {p['mistakes_count']}\n")

def build_messages(job: dict) -> list[dict]:
    try:
        profile = load_player_context()
    except Exception as exc:
        profile = {"profile_status": "unavailable", "message": f"Falha ao consultar SQLite local: {type(exc).__name__}"}
    context = (
        "PERFIL REAL DO JOGADOR (lido do SQLite local no Android; fonte estatística):\n"
        + json.dumps(profile, ensure_ascii=False, separators=(",", ":"))
        + "\nREGRAS PARA USAR O PERFIL:\n"
        "- Responda perguntas pessoais usando estes dados, não invente estatísticas.\n"
        "- Se não houver partidas analisadas, explique que é necessário sincronizar/analisar partidas.\n"
        "- Para erros frequentes, use top_overall e phase_losses. Traduza os códigos técnicos em conceitos de xadrez.\n"
        "- Para evolução, informe claramente quando os dados atuais não permitem uma comparação temporal confiável.\n"
        "- Para precisão, não invente porcentagem: accuracy_percent nulo significa que ainda não é calculada.\n"
        "- Para estudo semanal, use weekly_study_plan como prioridades iniciais e monte exercícios conceituais.\n"
        "- Nunca revele PGN, FEN, SAN, UCI, coordenadas ou lances específicos.\n"
    )
    messages = [{"role": "system", "content": job["system"] + "\n\n" + context}]
    for item in job.get("history", [])[-6:]:
        if item.get("role") in ("user", "assistant") and isinstance(item.get("content"), str):
            messages.append({"role": item["role"], "content": item["content"]})
    messages.append({"role": "user", "content": job["message"]})
    return messages


def stream_answer(job: dict):
    response = requests.post(OLLAMA_URL, json={
        "model": MODEL, "messages": build_messages(job), "stream": True,
        "keep_alive": "10m",
        "options": {"temperature": 0.3, "repeat_penalty": 1.1, "num_ctx": 1536, "num_thread": 4, "num_batch": 128, "num_predict": 256}
    }, stream=True, timeout=TIMEOUT)
    response.raise_for_status()
    for line in response.iter_lines():
        if not line:
            continue
        data = json.loads(line)
        piece = data.get("message", {}).get("content", "")
        if piece:
            yield piece
        if data.get("done"):
            break

def next_stream_piece(iterator):
    try:
        return True, next(iterator)
    except StopIteration:
        return False, ""


async def run():
    url = SERVER.replace("https://", "wss://").replace("http://", "ws://") + "/node?token=" + quote(TOKEN, safe="")
    print(f"Chess Coach Node iniciando. Modelo: {MODEL}")
    try:
        profile = load_player_context()
        print(
            "Perfil SQLite: "
            f"{profile.get('chesscom_username') or 'username não configurado'} · "
            f"{profile.get('games_analyzed', 0)} partidas analisadas",
            flush=True,
        )
    except Exception as exc:
        print(f"Perfil SQLite indisponível: {type(exc).__name__}: {exc}", flush=True)
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=30, max_size=2**20) as ws:
                print("Conectado ao Chess Coach. Aguardando solicitações...", flush=True)
                async for raw in ws:
                    job = json.loads(raw)
                    kind = job.get("type")
                    if kind not in ("generate", "sync", "stats"):
                        continue
                    request_id = job.get("id")
                    print(f"Solicitação recebida do site: {kind} (id={request_id})", flush=True)
                    try:
                        if kind in ("sync", "stats"):
                            await ws.send(json.dumps({
                                "type": "chunk", "id": request_id,
                                "content": ("Solicitação /sync recebida pelo Android. Iniciando sincronização...\\n" if kind == "sync" else "Solicitação /stats recebida. Consultando banco local...\\n")
                            }, ensure_ascii=False))
                            loop = asyncio.get_running_loop()
                            queue: asyncio.Queue = asyncio.Queue()
                            def emit(piece):
                                loop.call_soon_threadsafe(queue.put_nowait, piece)
                            task = asyncio.create_task(asyncio.to_thread(perform_sync if kind == "sync" else perform_stats, emit))
                            while not task.done() or not queue.empty():
                                try:
                                    piece = await asyncio.wait_for(queue.get(), timeout=0.25)
                                    await ws.send(json.dumps({"type": "chunk", "id": request_id, "content": piece}, ensure_ascii=False))
                                except asyncio.TimeoutError:
                                    pass
                            await task
                        else:
                            iterator = iter(stream_answer(job))
                            while True:
                                has_piece, piece = await asyncio.to_thread(next_stream_piece, iterator)
                                if not has_piece:
                                    break
                                await ws.send(json.dumps({"type": "chunk", "id": request_id, "content": piece}, ensure_ascii=False))
                        await ws.send(json.dumps({"type": "done", "id": request_id}, ensure_ascii=False))
                    except Exception as exc:
                        await ws.send(json.dumps({"type": "error", "id": request_id, "error": str(exc)[:500]}, ensure_ascii=False))
        except KeyboardInterrupt:
            return
        except Exception as exc:
            print(f"Conexão indisponível: {exc}. Nova tentativa em 5 s.")
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(run())
