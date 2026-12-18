# Wake word "Kora"

O modelo que acorda a Kora quando alguém fala "Kora". Roda no navegador (`static/device/wakeword.js`)
com ONNX Runtime Web, sem mandar nada para a internet até acordar.

## Como funciona

```
microfone 16 kHz ─► melspectrogram.onnx ─► embedding_model.onnx ─► kora.onnx ─► nota 0..1 a cada 80 ms
                    (openWakeWord)          (fala do Google,        (treinado aqui,
                                             congelado)              ~150 mil números)
```

1. A cada 80 ms a página calcula o mel do áudio novo e um "resumo" da fala (embedding) com o modelo
   do Google, que já sabe ouvir fala em geral.
2. O `kora.onnx` olha os últimos 16 resumos (~2 s) e dá uma nota de 0 a 1 para "acabou de falar Kora".
3. Nota acima do limiar (por 1 ou 2 pedaços seguidos, depende da sensibilidade) e tem fala no VAD: acorda.
4. A caixinha grava o comando junto com o "Kora" e manda para a nuvem. A nuvem transcreve e confere
   se a frase começa com "Kora" (`wake_check`), mas só quando a nota ficou perto do limiar: com folga
   (limiar + 0,03) a nuvem confia no modelo. Se não começar, foi falso disparo: ela fica quieta.

Só o `kora.onnx` é treinado aqui. Treinar é ensinar a diferença entre "Kora" e todo o resto
(principalmente palavras parecidas: agora, cara, hora, Laura, Cora…).

## De onde vêm as vozes

Tudo sintético, gerado no seu computador. As vozes neurais são baixadas uma vez (arquivos abertos do
GitHub, sem conta) por `python wakeword/baixar_vozes.py` para `wakeword/dados/vozes/` (fora do git):

- **Kokoro** (Apache-2.0): 54 vozes prontas. Cada fala usa uma **mistura aleatória de 1 a 3 delas**,
  o que dá um "falante" novo a cada fala, sempre com a pronúncia do português do Brasil (às vezes com
  pronúncia de inglês ou espanhol, para ter sotaque) e velocidade variada.
- **Piper**: 9 vozes de várias línguas falando "Kora" com os fonemas do português, o que dá sotaques
  diferentes. 8 entram no treino (português, inglês com 904 falantes, holandês, polonês, alemão, espanhol,
  catalão, inglês britânico) e a francesa fica guardada só para o teste.
- **espeak-ng** e **MBROLA** br1 a br4, se estiverem instalados (opcional; ~100 variações de voz).
- cada fala passa por mudança de tom, velocidade e "tamanho de garganta", eco de sala de vários tamanhos,
  ruído (ventilador, TV, conversa de fundo, música, chiado), filtro de microfone e volume variado
- positivos: "Kora" sozinho, com pontuação diferente (pergunta, chamado), "ei Kora" e "Kora, que horas são"
  dito de uma vez pela mesma voz
- negativos: palavras parecidas com "Kora" (agora, cara, hora, coral, Laura, Dora, corra, coração, Korea,
  cola, gola, bora, "o cara", "agora não"…), frases comuns e comandos, "Ko…" cortado, só ruído

Licença de cada voz: [LICENCAS-VOZES.md](LICENCAS-VOZES.md).

**Dois conjuntos de teste, com vozes que nunca entram no treino:**
- **espeak/MBROLA:** 14 variações do espeak-ng e a voz MBROLA br4 (o mesmo teste de antes, para comparar);
- **neural:** misturas do Kokoro feitas só com 9 vozes reservadas (pm_santa, ef_dora, im_nicola, bf_emma,
  am_michael, af_sky, hf_beta, jm_kumo, zf_xiaoyi), a voz Piper fr-siwis inteira e os falantes 800 a 903
  da LibriTTS.

Os dois têm tamanho fixo e são gerados uma vez só, para todo modelo ser medido nas mesmas falas.
Mas são vozes sintéticas: com gente de verdade o resultado muda. Por isso a página `/gravar`.

## Números do modelo atual

