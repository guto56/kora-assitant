"""Matter: a Kora como controlador, pareando aparelhos pelo QR code (ou código de 11 dígitos).

Usa o servidor Matter aberto do projeto matter.js (pacote npm "matter-server", Apache 2.0; é o
sucessor do python-matter-server, arquivado em 2026). A Kora liga ele sozinha, só neste
computador (127.0.0.1:5580), e conversa pela WebSocket dele. Precisa do Node.js 22 ou mais
novo. Quem já roda um servidor Matter pode apontar KORA_MATTER_URL para ele.

Parear:
  - aparelho que já está no Wi-Fi de casa (ou já pareado em outro app, que gera um código para
    "adicionar a outro app"): só o código, pela rede;
  - aparelho novo de fábrica: em geral precisa de Bluetooth (KORA_MATTER_BLUETOOTH=1) e da senha
    do Wi-Fi, que vai para o aparelho; o jeito mais simples é parear primeiro no app do
    fabricante e usar o código de compartilhar.

Variáveis (opcionais): KORA_MATTER_URL, KORA_MATTER_PORTA (5580), KORA_MATTER_VERSAO,
KORA_MATTER_BLUETOOTH.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import time
from typing import Any

from .. import dados
from . import Dispositivo

log = logging.getLogger("kora.matter")

VERSAO = os.getenv("KORA_MATTER_VERSAO", "1.6.2").strip()
PORTA = int(os.getenv("KORA_MATTER_PORTA", "5580") or 5580)
ARQUIVO = "matter.json"          # nomes que a pessoa deu aos aparelhos
ESPERA_SUBIR_S = 180             # primeira vez o npx baixa o servidor

# clusters Matter (números da especificação)
ONOFF, LEVEL, BASIC, DOORLOCK, COVER, THERMOSTAT, FAN, COLOR = 6, 8, 40, 257, 258, 513, 514, 768

ERROS = {
    "not-discovered": "Não achei o aparelho. Confira se ele está ligado, perto e no modo de parear "
                      "(ou gere um código novo no app em que ele já está).",
    "passcode-mismatch": "O código não bateu com o aparelho. Confira os números ou escaneie de novo.",
    "invalid-payload": "Esse código não é de Matter. Ele começa com MT: (QR code) ou tem 11 ou 21 números.",
    "attestation-rejected": "O aparelho não passou na verificação de autenticidade do Matter.",
    "timeout": "O aparelho demorou demais para responder. Tente de novo com ele mais perto do roteador.",
}


def normalizar_codigo(codigo: str) -> str:
    """'3497-011-2332' -> '34970112332'; 'mt:y.k90...' fica como veio (QR code)."""
    c = (codigo or "").strip()
    if c.upper().startswith("MT:"):
        return "MT:" + c[3:].strip()
    digitos = re.sub(r"[\s\-.]", "", c)
    return digitos if re.fullmatch(r"\d{11}|\d{21}", digitos) else ""


def _node_versao() -> tuple[int, int] | None:
    node = shutil.which("node")
    if not node:
        return None
    try:
        v = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip().lstrip("v")
        a, b = v.split(".")[:2]
        return int(a), int(b)
    except Exception:
        return None


class ErroMatter(RuntimeError):
    pass


class Matter:
    def __init__(self) -> None:
        self.url_externa = os.getenv("KORA_MATTER_URL", "").strip()
        self.estado = "parado"            # parado | iniciando | pronto | erro
        self.mensagem = ""
        self.nodes: dict[int, dict[str, Any]] = {}
        self.info: dict[str, Any] = {}
        self._ws: Any = None
        self._leitor: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._esperando: dict[str, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._lock = asyncio.Lock()
        self._tarefa: asyncio.Task | None = None

    @property
    def url(self) -> str:
        return self.url_externa or f"ws://127.0.0.1:{PORTA}/ws"

    # ---------- situação
    def disponivel(self) -> tuple[bool, str]:
        if self.url_externa:
            return True, ""
        v = _node_versao()
        if not v or v < (22, 13) or not shutil.which("npx"):
            return False, "O Matter precisa do Node.js 22 ou mais novo neste computador (no Mac: brew install node)."
        return True, ""

    def usado(self) -> bool:
        """Já pareou algo alguma vez (então liga sozinho quando a Kora sobe)."""
        return bool(self.url_externa) or (dados.caminho("matter") / "servidor").exists()

    def para_menu(self) -> dict[str, Any]:
        ok, motivo = self.disponivel()
        return {"estado": self.estado, "mensagem": self.mensagem, "disponivel": ok, "motivo": motivo,
                "bluetooth": _bluetooth(), "aparelhos": [d.para_menu() for d in self.dispositivos()]}

    # ---------- ligar
    async def iniciar(self) -> None:
        async with self._lock:
            if self._ws is not None and self.estado == "pronto":
                return
            ok, motivo = self.disponivel()
            if not ok:
                raise ErroMatter(motivo)
            self.estado, self.mensagem = "iniciando", "Ligando o Matter…"
            try:
                if not self.url_externa and not await self._conecta():
                    await self._subir()
                if self._ws is None and not await self._conecta():
                    raise ErroMatter("o servidor Matter não respondeu")
                await self._ouvir()
                self.estado, self.mensagem = "pronto", ""
            except Exception as exc:
                self.estado, self.mensagem = "erro", f"O Matter não ligou: {exc}"
                raise ErroMatter(str(exc)) from exc

    def iniciar_fundo(self) -> None:
        if self._tarefa and not self._tarefa.done():
            return

        async def _vai() -> None:
            try:
                await self.iniciar()
            except Exception:
                log.warning("matter: não ligou na subida", exc_info=True)
        self._tarefa = asyncio.get_running_loop().create_task(_vai())

    async def _subir(self) -> None:
        pasta = dados.pasta_privada(dados.caminho("matter"))
        cmd = [shutil.which("npx") or "npx", "--yes", f"matter-server@{VERSAO}",
               "--storage-path", str(pasta / "servidor"), "--listen-address", "127.0.0.1", "--port", str(PORTA),
               "--disable-dashboard", "--default-fabric-label", "Kora", "--log-level", "notice"]
        if _bluetooth():
            cmd.append("--bluetooth-adapter")
            if os.getenv("KORA_MATTER_BLUETOOTH", "").strip() not in ("1", "true", "sim"):
                cmd.append(os.getenv("KORA_MATTER_BLUETOOTH", "").strip())
        logf = open(pasta / "servidor.log", "ab")
        self._proc = await asyncio.create_subprocess_exec(*cmd, stdout=logf, stderr=logf, start_new_session=True)
        logf.close()
        fim = time.monotonic() + ESPERA_SUBIR_S
        while not await self._conecta():
            if self._proc.returncode is not None:
                raise ErroMatter("o servidor Matter fechou ao ligar (veja .kora/matter/servidor.log)")
            if time.monotonic() > fim:
                raise ErroMatter("o servidor Matter demorou demais para ligar")
            await asyncio.sleep(1.5)

    async def _conecta(self) -> bool:
        import websockets
        try:
            self._ws = await websockets.connect(self.url, max_size=None, open_timeout=4)
            self.info = json.loads(await asyncio.wait_for(self._ws.recv(), 10))   # server_info vem primeiro
            return True
        except Exception:
            self._ws = None
            return False

    async def _ouvir(self) -> None:
        self._leitor = asyncio.get_running_loop().create_task(self._ler())
        nodes = await self.comando("start_listening")
        self.nodes = {int(n["node_id"]): n for n in (nodes or [])}

    async def _ler(self) -> None:
        ws = self._ws
        try:
            async for bruto in ws:
                try:
                    msg = json.loads(bruto)
                except ValueError:
                    continue
                if "message_id" in msg:
                    fut = self._esperando.pop(str(msg["message_id"]), None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif "event" in msg:
                    self._evento(msg["event"], msg.get("data"))
        except Exception:
            log.info("matter: conexão caiu", exc_info=True)
        finally:
            for fut in self._esperando.values():
                if not fut.done():
                    fut.set_exception(ErroMatter("a conexão com o Matter caiu"))
            self._esperando.clear()
            if self._ws is ws:
                self._ws = None
                if self.estado == "pronto":
                    self.estado = "parado"

    def _evento(self, nome: str, data: Any) -> None:
        if nome in ("node_added", "node_updated") and isinstance(data, dict):
            self.nodes[int(data["node_id"])] = data
        elif nome == "node_removed":
            self.nodes.pop(int(data), None)
        elif nome == "attribute_updated" and isinstance(data, list) and len(data) == 3:
            n = self.nodes.get(int(data[0]))
            if n is not None:
                n.setdefault("attributes", {})[str(data[1])] = data[2]
        elif nome == "node_event" and isinstance(data, dict):
            pass

    async def comando(self, cmd: str, timeout: float = 60, **args: Any) -> Any:
        if self._ws is None:
            if cmd == "start_listening":
                raise ErroMatter("sem conexão com o Matter")
            await self.iniciar()
        mid = str(next(self._ids))
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._esperando[mid] = fut
        await self._ws.send(json.dumps({"message_id": mid, "command": cmd, "args": args}))
        try:
            r = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self._esperando.pop(mid, None)
            raise ErroMatter(ERROS["timeout"]) from None
        if "error_code" in r:
            raise ErroMatter(ERROS.get(str(r.get("reason") or ""), "") or str(r.get("details") or f"erro {r['error_code']}"))
        return r.get("result")

    async def parar(self) -> None:
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        p, self._proc = self._proc, None
        if p and p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, AttributeError):
                p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 10)
            except asyncio.TimeoutError:
                p.kill()
        self.estado = "parado"

    # ---------- parear
    async def parear(self, codigo: str, wifi_nome: str = "", wifi_senha: str = "") -> Dispositivo:
        c = normalizar_codigo(codigo)
        if not c:
            raise ErroMatter(ERROS["invalid-payload"])
        await self.iniciar()
        try:
            await self.comando("parse_onboarding_payload", timeout=15, code=c)
        except ErroMatter as exc:
            if "não é de Matter" in str(exc) or "invalid" in str(exc).lower():
                raise ErroMatter(ERROS["invalid-payload"]) from None
            raise
        if wifi_nome:
            await self.comando("set_wifi_credentials", timeout=15, ssid=wifi_nome, credentials=wifi_senha)
        antes = set(self.nodes)
        node = await self.comando("commission_with_code", timeout=300, code=c, network_only=not (_bluetooth() and wifi_nome))
        if isinstance(node, dict) and "node_id" in node:
            self.nodes[int(node["node_id"])] = node
        novo = next((n for n in self.nodes if n not in antes), None)
        if novo is None and isinstance(node, dict) and "node_id" in node:
            novo = int(node["node_id"])
        d = self._dispositivo(novo) if novo is not None else None
        if d is None:
            raise ErroMatter("O aparelho pareou, mas não apareceu na lista. Tente Buscar dispositivos.")
        return d

    async def remover(self, node_id: int) -> None:
        await self.comando("remove_node", timeout=60, node_id=int(node_id))
        self.nodes.pop(int(node_id), None)
        nomes = _nomes()
        nomes.pop(str(node_id), None)
        dados.gravar(ARQUIVO, {"nomes": nomes})

    def renomear(self, node_id: int, nome: str) -> None:
        nomes = _nomes()
        nome = re.sub(r"\s+", " ", nome or "").strip()[:60]
        if nome:
            nomes[str(int(node_id))] = nome
        else:
            nomes.pop(str(int(node_id)), None)
        dados.gravar(ARQUIVO, {"nomes": nomes})

    # ---------- aparelhos
    def dispositivos(self) -> list[Dispositivo]:
        return [d for n in sorted(self.nodes) if (d := self._dispositivo(n))]

    def _dispositivo(self, node_id: int) -> Dispositivo | None:
        n = self.nodes.get(int(node_id))
        if not n:
            return None
        attrs: dict[str, Any] = n.get("attributes") or {}
        clusters: dict[int, set[int]] = {}
        for chave in attrs:
            try:
                ep, cl, _ = (int(x) for x in str(chave).split("/"))
            except ValueError:
                continue
            clusters.setdefault(cl, set()).add(ep)

        def ep_de(cl: int) -> int | None:
            eps = sorted(e for e in clusters.get(cl, ()) if e > 0)
            return eps[0] if eps else None

        if ep_de(THERMOSTAT) is not None:
            tipo, ep = "ar", ep_de(THERMOSTAT)
        elif ep_de(COLOR) is not None or (ep_de(LEVEL) is not None and ep_de(ONOFF) is not None):
            tipo, ep = "luz", ep_de(ONOFF)
        elif ep_de(COVER) is not None:
            tipo, ep = "cortina", ep_de(COVER)
        elif ep_de(DOORLOCK) is not None:
            tipo, ep = "fechadura", ep_de(DOORLOCK)
        elif ep_de(FAN) is not None:
            tipo, ep = "ventilador", ep_de(FAN)
        elif ep_de(ONOFF) is not None:
            tipo, ep = "tomada", ep_de(ONOFF)
        else:
            tipo, ep = "sensor", None
        nome = (_nomes().get(str(node_id)) or attrs.get("0/40/5") or attrs.get("0/40/3")
                or f"Aparelho Matter {node_id}")
        ligado = attrs.get(f"{ep}/6/0") if ep is not None and f"{ep}/6/0" in attrs else None
        nivel = attrs.get(f"{ep}/8/0") if ep is not None else None
        brilho = round(int(nivel) * 100 / 254) if isinstance(nivel, (int, float)) and tipo == "luz" else None
        alvo = attrs.get(f"{ep}/513/17") if tipo == "ar" else None   # OccupiedCoolingSetpoint (centésimos de grau)
        d = Dispositivo(id=f"matter:{node_id}", origem="matter", nome=str(nome), tipo=tipo,
                        ligado=bool(ligado) if ligado is not None else None, online=bool(n.get("available", True)),
                        brilho=brilho, temp=round(alvo / 100) if isinstance(alvo, (int, float)) else None)
        d._ep = ep   # type: ignore[attr-defined]
        return d

    async def ligar(self, d: Dispositivo, ligado: bool) -> None:
        node, ep = int(d.id.split(":")[1]), getattr(d, "_ep", None) or 1
        if d.tipo == "ar":
            await self._escrever(node, ep, THERMOSTAT, 28, 3 if ligado else 0)   # SystemMode: 3 frio, 0 desligado
            return
        await self.comando("device_command", node_id=node, endpoint_id=ep, cluster_id=ONOFF,
                           command_name="on" if ligado else "off", payload={})

    async def brilho(self, d: Dispositivo, pct: int) -> None:
        node, ep = int(d.id.split(":")[1]), getattr(d, "_ep", None) or 1
        nivel = max(1, min(254, round(pct * 254 / 100)))
        await self.comando("device_command", node_id=node, endpoint_id=ep, cluster_id=LEVEL,
                           command_name="moveToLevelWithOnOff",
                           payload={"level": nivel, "transitionTime": 0, "optionsMask": 0, "optionsOverride": 0})

    async def temperatura(self, d: Dispositivo, graus: int) -> None:
        node, ep = int(d.id.split(":")[1]), getattr(d, "_ep", None) or 1
        await self._escrever(node, ep, THERMOSTAT, 17, int(graus) * 100)   # OccupiedCoolingSetpoint

    async def _escrever(self, node: int, ep: int, cluster: int, atributo: int, valor: Any) -> None:
        await self.comando("write_attribute", node_id=node, attribute_path=f"{ep}/{cluster}/{atributo}", value=valor)


def _nomes() -> dict[str, str]:
    d = dados.ler(ARQUIVO, {})
    n = d.get("nomes") if isinstance(d, dict) else None
    return dict(n) if isinstance(n, dict) else {}


def _bluetooth() -> bool:
    return os.getenv("KORA_MATTER_BLUETOOTH", "").strip().lower() not in ("", "0", "false", "nao", "não")


servidor = Matter()
