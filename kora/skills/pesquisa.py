"""Pesquisa na web pelo OpenRouter (motor Exa): para o que muda com o tempo (preço, cotação,
notícia, resultado de jogo…). O modelo responde só com o que achou."""
from __future__ import annotations

from .. import config
from . import Ctx, Resposta, Skill


class Pesquisa(Skill):
    id = "pesquisa"
    nome = "Pesquisa na web"
    descricao = ("Para o que muda com o tempo: preços, cotações, notícias, resultados de jogo. Ela responde "
                 "só com o que achou (US$ 0,007 por pesquisa, nos créditos do OpenRouter).")
    exemplos = ["Kora, quanto tá a gasolina?", "Kora, quem ganhou o jogo do Flamengo?", "Kora, notícias do Flamengo"]
    ordem = 90

    def _liga(self) -> bool:
        return config.WEB_SEARCH and bool(config.OPENROUTER_API_KEY)

    def reconhece(self, ctx: Ctx) -> bool:
        from ..router import needs_web
        return needs_web(ctx.text)

    async def responder(self, ctx: Ctx) -> Resposta | None:
        from ..router import needs_web
        if needs_web(ctx.text):
            return Resposta(rota="web")
        return None

    def status(self):
        if not config.WEB_SEARCH:
            return {"pronta": False, "texto": "desligada no .env (KORA_WEB_SEARCH=off)"}
        if not config.OPENROUTER_API_KEY:
            return {"pronta": False, "texto": "falta a OPENROUTER_API_KEY no .env"}
        return {"pronta": True, "texto": f"motor {config.WEB_ENGINE}"}


SKILL = Pesquisa()
