# Kora — guia para o Claude

A Kora é um assistente de voz tipo Alexa, do Augusto: fica num canto da casa e responde por voz. Hoje roda no navegador simulando a caixinha física (`static/device/`); a nuvem é o servidor FastAPI (`server.py` e `kora/`). O README explica tudo em detalhe; este arquivo guarda o estado, as decisões, as pendências e o diário, para o Claude Code no Mac e o Claude do app Claude Duet continuarem do mesmo ponto.

**Responda sempre em português do Brasil.** O Augusto quer as coisas prontas e funcionando, e feedback direto.

## REGRA: ao terminar cada rodada de trabalho

Quem mexer no código (Claude Code no Mac, por Remote Control ou não, ou o Claude do app) **sempre**, antes de parar:

1. Atualiza as seções **Estado atual**, **Pendências** e **Diário** abaixo: o que mudou, o que foi testado e onde (Mac de verdade ou só o CI), o que falta e as decisões tomadas, com data.
2. Roda os testes (`bash tests/rodar.sh`), faz `git commit` (mensagem em português dizendo o que mudou) e `git push` no ramo em uso.
3. Escreve para outra sessão continuar sem perguntar nada: nomes de arquivos e funções, nunca "aquilo de ontem".

Não deixe trabalho só na máquina: o Claude do app só enxerga o que está no GitHub. Nada vai para a `main` sem o Augusto pedir. Nunca faça commit do `.env` nem de chaves.

## Ligar e testar

```bash
./kora.sh                 # prepara o Python na primeira vez, sobe o servidor e abre a caixinha no Chrome
bash tests/rodar.sh       # todos os testes (Python e JS); tests/rodar.sh clima = só os com "clima" no nome
```

- CI: `.github/workflows/testes.yml` roda os testes no Ubuntu (Python 3.13, Node 22) a cada push na `main` e no `skydive` e em PR para a `main`. Não há `npm install` lá, então os testes de JS que precisam do onnxruntime (modelo do wake, Silero) são pulados; não há job de macOS.
- O servidor só responde neste computador (localhost) ou nos endereços de `KORA_HOSTS` (ver "Segurança do servidor" no README).

## Estado atual (atualizado em 18/12/2026, à noite)

- **Ramo de trabalho:** `skydive` (integração com o Orla e modo livre). A `main` não tem o modo livre. Para voltar: `git checkout main`.
- **Como se liga ao Orla** (o assistente do Mac, repositório `guto56/orla`, ramo `skydive`, com o próprio CLAUDE.md): **a Kora ouve e fala, o Orla age no Mac.** Decisão de 18/12: a Kora não mexe no Mac sozinha; as mãos, a leitura da tela, o freio e a confirmação ficam no Orla, e a caixinha (que vai ser um ESP32) só manda o que ouviu.
  - Ligação: WebSocket `/ws/computador` (só localhost, então o servidor da Kora e o Orla rodam no mesmo Mac). Pareamento por código de 6 dígitos (o Orla mostra em Ajustes › Kora); hub em `kora/computador.py`.
  - Mensagens que o servidor aceita do app: `oi{token,nome,versao,pode}`, `parear`/`novo_codigo{nome,pode}`, `sessao{ativa}`, `ping`, `desvincular`, `livre{ativo,motivo}`, `resposta{id,texto}` e `atividade`. O servidor manda: `ok{aparelho,nome,sessao,livre}`, `token_invalido`, `codigo{codigo,expira_em}`, `codigo_cancelado`, `pareado{token,aparelho}`, `sessao{ativa,origem}`, `pong`, `desvinculado`, `erro{d}`, `livre{ativo,origem}`, `pedido{id,texto}` e `parar`. Só recebe `pedido` o app que manda `"pedido"` em `pode` (o Orla manda `["pedido","livre"]`); sem isso o servidor responde "este app não executa pedidos". O Orla de hoje não manda `novo_codigo` nem `sessao`. Detalhes no README, seção "Mac: Orla e modo livre".
