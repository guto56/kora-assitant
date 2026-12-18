"""Smart Life / Tuya: o cartão com o botão "Conectar conta" (login oficial da Tuya).

Os pedidos por voz desses aparelhos ficam na skill Aparelhos; aqui é só a conta. Sem
TUYA_CLIENT_ID e TUYA_CLIENT_SECRET no .env do dono da Kora, o botão aparece "Indisponível".
"""
from __future__ import annotations

from typing import Any

from ..aparelhos import tuya
from . import Skill
from .oauth import novo_login, volta_do_login


class Tuya(Skill):
    id = "tuya"
    nome = "Smart Life / Tuya"
    descricao = ("Conecta sua conta do app Smart Life ou Tuya Smart: lâmpadas, tomadas, ar e sensores dessas marcas "
                 "passam a obedecer a Kora, até os de outra casa.")
    exemplos = ["Kora, liga o ar do quarto do pai", "Kora, desliga a tomada da varanda", "Kora, luz da cozinha em 50%"]
    ordem = 78
    conta = "oauth"
    no_roteador = False   # os pedidos vão pela skill Aparelhos

    def disponivel(self) -> bool:
        return tuya.conta.disponivel()

    def conectada(self) -> bool | None:
        return tuya.conta.conectada()

    def conta_nome(self) -> str:
        return tuya.conta.conta()

    def status(self) -> dict[str, Any]:
        if not self.disponivel():
            return {"pronta": False, "texto": "Ainda não disponível nesta Kora."}
        if not tuya.conta.conectada():
            return {"pronta": False, "texto": "Conecte sua conta Smart Life ou Tuya Smart."}
        n = len(tuya.conta.dispositivos())
        return {"pronta": True, "texto": f"Conectada, {n} aparelhos." if n else "Conectada."}

    async def conectar(self, base_url: str, extra: dict[str, Any] | None = None) -> str:
        if not self.disponivel():
            raise RuntimeError("A conta Smart Life ainda não está disponível nesta Kora.")
        redirect = f"{base_url}/oauth/{self.id}/callback"
        state, _ = novo_login(self.id, redirect)
        return tuya.conta.url_login(redirect, state)

    async def callback(self, code: str, state: str, base_url: str, params: dict[str, str] | None = None) -> None:
        volta_do_login(self.id, state)
        await tuya.conta.trocar_codigo(code, (params or {}).get("platform_url", ""))
        try:
            await tuya.conta.atualizar(forcar=True)
        except Exception:
            pass

    async def desconectar(self) -> None:
        tuya.conta.desconectar()

    async def ao_mudar(self) -> None:
        if tuya.conta.conectada():
            try:
                await tuya.conta.atualizar(forcar=True)
            except Exception:
                pass


SKILL = Tuya()
