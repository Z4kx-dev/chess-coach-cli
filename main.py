#!/usr/bin/env python3
"""Interactive terminal interface for Chess Coach CLI."""
from __future__ import annotations

import time
from pathlib import Path

import requests
import yaml
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.prompt import Prompt
from rich.table import Table

from core.analyzer import StockfishAnalyzer
from core.database import ChessDatabase
from core.fetcher import ChessComFetcher
from core.llm_client import LocalCoach

console = Console()
ROOT = Path(__file__).resolve().parent


def load_config() -> dict:
    with (ROOT / "config.yaml").open(encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    required = ("chesscom_username", "database_path", "stockfish", "llm", "analysis")
    missing = [k for k in required if k not in cfg]
    if missing:
        raise ValueError("Configuração ausente: " + ", ".join(missing))
    if cfg["chesscom_username"] == "SEU_USUARIO_CHESS_COM":
        raise ValueError("Edite config.yaml e informe chesscom_username.")
    return cfg


def show_stats(db: ChessDatabase) -> None:
    p = db.player_profile()
    console.print(Panel.fit(
        f"Partidas baixadas: [bold]{p['games_downloaded']}[/]\n"
        f"Partidas analisadas: [bold]{p['games_analyzed']}[/]\n"
        f"Pendentes: [bold]{p['pending_games']}[/]\n"
        f"Erros: [bold]{p['mistakes_count']}[/] · CPL acumulado: [bold]{p['total_cpl']}[/]",
        title="Raio-X do jogador", border_style="cyan"))
    for title, key in (("Geral", "top_overall"), ("Brancas", "top_white"), ("Pretas", "top_black")):
        table = Table(title=f"Top padrões · {title}")
        table.add_column("Padrão", style="yellow")
        table.add_column("Ocorrências", justify="right")
        for item in p[key] or [{"tag": "Sem dados", "count": 0}]:
            table.add_row(item["tag"], str(item["count"]))
        console.print(table)
    table = Table(title="Perda por fase")
    table.add_column("Fase")
    table.add_column("CPL", justify="right")
    table.add_column("Ocorrências", justify="right")
    for row in p["phase_losses"] or [{"phase": "Sem dados", "total_cpl": 0, "occurrences": 0}]:
        table.add_row(row["phase"], str(row["total_cpl"]), str(row["occurrences"]))
    console.print(table)


def sync_and_analyze(cfg: dict, db: ChessDatabase) -> None:
    ac = cfg["analysis"]
    fetcher = ChessComFetcher(cfg["chesscom_username"], db,
                              ac.get("user_agent", "ChessCoachCLI/2.0"),
                              int(ac.get("request_timeout_seconds", 30)))
    console.print("[cyan]Sincronizando arquivos públicos do Chess.com...[/]")
    try:
        result = fetcher.sync(int(ac.get("max_games_per_sync", 0)))
        console.print(f"Encontradas: {result['downloaded']} · novas no banco: {result['inserted']}")
    except requests.RequestException as e:
        console.print(f"[red]Falha na API/rede:[/] {e}")
        return
    pending = db.pending_games()
    if not pending:
        console.print("[green]Nenhuma partida pendente.[/]")
        return
    sf, ac = cfg["stockfish"], cfg["analysis"]
    try:
        with StockfishAnalyzer(
            sf["path"], sf.get("depth", 12), sf.get("time_limit", 0.1),
            sf.get("threads", 2), sf.get("hash_mb", 128),
            sf.get("move_overhead_ms", 20), ac.get("mistake_cpl", 100),
            ac.get("blunder_cpl", 200), sf.get("critical_depth", 16),
            sf.get("critical_time_limit", 0.35), db=db
        ) as engine:
            with Progress(SpinnerColumn(), TextColumn("{task.description}"),
                          BarColumn(), TextColumn("{task.completed}/{task.total}"),
                          TimeElapsedColumn(), console=console) as progress:
                task = progress.add_task("Analisando com Stockfish...", total=len(pending))
                for game in pending:
                    try:
                        mistakes = engine.analyze_game(game["pgn"], game["player_color"])
                        db.add_mistakes(game["game_id"], mistakes)
                        db.mark_analyzed(game["game_id"])
                    except Exception as e:
                        console.print(f"[red]Partida {game['game_id']} falhou:[/] {e}")
                    progress.advance(task)
    except Exception as e:
        console.print(f"[red]Não foi possível iniciar o Stockfish:[/] {e}")
        return
    console.print("[green]Lote concluído. O que falhou continuará pendente para a próxima execução.[/]")


def main() -> int:
    try:
        cfg = load_config()
        db = ChessDatabase(cfg["database_path"])
        prompt = (ROOT / "prompts" / "coach_system.txt").read_text(encoding="utf-8")
        coach = LocalCoach(cfg["llm"], prompt)
    except Exception as e:
        console.print(f"[red]Erro de inicialização:[/] {e}")
        return 1
    console.print(Panel(
        "[bold cyan]CHESS COACH CLI[/]\n"
        "/sync sincronizar e analisar · /stats estatísticas · /last última partida\n"
        "/help ajuda · /exit sair", title="Treinador pessoal", border_style="cyan"))
    history: list[dict[str, str]] = []
    context = None
    while True:
        try:
            user_text = Prompt.ask("\n[bold green]Você[/]").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\nSessão encerrada.")
            break
        if not user_text:
            continue
        cmd = user_text.lower()
        if cmd in ("/exit", "/quit", "/sair"):
            break
        if cmd == "/help":
            console.print("/sync · /stats · /last · /help · /exit")
        elif cmd == "/sync":
            sync_and_analyze(cfg, db)
        elif cmd == "/stats":
            show_stats(db)
        elif cmd == "/last":
            report = db.last_game_report()
            if not report:
                console.print("[yellow]Nenhuma partida analisada. Use /sync.[/]")
            else:
                g = report["game"]
                safe_mistakes = [
                    {k: item[k] for k in ("move_number", "phase", "cpl", "severity", "tags")}
                    for item in report["mistakes"]
                ]
                context = {"resultado": g["result"], "cor": g["player_color"],
                           "ritmo": g["time_class"], "eco": g["eco"],
                           "erros_conceituais": safe_mistakes}
                history.clear()
                console.print(Panel(f"Resultado: {g['result']} · Cor: {g['player_color']}\n"
                                    f"Erros conceituais: {len(report['mistakes'])}",
                                    title="Última partida"))
        else:
            try:
                with console.status("[cyan]Treinador pensando...[/]"):
                    answer = coach.chat(user_text, history, db.player_profile(), context)
                console.print(Panel(Markdown(answer), title="Treinador", border_style="blue"))
                history.extend([{"role": "user", "content": user_text},
                                {"role": "assistant", "content": answer}])
                history = history[-16:]
            except requests.RequestException as e:
                console.print(f"[red]Servidor LLM indisponível:[/] {e}")
            except Exception as e:
                console.print(f"[red]Erro na conversa:[/] {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