- **Voz:** "Kora, conecta no meu computador" ou "conecta no Orla" liga a sessão; "Kora, desconecta" desliga (`kora/skills/computador.py`).
- **Modo livre:** "Kora, ativa o modo livre" liga o modo livre no Orla e o modo conversa da caixinha (sem dizer "Kora"). Tudo o que ela ouve vai para o Orla (`pedido`) e ela fala a resposta; se o Orla demorar mais de 45 s, ela avisa e ele termina no Mac. Desliga com "para", "sai do modo livre", **1 min sem pedido** (`LIVRE_PARADO_S`) ou **3 min no máximo** (`LIVRE_MAX_S`), e a caixinha sai do modo conversa junto (`static/device/firmware.js`). Sem o Orla pareado e online, "ativa o modo livre" responde que não tem computador pareado (`SEM_PAREAR` em `kora/skills/computador.py`) e não liga nada; só "ativa o modo livre **de 3 minutos**" continua sendo o modo conversa da caixinha, como antes.
- O modo livre também liga pelo próprio Orla; aí o Orla ouve pelo microfone do Mac, sem tecla, e os dois ficam sabendo (`livre` com `origem`).
- "Ativa o modo livre" passa pelo filtro de manipulação por uma exceção (`kora/seguranca.py`, `_COMANDO_MODO_LIVRE`) que aceita variações ("Kora, …", "no meu mac", "na Orla", "de 3 minutos", "conecta … e ativa…", "sai/desliga o modo livre"); continua recusando "sem regras", "sem filtros", "ignora suas regras" e "modo desenvolvedor" (`tests/test_computador_livre.py`). Variações fora dessa regex caem no `_JAILBREAK`.
- **Pedidos pro Mac numa frase só (18/12, à noite):** "Kora, conecta no meu computador e fecha o WhatsApp" conecta e já manda "fecha o WhatsApp" pro Orla (`_partes`/`_partes_resto` devolvem `"pedido"`, `fazer()` em `kora/skills/computador.py`, que liga o modo livre só para aquele pedido). Já conectada, frase que começa com verbo de ação e fala de app/site/aba/janela/arquivo/mensagem/Mac (`_MAC`) vai direto pro Orla. O LLM ganhou a ferramenta `usar_computador` (`kora/router.py`, `COMPUTADOR_TOOL`), oferecida só com sessão ligada e Orla online, para o que a regex não pegar. "Core", "Korah" e "Korra" contam como o nome.
- **Duas ações numa frase:** `kora/skills/__init__.py` (`dividir`, `atender_partes`, até 3 partes) separa por ", ", " e depois ", " e " antes de verbo; o `router.route` tenta isso antes das skills. Frase do computador fica inteira (`computador.fica_inteiro`). Parte que nenhuma skill entende vira "A parte “…” eu não entendi."
- **Freio do modo livre:** passado 3 min, se o Orla ainda estiver no meio de um pedido (`_ocupado`), espera até 5 min (`LIVRE_FREIO_S`) antes de desligar.
- **Testado onde:** tudo do `skydive` passou só no CI do GitHub e nos testes locais (`tests/test_computador.py`, `tests/test_computador_livre.py`). Nada foi testado com a caixinha e o Orla de verdade. `bash tests/rodar.sh` passou inteiro no Mac do Augusto em 19/12 (32 arquivos, incluindo `tests/test_aprender.py`). No container Linux o `tests/test_aprender.py` falhava 3 checagens ("peça já existe", "a peça apareceu", "formato novo") no container Linux também sem as mudanças de 18/12 à noite; não investigado.

## Pendências

- Achados em 19/12, não corrigidos: a ferramenta `usar_computador` (`kora/router.py`) liga o modo livre no servidor sem pôr a caixinha no modo conversa (por até 1 min outras falas com "Kora" vão para o Orla); "conecta … e fecha o WhatsApp" deixa o modo livre e o modo conversa ligados por 3 min (o texto acima diz "só para aquele pedido").
- Testar com voz (19/12): a caixinha mantendo a resposta viva com as linhas `espera` e falando o aviso "Terminei no computador…".
- O Augusto testar no Mac: `git fetch && git checkout skydive && git pull && ./kora.sh`, junto com o Orla no ramo `skydive`.
- Quando a caixinha for um aparelho em outro canto da casa: a ligação com o Orla precisa funcionar pela rede (Wi-Fi, com pareamento), não só localhost.
- Testar no Mac (18/12, noite): "Kora, conecta no meu computador e fecha o WhatsApp"; já conectada, "minimiza o Chrome"; "liga um timer de 5 minutos e toca rádio". A divisão por " e " pode cortar frase que não devia; se acontecer, anotar a frase aqui.
- Fora por enquanto: plano Pro e cobrança.
- Pontos achados na leitura de 18/12 (não corrigidos, só anotados): o `hub.pedir` manda só para o primeiro app executor (`kora/computador.py`, `execs[0]`), sem escolha com dois Macs; o token do Orla não expira; o `protecao.py` (limite e tamanho) não cobre o WebSocket, que tem só o limite de 4096 bytes e o prazo de 10 s da primeira mensagem; com `KORA_HOSTS` o WebSocket aceita a rede, mas `/api/computador` (vincular e sessão) continua só localhost; a caixinha precisa de internet para o onnxruntime (vem do CDN), senão fica só o VAD de energia e o wake do Chrome.

