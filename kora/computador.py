"""App do Mac pareado com a Kora: o Orla (assistente do Mac, repositório guto56/orla, Ajustes › Kora).

Antes era um app de teste em mac/ (só mostrava "Kora conectada"). Desde 18/12 quem pareia é o Orla, e ele
executa: no modo livre a Kora manda o que a pessoa falou e o Orla faz na tela do Mac (clica, digita, pesquisa).

Pareamento, como uma TV com o app do celular:
  1. O app abre um WebSocket em /ws/computador e, sem token guardado, pede um código.
  2. O servidor manda um código de 6 dígitos que vale CODIGO_SEGUNDOS. O app mostra.
  3. A pessoa digita o código nos Ajustes do site da Kora (POST /api/computador/vincular, só localhost).
  4. O servidor cria um token, guarda só o hash dele em .kora/computador.json e manda o token pelo
     mesmo WebSocket. O app guarda no Keychain e usa nas próximas vezes ({"t":"oi","token":...}).

Errar o código MAX_TENTATIVAS vezes cancela todos os códigos abertos (codigo_cancelado: o Orla volta ao "Parear" e
a pessoa pede outro código lá; ele não pede sozinho). O Orla não usa novo_codigo, sessao nem o ping daqui (usa o
ping do próprio WebSocket a cada 15 s).

"Kora, conecta no meu computador" liga a sessão (kora/skills/computador.py): o app acende o mascote
e mostra a ilha "Kora conectada". "Kora, desconecta" desliga. O menu do app e o site também ligam e
desligam. Quando o último app fecha, a sessão acaba.

Modo livre (18/12): "Kora, ativa o modo livre" liga no Orla; enquanto está ligado, o que a pessoa fala
vira um pedido{id,texto} para o Orla, que faz na tela e devolve resposta{id,texto} para a Kora falar.
"Para" manda parar{} e desliga. O Orla também avisa livre{ativo} quando liga ou desliga por lá (voz no Mac,
Esc duas vezes, tempo). Só apps que dizem pode:["pedido"] no oi/parear recebem pedidos.
Tempo (18/12, igual ao Orla e à caixinha): desliga sozinho com LIVRE_PARADO_S sem pedido (o Orla manda
atividade{} enquanto a pessoa pede direto a ele ou ele ainda está fazendo) e no máximo LIVRE_MAX_S depois de ligar.
Resposta atrasada (19/12): pedido que passa dos ESPERA_RESPOSTA_S continua no Mac; a Kora diz que ainda está fazendo e,
quando a resposta chega, guarda em `avisos` (vai no /api/health) e a caixinha fala sozinha (POST /api/aviso/{id}/falar).
Enquanto isso o pedido conta como em andamento (`ocupado`), para o minuto parado e os 3 minutos não cortarem no meio.

Mensagens (JSON, uma por quadro do WebSocket):
  app -> servidor: oi{token,nome,versao,pode} | parear{nome,pode} | novo_codigo | sessao{ativa} | ping
                   | desvincular | livre{ativo,motivo?} | resposta{id,texto} | atividade
  servidor -> app: ok{aparelho,nome,sessao,livre} | token_invalido | codigo{codigo,expira_em} | codigo_cancelado
                   | pareado{token,aparelho} | sessao{ativa,origem} | pong | desvinculado | erro{d}
                   | livre{ativo,origem} | pedido{id,texto,livre} | parar{}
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
MAX_PEDIDO = 1000              # caracteres de um pedido para o Orla
ESPERA_RESPOSTA_S = 45         # quanto a Kora espera o Orla terminar antes de dizer que ainda está fazendo
LIVRE_PARADO_S = 60            # modo livre: 1 minuto sem pedido desliga
LIVRE_MAX_S = 180              # modo livre: no máximo 3 minutos ligado (como o modo conversa da caixinha)
LIVRE_FREIO_S = 300            # pedido em andamento passa dos 3 minutos e termina, mas não dos 5 (como no Orla)
AVISO_VALE_S = 600             # resposta que chegou depois dos 45 s: a caixinha fala em até 10 minutos
MAX_AVISOS = 3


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
    pode: frozenset[str] = frozenset()   # o que o app sabe fazer além de mostrar a conexão ("pedido")
    apresentou: bool = False           # disse quem é (oi/parear): um Orla aberto, mesmo sem pareamento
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
        self.livre = False             # modo livre: o que a pessoa fala vai para o Orla fazer na tela
        self.livre_fim = ""            # por que o último modo livre acabou ("parado", "tempo", "voz", "app"...)
        self._livre_desde = 0.0
        self._livre_ultimo = 0.0
        self._ocupado = 0               # pedidos esperando resposta do Orla agora
        self._relogio: asyncio.Task | None = None
        self.erros = 0
        self._dados: dict[str, Any] | None = None
        self._esperando: dict[str, asyncio.Future] = {}
        self._atrasados: dict[str, float] = {}   # pedidos que passaram dos 45 s e o Orla ainda está fazendo
        self.avisos: list[dict[str, Any]] = []   # respostas atrasadas que a caixinha ainda vai falar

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

    def sem_pareamento(self) -> list[Conexao]:
        """Apps abertos que disseram quem são mas não estão pareados (19/12: o Orla sem token, depois que o token
        mudou para o segredos.dat, ficava calado e a Kora dizia "o Orla não está aberto")."""
        return [c for c in self.conexoes if c.apresentou and not c.aparelho]

    def situacao(self) -> str:
        """Como está a ligação, para a frase certa: "online" (Orla pareado e aberto), "sem_par" (nenhum pareamento
        que valha: nada pareado ou um Orla aberto sem pareamento), "fechado" (pareado, Orla fechado) ou "antigo"
        (pareado e aberto, mas é um app que não faz pedidos)."""
        if self.executores():
            return "online"
        if self.online():
            return "antigo"
        if not self.pareados() or self.sem_pareamento():
            return "sem_par"
        return "fechado"

    def resumo(self) -> dict[str, Any]:
        online = {c.aparelho for c in self.online()}
        return {
            "pareados": self.pareados(),
            "online": len(online),
            "sem_pareamento": len(self.sem_pareamento()),
            "situacao": self.situacao(),
            "sessao": self.sessao,
            "livre": self.livre,
            "livre_fim": self.livre_fim,
            "avisos": [{"id": a["id"], "texto": a["texto"]} for a in self.avisos_validos()],
            "aparelhos": [{"id": i, "nome": a.get("nome", "Mac"), "online": i in online,
                           "pareado_em": a.get("criado", "")} for i, a in self.aparelhos().items()],
        }

    def executores(self) -> list[Conexao]:
        """Apps pareados e abertos que executam pedidos (o Orla)."""
        return [c for c in self.online() if "pedido" in c.pode]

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
        # 19/12: parear de novo o mesmo Mac deixava o pareamento velho na lista, "offline" para sempre
        online = {c.aparelho for c in self.online()}
        for velho, a in list(self.aparelhos().items()):
            if a.get("nome") == achado.nome and velho not in online:
                self.aparelhos().pop(velho, None)
        self.aparelhos()[aparelho] = {"nome": achado.nome, "token": _hash(token),
                                      "criado": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self._salvar()
        achado.codigo, achado.expira, achado.aparelho = "", 0.0, aparelho
        await achado.mandar({"t": "pareado", "token": token, "aparelho": aparelho})
        await achado.mandar({"t": "ok", "aparelho": aparelho, "nome": achado.nome, "sessao": self.sessao,
                             "livre": self.livre})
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
        if not ativa:              # sem sessão não tem modo livre (o Orla desliga o dele ao receber sessao false)
            if self.livre:
                self.livre_fim = "sessao"
            self.livre = False
            self._largar_pedidos()
        n = 0
        for c in on:
            if await c.mandar({"t": "sessao", "ativa": ativa, "origem": origem}):
                n += 1
        return n

    async def _sessao_sem_apps(self) -> None:
        if self.sessao and not self.online():
            self.sessao = False
        if not self.sessao or not self.executores():
            if self.livre:
                self.livre_fim = "sem_orla"
            self.livre = False
            self._largar_pedidos()
        if not self.executores():
            self._atrasados.clear()        # o Orla fechou: o que estava fazendo não volta mais

    # ------------------------------------------------------------ modo livre (Orla)
    async def definir_livre(self, ativo: bool, origem: str = "voz", menos: Conexao | None = None) -> int:
        """Liga ou desliga o modo livre e avisa os apps que executam (menos quem avisou). Ligar liga a
        sessão junto. Devolve quantos apps executam (0 = não deu para ligar)."""
        execs = self.executores()
        ativo = bool(ativo) and bool(execs)
        if ativo and not self.sessao:
            await self.definir_sessao(True, origem)
        agora = _agora()
        if ativo and not self.livre:
            self._livre_desde = agora
            self.livre_fim = ""
            self._ligar_relogio()
        if ativo:
            self._livre_ultimo = agora
        elif self.livre:
            self.livre_fim = origem
        self.livre = ativo
        if not ativo:
            self._largar_pedidos()
        for c in execs:
            if c is not menos:
                await c.mandar({"t": "livre", "ativo": ativo, "origem": origem})
        return len(execs)

    async def pedir(self, texto: str, espera: float = ESPERA_RESPOSTA_S) -> str | None:
        """Manda o pedido para o Orla e espera a resposta dele. None = não terminou a tempo (ele continua
        fazendo e mostra o resultado no Mac). "" = não tinha Orla aberto ou ele parou."""
        execs = self.executores()
        texto = " ".join(str(texto or "").split())[:MAX_PEDIDO]
        if not execs or not texto:
            return ""
        pid = secrets.token_hex(6)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._esperando[pid] = fut
        self.atividade()
        self._ocupado += 1
        try:
            # "livre": o Orla sabe se é um pedido solto (desliga o modo livre dele ao terminar) ou do modo livre
            if not await execs[0].mandar({"t": "pedido", "id": pid, "texto": texto, "livre": self.livre}):
                return ""
            try:
                return await asyncio.wait_for(asyncio.shield(fut), espera)
            except asyncio.TimeoutError:
                # o Orla continua no Mac: a resposta dele vira um aviso que a caixinha fala depois
                self._atrasados[pid] = _agora()
                return None
        finally:
            self._ocupado -= 1
            self.atividade()
            self._esperando.pop(pid, None)

    # ------------------------------------------------------------ respostas atrasadas
    def _atrasados_validos(self) -> dict[str, float]:
        agora = _agora()
        for pid, desde in list(self._atrasados.items()):
            if agora - desde > LIVRE_FREIO_S:
                self._atrasados.pop(pid, None)
        return self._atrasados

    def ocupado(self) -> int:
        """Pedidos que o Orla ainda está fazendo: os que a Kora espera agora e os que passaram dos 45 s."""
        return self._ocupado + len(self._atrasados_validos())

    def avisos_validos(self) -> list[dict[str, Any]]:
        agora = _agora()
        self.avisos = [a for a in self.avisos if agora - a["em"] <= AVISO_VALE_S]
        return self.avisos

    def entregar_aviso(self, aid: str) -> str:
        """A caixinha vai falar o aviso: sai da lista. "" = já foi entregue (duas abas) ou venceu."""
        for a in self.avisos_validos():
            if a["id"] == aid:
                self.avisos.remove(a)
                return a["texto"]
        return ""

    def _resposta_atrasada(self, pid: str, texto: str) -> None:
        self._atrasados.pop(pid, None)
        self.atividade()
        if not texto or texto in ("Parei.", "Parei"):     # parou (Esc×2, "para"): não tem o que avisar
            return
        self.avisos.append({"id": pid, "texto": texto, "em": _agora()})
        del self.avisos[:-MAX_AVISOS]
        log.info("computador: resposta atrasada guardada para a caixinha falar")

    # ------------------------------------------------------------ tempo do modo livre
    def atividade(self) -> None:
        """Um pedido chegou ou o Orla ainda está fazendo: o minuto sem pedido recomeça."""
        if self.livre:
            self._livre_ultimo = _agora()

    async def conferir_tempo(self) -> str:
        """Desliga o modo livre se passou o minuto sem pedido ou os 3 minutos. Devolve o motivo ("" = segue)."""
        if not self.livre:
            return ""
        agora = _agora()
        motivo = ""
        ocupado = self.ocupado()
        if agora - self._livre_desde >= LIVRE_MAX_S:
            # 18/12: pedido em andamento termina antes de desligar (até o freio de 5 minutos)
            if ocupado and agora - self._livre_desde < LIVRE_FREIO_S:
                return ""
            motivo = "tempo"
        elif not ocupado and agora - self._livre_ultimo >= LIVRE_PARADO_S:
            motivo = "parado"
        if motivo:
            log.info("computador: modo livre desligado (%s)", motivo)
            if ocupado:
                await self.parar()
            await self.definir_livre(False, motivo)
        return motivo

    def _ligar_relogio(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:     # sem loop (teste síncrono): só o conferir_tempo manual
            self._relogio = None
            return
        if self._relogio and not self._relogio.done() and self._relogio.get_loop() is loop:
            return
        self._relogio = loop.create_task(self._vigiar())

    async def _vigiar(self) -> None:
        try:
            while self.livre:
                await asyncio.sleep(1)
                await self.conferir_tempo()
        except asyncio.CancelledError:
            pass
        except Exception as exc:   # o relógio nunca derruba o servidor
            log.warning("computador: relógio do modo livre: %s", exc.__class__.__name__)

    async def parar(self) -> None:
        """"Para": o Orla larga o que estava fazendo."""
        for c in self.executores():
            await c.mandar({"t": "parar"})
        self._largar_pedidos()
        self._atrasados.clear()

    def _largar_pedidos(self) -> None:
        for fut in self._esperando.values():
            if not fut.done():
                fut.set_result("")
        self._esperando.clear()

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
            con.pode = _pode(msg.get("pode"))
            con.apresentou = True
            aparelho = self._por_token(str(msg.get("token") or ""))
            if not aparelho:
                # sem token (ou token velho): o app continua aberto, sem pareamento, e a Kora sabe dizer isso
                con.aparelho = ""
                await con.mandar({"t": "token_invalido"})
                return
            con.aparelho, con.codigo = aparelho, ""
            a = self.aparelhos()[aparelho]
            if a.get("nome") != con.nome:
                a["nome"] = con.nome
                self._salvar()
            await con.mandar({"t": "ok", "aparelho": aparelho, "nome": con.nome, "sessao": self.sessao,
                              "livre": self.livre and "pedido" in con.pode})
        elif tipo in ("parear", "novo_codigo"):
            con.apresentou = True
            if msg.get("nome"):
                con.nome = _limpa_nome(msg.get("nome"))
            if "pode" in msg:
                con.pode = _pode(msg.get("pode"))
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
        elif tipo == "livre":
            if not con.aparelho or "pedido" not in con.pode:
                await con.mandar({"t": "erro", "d": "este app não executa pedidos"})
                return
            motivo = str(msg.get("motivo") or "")
            await self.definir_livre(bool(msg.get("ativo")), motivo if motivo in ("parado", "tempo") else "app", menos=con)
        elif tipo == "atividade":
            if con.aparelho and "pedido" in con.pode:
                self.atividade()
        elif tipo == "resposta":
            pid = str(msg.get("id") or "")
            texto = " ".join(str(msg.get("texto") or "").split())[:MAX_PEDIDO]
            fut = self._esperando.get(pid)
            if not con.aparelho or "pedido" not in con.pode:
                return
            if fut and not fut.done():
                fut.set_result(texto)
            elif pid in self._atrasados:
                self._resposta_atrasada(pid, texto)
        else:
            await con.mandar({"t": "erro", "d": "não conheço esta mensagem"})


def _pode(v: Any) -> frozenset[str]:
    if not isinstance(v, (list, tuple)):
        return frozenset()
    return frozenset(str(x)[:20] for x in v[:10])


hub = Hub()