Medido em vozes **sintéticas** que ficaram fora do treino, não em vozes reais. Ainda não há medição com
gente de verdade.

- **Acerto ao vivo:** de ~2000 "Kora" ditos no meio de um fluxo contínuo de fala, quantos dispararam.
- **Falsos por hora:** disparos em 1 h de fala sem "Kora". Metade dessa fala são palavras parecidas
  (agora, cara, hora, Laura, coral…), então é bem mais difícil do que uma casa normal e o número real
  deve ser menor. Com 1 h de teste, uma diferença de 1 ou 2 falsos por hora é sorte, não diferença real.

O modelo de agora (dezembro de 2026) é uma mistura: 40% do modelo anterior e 60% de três modelos novos
treinados com as vozes Kokoro e Piper. Sozinhos, os novos eram bem melhores nas vozes neurais e um pouco
piores nas do espeak; juntos, ficam iguais ou melhores nos dois testes. Os limiares mudaram um pouco
para cada sensibilidade pegar mais "Kora" sem disparar mais à toa:

| sensibilidade | antes: limiar · espeak · neurais | agora: limiar · espeak · neurais |
|---|---|---|
| baixa | 0.9 · 30%, 6/h · 16%, 9/h | 0.88 · 33%, 6/h · 24%, 8/h |
| média (padrão) | 0.7 · 51%, 32/h · 35%, 42/h | 0.67 · 50%, 30/h · 42%, 42/h |
| alta | 0.5 · 65%, 88/h · 51%, 110/h | 0.42 · 66%, 86/h · 62%, 106/h |

(cada célula: acerto ao vivo, falsos por hora; todos com 1 pedaço de 80 ms acima do limiar). Na média, o
espeak ficou igual (50% contra 51%, diferença de 8 "Kora" em 2000) com 2 falsos a menos por hora, e as
vozes neurais subiram de 35% para 42% com os mesmos falsos. Somando os dois testes (4000 "Kora"):
46% contra 43%, com 72 falsos em 2 h contra 74.

Outros pontos da curva estão em `static/device/models/kora.avaliacao.json` (no topo o teste espeak, em
`neural` o das vozes Kokoro/Piper). Nas duas falas de voz neural de `tests/fixtures/` o modelo dá nota
0.93 e 0.94 (antes 0.94 e 0.95), acima do limiar mais alto (0.88).

O modelo ainda é fraco: são vozes sintéticas, e o modelo aprende as vozes do treino mais do que a palavra.
O que mais melhora é gravar a sua voz e a da família em `/gravar` e treinar de novo com `--gravacoes`.
Os falsos disparos são barrados pela checagem na nuvem: se a transcrição não começa com "Kora", a
caixinha não responde, mas cada falso disparo gasta uma transcrição.

## Treinar de novo no Mac

Não precisa de Homebrew: o Kokoro e o Piper vêm do pip, e as vozes são baixadas por um script.

```bash
cd kora-assitant
python3 -m venv .venv-ww && source .venv-ww/bin/activate
pip install -r wakeword/requirements.txt
python wakeword/baixar_vozes.py          # uma vez: ~600 MB em wakeword/dados/vozes/
python wakeword/kora_ww.py tudo
```

O `tudo` faz as quatro etapas com os valores usados no modelo atual (vozes, features, treinar uma
"comissão" de 3 modelos e juntar, avaliar). No fim ele grava `static/device/models/kora.onnx` e
`kora.avaliacao.json` (os números). Recarregue a página da Kora e pronto. Compare os números novos com
os de antes (o git guarda o `kora.avaliacao.json` anterior) antes de ficar com o modelo novo.

Para misturar o modelo que já existe, como foi feito no atual, acrescente `--junto-com` com o peso dele
(o arquivo é lido antes de ser sobrescrito):

```bash
cp static/device/models/kora.onnx wakeword/dados/kora_anterior.onnx
python wakeword/kora_ww.py tudo --junto-com wakeword/dados/kora_anterior.onnx:0.4
```

Ou junte modelos prontos à mão: `python wakeword/juntar_modelos.py novo.onnx a.onnx:0.4 b.onnx:0.6`.

