# Chess Coach CLI

Treinador local para partidas públicas do Chess.com, com análise Stockfish, histórico SQLite e coaching por Ollama ou servidor compatível com a API OpenAI.

## Instalação no Termux

```bash
pkg update && pkg upgrade
pkg install python stockfish git
git clone https://github.com/Z4kx-dev/chess-coach-cli.git
cd chess-coach-cli
python -m pip install -r requirements.txt
nano config.yaml
python main.py
```

Edite `chesscom_username` em `config.yaml`. O caminho padrão do Stockfish corresponde ao pacote do Termux. Confirme com `which stockfish` e ajuste se necessário.

## Comandos

- `/sync`: baixa partidas novas e analisa as pendentes.
- `/stats`: estatísticas e padrões recorrentes.
- `/last`: contexto da última partida analisada.
- `/help`, `/exit`.

## Otimizações

- Cache SQLite persistente de avaliações por FEN, lado, profundidade e versão.
- Cache em memória durante cada execução.
- Análise em duas etapas: passagem rápida em todas as posições do jogador e confirmação mais profunda somente em posições sinalizadas.
- Partidas são marcadas como concluídas somente após a análise e persistência dos erros, permitindo retomada após interrupção.
- WAL e transações curtas no SQLite.
- Sincronização incremental por data final mais recente.

## Limitações

A análise seletiva reduz custo, mas os CPL profundos são recalculados apenas nos lances sinalizados pela primeira passagem. Isso pode deixar passar erros que a busca rápida não identificou. O cache depende da versão do analisador e das configurações de busca. O tempo real varia com CPU, temperatura, bateria e tamanho das partidas.

O treinador usa um filtro de notação para reduzir spoilers, mas nenhum filtro textual garante matematicamente que um modelo generativo nunca descreva um lance indiretamente.
