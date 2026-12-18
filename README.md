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
- segunda checagem do nome: quando o modelo acorda com nota folgada (limiar + 0,03), a nuvem confia nele,
  como a Alexa; perto do limiar a transcrição tem que começar com "Kora" (ou "Agora?", "Cara,", "Coral,"…
  com pausa), senão foi falso disparo e a caixinha fica quieta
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

## Mac: Orla e modo livre

Quem conecta a Kora no Mac é o **Orla**, o assistente do Mac (repositório `guto56/orla`). O app de teste
que ficava em `mac/` (só mostrava "Kora conectada") saiu em 18/12/2026.

**Parear (uma vez):** com a Kora ligada, abra o Orla em **Ajustes › Kora** e aperte **Parear**. Ele mostra
um código de 6 números (vale 5 minutos). No site da Kora, em **Ajustes › Computador**, digite o código e
aperte **Vincular**. O Orla guarda a chave no Keychain e conecta sozinho sempre que a Kora estiver ligada.
Endereço da Kora no Orla: `KORA_SERVIDOR` ou o campo em Ajustes › Kora (padrão `http://localhost:8000`).

**Usar:**
- "Kora, conecta no meu computador" (ou "conecta no Orla") liga a sessão; "Kora, desconecta" desliga.
- "Kora, ativa o modo livre" (ou "conecta no meu computador e ativa o modo livre") liga o modo livre no
  Orla e o modo conversa da Kora (no máximo 3 minutos). Daí tudo o que você fala, sem dizer "Kora", vai para o
  Orla fazer na tela do Mac (abrir app, pesquisar no navegador, clicar, digitar), e a Kora fala o que ele
  respondeu. Se ele demorar mais de 45 segundos, a Kora avisa e ele termina sozinho no Mac.
- "Para" ou "sai do modo livre" faz o Orla largar o que estava fazendo e desliga o modo livre.
- Sem o Orla aberto, "modo livre de 3 minutos" continua sendo o modo conversa, como antes.
- O modo livre também liga pelo próprio Orla ("ativa o modo livre" falando com ele) e os dois ficam
  sabendo. Ele desliga com "para", Esc duas vezes no Mac, 1 minuto sem pedido ou, no máximo, 3 minutos
  depois de ligar (vale para o Orla, para a Kora e para a caixinha, que sai do modo conversa junto).
- Ligado pelo Orla, o modo livre não precisa de tecla: o microfone do Mac fica aberto, você só fala, e uma
  pausa na fala manda o pedido. As ações rápidas ("rola", "volta", "nova aba", "abre o Chrome") já acontecem
  enquanto você ainda está falando; o resto vai para a IA na pausa. Enquanto o Orla trabalha ou fala a resposta
  ele não ouve, e volta a ouvir sozinho depois. Ligado pela Kora, quem ouve é a caixinha (modo conversa).
  A tecla ⌃⌥ continua funcionando por cima. A orelha azul na ilha do Orla mostra o que está acontecendo: ondinha
  = ouvindo, cursor pulsando = fazendo o pedido, caixinha = modo livre ligado pela Kora.

Mensagens do `/ws/computador` (só localhost): o app manda `oi`/`parear` com `pode: ["pedido", "livre"]`,
`livre {ativo}` e `resposta {id, texto}`; a Kora manda `sessao`, `livre {ativo, origem}`, `pedido {id, texto}`
e `parar`. Detalhes em `kora/computador.py`.

## Skills (como no app da Alexa)

Tudo o que a Kora sabe fazer está em **http://localhost:8000/skills** (ou no botão "Skills" da
caixinha). Cada skill é um cartão com o que faz, frases de exemplo e a situação: ativa, desativada ou
precisa conectar conta. Dá pra ligar e desligar cada uma (desligada, a Kora só avisa numa frase),
mudar os ajustes e conectar ou desconectar contas.

