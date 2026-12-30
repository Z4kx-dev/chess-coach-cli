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


## Versão web + nó Android

A versão web usa uma API leve no Render. O modelo **não roda no Render**: o celular executa Ollama e mantém uma conexão WebSocket de saída com o servidor. Assim, não é necessário abrir a porta 11434 do celular na internet.

### 1. Preparar o Ollama no Android

Instale/abra o Ollama no ambiente Android que você já utiliza e baixe o modelo:

```bash
ollama pull llama3.2:3b
ollama run llama3.2:3b
```

Confirme que a API local responde em `http://127.0.0.1:11434`.

### 2. Implantar o site

O arquivo `render.yaml` cria um serviço web gratuito e gera dois segredos:
- `CHESS_COACH_NODE_TOKEN`: autentica o celular.
- `CHESS_COACH_WEB_TOKEN`: autentica o chat no navegador.

Depois de aplicar o Blueprint no Render, copie esses valores nas configurações do serviço. Não publique os tokens em repositórios, prints ou mensagens.

### 3. Iniciar o nó no Termux

```bash
pkg update
pkg install python git
git clone https://github.com/Z4kx-dev/chess-coach-cli.git
cd chess-coach-cli
python -m pip install -r requirements.txt
export CHESS_COACH_SERVER="https://SEU-SERVICO.onrender.com"
export CHESS_COACH_NODE_TOKEN="TOKEN_DO_NODE"
export OLLAMA_MODEL="llama3.2:3b"
python node/chess_coach_node.py
```

Mantenha o processo ativo. O nó se reconecta automaticamente se a rede cair. Para evitar que o Android encerre o processo, desative a otimização de bateria para o Termux e mantenha o aparelho carregado.

### 4. Abrir o chat

Acesse a URL do serviço Render e informe o `CHESS_COACH_WEB_TOKEN`. O chat verifica se o nó está online e encaminha as perguntas ao Ollama do celular.

### Segurança e limites

- A porta do Ollama não é exposta publicamente.
- A conexão do nó usa WebSocket seguro quando o site usa HTTPS.
- O serviço permite um nó conectado por vez.
- O chat é protegido por token compartilhado, não por contas individuais.
- O filtro antisspoiler precisa ser reforçado e testado antes de tratar a interface como produto público.
- O nó Android lê o perfil agregado diretamente do SQLite local a cada pergunta e envia apenas estatísticas ao Ollama. O contexto inclui partidas baixadas/analisadas, padrões de erro, perdas por fase e uma comparação aproximada de erros detectados por partida entre os dois grupos mais recentes de até dez partidas. PGN/FEN e lances não são enviados como contexto ao modelo. A precisão percentual completa ainda não está disponível: para calculá-la, o analisador precisa registrar a avaliação de todos os lances, não apenas dos erros sinalizados. A tendência de erros é um indicador aproximado, não uma medida completa de força.
