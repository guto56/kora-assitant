# Licenças das vozes usadas no treino do "Kora"

O treino gera falas sintéticas com estas vozes. **Nenhum áudio vai para o git**: as vozes são baixadas
por `python wakeword/baixar_vozes.py` para `wakeword/dados/vozes/` (fora do git), e o `kora.onnx`
guarda só números aprendidos (o classificador), não áudio nem pedaço de voz.

Conferido no próprio pacote de cada voz (o `MODEL_CARD` que vem dentro do `.tar.gz` do Piper, e o
repositório do Kokoro) em dezembro de 2026.

## Kokoro (modelo e as 54 vozes)

| arquivo | de onde | licença |
|---|---|---|
| `kokoro-v1.0.int8.onnx` | releases do projeto kokoro-onnx no GitHub (`model-files-v1.0`), convertido do Kokoro-82M | Apache-2.0 |
| `voices-v1.0.bin` | idem (vetores de estilo das vozes do Kokoro-82M) | Apache-2.0 |
| pacote `kokoro-onnx` (pip) | PyPI | MIT |

O Kokoro-82M (hexgrad) é publicado com licença Apache-2.0, que permite uso comercial.
As misturas de vozes ("falantes novos") são médias desses vetores, feitas na hora do treino.

## Piper (vozes de várias línguas, falando com fonemas do português)

Releases `v0.0.2` do repositório rhasspy/piper no GitHub. A licença é a dos dados de cada voz,
como está no `MODEL_CARD`:

| voz | uso | licença dos dados (MODEL_CARD) |
|---|---|---|
| pt-br-edresson-low | treino | CC BY 4.0 (TTS-Portuguese-Corpus) |
| en-us-libritts-high (904 falantes) | treino (falantes 0–749), validação (750–799), **teste** (800–903) | CC BY 4.0 (LibriTTS) |
| nl-mls_5809-low | treino | CC BY 4.0 (Multilingual LibriSpeech) |
| pl-mls_6892-low | treino | CC BY 4.0 (Multilingual LibriSpeech) |
| fr-siwis-low | **só teste** | CC BY 4.0 (SIWIS) |
| de-thorsten-low | treino | CC0 (Thorsten-Voice) |
| es-carlfm-x-low | treino | domínio público |
| en-gb-southern_english_female-low | treino | CC BY-SA 4.0 (OpenSLR 83) |
| ca-upc_ona-x-low | treino | CC BY-SA 3.0 ES (UPC Festcat) |

O pacote `piper-tts` (pip) é GPL-3.0; ele só roda no treino, não vai junto com a Kora.

Ficaram de fora de propósito:
- `en-us-ryan-*` (dados CC BY-NC-SA, não comercial) e `it-riccardo_fasol` (licença só "veja o site");
- `es-mls_10246`, `es-mls_9972`, `fr-mls_1840`: com fonemas do português falam arrastado, com pausas enormes.

Atribuição (CC BY): vozes treinadas por Michael Hansen (rhasspy/piper) sobre TTS-Portuguese-Corpus
(Edresson Casanova et al.), LibriTTS (Zen et al., Google), Multilingual LibriSpeech (Pratap et al., Meta)
e SIWIS (Yamagishi et al., Universidade de Edimburgo).

## espeak-ng e MBROLA (opcionais)

- espeak-ng: GPL-3.0, roda só no treino.
- vozes MBROLA br1, br3, br4: livres só para uso **não comercial**. Se um dia for vender o aparelho,
  treine sem MBROLA (é só não instalar) ou só com Kokoro, Piper e gravações próprias.

## Fala real

Não foi usada fala gravada de bancos públicos. A única fala real que entra no treino é a que você
mesmo grava em `/gravar` ou que a caixinha aprende com o uso (fica no seu computador, apagada em 30 dias).