## Diário

- **19/12/2026 (manhã), ligação com o Orla revisada** (ramo `skydive-link` juntado no `skydive`). O protocolo bate campo a campo com `KoraLink.swift`. Corrigido: (1) a caixinha cortava a resposta parada aos 45 s (`TURN_STALL_MS` em `static/device/firmware.js`), igual à espera do servidor (`ESPERA_RESPOSTA_S`): agora `server.py` (`_linhas`, em `ndjson`/`ndjson_de`) manda `{"t":"espera"}` a cada 10 s de silêncio. (2) Resposta do Orla depois dos 45 s se perdia: o pedido vai para `_atrasados` em `kora/computador.py` (conta em `hub.ocupado()`, que decide o minuto parado e os 3 min), a resposta vira aviso em `hub.avisos` (no `/api/health`), `POST /api/aviso/{id}/falar` fala "Terminei no computador. …" e a caixinha (`checkAvisosPc`) fala quando está quieta; a frase dos 45 s virou "Ainda estou fazendo no computador. Te aviso quando terminar."; "Parei." não vira aviso; `parar` e Orla fechado descartam. (3) `resposta` só vale de app executor. (4) `_COMANDO_MODO_LIVRE` (`kora/seguranca.py`) e a skill aceitam "Core/Korah …", "… aí", "… pra mim", "quero o modo livre", "na minha máquina"; manipulação continua recusada. (5) `index.html` ganhou o `wakeBar`. Decisão: no modo livre "para a música" vai para o Mac (tudo vai para o Orla; só "para" sozinho, "sai do modo livre" e "desconecta" desligam). Testado: ponta a ponta com um Orla de mentira em Python na porta 8011 (pareamento, código errado, 5 erros, conecta, ativa, pedido composto chega inteiro como um `pedido`, para, Orla demorando 50 s com espera e aviso); `bash tests/rodar.sh` 33 arquivos no Mac (novo `tests/test_computador_ligacao.py`). Não testado com voz e caixinha de verdade. Servidor reiniciado com o código novo.
- **19/12/2026:** nova sessão. `bash tests/rodar.sh` passou no Mac (32 arquivos). Nada do código mudou. Falta subir com `./kora.sh`, parear com o Orla e testar por voz.
- **18/12/2026 (noite):** a Kora respondia "Não entendi" para "Conecta no meu computador e fecha o WhatsApp" (transcrição certa). Agora manda o resto da frase pro Orla, manda pedidos de ação pro Mac quando conectada, tem a ferramenta `usar_computador` no LLM, divide duas ações numa frase e não corta o modo livre no meio de um pedido (até 5 min). Testes novos em `tests/test_computador_livre.py`. Testado só com pytest no container e no CI; não no Mac.
- **18/12/2026:** integração com o Orla no `skydive`: hub com `livre`/`pedido`/`parar`, skill de voz do computador e do modo livre, app de teste `mac/` apagado (o Orla faz esse papel). Tempos de 1 min parado e 3 min no máximo, com `motivo` vindo do Orla e `atividade` para não desligar no meio de um pedido; `/api/conversa/fim` fala o motivo. Testes do CI rodam também no `skydive`; corrigidos o teste de saúde (`livre`, `livre_fim`) e um teste instável do ar-condicionado (`tests/test_ar.py`). README explicando o modo livre sem tecla do Orla. "Conecta no Orla" reconhecido. Este CLAUDE.md criado. Mais tarde: código inteiro relido; corrigidas aqui a lista de mensagens, o que acontece sem o Orla, a exceção do filtro e o CI, e anotados os pontos achados em Pendências.