- Precisa de um Python que tenha `onnxruntime` no pip (o 3.12 ou 3.13 servem; no 3.15 pode ainda não ter).
  O aprendizado com o uso (mais abaixo) não precisa disso: ele roda só com numpy.
- O **espeak-ng é opcional**. Sem ele o treino usa só Kokoro e Piper e o teste espeak/MBROLA é pulado
  (só sai o número do teste neural). Com ele (Linux: `apt install espeak-ng mbrola mbrola-br1 mbrola-br3
  mbrola-br4`), o treino junta mais 4 mil "Kora" do espeak, que são rápidos de gerar.
- Tempo: o que mais demora é o Kokoro falar (umas 15 mil falas). Aqui, com 3 processos, foram ~1 h de
  vozes, ~20 min de features e ~15 min de treino. No Mac a síntese também roda em paralelo, mas as
  features rodam num processo só (mais lento). Memória: uns 6 GB.

Etapas separadas, se quiser refazer só uma parte: `vozes`, `features`, `treinar`, `avaliar`.
Os dados intermediários ficam em `wakeword/dados/` (fora do git). Os dois conjuntos de teste são gerados
uma vez só e reaproveitados (use `--refazer-teste` para gerar de novo).

## Gravar a sua voz e a da família (o que mais melhora)

1. Rode o servidor (`uvicorn server:app --reload`) e abra http://localhost:8000/gravar
2. Cada pessoa escreve o nome e grava uns **50 "Kora"** e umas **50 frases comuns**. A página mostra o que falar.
   Grave em lugares diferentes da casa, perto e longe, às vezes com TV ou música ligada, às vezes baixinho.
3. Treine de novo com as gravações:

```bash
python wakeword/kora_ww.py tudo --gravacoes wakeword/dados/gravacoes
```

Também dá para gravar em qualquer app e salvar WAV nesta estrutura:
`wakeword/dados/gravacoes/<pessoa>/kora/*.wav` (só o "Kora", até ~1,8 s) e
`wakeword/dados/gravacoes/<pessoa>/outras/*.wav` (qualquer outra coisa).

Se estiver disparando sozinho com alguma coisa (a TV, um nome), grave essa coisa em `outras` e treine de novo.

## Aprender com o uso (sozinho)

Você não precisa gravar nada: a caixinha aprende com o dia a dia.

1. **Cada disparo vira exemplo.** Quando o modelo acorda, o áudio já vai para a nuvem e é transcrito.
   O servidor guarda o trecho com um rótulo automático (`kora/aprender.py`):
   - `kora`: a transcrição começa com "Kora" (ou "Cora", "Corra"…), ou o Chrome também ouviu "Kora",
     ou a nota tinha folga e você continuou a conversa logo depois (um pedido sem "Kora" em até 45 s);
   - `provavel`: começa com "Agora?", "Cara,"… com pausa e o modelo deu 80% ou mais (a nuvem costuma
     escrever o "Kora" assim). Entra no treino com meio peso e nunca no teste;
   - `nao`: só o que a checagem barrou de verdade: nota perto do limiar (menos de limiar + 0,03) e nada
     parecido com "Kora" nas primeiras palavras (falso disparo);
   - `duvida`: o resto ("agora não", transcrição vazia, "Kora" no meio da frase, ou nota com folga e o
     texto sem "Kora", em que a Kora respondeu). Trechos antigos de `nao` com nota alta viram `duvida`
     sozinhos quando o servidor sobe. **Dúvida nunca vira
     exemplo de "não é Kora"**: só a fala depois do disparo é usada como fala comum.
2. **O Chrome é o professor.** Com "Chrome conferindo" ligado, o reconhecimento do Chrome fica ouvindo junto.
   Quando ele ouve "Kora" no começo de uma frase e o modelo não acordou (e a Kora não estava falando),
   a caixinha manda esse trecho como `perdido`: um acerto que o modelo deixou passar.