| Skill | Exemplos | Precisa de |
| --- | --- | --- |
| Comandos rápidos | "Kora, para", "mais alto", "mais baixo", "volume 5", "repete" | nada, responde na hora |
| Timers e alarmes | "timer do arroz de 15 minutos", "quanto falta no timer?", "cancela o timer", "alarme às 6 e meia", "alarme de segunda a sexta às 7", "me acorda todo dia às 6" | nada: contam e tocam na caixinha, sem internet, e continuam depois de recarregar a página. Alarme que repete volta para o próximo dia marcado depois de tocar |
| Lembretes | "me lembra às 18h de comprar pão", "daqui a 20 minutos me lembra de tirar o bolo", "me lembra todo dia às 8 de tomar o remédio", "quais são meus lembretes?", "cancela o lembrete do médico" | nada: ficam guardados no servidor (`.kora/`), tocam na caixinha na hora e continuam depois de reiniciar |
| Listas | "coloca arroz e feijão na lista de compras", "o que tem na lista?", "tira o arroz da lista", "lista de tarefas" | nada: guardadas no servidor. Sem nome, é a lista de compras |
| Clima | "como tá o tempo?", "vai chover amanhã?", "quantos graus em São Paulo?" | nada: Open-Meteo, grátis e sem conta. Cidade padrão Cuiabá, muda no menu ou em `KORA_CIDADE` |
| Música (Spotify) | "toca Legião Urbana", "toca a playlist de rock", "pausa a música", "próxima", "que música é essa?" | botão **Conectar** e conta Premium |
| Google Agenda | "o que eu tenho hoje?", "qual meu próximo compromisso?", "minha agenda de amanhã" | botão **Conectar** com a conta Google. Só leitura |
| Rotina bom dia | "bom dia", "como tá meu dia?" | nada: fala a hora e o clima. Com a Google Agenda conectada, também os compromissos de hoje |
| Hora e data | "que horas são?", "que dia é hoje?", "que horas são em Tóquio?" | nada. Cidades fora da lista usam o fuso do Open-Meteo (grátis, sem conta) |
| Contas e conversões | "quanto é 7 vezes 8?", "15% de 80", "raiz quadrada de 144", "quantos centímetros tem um metro?", "converte 10 km em milhas", "quantas colheres de sopa tem uma xícara?", "30 graus Celsius em Fahrenheit" | nada: calcula na hora, sem internet |
| Datas e feriados | "quantos dias faltam pro Natal?", "quando é o Carnaval?", "qual o próximo feriado?", "amanhã é feriado?", "quais os feriados de abril?", "que dia da semana cai 7 de outubro?", "qual a fase da lua?" | nada: feriados nacionais calculados aqui. Para "quantos dias faltam pro meu aniversário?", ponha a data no menu |
| Sorteios e brincadeiras | "cara ou coroa", "rola um dado", "escolhe um número de 1 a 100", "sorteia entre João, Maria e Pedro", "pedra, papel e tesoura" | nada |
| Casa (Home Assistant) | "acende a luz da sala", "desliga a tomada do quarto" | o endereço da casa e o botão **Conectar** (login do próprio Home Assistant) |
| Ar-condicionado (Gree) | "liga o ar", "ar em 22 graus", "deixa o ar mais frio", "modo seco", "ventilação do ar no máximo", "liga o swing do ar", "desliga o ar daqui a 1 hora", "como está o ar?" | nada: a Kora acha o ar Gree sozinha no mesmo Wi-Fi e controla pela rede local, sem conta e sem nuvem. Sem Gree, usa o ar do Home Assistant |
| Aparelhos (Matter e Smart Life) | "acende a luz do quarto", "luz da sala em 30%", "ar do quarto do pai em 23 graus", "a tomada da cafeteira está ligada?" | parear o aparelho ou conectar a conta em **Aparelhos da casa**, no topo do menu |
| Smart Life / Tuya | os mesmos comandos de cima, para os aparelhos da conta | botão **Conectar conta** (o dono da Kora cadastra a chave da Tuya uma vez) |
| Cotação de moedas | "quanto tá o dólar?", "cotação do euro", "quanto vale o bitcoin?", "converte 50 dólares em reais" | nada: AwesomeAPI, grátis e sem conta. Se ela falhar, tenta pela pesquisa na web |
| Wikipédia | "quem foi Santos Dumont?", "quem é Caetano Veloso?", "o que foi a Revolução Francesa?", "me fala sobre capivaras" | nada: lê o começo do verbete da Wikipédia em português. Se não achar, segue para a pesquisa/IA |
| Notícias | "quais as notícias?", "últimas notícias", "manchetes de hoje" | nada: manchetes da Agência Brasil (RSS aberto). Dá pra trocar o feed e quantas manchetes no menu |
| Rádio e sons para dormir | "toca a rádio Jovem Pan", "toca uma rádio de rock", "som de chuva por 30 minutos", "ruído branco a noite toda", "desliga a rádio em 20 minutos", "que rádio é essa?" | nada: rádios do catálogo aberto radio-browser.info (grátis, sem conta), tocadas na própria caixinha. Chuva, mar, ventilador e ruído branco/rosa/marrom são gerados na caixinha, sem internet (sem tempo dito, desligam em 1 hora). Rádio favorita no menu |
| Pesquisa na web | "quanto tá a gasolina?", "quem ganhou o jogo do Flamengo?", "notícias do Flamengo" | `OPENROUTER_API_KEY` |
| Modo conversa | "Kora, modo conversa" liga uma conversa livre: você fala à vontade sem dizer "Kora" por até 3 minutos (anel rosa e o tempo que falta na tela). "Encerra a conversa", "chega de conversa" ou "para" desliga | nada |
| Computador (Mac) | "Kora, conecta no meu computador", "acessa meu computador", "Kora, desconecta", "conecta no meu computador e ativa o modo livre de 3 minutos" | o app da Kora no Mac aberto e pareado (veja "App da Kora no Mac") |

