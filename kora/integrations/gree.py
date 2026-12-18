"""Ar-condicionado Gree pela rede de casa, sem nuvem, sem conta e sem chave.

Os aparelhos Gree com Wi-Fi (os que pareiam no app Gree+ ou EWPE Smart) aceitam comandos na
rede local por UDP, porta 7000, com JSON cifrado em AES. O protocolo é o mesmo que o
Home Assistant usa na integração Gree:

  1. procurar: manda {"t":"scan"} em broadcast; cada ar responde com nome e MAC (cifrado com a
     chave genérica);
  2. vincular ("bind"): pede a chave do aparelho; ele devolve uma chave só dele;
  3. "status" lê o estado (colunas Pow, Mod, SetTem...) e "cmd" muda (opt + p).

Firmware antigo cifra com AES-ECB; firmware novo (desde ~2022) usa AES-GCM com outra chave
genérica. A Kora tenta os dois e guarda qual o aparelho aceitou.
Referência do protocolo: github.com/tomikaa87/gree-remote (documentação aberta).
A criptografia está em aes.py, em Python puro (nenhuma dependência nova).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import socket
from dataclasses import asdict, dataclass
from typing import Any

from . import aes

log = logging.getLogger("kora.gree")

PORTA = 7000
CHAVE_V1 = b"a3K8Bx%2r8Y7#xDh"          # chave genérica do firmware antigo (ECB)
CHAVE_V2 = b"{yxAHAY_Lm6pbC/<"          # chave genérica do firmware novo (GCM)
NONCE_V2 = bytes.fromhex("5440784449675a516c5e6313")
AAD_V2 = b"qualcomm-test"

# O que a Kora lê do aparelho. Aparelho que não tem uma coluna simplesmente não manda.
COLUNAS = ["Pow", "Mod", "SetTem", "WdSpd", "SwUpDn", "SwingLfRig", "Tur", "Quiet", "SwhSlp", "SlpMod",
           "TemUn", "TemSen", "Lig", "Blo", "Health", "Air", "SvSt", "TemRec"]


class SemResposta(Exception):
    """O ar não respondeu (desligado da tomada, outro Wi-Fi, IP mudou)."""


@dataclass
class Aparelho:
    ip: str
    mac: str
    nome: str = ""
    versao: int = 1          # 1 = ECB (antigo), 2 = GCM (novo)
    chave: str = ""          # chave do aparelho, dada no bind (fica só em .kora/)
    porta: int = 0

    def para_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def de_dict(cls, d: dict[str, Any]) -> "Aparelho | None":
        try:
            return cls(ip=str(d["ip"]), mac=str(d["mac"]), nome=str(d.get("nome") or ""),
                       versao=int(d.get("versao") or 1), chave=str(d.get("chave") or ""),
                       porta=int(d.get("porta") or 0))
        except (KeyError, TypeError, ValueError):
            return None

    @property
    def destino(self) -> tuple[str, int]:
        return self.ip, self.porta or PORTA


# ---------------------------------------------------------------- cifra
def cifrar(obj: dict[str, Any], chave: bytes, versao: int) -> dict[str, str]:
    texto = json.dumps(obj, separators=(",", ":")).encode()
    if versao == 2:
        cifrado, tag = aes.gcm_cifrar(chave, NONCE_V2, texto, AAD_V2)
        return {"pack": base64.b64encode(cifrado).decode(), "tag": base64.b64encode(tag).decode()}
    return {"pack": base64.b64encode(aes.ecb_cifrar(chave, texto)).decode()}


def decifrar(pack: str, chave: bytes, versao: int, tag: str | None = None) -> dict[str, Any]:
    bruto = base64.b64decode(pack)
    if versao == 2:
        if not tag:
            raise ValueError("sem tag")
        texto = aes.gcm_decifrar(chave, NONCE_V2, bruto, base64.b64decode(tag), AAD_V2)
    else:
        texto = aes.ecb_decifrar(chave, bruto)
    s = texto.decode("utf-8", "ignore")
    s = s[: s.rindex("}") + 1]   # alguns aparelhos preenchem o fim com lixo
    obj = json.loads(s)
    if not isinstance(obj, dict):
        raise ValueError("pacote não é objeto")
    return obj


def _decifrar_qualquer(env: dict[str, Any], chave: bytes | None, versao: int | None) -> tuple[dict[str, Any], int]:
    """Decifra o "pack" de uma resposta. Sem versão conhecida, tenta a antiga e a nova."""
    pack, tag = env.get("pack"), env.get("tag")
    if not isinstance(pack, str):
        raise ValueError("sem pack")
    versoes = [versao] if versao else ([2, 1] if tag else [1, 2])
    erro: Exception = ValueError("não decifrou")
    for v in versoes:
        try:
            return decifrar(pack, chave or (CHAVE_V2 if v == 2 else CHAVE_V1), v, tag), v
        except Exception as exc:  # noqa: BLE001
            erro = exc
    raise erro


# ---------------------------------------------------------------- UDP
class _Escuta(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.fila: asyncio.Queue[tuple[bytes, tuple[str, int]]] = asyncio.Queue()
        self.transporte: asyncio.DatagramTransport | None = None

    def connection_made(self, transport) -> None:  # type: ignore[override]
        self.transporte = transport

    def datagram_received(self, data: bytes, addr) -> None:  # type: ignore[override]
        self.fila.put_nowait((data, addr))

    def error_received(self, exc: Exception) -> None:
        log.debug("gree udp: %s", exc)


async def _abrir() -> _Escuta:
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", 0))
    sock.setblocking(False)
    _, prot = await loop.create_datagram_endpoint(_Escuta, sock=sock)
    return prot


async def _respostas(prot: _Escuta, ate: float):
    loop = asyncio.get_running_loop()
    while True:
        falta = ate - loop.time()
        if falta <= 0:
            return
        try:
            data, addr = await asyncio.wait_for(prot.fila.get(), falta)
        except asyncio.TimeoutError:
            return
        try:
            env = json.loads(data)
        except ValueError:
            continue
        if isinstance(env, dict):
            yield env, addr


def broadcasts() -> list[str]:
    """Para onde mandar a procura: o broadcast geral e o da rede deste computador (/24)."""
    alvos = ["255.255.255.255"]
    ips: set[str] = set()
    for destino in ("10.255.255.255", "192.168.255.255", "8.8.8.8"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((destino, 1))   # UDP: não manda nada, só descobre o IP de saída
            ips.add(s.getsockname()[0])
        except OSError:
            pass
        finally:
            s.close()
    for ip in sorted(ips):
        partes = ip.split(".")
        if len(partes) == 4 and not ip.startswith("127."):
            alvos.append(".".join(partes[:3] + ["255"]))
    return alvos


async def procurar(alvos: list[str] | None = None, espera: float = 2.5) -> list[Aparelho]:
    """Procura os ares Gree na rede. `alvos`: IPs para perguntar direto (sem broadcast)."""
    prot = await _abrir()
    achados: dict[str, Aparelho] = {}
    try:
        loop = asyncio.get_running_loop()
        for alvo in (alvos or broadcasts()):
            try:
                prot.transporte.sendto(b'{"t":"scan"}', (alvo, PORTA))
            except OSError as exc:
                log.debug("gree: procura em %s falhou: %s", alvo, exc)
        async for env, addr in _respostas(prot, loop.time() + espera):
            try:
                pack, versao = _decifrar_qualquer(env, None, None)
            except Exception:  # noqa: BLE001
                continue
            if str(pack.get("t", "")).lower() != "dev":
                continue
            mac = str(pack.get("mac") or env.get("cid") or "")
            if not mac or mac in achados:
                continue
            nome = str(pack.get("name") or "").strip()
            achados[mac] = Aparelho(ip=addr[0], mac=mac, nome=nome, versao=versao,
                                    porta=addr[1] if addr[1] != PORTA else 0)
            if alvos and len(achados) >= len(alvos):
                break
    finally:
        prot.transporte.close()
    return list(achados.values())


async def vincular(ap: Aparelho, espera: float = 2.0) -> Aparelho:
    """Pede a chave do aparelho ("bind"). Tenta primeiro a versão que respondeu à procura."""
    for versao in (ap.versao, 2 if ap.versao == 1 else 1):
        chave_gen = CHAVE_V2 if versao == 2 else CHAVE_V1
        env = {"cid": "app", "i": 1, "t": "pack", "uid": 0, "tcid": ap.mac,
               **cifrar({"mac": ap.mac, "t": "bind", "uid": 0}, chave_gen, versao)}
        prot = await _abrir()
        try:
            prot.transporte.sendto(json.dumps(env).encode(), ap.destino)
            loop = asyncio.get_running_loop()
            async for resp, _addr in _respostas(prot, loop.time() + espera):
                try:
                    pack = decifrar(resp.get("pack", ""), chave_gen, versao, resp.get("tag"))
                except Exception:  # noqa: BLE001
                    continue
                if str(pack.get("t", "")).lower() == "bindok" and pack.get("key"):
                    ap.chave, ap.versao = str(pack["key"]), versao
                    return ap
        finally:
            prot.transporte.close()
    raise SemResposta("o ar não aceitou conectar")


async def _pedir(ap: Aparelho, pack: dict[str, Any], esperado: tuple[str, ...],
                 espera: float = 2.0, tentativas: int = 2) -> dict[str, Any]:
    if not ap.chave:
        raise SemResposta("sem chave")
    chave = ap.chave.encode()
    env = {"cid": "app", "i": 0, "t": "pack", "uid": 0, "tcid": ap.mac, **cifrar(pack, chave, ap.versao)}
    dados = json.dumps(env).encode()
    prot = await _abrir()
    try:
        loop = asyncio.get_running_loop()
        for _ in range(tentativas):
            prot.transporte.sendto(dados, ap.destino)
            async for resp, _addr in _respostas(prot, loop.time() + espera):
                try:
                    p = decifrar(resp.get("pack", ""), chave, ap.versao, resp.get("tag"))
                except Exception:  # noqa: BLE001
                    continue
                if str(p.get("t", "")).lower() in esperado:
                    return p
    finally:
        prot.transporte.close()
    raise SemResposta("o ar não respondeu")


async def estado(ap: Aparelho) -> dict[str, Any]:
    p = await _pedir(ap, {"cols": COLUNAS, "mac": ap.mac, "t": "status"}, ("dat",))
    cols, dat = p.get("cols") or [], p.get("dat") or []
    return {c: v for c, v in zip(cols, dat)}


async def mandar(ap: Aparelho, valores: dict[str, Any]) -> dict[str, Any]:
    """Muda o que estiver em `valores` ({"Pow": 1, "SetTem": 22}). Devolve o que o ar confirmou."""
    opt, p = list(valores), list(valores.values())
    r = await _pedir(ap, {"opt": opt, "p": p, "t": "cmd"}, ("res",))
    vals = r.get("val") or r.get("p") or p   # alguns firmwares devolvem só "p"
    return {c: v for c, v in zip(r.get("opt") or opt, vals)}


def temperatura_ambiente(st: dict[str, Any]) -> int | None:
    """TemSen vem com +40 na maioria dos aparelhos (65 = 25 °C); 0 = sem sensor."""
    v = st.get("TemSen")
    if not isinstance(v, (int, float)) or v <= 0:
        return None
    v = v - 40 if v > 40 else v
    return int(v) if 0 < v < 50 else None