3. **Retreino de madrugada, no próprio Mac.** O servidor que o `./kora.sh` sobe roda
   `python wakeword/aprender.py treinar` uma vez por dia, a partir das 3 h (`KORA_APRENDER_HORA`), com a
   caixinha parada há 10 minutos e com trechos novos. Se o Mac estava dormindo, roda na primeira vez que
   estiver ligado e parado depois disso. Roda com prioridade baixa; a primeira vez demora mais (calcula
   os embeddings de todos os trechos), depois só os trechos novos pesam.
   - 1 em cada 4 trechos (sempre os mesmos) fica separado para o teste e nunca é treinado.
   - Parte do modelo em uso e ajusta só a última parte (o `kora.onnx`), presa perto do modelo atual,
     com 3 versões de cada trecho (normal, baixo com ruído, alto com chiado).
   - Compara o atual e o novo nos trechos de teste e nas falas de `tests/fixtures/`. **Só troca se o novo
     acertar pelo menos o mesmo, disparar no máximo o mesmo e for melhor em alguma coisa.** Com poucos
     trechos (menos de 3 acertos no treino ou 2 de cada no teste), não troca e espera juntar mais.
   - Se você já treinou do zero neste Mac (`kora_ww.py`), ele mistura um pouco daqueles exemplos e confere
     os falsos disparos por hora na fala sintética também.
4. **A caixinha baixa sozinha.** O modelo novo fica em `wakeword/dados/modelo/kora.onnx` e é servido em
   `/api/wakeword/kora.onnx`. A página confere a versão a cada 3 segundos e troca o modelo sem desligar
   (aparece no Registro: "Modelo do “Kora” atualizado").

O que precisa: só `numpy` (`wakeword/requirements-aprender.txt`). O `./kora.sh` confere toda vez que liga (e antes de
religar o servidor) e instala se faltar; se um treino falhou por falta dele, o servidor tenta de novo sozinho quando
ele aparece, com a caixinha parada. A tela só mostra "Preparando o aprendizado…", nunca comando. Os modelos `.onnx` rodam
num leitor próprio em numpy (`wakeword/onnx_numpy.py`), porque o `onnxruntime` demora a sair para cada Python novo
(no 3.15 ainda não tinha). Os embeddings de cada trecho ficam guardados ao lado do áudio (`.emb*.npz`), então só os
trechos novos pesam no retreino; somem junto com o áudio (30 dias ou o botão de apagar).
O resultado de cada treino aparece em **Ajustes → Aprendizado** e em `wakeword/dados/modelo/treino.log`.
"Treinar agora" roda na hora; "Voltar ao modelo original" desfaz o aprendido. Se você treinar do zero de novo
(`kora_ww.py`), o aprendido antigo deixa de valer e o próximo retreino parte do modelo novo.

Privacidade: tudo isso fica em `wakeword/dados/` (fora do git), os trechos são apagados depois de 30 dias e dá
para apagar tudo pelos Ajustes. Detalhes no [README principal](../README.md#a-caixinha-guarda-trechos-de-áudio-para-aprender-o-kora).

## Ajustar no uso

No painel da caixinha: **Sensibilidade** (baixa, média, alta) muda o limiar. Enquanto a própria Kora fala,
o limiar sobe para ela não se acordar sozinha. O motor "reconhecimento do Chrome" fica de reserva.

## No aparelho (ESP32-S3)

O `embedding_model.onnx` é grande demais para o chip. Lá a ideia é treinar um microWakeWord
com as mesmas vozes, os mesmos ruídos e as mesmas gravações da família.

## Licenças

- `melspectrogram.onnx` e `embedding_model.onnx`: openWakeWord / Google, Apache-2.0
  (`static/device/models/LICENSE-openwakeword.txt`)
- Kokoro (Apache-2.0) e as vozes Piper (CC BY, CC BY-SA, CC0, domínio público): detalhes de cada uma em
  [LICENCAS-VOZES.md](LICENCAS-VOZES.md). Nenhum áudio vai para o git.
- vozes MBROLA: livres só para uso não comercial. O `kora.onnx` não guarda áudio, mas se um dia
  for vender o aparelho, treine sem `mbrola` (é só não instalar) ou só com Kokoro, Piper e gravações próprias.