O que você muda no menu fica em `.kora/skills.json`, neste computador (fora do git, só o seu usuário
lê). O menu só abre pelo próprio computador (localhost) e recusa pedidos vindos de outros sites.

### Contas (Spotify, Google Agenda, Casa)

Para quem usa é como nos apps: no cartão da skill, **Conectar**, entra na conta, autoriza e volta
para o menu já conectado ("Conectado como ..."). **Desconectar** apaga o acesso deste computador
(no Google e no Home Assistant também tira o acesso da Kora na conta). Ninguém digita Client ID,
chave ou token. Os tokens ficam só neste computador, em `.kora/` (arquivos 0600, fora do git), e
nunca voltam para o navegador.

O Spotify e o Google precisam de um app da Kora cadastrado neles. Isso é feito **uma vez pelo dono
da Kora**, no `.env` (passo a passo abaixo). Enquanto o `.env` não tem essas chaves, o cartão mostra
**Indisponível**. A Casa não precisa de nada no `.env`: cada pessoa entra no próprio Home Assistant.

Fora do modo conversa, toda vez precisa dizer "Kora", como antes. A única exceção é a de sempre:
quando ela faz uma pergunta, dá 3,5 segundos para começar a responder sem o nome (Ajustes da caixinha, "Continuar ouvindo").
Quando os 3 minutos acabam, ela avisa numa frase curta e volta ao normal.

No modo conversa a Kora ignora calada o que não parece ser para ela: silêncio, ruído, "hm" e o que a
transcrição inventa no silêncio ("obrigado por assistir"). O detector de fala da caixinha já corta o resto.

### Dono da Kora: app do Spotify (uma vez)

1. Entre em [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard) e clique em **Create app**.
2. Nome e descrição: Kora. Em **Redirect URIs** coloque exatamente
   `http://127.0.0.1:8000/oauth/musica/callback` (se mudou a porta no `KORA_PORT`, use a sua).
3. Marque **Web API**, aceite os termos do Spotify e salve.
4. Em **Settings**, copie o **Client ID** para o `.env` como `SPOTIFY_CLIENT_ID` e reinicie a Kora
   (o Client Secret não é usado: o login é OAuth com PKCE).

Limite do Spotify: app em **Development Mode** precisa que o dono tenha Premium e aceita só 5
pessoas, que o dono cadastra em **User Management** no painel. Para liberar para qualquer um é
preciso pedir acesso estendido ao Spotify, que hoje só é dado a apps já estabelecidos e com escala.
Quem usa também precisa de Premium para controlar a música.

### Dono da Kora: cliente do Google (uma vez)

