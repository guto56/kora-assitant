# Kora

Assistente de voz tipo Alexa. Hoje roda no navegador, simulando a caixinha física.

## Como está dividido

**Na caixinha** (no aparelho de verdade isso roda num chip barato tipo ESP32-S3; aqui, no navegador, em `static/device/`):

- microfone com cancelamento de eco, supressão de ruído e ganho automático
- detector de fala (VAD): Silero VAD v6 em ONNX, com um VAD de energia de reserva
- wake word "Kora": por enquanto o reconhecimento de voz do Chrome (`static/wake.js`)
- grava o comando com 4 s de memória, para não cortar o começo
- anel de LED, bipes, botão de ação, volume e mudo
- toca a resposta assim que o primeiro pedaço de áudio chega (PCM 24 kHz)

**Na nuvem** (o servidor FastAPI, `server.py` e `kora/`):

- transcrição do áudio: ElevenLabs Scribe ou Cartesia Ink (sem chave, usa o texto do Chrome)
- IA: OpenRouter
- voz: ElevenLabs ou Cartesia, em streaming (sem chave, usa edge-tts, grátis)
- Home Assistant, webhooks e MCP, como antes

## Rodar

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # e preencha as chaves que tiver
uvicorn server:app --reload
```

Abra http://localhost:8000 no Chrome. A Kora liga sozinha, como uma Alexa: ao abrir, ao
recarregar, se o microfone cair ou se o servidor reiniciar (tenta de novo a cada 3 segundos).
Só o botão **Desligar** desliga, e recarregar a página liga de novo.

No Chrome normal sobra um clique: ele segura o som até o primeiro toque ou tecla na página
(regra de autoplay do navegador), e na primeira vez pede a permissão do microfone.

### Modo caixinha (sem nenhum clique)

```bash
./caixinha.sh
```

Abre o Chrome em tela cheia num perfil só da Kora, com o som e o microfone liberados
(`--autoplay-policy=no-user-gesture-required` e `--use-fake-ui-for-media-stream`), espera o
servidor subir e reabre sozinho se o Chrome fechar. Para sair: Ctrl+C no terminal e Cmd+Q.
A página antiga continua em http://localhost:8000/classico.

## Tamanho das respostas

Curta por padrão, como a Alexa: a resposta primeiro, em 1 ou 2 frases (`KORA_MAX_TOKENS`).
Quando você pede para explicar, passo a passo, receita ou "fala mais", ela responde mais longo
(`KORA_MAX_TOKENS_LONG`), com os passos em ordem. A regra está em `kora/router.py` (`wants_long`).

## Sem inventar

A Kora não chuta. Cada pergunta passa por um roteador (`kora/router.py`) antes do modelo:

1. **Hora e data**: respondidas no próprio servidor, com o relógio de `KORA_TZ`. Zero custo.
2. **Casa**: comandos claros vão direto para o Home Assistant.
3. **Coisas que mudam** (preço, cotação, clima, notícia, resultado de jogo, "atualmente"...):
   o modelo responde na mesma chamada com a **pesquisa na web do OpenRouter** ligada
   (motor Exa, modo fast, 3 resultados, US$0,007 por pesquisa) e só com o que achou.
4. **O resto**: o modelo conversa, recebe a hora certa em toda chamada e tem a ferramenta
   `pesquisar_web` para o que o roteador não reconheceu. Sem ferramenta, diz que não sabe.

Ela também avisa que ainda não tem agenda, e-mail, lembretes nem música, em vez de fingir.
`KORA_WEB_SEARCH=off` desliga a pesquisa.

## Chaves

| Variável | Para quê |
| --- | --- |
| `OPENROUTER_API_KEY` | conversar |
| `ELEVENLABS_API_KEY` | voz e transcrição pela ElevenLabs |
| `CARTESIA_API_KEY` | voz e transcrição pela Cartesia |

Com as duas chaves de voz, `KORA_TTS_PROVIDER=elevenlabs` ou `cartesia` escolhe qual usar.

## Rotas

- `POST /api/kora` texto → resposta em NDJSON (frases e áudio)
- `POST /api/kora/voz` áudio WAV 16 kHz em base64 → transcreve e responde do mesmo jeito
- `GET /api/health` mostra o que está configurado

## Testes

```bash
node tests/wake.test.js
node tests/vad.test.js     # o Silero só roda se o onnxruntime-node estiver instalado
python tests/test_resposta.py
python tests/test_sem_inventar.py
python tests/test_nuvem_mock.py
```

## Protocolo caixinha ↔ nuvem

É o mesmo que o aparelho físico vai usar, então a página não usa nada que o chip não teria.

Pedido (`POST /api/kora/voz`, JSON):

```json
{"audio": "<WAV 16 kHz mono PCM16 em base64, até 30 s>", "hint": "", "history": [], "audio_format": "pcm"}
```

Resposta: uma linha JSON por evento (NDJSON), na ordem em que acontecem:

```text
{"t":"heard","d":"que horas são","stt":"elevenlabs","ms":180}   o que a nuvem entendeu
{"t":"meta","route":"local","tools":[]}
{"t":"sent","d":"Agora são 19:02."}                             cada frase da resposta
{"t":"audio","f":"pcm16","sr":24000,"d":"<base64>"}             toque assim que chegar
{"t":"say","d":"...","why":"..."}                               a voz da nuvem falhou nesta frase
{"t":"done","reply":"...","ms":{"stt":..,"llm_ttft":..,"first_audio":..}}
```

## Do site para o aparelho

| Na página | No aparelho |
| --- | --- |
| microfone do computador + eco/ruído do Chrome | 2 microfones I2S + ESP-SR AFE (eco, ruído, ganho) |
| Silero VAD em ONNX (`vad.js`) | ESP-SR VADNet ou o mesmo Silero |
| “Kora” pelo reconhecimento do Chrome (`wake.js`) | modelo de wake word treinado para “Kora” (WakeNet ou microWakeWord) |
| `audio.js`: memória de 4 s, WAV 16 kHz | mesmo buffer em PSRAM |
| `fetch` com NDJSON | HTTP ou WebSocket do ESP-IDF com o mesmo formato |
| Web Audio tocando PCM 24 kHz | amplificador I2S (MAX98357A) + alto-falante |
| anel e botões na tela (`firmware.js`) | anel de LEDs WS2812 e 4 botões físicos |
