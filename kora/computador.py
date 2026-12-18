"""App do Mac pareado com a Kora (ícone na barra de cima do macOS, pasta mac/).

Por enquanto o app só mostra que a Kora está conectada no computador: ele ainda não executa nada.

Pareamento, como uma TV com o app do celular:
  1. O app abre um WebSocket em /ws/computador e, sem token guardado, pede um código.
  2. O servidor manda um código de 6 dígitos que vale CODIGO_SEGUNDOS. O app mostra.
  3. A pessoa digita o código nos Ajustes do site da Kora (POST /api/computador/vincular, só localhost).
  4. O servidor cria um token, guarda só o hash dele em .kora/computador.json e manda o token pelo
     mesmo WebSocket. O app guarda no Keychain e usa nas próximas vezes ({"t":"oi","token":...}).

Errar o código MAX_TENTATIVAS vezes cancela todos os códigos abertos (o app pede outro sozinho).

"Kora, conecta no meu computador" liga a sessão (kora/skills/computador.py): o app acende o mascote
e mostra a ilha "Kora conectada". "Kora, desconecta" desliga. O menu do app e o site também ligam e
desligam. Quando o último app fecha, a sessão acaba.

Mensagens (JSON, uma por quadro do WebSocket):
  app -> servidor: oi{token,nome,versao} | parear{nome} | novo_codigo | sessao{ativa} | ping | desvincular
  servidor -> app: ok{aparelho,nome,sessao} | token_invalido | codigo{codigo,expira_em} | codigo_cancelado
                   | pareado{token,aparelho} | sessao{ativa,origem} | pong | desvinculado | erro{d}
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from . import dados

log = logging.getLogger("kora.computador")

ARQUIVO = "computador.json"
CODIGO_SEGUNDOS = 300          # o código vale 5 minutos
MAX_TENTATIVAS = 5             # erros seguidos antes de cancelar todos os códigos
MAX_PEDIDOS = 4                # apps esperando código ao mesmo tempo
MAX_APARELHOS = 10
PRIMEIRA_MENSAGEM_S = 10       # o app tem 10 s para dizer quem é
MAX_MENSAGEM = 4096


def _agora() -> float:
    return time.monotonic()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _limpa_nome(nome: Any) -> str:
    t = " ".join(str(nome or "").split())[:60]
    return t or "Mac"


@dataclass
class Conexao:
    """Um app aberto agora. `ws` é o WebSocket do Starlette (ou um falso nos testes)."""
    ws: Any
    nome: str = "Mac"
    aparelho: str = ""                 # vazio enquanto não pareou
    codigo: str = ""
    expira: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def mandar(self, msg: dict[str, Any]) -> bool:
        try:
            async with self.lock:
                await self.ws.send_text(json.dumps(msg, ensure_ascii=False))
            return True
        except Exception:
            return False


class Hub:
    def __init__(self) -> None:
        self.conexoes: list[Conexao] = []
        self.sessao = False
        self.erros = 0
        self._dados: dict[str, Any] | None = None

    # ------------------------------------------------------------ guardado (.kora/computador.json)
    def _carregar(self) -> dict[str, Any]:
        if self._dados is None:
            d = dados.ler(ARQUIVO, {})
            self._dados = {"aparelhos": dict(d.get("aparelhos") or {})}
        return self._dados

    def _salvar(self) -> None:
        dados.gravar(ARQUIVO, self._carregar())

    def recarregar(self) -> None:
        self._dados = None

    def aparelhos(self) -> dict[str, dict[str, Any]]:
        return self._carregar()["aparelhos"]

    # ------------------------------------------------------------ consultas
    def online(self) -> list[Conexao]:
        return [c for c in self.conexoes if c.aparelho]

    def pareados(self) -> int:
        return len(self.aparelhos())

    def resumo(self) -> dict[str, Any]:
        online = {c.aparelho for c in self.online()}
        return {
            "pareados": self.pareados(),
            "online": len(online),
            "sessao": self.sessao,
            "aparelhos": [{"id": i, "nome": a.get("nome", "Mac"), "online": i in online,
                           "pareado_em": a.get("criado", "")} for i, a in self.aparelhos().items()],
        }

    def nome_online(self) -> str:
        on = self.online()
        return on[0].nome if on else ""

    # ------------------------------------------------------------ pareamento
    def _codigo_novo(self) -> str:
        abertos = {c.codigo for c in self.conexoes if c.codigo}
        while True:
            cod = f"{secrets.randbelow(1_000_000):06d}"
            if cod not in abertos:
                return cod

    async def dar_codigo(self, con: Conexao) -> None:
        esperando = [c for c in self.conexoes if c.codigo and c is not con]
        if len(esperando) >= MAX_PEDIDOS:
            await con.mandar({"t": "erro", "d": "muitos apps esperando código"})
            return
        con.codigo = self._codigo_novo()
        con.expira = _agora() + CODIGO_SEGUNDOS
        await con.mandar({"t": "codigo", "codigo": con.codigo, "expira_em": CODIGO_SEGUNDOS})

    async def vincular(self, codigo: str) -> dict[str, Any]:
        """Chamado pelo site. Devolve {"ok": True, "nome": ...} ou levanta ValueError com o motivo."""
        cod = "".join(ch for ch in str(codigo or "") if ch.isdigit())
        agora = _agora()
        achado = None
        if len(cod) == 6:
            for c in self.conexoes:
                if c.codigo and c.expira > agora and hmac.compare_digest(c.codigo, cod):
                    achado = c
                    break
        if not achado:
            self.erros += 1
            if self.erros >= MAX_TENTATIVAS:
                self.erros = 0
                for c in self.conexoes:
                    if c.codigo:
                        c.codigo, c.expira = "", 0.0
                        await c.mandar({"t": "codigo_cancelado"})
                raise ValueError("Errou o código muitas vezes. Peça um código novo no app do Mac.")
            raise ValueError("Código errado ou vencido. Confira o número que aparece no app do Mac.")
        if self.pareados() >= MAX_APARELHOS:
            raise ValueError("Já tem computadores demais pareados. Desvincule algum antes.")
        self.erros = 0
        aparelho = secrets.token_hex(8)
        token = secrets.token_urlsafe(32)
        self.aparelhos()[aparelho] = {"nome": achado.nome, "token": _hash(token),
                                      "criado": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self._salvar()
        achado.codigo, achado.expira, achado.aparelho = "", 0.0, aparelho
        await achado.mandar({"t": "pareado", "token": token, "aparelho": aparelho})
        await achado.mandar({"t": "ok", "aparelho": aparelho, "nome": achado.nome, "sessao": self.sessao})
        log.info("computador pareado: %s", achado.nome)
        return {"ok": True, "nome": achado.nome, "aparelho": aparelho}

    def _por_token(self, token: str) -> str:
        if not token or len(token) > 200:
            return ""
        h = _hash(token)
        for i, a in self.aparelhos().items():
            if hmac.compare_digest(str(a.get("token", "")), h):
                return i
        return ""

    async def desvincular(self, aparelho: str) -> bool:
        if aparelho not in self.aparelhos():
            return False
        self.aparelhos().pop(aparelho, None)
        self._salvar()
        for c in list(self.conexoes):
            if c.aparelho == aparelho:
                await c.mandar({"t": "desvinculado"})
                c.aparelho = ""
                try:
                    await c.ws.close(code=1000)
                except Exception:
                    pass
        await self._sessao_sem_apps()
        return True

    # ------------------------------------------------------------ sessão
    async def definir_sessao(self, ativa: bool, origem: str = "voz") -> int:
        """Liga ou desliga a sessão e avisa todos os apps pareados abertos. Devolve quantos receberam."""
        on = self.online()
        ativa = bool(ativa) and bool(on)
        self.sessao = ativa
        n = 0
        for c in on:
            if await c.mandar({"t": "sessao", "ativa": ativa, "origem": origem}):
                n += 1
        return n

    async def _sessao_sem_apps(self) -> None:
        if self.sessao and not self.online():
            self.sessao = False

    # ------------------------------------------------------------ uma conexão
    async def atender(self, ws) -> None:
        """Conversa com um app, do aceite até fechar."""
        con = Conexao(ws=ws)
        self.conexoes.append(con)
        try:
            primeira = True
            while True:
                try:
                    if primeira:
                        texto = await asyncio.wait_for(ws.receive_text(), PRIMEIRA_MENSAGEM_S)
                    else:
                        texto = await ws.receive_text()
                except asyncio.TimeoutError:
                    await ws.close(code=1008)
                    return
                primeira = False
                if len(texto) > MAX_MENSAGEM:
                    await ws.close(code=1009)
                    return
                try:
                    msg = json.loads(texto)
                    tipo = str(msg.get("t", ""))
                except (ValueError, AttributeError):
                    await con.mandar({"t": "erro", "d": "mensagem inválida"})
                    continue
                await self._mensagem(con, tipo, msg)
        except Exception as exc:   # WebSocketDisconnect e afins: o app fechou
            if exc.__class__.__name__ not in ("WebSocketDisconnect", "ClientDisconnected"):
                log.debug("computador: conexão caiu: %s", exc.__class__.__name__)
        finally:
            if con in self.conexoes:
                self.conexoes.remove(con)
            await self._sessao_sem_apps()

    async def _mensagem(self, con: Conexao, tipo: str, msg: dict[str, Any]) -> None:
        if tipo == "ping":
            await con.mandar({"t": "pong"})
        elif tipo == "oi":
            con.nome = _limpa_nome(msg.get("nome"))
            aparelho = self._por_token(str(msg.get("token") or ""))
            if not aparelho:
                con.aparelho = ""
                await con.mandar({"t": "token_invalido"})
                return
            con.aparelho, con.codigo = aparelho, ""
            a = self.aparelhos()[aparelho]
            if a.get("nome") != con.nome:
                a["nome"] = con.nome
                self._salvar()
            await con.mandar({"t": "ok", "aparelho": aparelho, "nome": con.nome, "sessao": self.sessao})
        elif tipo in ("parear", "novo_codigo"):
            if msg.get("nome"):
                con.nome = _limpa_nome(msg.get("nome"))
            if con.aparelho:
                await con.mandar({"t": "erro", "d": "este app já está pareado"})
                return
            await self.dar_codigo(con)
        elif tipo == "sessao":
            if not con.aparelho:
                await con.mandar({"t": "erro", "d": "pareie o app antes"})
                return
            await self.definir_sessao(bool(msg.get("ativa")), "app")
        elif tipo == "desvincular":
            if con.aparelho:
                await self.desvincular(con.aparelho)
        else:
            await con.mandar({"t": "erro", "d": "não conheço esta mensagem"})


hub = Hub()