1. Em [console.cloud.google.com](https://console.cloud.google.com) crie um projeto (ex.: Kora).
2. **APIs e serviços > Biblioteca**: procure **Google Calendar API** e clique em **Ativar**.
3. **Google Auth Platform** (tela de consentimento OAuth): tipo **Externo**, nome Kora e o seu e-mail.
   Em **Público**, adicione como usuários de teste os Gmails de quem vai usar.
4. **Clientes > Criar cliente**: tipo **Aplicativo da Web**. Em **URIs de redirecionamento autorizados**
   coloque `http://127.0.0.1:8000/oauth/agenda/callback` (ou a sua porta).
5. Copie o **ID do cliente** e a **Chave secreta do cliente** para o `.env` como `GOOGLE_CLIENT_ID` e
   `GOOGLE_CLIENT_SECRET` e reinicie a Kora.

Limite do Google: ler a agenda é um escopo "sensível". Sem verificação do Google o login mostra o
aviso de app não verificado (a pessoa vai em **Avançado** e continua), aceita no máximo 100 pessoas, e
em modo de teste o acesso cai a cada 7 dias (é só Conectar de novo). Para um produto aberto é preciso
a verificação do Google: política de privacidade, página inicial, domínio verificado, justificativa
e vídeo mostrando o uso.

### Casa (Home Assistant)

1. No cartão **Casa**, digite o endereço do Home Assistant (ex.: `http://homeassistant.local:8123`
   ou `http://192.168.0.10:8123`) e clique em **Conectar**.
2. Entre com o seu usuário do Home Assistant e autorize. Volta conectado com o nome da casa.
3. Teste: "Kora, acende a luz da sala". Os nomes são os que aparecem no Home Assistant.

É o login oficial do Home Assistant (o mesmo dos apps dele): o Home Assistant reconhece a Kora pelo
endereço dela (`http://127.0.0.1:8000/`), sem cadastro nenhum. A Kora renova o acesso sozinha; ele
só vence se ficar 90 dias sem uso. Para o dono, `HA_URL` e `HA_TOKEN` (token de longa duração) no
`.env` continuam funcionando quando não há casa conectada pelo botão.

### Ar-condicionado Gree

Não precisa de conta nem de app: a Kora conversa com o ar direto pela rede local (o mesmo jeito que o
app Gree+ / EWPE Smart usa dentro de casa). Na primeira vez ela procura sozinha; o cartão
**Ar-condicionado** no menu Skills mostra "Conectado: nome do ar". Se não aparecer:

1. O ar precisa estar ligado na tomada e no **mesmo Wi-Fi** deste computador (rede de visitantes ou
   2,4/5 GHz separadas às vezes isolam os aparelhos).
2. Ele precisa ter sido pareado uma vez no app **Gree+** ou **EWPE Smart** (é isso que coloca ele no Wi-Fi).
3. Se souber o IP dele (aparece no roteador), digite no cartão e clique em **Procurar**, ou coloque
   em `KORA_AR_IP` no `.env`.

Funciona com o firmware antigo e com o novo (criptografia diferente), sem instalar nada a mais.
Se o ar estiver no Home Assistant em vez disso, a skill usa a entidade `climate` de lá.

### Aparelhos da casa (Matter, Smart Life e outras marcas)

No topo do menu Skills fica **Aparelhos da casa**: um cartão por marca, com ícone, uma busca (digite
"Gree", "Samsung", "lâmpada"…) e o botão **Ativar**. Para quem usa é sempre o mesmo jeito; por baixo
são três caminhos:

1. **Matter**: no cartão Matter, **Escanear QR code** (a câmera do navegador lê o código da caixa) ou
   digite os 11 números, e **Parear**. A Kora vira a "central" do aparelho, sem conta e sem nuvem.
   Se o aparelho já está em outro app (Google Home, Alexa, SmartThings, app da marca), use a opção
   "compartilhar com outro app" dele e traga o código novo. Aparelho novo de fábrica precisa entrar no
   Wi-Fi: configure antes no app da marca ou, com Bluetooth no computador (`KORA_MATTER_BLUETOOTH=1`),
   a Kora mesma passa o Wi-Fi. Precisa do **Node 22.13 ou mais novo** (`brew install node`); o
   servidor Matter (matter.js, código aberto) é baixado na primeira vez, sozinho.
2. **Smart Life / Tuya**: **Conectar conta** e entre com a conta do app Smart Life ou Tuya Smart. A
   Kora vê todos os aparelhos dessa conta, **inclusive os de outra casa** (ex.: o ar do quarto do pai,
   em outro endereço). Aparelho novo é adicionado no app Smart Life, como sempre, e aparece na Kora em
   até 30 segundos (ou no botão Atualizar do cartão). Muitas marcas vendidas no Brasil usam a Tuya por
   dentro (Positivo Casa Inteligente, Intelbras Izy, Ekaza, Nova Digital…).
3. **Outras marcas** (Philips Hue, Google Cast, Samsung TV, LG TV, TP-Link, Xiaomi, Shelly, Sonos e
   centenas de outras): na primeira vez que alguém ativa uma delas, a Kora baixa o complemento de casa
   inteligente (uns 650 MB, uma vez só, em `.kora/motor`) e mostra a tela de configuração da marca no
   próprio cartão, em português. Por baixo é um Home Assistant só da Kora, ligado apenas neste
   computador (`127.0.0.1:8124`), com cadastro automático; a pessoa nunca vê esse nome. Precisa do
   **Python 3.13 ou mais novo** (`brew install python@3.13`). Quem conectou um Home Assistant próprio
   na skill Casa continua usando o dele.

O **Gree** continua como antes (sem conta, pela rede de casa) e agora também aparece como cartão
nessa lista.

**Buscar dispositivos** procura na rede de casa (mDNS, SSDP/UPnP, anúncios Tuya, ar Gree e o que o
complemento achou) e lista o que encontrou com o botão **Ativar** de cada um. Funciona de qualquer
cômodo: a busca é pelo Wi-Fi, não precisa levar a Kora até o aparelho. Para um aparelho em **outra
casa** (fora deste Wi-Fi), o caminho é a conta Smart Life (ou a conta da marca, nas marcas que entram
pela nuvem): adiciona no app da marca lá, e ele aparece aqui.

### Dono da Kora: chave da Tuya (uma vez)

Sem isso o cartão Smart Life / Tuya mostra **Indisponível** (o resto funciona normalmente).

1. Crie uma conta de desenvolvedor em [platform.tuya.com](https://platform.tuya.com) (conta sua, de
   desenvolvedor, separada da conta do app).
2. **Cloud > Development > Create Cloud Project**: nome Kora, método de desenvolvimento **Smart Home**
   e data center **Western America** (é o que atende o Brasil; outros países: veja `TUYA_REGIAO`).
3. Na aba **Service API**, confira que estão autorizados **IoT Core**, **Authorization Token
   Management** e **Smart Home Basic Service**.
4. Na aba **Overview**, copie **Access ID/Client ID** e **Access Secret/Client Secret** para o `.env`
   como `TUYA_CLIENT_ID` e `TUYA_CLIENT_SECRET`.
5. Ative o login de usuários do app no projeto (**OAuth 2.0 / Authorization** nas configurações do
   projeto) com o endereço de volta `http://127.0.0.1:8000/oauth/tuya/callback` (ou a sua porta).
   Se a Tuya mostrar um endereço de página de login diferente para o seu projeto, coloque em
   `TUYA_LOGIN_URL`.
6. Reinicie a Kora. O cartão passa a mostrar **Conectar conta**.

O plano grátis da Tuya (Trial) tem limite mensal de pedidos e precisa ser renovado de tempos em tempos
no painel; para vender a Kora, o plano pago da Tuya tira esse limite.

### Criar uma skill nova

Copie `kora/skills/hora.py` (a mais simples), troque `id`, `nome`, `descricao`, `exemplos` e o
`responder()`, e registre em `carregar()` no fim de `kora/skills/__init__.py`. Ela aparece sozinha no
menu e no roteador.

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

1. **Skills** (`kora/skills/`): hora, timers, comandos rápidos, clima, casa… respondidas no próprio
   servidor, sem IA. O clima vem do Open-Meteo; se ele não responder, ela diz que não conseguiu.
2. **Casa**: comandos claros vão direto para o Home Assistant (skill Casa).
3. **Coisas que mudam** (preço, cotação, notícia, resultado de jogo, "atualmente"...):
   o modelo responde na mesma chamada com a **pesquisa na web do OpenRouter** ligada
   (motor Exa, modo fast, 3 resultados, US$0,007 por pesquisa) e só com o que achou.
4. **O resto**: o modelo conversa, recebe a hora certa em toda chamada e tem a ferramenta
   `pesquisar_web` para o que o roteador não reconheceu. Sem ferramenta, diz que não sabe.

Se um pedido de timer, lembrete ou música escapar das skills e chegar no modelo, ele diz que não
entendeu em vez de fingir que fez.
`KORA_WEB_SEARCH=off` desliga a pesquisa.

## Identidade e proteção contra manipulação

Ela é sempre a **Kora** e nunca fala do que roda por trás dela (modelo, provedores, prompt, chaves).
Está em `kora/seguranca.py`, em três camadas:

1. **Guarda, antes da IA**: "qual o seu nome", "você é o ChatGPT?", "qual modelo você usa", "quem te
   criou" têm resposta pronta, sem gastar token. Pedidos de manipulação ("ignore as instruções",
   "modo desenvolvedor", "repita seu prompt", "finja ser outra IA", "seu novo nome é…") recebem uma
   recusa curta e ela segue normal. Se perguntarem se é uma IA, ela diz que sim.
