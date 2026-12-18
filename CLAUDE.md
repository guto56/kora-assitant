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

- CI: `.github/workflows/testes.yml` roda os testes no Ubuntu a cada push na `main` e no `skydive`.
- O servidor só responde neste computador (localhost) ou nos endereços de `KORA_HOSTS` (ver "Segurança do servidor" no README).

## Estado atual (atualizado em 18/12/2026)

- **Ramo de trabalho:** `skydive` (integração com o Orla e modo livre). A `main` não tem o modo livre. Para voltar: `git checkout main`.
- **Como se liga ao Orla** (o assistente do Mac, repositório `guto56/orla`, ramo `skydive`, com o próprio CLAUDE.md): **a Kora ouve e fala, o Orla age no Mac.** Decisão de 18/12: a Kora não mexe no Mac sozinha; as mãos, a leitura da tela, o freio e a confirmação ficam no Orla, e a caixinha (que vai ser um ESP32) só manda o que ouviu.
  - Ligação: WebSocket `/ws/computador` (só localhost, então o servidor da Kora e o Orla rodam no mesmo Mac). Pareamento por código de 6 dígitos (o Orla mostra em Ajustes › Kora); hub em `kora/computador.py`.
  - Mensagens: o Orla manda `oi`/`parear`, `livre{ativo,motivo}`, `resposta` e `atividade`; a Kora manda `sessao`, `livre{ativo,origem}`, `pedido` e `parar`. Detalhes no README, seção "Mac: Orla e modo livre".
- **Voz:** "Kora, conecta no meu computador" ou "conecta no Orla" liga a sessão; "Kora, desconecta" desliga (`kora/skills/computador.py`).
- **Modo livre:** "Kora, ativa o modo livre" liga o modo livre no Orla e o modo conversa da caixinha (sem dizer "Kora"). Tudo o que ela ouve vai para o Orla (`pedido`) e ela fala a resposta; se o Orla demorar mais de 45 s, ela avisa e ele termina no Mac. Desliga com "para", "sai do modo livre", **1 min sem pedido** (`LIVRE_PARADO_S`) ou **3 min no máximo** (`LIVRE_MAX_S`), e a caixinha sai do modo conversa junto (`static/device/firmware.js`). Sem o Orla aberto, vira só o modo conversa de 3 min, como antes.
- O modo livre também liga pelo próprio Orla; aí o Orla ouve pelo microfone do Mac, sem tecla, e os dois ficam sabendo (`livre` com `origem`).
- "Ativa o modo livre" passa pelo filtro de manipulação só com a frase exata (`kora/seguranca.py`, `_COMANDO_MODO_LIVRE`).
- **Testado onde:** tudo do `skydive` passou só no CI do GitHub e nos testes locais (`tests/test_computador.py`, `tests/test_computador_livre.py`). Nada foi testado com a caixinha e o Orla de verdade.

## Pendências

- O Augusto testar no Mac: `git fetch && git checkout skydive && git pull && ./kora.sh`, junto com o Orla no ramo `skydive`.
- Quando a caixinha for um aparelho em outro canto da casa: a ligação com o Orla precisa funcionar pela rede (Wi-Fi, com pareamento), não só localhost.
- Fora por enquanto: plano Pro e cobrança.

## Diário

- **18/12/2026:** integração com o Orla no `skydive`: hub com `livre`/`pedido`/`parar`, skill de voz do computador e do modo livre, app de teste `mac/` apagado (o Orla faz esse papel). Tempos de 1 min parado e 3 min no máximo, com `motivo` vindo do Orla e `atividade` para não desligar no meio de um pedido; `/api/conversa/fim` fala o motivo. Testes do CI rodam também no `skydive`; corrigidos o teste de saúde (`livre`, `livre_fim`) e um teste instável do ar-condicionado (`tests/test_ar.py`). README explicando o modo livre sem tecla do Orla. "Conecta no Orla" reconhecido. Este CLAUDE.md criado.
