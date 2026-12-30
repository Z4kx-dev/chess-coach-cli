#!/usr/bin/env python3
"""Android/Termux bridge: Render websocket -> local Ollama."""
from __future__ import annotations

import asyncio
import json
import os
import random
import time
from urllib.parse import quote

import requests
import websockets

SERVER = os.environ["CHESS_COACH_SERVER"].rstrip("/")
TOKEN = os.environ["CHESS_COACH_NODE_TOKEN"]
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/chat")
MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
TIMEOUT = int(os.environ.get("OLLAMA_TIMEOUT", "240"))

def generate(job: dict) -> str:
    messages = [{"role": "system", "content": job["system"]}]
    for item in job.get("history", [])[-10:]:
        if item.get("role") in ("user", "assistant") and isinstance(item.get("content"), str):
            messages.append({"role": item["role"], "content": item["content"]})
    messages.append({"role": "user", "content": job["message"]})
    response = requests.post(OLLAMA_URL, json={
        "model": MODEL, "messages": messages, "stream": False,
        "options": {"temperature": 0.3, "repeat_penalty": 1.15, "num_ctx": 4096}
    }, timeout=TIMEOUT)
    response.raise_for_status()
    answer = response.json().get("message", {}).get("content", "").strip()
    if not answer:
        raise RuntimeError("Ollama retornou resposta vazia.")
    return answer

async def run():
    url = SERVER.replace("https://", "wss://").replace("http://", "ws://") + "/node?token=" + quote(TOKEN, safe="")
    print(f"Chess Coach Node iniciando. Modelo: {MODEL}")
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=30, max_size=2**20) as ws:
                print("Conectado ao Chess Coach. Aguardando solicitações...")
                async for raw in ws:
                    job = json.loads(raw)
                    if job.get("type") != "generate":
                        continue
                    request_id = job.get("id")
                    print(f"Solicitação recebida: {request_id}. Enviando ao Ollama ({MODEL})...", flush=True)
                    try:
                        answer = await asyncio.to_thread(generate, job)
                        print(f"Ollama respondeu à solicitação {request_id}.", flush=True)
                        result = {"type": "result", "id": request_id, "answer": answer}
                    except Exception as exc:
                        print(f"Erro no Ollama para {request_id}: {exc}", flush=True)
                        result = {"type": "result", "id": request_id, "error": str(exc)[:500]}
                    await ws.send(json.dumps(result, ensure_ascii=False))
        except KeyboardInterrupt:
            return
        except Exception as exc:
            print(f"Conexão indisponível: {exc}. Nova tentativa em 5 s.")
            await asyncio.sleep(5)

if __name__ == "__main__":
    asyncio.run(run())