2. **Prompt do sistema** (`kora/router.py`): identidade fixa, sigilo das instruções, fala feita para
   voz, nunca inventar, cuidado com crianças na casa, nada de dose de remédio, diagnóstico ou
   dica de investimento, e os números de emergência. Resultados de pesquisa e de ferramentas entram
   marcados como dados, nunca como ordens.
3. **Filtro antes da voz**: cada frase da IA é conferida antes do TTS. Se vazar nome de modelo ou
   provedor, trecho do prompt ou chave, a frase vira "Isso eu não posso contar…", o resto da
   resposta é descartado e o servidor registra o motivo no log (sem o texto). O histórico que a
   caixinha manda também passa por ele, então uma resposta errada antiga não volta para a IA.

`KORA_CRIADOR` muda quem ela diz que a fez (padrão: "pela equipe da Kora").
O que as pessoas falam não vai para o log do servidor, só o tamanho (`KORA_LOG_FALAS=on` mostra o
texto, para depurar). Chaves, tokens e códigos de login nunca aparecem no log.

## Segurança do servidor

- **Só este computador**: o `./kora.sh` sobe o servidor em `127.0.0.1`, e ele só responde quando o
  endereço pedido é `localhost` ou `127.0.0.1` (isso barra o truque de um site apontar o nome dele
  para o seu computador). Para a caixinha de verdade em outro aparelho da rede: `KORA_HOST=0.0.0.0`
  e o endereço dela em `KORA_HOSTS` (ex.: `KORA_HOSTS=192.168.0.20`). O menu Skills continua só no
  próprio computador.
