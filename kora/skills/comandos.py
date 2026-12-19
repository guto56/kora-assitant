"""Comandos rápidos: "para", "mais alto", "mais baixo", "volume 5", "repete".

Respondem na hora, sem passar pelo modelo. Quem executa é a caixinha: a nuvem só manda a
ordem ({"t":"acao","tipo":"parar"} etc.), como o aparelho físico vai receber.
"""
from __future__ import annotations

import re

from . import Ctx, Resposta, Skill

STOP = re.compile(r"^(para|pare|parar|chega|silencio|cancela|cancelar|cala a boca|fica quieta|quieta|stop|"
                  r"pode parar|para de falar|esquece|deixa pra la|deixa|ok para|ta bom para|para tudo|para com isso|chega disso)$")
# Com alarme, timer ou lembrete tocando: "desliga o alarme", "para o timer"…
STOP_TOQUE = re.compile(r"^(para|pare|desliga|desligar|chega|silencia|cala)( o| a)? (alarme|timer|despertador|lembrete|"
                        r"temporizador|barulho|som)$")
MAIS = re.compile(r"^((aumenta|aumentar|sobe|subir|aumente)( o| a)? (volume|som)( um pouco)?|mais alto|fala mais alto|"
                  r"aumenta|mais volume)$")
MENOS = re.compile(r"^((abaixa|abaixar|diminui|diminuir|baixa|baixar|abaixe|diminua)( o| a)? (volume|som)( um pouco)?|"
                   r"mais baixo|fala mais baixo|abaixa|diminui|menos volume)$")
VOLUME_N = re.compile(r"^(?:coloca |poe |bota |deixa )?(?:o )?volume (?:no |em |para |pra |a )?(\d{1,3}|maximo|minimo)(?: por cento|%)?$")
# 19/12: respostas curtas sem IA (antes ia para o modelo e voltava "De nada! Se precisar de algo, é só chamar.")
OBRIGADO = re.compile(r"^(?:(?:muito|muitissimo) )?(?:obrigad[oa]|brigad[oa]|valeu|vlw|obg|agradeco|grat[oa])"
                      r"(?: (?:kora|cora|core|viu|mesmo|demais|pela ajuda|por tudo))*$")
TCHAU = re.compile(r"^(?:tchau|xau|ate mais|ate logo|ate depois|falou|nada|nada nao|nao nada|nao e nada|"
                   r"deixa quieto|esquece isso|nao precisa|nao precisa mais)(?: (?:kora|cora|core))?$")
# "pausa" com rádio ou som tocando na caixinha: a rádio não pausa, para (antes ia para o Spotify e respondia que
# ele não está conectado).
PAUSA = re.compile(r"^(?:pausa|pausar|pause|da pausa|da um pause|pausa (?:a|o) (?:radio|som|musica|audio))$")
REPETE = re.compile(r"^(repete|repita|fala de novo|o que voce disse|como|o que|hein|repete por favor|pode repetir)$")

_NUM = {"zero": 0, "um": 1, "dois": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8,
        "nove": 9, "dez": 10, "cem": 100}


def _volume_n(t: str) -> float | None:
    for w, n in _NUM.items():
        t = re.sub(rf"\b{w}\b", str(n), t)
    m = VOLUME_N.match(t)
    if not m:
        return None
    v = m.group(1)
    if v == "maximo":
        return 1.0
    if v == "minimo":
        return 0.1
    n = int(v)
    return max(0.05, min(1.0, n / 10 if n <= 10 else n / 100))


class Comandos(Skill):
    id = "comandos"
    nome = "Comandos rápidos"
    descricao = "Para, volume e repetir. Respondem na hora, sem usar a IA."
    exemplos = ["Kora, para", "Kora, mais alto", "Kora, mais baixo", "Kora, volume 5", "Kora, repete"]
    ordem = 10

    def reconhece(self, ctx: Ctx) -> bool:
        t = ctx.t
        return bool(STOP.match(t) or OBRIGADO.match(t) or TCHAU.match(t) or MAIS.match(t) or MENOS.match(t) or REPETE.match(t)
                    or _volume_n(t) is not None)

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = ctx.t
        tocando = bool(ctx.estado.get("tocando"))
        if STOP.match(t) or (STOP_TOQUE.match(t) and tocando):
            acoes = [{"tipo": "parar"}]
            if not tocando and not ctx.estado.get("falando") and not ctx.estado.get("midia"):
                # nada tocando na caixinha (nem rádio/som): "Kora, para" também pausa a música, como a Alexa
                from . import get
                musica = get("musica")
                if musica and musica.ativa() and hasattr(musica, "pausar_se_tocando"):
                    await musica.pausar_se_tocando()
            return Resposta("", acoes)
        if PAUSA.match(t) and ctx.estado.get("midia"):
            return Resposta("", [{"tipo": "parar"}])
        if OBRIGADO.match(t):
            return Resposta("De nada!")
        if TCHAU.match(t):
            # a caixinha fala "Não entendi" quando não há fala nem ação, então sempre diz algo curto
            return Resposta("Até mais!" if re.match(r"(tchau|xau|ate|falou)", t) else "Tá bom.")
        if MAIS.match(t):
            return Resposta("", [{"tipo": "volume", "delta": 0.2}])
        if MENOS.match(t):
            return Resposta("", [{"tipo": "volume", "delta": -0.2}])
        v = _volume_n(t)
        if v is not None:
            return Resposta("", [{"tipo": "volume", "valor": round(v, 2)}])
        if REPETE.match(t):
            return Resposta(ctx.ultima_resposta() or "Ainda não falei nada.")
        return None


SKILL = Comandos()
