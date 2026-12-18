"""Casa: luzes, tomadas e o resto do Home Assistant por voz.

Comando claro ("acende a luz da sala", "desliga a tomada do quarto") roda direto, sem IA.
O resto vai para a IA com as ferramentas do Home Assistant. Sem endereço e token, a Kora só
avisa que a casa não está conectada.
"""
from __future__ import annotations

import re

from ..integrations.homeassistant import DOMAIN_HINTS, OFF_RE, ON_RE, QUERY_RE, ha
from . import Ajuste, Ctx, Resposta, Skill

NAO_CONECTADA = "A casa ainda não está conectada. Dá pra conectar no menu Skills."
_APARELHO = re.compile(r"\b(" + "|".join(sorted(set(DOMAIN_HINTS) - {"temperatura", "umidade", "som", "ar"})) +
                       r"|ar condicionado|ar-condicionado|interruptor|lampada|abajur)\b")


def _e_da_casa(t: str) -> bool:
    if not _APARELHO.search(t):
        return False
    return bool(ON_RE.match(t) or OFF_RE.match(t) or QUERY_RE.search(t))


class Casa(Skill):
    id = "casa"
    nome = "Casa (Home Assistant)"
    descricao = "Liga e desliga luzes, tomadas e outros aparelhos da casa pelo Home Assistant."
    exemplos = ["Kora, acende a luz da sala", "Kora, desliga a tomada do quarto", "Kora, a luz da cozinha está acesa?",
                "Kora, apaga todas as luzes"]
    ordem = 80
    ajustes = [
        Ajuste("url", "Endereço do Home Assistant", env="HA_URL", ajuda="Ex.: http://192.168.0.10:8123"),
        Ajuste("token", "Token de acesso", tipo="senha", env="HA_TOKEN",
               ajuda="No Home Assistant: seu perfil > Segurança > Tokens de acesso de longa duração > Criar token."),
    ]

    def reconhece(self, ctx: Ctx) -> bool:
        return _e_da_casa(ctx.t)

    async def responder(self, ctx: Ctx) -> Resposta | None:
        if not ha.enabled:
            return Resposta(NAO_CONECTADA) if _e_da_casa(ctx.t) else None
        direto = await ha.try_direct(ctx.text)
        return Resposta(direto) if direto else None   # o resto vai para a IA com as ferramentas da casa

    def conectada(self) -> bool | None:
        return ha.enabled

    def status(self) -> dict:
        if not ha.enabled:
            return {"pronta": False, "texto": "Precisa conectar: preencha o endereço e o token."}
        n = len(ha.entities)
        return {"pronta": True, "texto": f"Conectada, {n} aparelhos." if n else "Conectada."}

    async def ao_mudar(self) -> None:
        await ha.configurar(self.ajuste("url"), self.ajuste("token"))

    async def desconectar(self) -> None:
        from . import guardar_ajustes
        guardar_ajustes(self, {"_limpar": ["url", "token"]})
        await self.ao_mudar()   # se HA_URL/HA_TOKEN estiverem no .env, eles continuam valendo


SKILL = Casa()