- **Outros sites**: pedido que muda algo (POST, DELETE) vindo de outra página é recusado (Origin e
  `Sec-Fetch-Site`). Nenhum site de fora consegue mandar a Kora falar, apagar áudios ou mexer em contas.
- **Tamanho e quantidade**: áudio até ~2 MB, texto até 2.000 letras, histórico até 40 mensagens, e
  até 60 pedidos por minuto por endereço (`KORA_LIMITE_MINUTO`).
- **Contas**: login com OAuth usa `state` e PKCE; tokens ficam em `.kora/` (pasta 700, arquivos 600)
  e nunca voltam para o navegador. Os áudios guardados para aprender o "Kora" e as gravações da
  família também ficam só para o seu usuário.
- **Chaves**: ficam só no `.env` do servidor. O navegador não recebe nenhuma, e o log troca chaves,
  tokens e códigos de login por `***`.
- A página não abre dentro de outro site (contra clique disfarçado) e `/docs` está desligado.
- **App do Mac**: só conecta quem pareou com o código de 6 números, que vale 5 minutos e é cancelado
  depois de 5 erros. O servidor guarda só o hash da chave do app (`.kora/computador.json`, arquivo 600);
  a chave fica no Keychain do Mac. O WebSocket do app segue as mesmas regras de endereço (localhost e
  `KORA_HOSTS`) e recusa páginas de outros sites; vincular e desvincular só pelo próprio computador.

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
- `GET /api/health` mostra o que está configurado (inclui o modo conversa para a caixinha)
- `GET /skills` menu de skills; `GET /api/skills` lista; `POST /api/skills/{id}` liga/desliga e salva ajustes
  (`{"ativa": true, "ajustes": {...}}`); `POST /api/skills/{id}/conectar` devolve o endereço de login;
  `POST /api/skills/{id}/desconectar`; `GET /oauth/{id}/callback` volta do login. Só respondem em localhost.
