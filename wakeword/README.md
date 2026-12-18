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
   se a frase começa com "Kora" (`wake_check`). Se não começar, foi falso disparo: ela fica quieta.

Só o `kora.onnx` é treinado aqui. Treinar é ensinar a diferença entre "Kora" e todo o resto
(principalmente palavras parecidas: agora, cara, hora, Laura, Cora…).

## De onde vêm as vozes

Tudo sintético, gerado no seu computador, nada baixado:

- **espeak-ng** em português (BR e PT), espanhol e inglês, com ~100 variações de voz
- **MBROLA** br1 a br4, se estiver instalado (soa mais natural que o espeak)
- cada fala passa por mudança de tom, velocidade e "tamanho de garganta", eco de sala de vários tamanhos,
  ruído (ventilador, TV, conversa de fundo, música, chiado), filtro de microfone e volume variado
- negativos: palavras parecidas com "Kora", frases comuns e comandos, "Ko…" cortado, só ruído

As vozes de teste (14 variações do espeak + MBROLA br4) **nunca** entram no treino, então os números
abaixo medem vozes que o modelo não conhece. Mas são vozes sintéticas: com gente de verdade o resultado
muda (normalmente para pior no começo). Por isso a página `/gravar`.

## Números do modelo atual

Medido em vozes **sintéticas** que ficaram fora do treino (14 variantes do espeak-ng e a voz MBROLA br4), não em vozes reais. Ainda não há medição com gente de verdade.

- **Acerto ao vivo:** de 2000 "Kora" ditos no meio de um fluxo contínuo de fala, quantos dispararam.
- **Falsos por hora:** disparos em 1 h de fala sem "Kora". Metade dessa fala são palavras parecidas (agora, cara, hora, Laura, coral…), então é bem mais difícil do que uma casa normal e o número real deve ser menor.

| sensibilidade | limiar | acerto ao vivo | falsos por hora |
|---|---|---|---|
| baixa | 0.9 x1 | 28% | 4 |
| média (padrão) | 0.7 x1 | 50% | 36 |
| alta | 0.5 x1 | 64% | 90 |

Outros pontos da curva estão em `static/device/models/kora.avaliacao.json`. Em duas falas de voz neural (os arquivos de `tests/fixtures/`) o modelo dá nota 0.93 e 0.95, bem acima do limiar.

O modelo é fraco ainda: o espeak tem pouca variedade de vozes e o modelo aprende as vozes do treino mais do que a palavra. O que mais melhora é gravar a sua voz e a da família em `/gravar` e treinar de novo com `--gravacoes`. Os falsos disparos são barrados pela checagem na nuvem: se a transcrição não começa com "Kora", a caixinha não responde, mas cada falso disparo gasta uma transcrição.

## Treinar de novo no Mac

```bash
brew install espeak-ng
cd kora-assitant
python3 -m venv .venv-ww && source .venv-ww/bin/activate
pip install -r wakeword/requirements.txt
python wakeword/kora_ww.py tudo --n-pos 5000 --n-par 5000 --n-fra 4000 --epocas 60
```

Demora uns 30 a 60 minutos e usa uns 10 GB de memória. No fim ele grava `static/device/models/kora.onnx`
e `kora.avaliacao.json` (os números). Recarregue a página da Kora e pronto.

Etapas separadas, se quiser refazer só uma parte: `vozes`, `features`, `treinar`, `avaliar`.
Os dados intermediários ficam em `wakeword/dados/` (fora do git).

## Gravar a sua voz e a da família (o que mais melhora)

1. Rode o servidor (`uvicorn server:app --reload`) e abra http://localhost:8000/gravar
2. Cada pessoa escreve o nome e grava uns **50 "Kora"** e umas **50 frases comuns**. A página mostra o que falar.
   Grave em lugares diferentes da casa, perto e longe, às vezes com TV ou música ligada, às vezes baixinho.
3. Treine de novo com as gravações:

```bash
python wakeword/kora_ww.py tudo --n-pos 5000 --n-par 5000 --n-fra 4000 --epocas 60 --gravacoes wakeword/dados/gravacoes
```

Também dá para gravar em qualquer app e salvar WAV nesta estrutura:
`wakeword/dados/gravacoes/<pessoa>/kora/*.wav` (só o "Kora", até ~1,8 s) e
`wakeword/dados/gravacoes/<pessoa>/outras/*.wav` (qualquer outra coisa).

Se estiver disparando sozinho com alguma coisa (a TV, um nome), grave essa coisa em `outras` e treine de novo.

## Vozes melhores (opcional)

Com vozes neurais do Piper o modelo fica mais robusto. Baixe vozes `.onnx` + `.onnx.json` do Piper
(ex.: `pt_BR-faber-medium`, `pt_BR-cadu-medium`, `pt_BR-jeff-medium`, `pt_BR-edresson-low` e,
para variedade, `en_US-libritts_r-medium`), coloque numa pasta e rode com `--piper <pasta>`
(precisa de `pip install piper-tts`). Isso não foi testado aqui porque o ambiente de treino não
tinha acesso a esses downloads.

## Ajustar no uso

No painel da caixinha: **Sensibilidade** (baixa, média, alta) muda o limiar. Enquanto a própria Kora fala,
o limiar sobe para ela não se acordar sozinha. O motor "reconhecimento do Chrome" fica de reserva.

## No aparelho (ESP32-S3)

O `embedding_model.onnx` é grande demais para o chip. Lá a ideia é treinar um microWakeWord
com as mesmas vozes, os mesmos ruídos e as mesmas gravações da família.

## Licenças

- `melspectrogram.onnx` e `embedding_model.onnx`: openWakeWord / Google, Apache-2.0
  (`static/device/models/LICENSE-openwakeword.txt`)
- vozes MBROLA: livres só para uso não comercial. O `kora.onnx` não guarda áudio, mas se um dia
  for vender o aparelho, treine sem `mbrola` (é só não instalar) ou com Piper e gravações próprias.
