from __future__ import annotations

import asyncio
import os
import secrets
import uuid
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Chess Coach")
NODE_TOKEN = os.environ.get("CHESS_COACH_NODE_TOKEN", "")
WEB_TOKEN = os.environ.get("CHESS_COACH_WEB_TOKEN", "")
node_socket: WebSocket | None = None
node_lock = asyncio.Lock()
pending: dict[str, asyncio.Future[str]] = {}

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
    loop = asyncio.get_running_loop()
    future: asyncio.Future[str] = loop.create_future()
    pending[request_id] = future
    try:
        await node_socket.send_json({
            "type": "generate", "id": request_id, "system": SYSTEM_PROMPT,
            "message": body.message, "history": body.history[-10:]
        })
        answer = await asyncio.wait_for(future, timeout=240)
        return {"answer": answer}
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="O nó demorou demais para responder.")
    except (WebSocketDisconnect, RuntimeError):
        raise HTTPException(status_code=503, detail="Conexão com o nó foi perdida.")
    finally:
        pending.pop(request_id, None)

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
            if data.get("type") == "result":
                future = pending.get(str(data.get("id", "")))
                if future and not future.done():
                    if data.get("error"):
                        future.set_exception(RuntimeError(str(data["error"])))
                    else:
                        future.set_result(str(data.get("answer", "")))
    except WebSocketDisconnect:
        pass
    finally:
        async with node_lock:
            if node_socket is websocket:
                node_socket = None
        for future in list(pending.values()):
            if not future.done():
                future.set_exception(RuntimeError("Nó desconectado"))
