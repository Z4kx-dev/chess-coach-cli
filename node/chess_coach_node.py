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


def build_messages(job: dict) -> list[dict]:
    try:
        profile = load_player_context()
    except Exception as exc:
        profile = {"profile_status": "unavailable", "message": f"Falha ao consultar SQLite local: {type(exc).__name__}"}
    context = (
        "PERFIL REAL DO JOGADOR (lido do SQLite local no Android; fonte estatística):\\n"
        + json.dumps(profile, ensure_ascii=False, separators=(",", ":"))
        + "\\nREGRAS PARA USAR O PERFIL:\\n"
        "- Responda perguntas pessoais usando estes dados, não invente estatísticas.\\n"
        "- Se não houver partidas analisadas, explique que é necessário sincronizar/analisar partidas.\\n"
        "- Para erros frequentes, use top_overall e phase_losses. Traduza os códigos técnicos em conceitos de xadrez.\\n"
        "- Para evolução, informe claramente quando os dados atuais não permitem uma comparação temporal confiável.\\n"
        "- Para precisão, não invente porcentagem: accuracy_percent nulo significa que ainda não é calculada.\\n"
        "- Para estudo semanal, use weekly_study_plan como prioridades iniciais e monte exercícios conceituais.\\n"
        "- Nunca revele PGN, FEN, SAN, UCI, coordenadas ou lances específicos.\\n"
    )
    messages = [{"role": "system", "content": job["system"] + "\\n\\n" + context}]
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
                    if job.get("type") != "generate":
                        continue
                    request_id = job.get("id")
                    print(f"Solicitação recebida: {request_id}. Consultando perfil e enviando ao Ollama ({MODEL})...", flush=True)
                    try:
                        iterator = iter(stream_answer(job))
                        while True:
                            has_piece, piece = await asyncio.to_thread(next_stream_piece, iterator)
                            if not has_piece:
                                break
                            await ws.send(json.dumps({"type": "chunk", "id": request_id, "content": piece}, ensure_ascii=False))
                        await ws.send(json.dumps({"type": "done", "id": request_id}, ensure_ascii=False))
                        print(f"Ollama concluiu a solicitação {request_id}.", flush=True)
                    except Exception as exc:
                        print(f"Erro no Ollama para {request_id}: {exc}", flush=True)
                        await ws.send(json.dumps({"type": "error", "id": request_id, "error": str(exc)[:500]}, ensure_ascii=False))
        except KeyboardInterrupt:
            return
        except Exception as exc:
            print(f"Conexão indisponível: {exc}. Nova tentativa em 5 s.")
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(run())
