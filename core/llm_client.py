"""Local LLM client with strict no-move coaching policy."""
from __future__ import annotations

import re
import requests


class LocalCoach:
    def __init__(self, config: dict, system_prompt: str):
        self.config = config
        self.system_prompt = system_prompt
        self.session = requests.Session()

    def chat(self, user_text: str, history: list[dict], profile: dict,
             match_context: dict | None = None) -> str:
        context = (
            "PERFIL ESTATÍSTICO (dados): " + str(profile) +
            "\nCONTEXTO DA PARTIDA: " + str(match_context or "não selecionado")
        )
        messages = [{"role": "system", "content": self.system_prompt + "\n\n" + context}]
        messages.extend(history[-12:])
        messages.append({"role": "user", "content": user_text})
        provider = self.config.get("provider", "ollama").lower()
        url = self.config.get("api_url", "http://localhost:11434/api/chat")
        model = self.config.get("model", "llama3.2")
        payload = {
            "model": model, "messages": messages, "stream": False,
            "options": {
                "temperature": float(self.config.get("temperature", 0.3)),
                "repeat_penalty": float(self.config.get("repeat_penalty", 1.15)),
                "num_ctx": int(self.config.get("num_ctx", 4096)),
            }
        }
        response = self.session.post(
            url, json=payload, timeout=int(self.config.get("timeout_seconds", 120))
        )
        response.raise_for_status()
        data = response.json()
        answer = (data.get("message", {}).get("content") or
                  data.get("choices", [{}])[0].get("message", {}).get("content", ""))
        if not answer:
            raise RuntimeError("O servidor LLM retornou uma resposta vazia.")
        # Reject algebraic SAN and UCI-like coordinate move strings.
        san = re.compile(r"(?<![A-Za-z0-9])(?:O-O-O|O-O|[KQRBNDTC]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBNDTC])?[+#]?)(?![A-Za-z0-9])")
        uci = re.compile(r"(?<![a-h1-8])[a-h][1-8][a-h][1-8][qrbn]?(?![a-h1-8])", re.I)
        if san.search(answer) or uci.search(answer):
            return ("Vou reformular sem revelar lances específicos. O ponto central é "
                    "identificar o padrão estratégico, avaliar as ameaças do adversário "
                    "e calcular as consequências antes de decidir.")
        return answer
