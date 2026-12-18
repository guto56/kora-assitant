# Kora

Assistente de voz tipo Alexa. Hoje roda no navegador, simulando a caixinha física.

## Como está dividido

**Na caixinha** (no aparelho de verdade isso roda num chip barato tipo ESP32-S3; aqui, no navegador, em `static/device/`):

- microfone com cancelamento de eco, supressão de ruído e ganho automático
- detector de fala (VAD): Silero VAD v6 em ONNX, com um VAD de energia de reserva
- wake word "Kora": modelo treinado para "Kora" (openWakeWord em ONNX, `static/device/wakeword.js`),
  rodando no próprio navegador. O reconhecimento do Chrome (`static/wake.js`) só entra se o modelo
  não carregar, ou se você escolher no painel. Como treinar e melhorar: `wakeword/README.md`
- grava o comando com 4 s de memória, para não cortar o começo
- anel de LED, bipes, botão de ação, volume e mudo
- toca a resposta assim que o primeiro pedaço de áudio chega (PCM 24 kHz)

**Na nuvem** (o servidor FastAPI, `server.py` e `kora/`):

- transcrição do áudio: ElevenLabs Scribe ou Cartesia Ink (sem chave, usa o texto do Chrome)
- segunda checagem do nome: quando quem acordou foi o modelo, a transcrição tem que começar com
  "Kora"; se não começar, foi falso disparo e a caixinha fica quieta
- IA: OpenRouter
- voz: ElevenLabs ou Cartesia, em streaming (sem chave, usa edge-tts, grátis)
- Home Assistant, webhooks e MCP, como antes

## Ligar

```bash
./kora.sh
```

É o único jeito de ligar, como tirar a caixinha da caixa e pôr na tomada. Na primeira vez ele
prepara o Python e cria o `.env` a partir do `.env.example` (preencha suas chaves e rode de novo).
Depois ele sobe o servidor e abre o Chrome em tela cheia, num perfil só da Kora, com o som e o
microfone liberados: ela já começa ligada, sem clique. Se o servidor ou o Chrome caírem, ele religa
os dois sozinho, e a página reconecta o microfone e o servidor a cada 3 segundos.
Para desligar: Ctrl+C no terminal.
Para gravar a sua voz e a da família (melhora o modelo da wake word): http://localhost:8000/gravar.

## A caixinha guarda trechos de áudio (para aprender o "Kora")

Para o "Kora" ficar melhor com o uso, sem você precisar gravar nada, a caixinha guarda **neste computador**
os trechos em que o modelo da wake word acordou (o "Kora" e o pedido logo depois) e os "Kora" que ele deixou
passar. De madrugada o servidor usa esses trechos para ajustar o modelo e só troca se o novo for melhor.
Como funciona: [wakeword/README.md](wakeword/README.md#aprender-com-o-uso-sozinho).

- Ficam em `wakeword/dados/uso/`, fora do git, e nunca saem do computador (o retreino roda aqui também).
- São apagados sozinhos depois de 30 dias (`KORA_APRENDER_DIAS` no `.env`).
- Para apagar tudo na hora: **Ajustes → Apagar áudios guardados** na caixinha, ou `curl -X DELETE localhost:8000/api/aprender`.
- Para não guardar nada: **Ajustes → Aprender o “Kora” com o uso → não guardar nada**, ou `KORA_APRENDER=off` no `.env`.
- Com a opção "Chrome conferindo" (o padrão), o reconhecimento de voz do Chrome também fica ouvindo para
  conferir os disparos. Ele manda o áudio para o Google, como já fazia no modo antigo "reconhecimento do Chrome".
  A opção "só pela transcrição" não usa o Chrome.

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
- `GET /gravar` e `POST /api/gravar` gravações para treinar a wake word (ficam em `wakeword/dados/gravacoes/`, fora do git)
- `GET /api/aprender` quantos trechos a caixinha guardou e o que o último retreino decidiu
- `DELETE /api/aprender` apaga os trechos guardados (`?modelo=true` também volta ao modelo original)
- `POST /api/aprender/perdido` um "Kora" que o Chrome ouviu e o modelo perdeu; `POST /api/aprender/treinar` treina agora
- `GET /api/wakeword/kora.onnx` o modelo do "Kora" que a caixinha usa (o aprendido, se já houver)

## Testes

```bash
node tests/wake.test.js
node tests/vad.test.js     # o Silero só roda se o onnxruntime-node estiver instalado
node tests/wakeword.test.js  # confere que o navegador dá as mesmas notas do treino (precisa do onnxruntime-node)
python tests/test_wake_check.py
python tests/test_resposta.py
python tests/test_sem_inventar.py
python tests/test_nuvem_mock.py
python tests/test_aprender.py   # rótulo automático, guardar/apagar, agenda e decisão de troca
python tests/test_retreino.py   # retreino de verdade com trechos de teste (precisa só de numpy)
python tests/test_onnx_numpy.py # o leitor de .onnx em numpy dá as mesmas notas de sempre
```

## Protocolo caixinha ↔ nuvem

É o mesmo que o aparelho físico vai usar, então a página não usa nada que o chip não teria.

Pedido (`POST /api/kora/voz`, JSON):

```json
{"audio": "<WAV 16 kHz mono PCM16 em base64, até 30 s>", "hint": "", "history": [], "audio_format": "pcm", "wake_check": true}
```

`wake_check: true` quando o modelo da wake word acordou a caixinha: o áudio começa com o "Kora" e a nuvem
confere. Se a transcrição não começar com "Kora", vem `{"t":"nowake","d":"<o que ouviu>"}` e um `done` sem resposta.
Junto, para o aprendizado (opcionais): `wake_score` (a nota do modelo), `wake_at` (segundos, no áudio, em que
ele acordou), `chrome_kora` (o Chrome também ouviu "Kora") e `aprender: false` para não guardar o trecho.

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
| modelo “Kora” (openWakeWord, `wakeword.js`) | microWakeWord treinado com as mesmas vozes e gravações (o modelo do navegador é grande demais para o chip) |
| `audio.js`: memória de 4 s, WAV 16 kHz | mesmo buffer em PSRAM |
| `fetch` com NDJSON | HTTP ou WebSocket do ESP-IDF com o mesmo formato |
| Web Audio tocando PCM 24 kHz | amplificador I2S (MAX98357A) + alto-falante |
| anel e botões na tela (`firmware.js`) | anel de LEDs WS2812 e 4 botões físicos |

## Desenvolvimento

Para mexer no código sem o modo caixinha: `.venv/bin/python -m uvicorn server:app --reload` e abra
http://localhost:8000 num Chrome comum (aí ele segura o som até o primeiro toque na página).
A página antiga continua em http://localhost:8000/classico.
