from __future__ import annotations

import asyncio
import os
import secrets
import uuid
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Chess Coach")
NODE_TOKEN = os.environ.get("CHESS_COACH_NODE_TOKEN", "")
WEB_TOKEN = os.environ.get("CHESS_COACH_WEB_TOKEN", "")
node_socket: WebSocket | None = None
node_lock = asyncio.Lock()
pending: dict[str, asyncio.Queue] = {}

SYSTEM_PROMPT = """Você é o treinador do Chess Coach. Ensine conceitos, padrões, cálculo e
tomada de decisão. NUNCA revele, sugira ou escreva lances específicos, coordenadas,
notação SAN/UCI ou sequências de jogadas. Não inclua FEN nem PGN. Explique ideias
gerais sem spoilers. Responda em português claro e objetivo."""

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[dict[str, str]] = Field(default_factory=list)

def check_web_token(token: str | None) -> None:
    if not WEB_TOKEN or not token or not secrets.compare_digest(token, WEB_TOKEN):
        raise HTTPException(status_code=401, detail="Token de acesso inválido.")

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/", response_class=HTMLResponse)
async def home():
    return HTMLResponse((Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8"))

@app.get("/api/status")
async def status(x_api_key: str | None = Header(default=None)):
    check_web_token(x_api_key)
    return {"node_connected": node_socket is not None}

@app.post("/api/chat")
async def chat(body: ChatRequest, x_api_key: str | None = Header(default=None)):
    check_web_token(x_api_key)
    if node_socket is None:
        raise HTTPException(status_code=503, detail="Nó de IA offline. Abra o Chess Coach Node no celular.")
    request_id = str(uuid.uuid4())
    queue: asyncio.Queue = asyncio.Queue()
    pending[request_id] = queue
    try:
        await node_socket.send_json({
            "type": ("sync" if body.message.strip().lower() == "/sync" else "stats" if body.message.strip().lower() == "/stats" else "generate"), "id": request_id, "system": SYSTEM_PROMPT,
            "message": body.message, "history": body.history[-6:]
        })
    except (WebSocketDisconnect, RuntimeError):
        pending.pop(request_id, None)
        raise HTTPException(status_code=503, detail="Conexão com o nó foi perdida.")

    async def response_stream():
        try:
            while True:
                item = await asyncio.wait_for(queue.get(), timeout=240)
                if item["type"] == "chunk":
                    yield item["content"]
                elif item["type"] == "done":
                    break
                elif item["type"] == "error":
                    yield "\\n[Erro do treinador: " + item.get("error", "falha") + "]"
                    break
        except asyncio.TimeoutError:
            yield "\\n[Tempo limite: o nó demorou demais para responder.]"
        finally:
            pending.pop(request_id, None)

    return StreamingResponse(response_stream(), media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})

@app.websocket("/node")
async def node(websocket: WebSocket, token: str = ""):
    if not NODE_TOKEN or not secrets.compare_digest(token, NODE_TOKEN):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    global node_socket
    async with node_lock:
        if node_socket is not None:
            await websocket.close(code=1013)
            return
        node_socket = websocket
    try:
        await websocket.send_json({"type": "connected"})
        while True:
            data = await websocket.receive_json()
            if data.get("type") in ("chunk", "done", "error"):
                queue = pending.get(str(data.get("id", "")))
                if queue is not None:
                    await queue.put(data)
    except WebSocketDisconnect:
        pass
    finally:
        async with node_lock:
            if node_socket is websocket:
                node_socket = None
        for queue in list(pending.values()):
            await queue.put({"type": "error", "error": "Nó desconectado"})