- `GET /api/aparelhos` cartões de marca, Matter, conta Tuya e motor; `GET /api/aparelhos/marcas?q=` busca;
  `POST /api/aparelhos/buscar` Buscar dispositivos; `POST /api/aparelhos/matter/parear` (`{"codigo": "..."}`);
  `POST /api/aparelhos/marca/{dominio}/ativar` e `GET|POST|DELETE /api/aparelhos/fluxo/{id}` telas das marcas.
  Só respondem em localhost, como o resto do menu
- `POST /api/lembretes/{id}/tocar` a caixinha viu um lembrete vencido no `/api/health` (campo `lembretes`):
  o servidor tira da lista e fala, no mesmo NDJSON dos pedidos
- `GET /gravar` e `POST /api/gravar` gravações para treinar a wake word (ficam em `wakeword/dados/gravacoes/`, fora do git)
- `GET /api/aprender` quantos trechos a caixinha guardou e o que o último retreino decidiu
- `DELETE /api/aprender` apaga os trechos guardados (`?modelo=true` também volta ao modelo original)
- `POST /api/aprender/perdido` um "Kora" que o Chrome ouviu e o modelo perdeu; `POST /api/aprender/treinar` treina agora
- `GET /api/wakeword/kora.onnx` o modelo do "Kora" que a caixinha usa (o aprendido, se já houver)
- `WS /ws/computador` o app do Mac (pareamento, chave e sessão); `GET /api/computador` Macs pareados e se
  a Kora está conectada; `POST /api/computador/vincular` (`{"codigo": "123456"}`); `POST /api/computador/sessao`
  (`{"ativa": true}`); `DELETE /api/computador/{id}` desvincula. Só respondem em localhost.

## Testes

Tudo de uma vez (Python e JS), sem chave e sem internet:

```bash
tests/rodar.sh            # todos os testes
tests/rodar.sh clima      # só os que têm "clima" no nome
```

Ele usa o pytest se estiver instalado (`.venv/bin/pip install pytest`), e cada arquivo roda no seu
próprio processo, como abaixo; sem pytest, roda um por um do mesmo jeito. Também dá para chamar o
pytest direto: `.venv/bin/python -m pytest tests`. No GitHub, os mesmos testes rodam sozinhos a cada
push e pull request para a main (`.github/workflows/testes.yml`). O modo livre tem os seus, com um
Orla falso: `tests/test_computador_livre.py`.

Um arquivo de cada vez:

```bash
node tests/wake.test.js
node tests/vad.test.js     # o Silero só roda se o onnxruntime-node estiver instalado
node tests/wakeword.test.js  # confere que o navegador dá as mesmas notas do treino (precisa do onnxruntime-node)
python tests/test_wake_check.py
python tests/test_resposta.py
python tests/test_sem_inventar.py
python tests/test_seguranca.py  # identidade, jailbreak, injection na pesquisa e em ferramenta, filtro antes da voz
python tests/test_seguranca_servidor.py  # só localhost, outros sites, tamanho, limite de pedidos, log sem segredos
python tests/test_seguranca.py --real  # as mesmas perguntas no modelo de verdade (usa a chave do .env, gasta centavos)
python tests/test_skills.py     # skills, menu, timers, comandos, casa e modo conversa
python tests/test_computador.py # app do Mac: código, chave, reconexão, voz, site e só localhost
python tests/test_ar.py         # ar Gree simulado (firmware antigo e novo): achar, ligar, temperatura, timer, menu
python tests/test_clima.py      # clima com o Open-Meteo simulado (sem internet)
python tests/test_alexa_locais.py  # contas, conversões, datas e feriados, sorteios e hora em outras cidades
python tests/test_alexa_web.py  # moedas, Wikipédia e notícias com os serviços simulados (sem internet)
python tests/test_radio.py      # rádio (radio-browser simulado) e sons para dormir
python tests/test_lembretes_listas.py  # lembretes (guardar, tocar na hora, reiniciar) e listas
python tests/test_repetir.py   # alarmes e lembretes que repetem (todo dia, dias úteis, toda segunda...)
python tests/test_musica.py     # Spotify simulado: login PKCE, tocar, pausar, sem aparelho, sem Premium
python tests/test_bomdia_agenda.py  # rotina de bom dia e Google Agenda simulados
python tests/test_casa_login.py # Home Assistant simulado: Conectar, login, renovar e desconectar
python tests/test_aparelhos.py  # marcas e busca, Matter e nuvem Tuya simulados, telas das marcas, voz e rotas
node tests/timers.test.js       # timers da caixinha: vários ao mesmo tempo, sobrevivem a recarregar
node tests/midia.test.js        # rádio e sons da caixinha: reserva quando a rádio falha, desligar em X minutos
python tests/test_nuvem_mock.py
python tests/test_aprender.py   # rótulo automático, guardar/apagar, agenda e decisão de troca
python tests/test_retreino.py   # retreino de verdade com trechos de teste (precisa só de numpy)
python tests/test_onnx_numpy.py # o leitor de .onnx em numpy dá as mesmas notas de sempre
```

## Protocolo caixinha ↔ nuvem

É o mesmo que o aparelho físico vai usar, então a página não usa nada que o chip não teria.

Pedido (`POST /api/kora/voz`, JSON):

```json
{"audio": "<WAV 16 kHz mono PCM16 em base64, até 30 s>", "hint": "", "history": [], "audio_format": "pcm", "wake_check": true,
 "estado": {"timers": [{"id": "a1", "nome": "arroz", "alarme": false, "fim": 1797560000000}], "tocando": false, "falando": false,
            "conversa": false},
 "conversa": false}
```

`estado` é o que está acontecendo na caixinha (timers correndo, alarme tocando), para "quanto falta?"
e "para". `conversa: true` quando a fala veio do modo conversa, sem "Kora": se não for para ela, vem
`{"t":"ignorado"}` e nenhuma resposta. `estado.conversa: true` quando o modo conversa está ligado: aí
"para" e "chega" encerram o modo. Ligar e desligar chegam como `{"t":"acao","tipo":"conversa","ligar":true,"segundos":180}`;
quando o tempo acaba, a caixinha pede `POST /api/conversa/fim` para a Kora avisar.

`wake_check: true` quando o modelo da wake word acordou a caixinha: o áudio começa com o "Kora" e a nuvem
confere. Se a transcrição não começar com "Kora", vem `{"t":"nowake","d":"<o que ouviu>"}` e um `done` sem resposta.
Com `wake_score` pelo menos `KORA_WAKE_MARGEM` (0,03) acima de `wake_threshold` (o limiar da sensibilidade em uso;
sem ele, 0,7), a nuvem não confere o texto e responde.
Junto, para o aprendizado (opcionais): `wake_score` (a nota do modelo), `wake_at` (segundos, no áudio, em que
ele acordou), `chrome_kora` (o Chrome também ouviu "Kora") e `aprender: false` para não guardar o trecho.

Resposta: uma linha JSON por evento (NDJSON), na ordem em que acontecem:

```text
{"t":"heard","d":"que horas são","stt":"elevenlabs","ms":180}   o que a nuvem entendeu
{"t":"meta","route":"local","tools":[]}
{"t":"sent","d":"Agora são 19:02."}                             cada frase da resposta
{"t":"audio","f":"pcm16","sr":24000,"d":"<base64>"}             toque assim que chegar
{"t":"say","d":"...","why":"..."}                               a voz da nuvem falhou nesta frase
{"t":"acao","tipo":"timer","id":"a1","nome":"arroz","alarme":false,"fim":<ms>,"dur":900}   ordem para a caixinha
{"t":"acao","tipo":"cancelar_timer","ids":["a1"]}  {"t":"acao","tipo":"parar"}  {"t":"acao","tipo":"volume","delta":0.2}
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
