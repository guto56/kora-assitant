"""Botão "Buscar dispositivos": procura aparelhos na rede de casa, de qualquer cômodo.

A Kora não precisa estar perto do aparelho: basta os dois estarem no mesmo Wi-Fi. Em ~5 s ela
pergunta na rede de vários jeitos ao mesmo tempo e diz o que achou e de qual marca é:
  - mDNS / Bonjour (Hue, Chromecast, HomeKit, Matter, Shelly, ESPHome, impressoras…)
  - SSDP / UPnP (TVs Samsung e LG, Roku, Sonos…)
  - anúncios Tuya na rede (UDP 6666/6667, os aparelhos se anunciam a cada ~5 s)
  - ar Gree (a mesma procura da skill do ar)
  - aparelhos Matter já pareados e o que o motor achou sozinho

Só olha a rede local; nada sai para a internet.
"""
from __future__ import annotations

import ast
import asyncio
import hashlib
import ipaddress
import json
import logging
import re
import socket
import struct
from dataclasses import asdict, dataclass, field
from typing import Any

from ..integrations import aes

log = logging.getLogger("kora.descoberta")

MDNS = ("224.0.0.251", 5353)
SSDP = ("239.255.255.250", 1900)
ESPERA_S = 4.0

# serviço mDNS -> marca do catálogo (o motor, se instalado, completa com a lista dele)
SERVICOS = {
    "_hue._tcp": "hue", "_googlecast._tcp": "cast", "_sonos._tcp": "sonos", "_hap._tcp": "homekit_controller",
    "_hap._udp": "homekit_controller", "_airplay._tcp": "apple_tv", "_androidtvremote2._tcp": "androidtv_remote",
    "_matterc._udp": "matter", "_matter._tcp": "matter", "_shelly._tcp": "shelly", "_nanoleafapi._tcp": "nanoleaf",
    "_miio._udp": "xiaomi_miio", "_esphomelib._tcp": "esphome", "_ewelink._tcp": "sonoff", "_wled._tcp": "wled",
    "_yeelight._tcp": "yeelight", "_lifx._tcp": "lifx", "_roku._tcp": "roku", "_daikin._tcp": "daikin",
    "_ipp._tcp": "ipp", "_spotify-connect._tcp": "spotify", "_elg._tcp": "elgato",
}
# trecho do SSDP (ST/USN/SERVER/fabricante) -> marca
SSDP_MARCAS = [
    (r"roku:ecp|roku", "roku"), (r"samsung|remotecontrolreceiver|tizen", "samsungtv"),
    (r"webos|lge|lg electronics", "webostv"), (r"sonos", "sonos"), (r"philips hue|ipbridge", "hue"),
    (r"denon|marantz|heos", "denonavr"), (r"yamaha", "yamaha_musiccast"), (r"wemo|belkin", "wemo"),
    (r"dial-multiscreen|chromecast", "cast"),
]
TUYA_CHAVE = hashlib.md5(b"yGAdlopoPVldABfn").digest()


@dataclass
class Achado:
    marca: str                 # id do catálogo (ou domínio do motor)
    nome: str
    ip: str = ""
    como: str = ""             # mdns | ssdp | tuya | gree | matter | motor
    detalhe: str = ""
    flow_id: str = ""          # o motor achou e espera confirmação
    extra: dict[str, Any] = field(default_factory=dict)

    def para_menu(self) -> dict[str, Any]:
        d = asdict(self)
        extra = d.pop("extra", None) or {}
        if extra.get("id"):
            d["aparelho_id"] = extra["id"]
        return d


# ---------------------------------------------------------------- DNS (mDNS) bem simples
def _nome_dns(nome: str) -> bytes:
    out = b""
    for parte in nome.strip(".").split("."):
        b = parte.encode()
        out += bytes([len(b)]) + b
    return out + b"\x00"


def pergunta_mdns(servicos: list[str], qid: int = 0x4b52) -> bytes:
    """Pergunta PTR para cada serviço (porta de origem comum = resposta direta para nós)."""
    cab = struct.pack("!HHHHHH", qid, 0, len(servicos), 0, 0, 0)
    corpo = b"".join(_nome_dns(s + ".local") + struct.pack("!HH", 12, 1) for s in servicos)
    return cab + corpo


def _ler_nome(pkt: bytes, pos: int, saltos: int = 0) -> tuple[str, int]:
    partes = []
    while True:
        if pos >= len(pkt) or saltos > 20:
            raise ValueError("nome DNS quebrado")
        n = pkt[pos]
        if n == 0:
            return ".".join(partes), pos + 1
        if n & 0xC0 == 0xC0:
            ponteiro = struct.unpack("!H", pkt[pos:pos + 2])[0] & 0x3FFF
            resto, _ = _ler_nome(pkt, ponteiro, saltos + 1)
            if resto:
                partes.append(resto)
            return ".".join(partes), pos + 2
        partes.append(pkt[pos + 1:pos + 1 + n].decode("utf-8", "replace"))
        pos += 1 + n


def ler_resposta_mdns(pkt: bytes) -> list[dict[str, Any]]:
    """Registros de uma resposta: [{tipo: PTR|SRV|TXT|A, nome, valor}]."""
    _, _, qd, an, ns, ar = struct.unpack("!HHHHHH", pkt[:12])
    pos = 12
    for _ in range(qd):
        _, pos = _ler_nome(pkt, pos)
        pos += 4
    out = []
    for _ in range(an + ns + ar):
        nome, pos = _ler_nome(pkt, pos)
        tipo, _, _, tam = struct.unpack("!HHIH", pkt[pos:pos + 10])
        pos += 10
        dado = pkt[pos:pos + tam]
        if tipo == 12:
            out.append({"tipo": "PTR", "nome": nome, "valor": _ler_nome(pkt, pos)[0]})
        elif tipo == 33:
            out.append({"tipo": "SRV", "nome": nome, "valor": _ler_nome(pkt, pos + 6)[0],
                        "porta": struct.unpack("!H", dado[4:6])[0]})
        elif tipo == 16:
            txt, i = {}, 0
            while i < len(dado):
                n = dado[i]
                item = dado[i + 1:i + 1 + n].decode("utf-8", "replace")
                k, _, v = item.partition("=")
                txt[k.lower()] = v
                i += 1 + n
            out.append({"tipo": "TXT", "nome": nome, "valor": txt})
        elif tipo == 1 and tam == 4:
            out.append({"tipo": "A", "nome": nome, "valor": socket.inet_ntoa(dado)})
        pos += tam
    return out


class _Coleta(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.pacotes: list[tuple[bytes, str]] = []

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        if len(self.pacotes) < 2000:
            self.pacotes.append((data, addr[0]))


async def _udp(destino: tuple[str, int], mensagens: list[bytes], espera: float, porta_local: int = 0,
               broadcast: bool = False) -> list[tuple[bytes, str]]:
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if broadcast:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    sock.bind(("", porta_local))
    sock.setblocking(False)
    transporte, prot = await loop.create_datagram_endpoint(_Coleta, sock=sock)
    try:
        for m in mensagens:
            try:
                transporte.sendto(m, destino)
            except OSError:
                pass
        await asyncio.sleep(espera)
    finally:
        transporte.close()
    return prot.pacotes


def _mapa_servicos() -> dict[str, str]:
    """Serviços conhecidos; com o motor instalado, soma os ~400 que ele reconhece."""
    mapa = dict(SERVICOS)
    from .motor import _pasta_ha
    base = _pasta_ha()
    if base:
        try:
            arvore = ast.parse((base / "generated" / "zeroconf.py").read_text("utf-8"))
            for no in arvore.body:
                if isinstance(no, ast.AnnAssign | ast.Assign) and getattr(getattr(no, "target", None) or no.targets[0], "id", "") == "ZEROCONF":
                    for tipo, regras in ast.literal_eval(no.value).items():
                        t = tipo.removesuffix(".local.").removesuffix(".local")
                        if regras and t not in mapa:
                            mapa[t] = regras[0].get("domain", "")
        except Exception:
            log.warning("descoberta: não leu a lista do motor", exc_info=True)
    return mapa


async def buscar_mdns(espera: float = ESPERA_S) -> list[Achado]:
    mapa = _mapa_servicos()
    servicos = list(mapa)
    msgs = [pergunta_mdns(servicos[i:i + 30], 0x4b00 + i) for i in range(0, len(servicos), 30)]
    pacotes = await _udp(MDNS, msgs, espera)
    return achados_mdns(pacotes, mapa)


def achados_mdns(pacotes: list[tuple[bytes, str]], mapa: dict[str, str] | None = None) -> list[Achado]:
    mapa = mapa or SERVICOS
    out: dict[tuple[str, str], Achado] = {}
    for pkt, ip in pacotes:
        try:
            regs = ler_resposta_mdns(pkt)
        except Exception:
            continue
        txts = {r["nome"]: r["valor"] for r in regs if r["tipo"] == "TXT"}
        for r in regs:
            if r["tipo"] != "PTR":
                continue
            servico = r["nome"].removesuffix(".local")
            marca = mapa.get(servico)
            if not marca:
                continue
            instancia = r["valor"]
            nome = instancia.split("." + servico)[0] if "." + servico in instancia else instancia.split(".")[0]
            txt = txts.get(instancia, {})
            nome = txt.get("fn") or txt.get("md") or txt.get("dn") or nome   # Cast manda o nome em fn
            chave = (marca, ip)
            if chave not in out:
                out[chave] = Achado(marca=marca, nome=_limpo(nome), ip=ip, como="mdns", detalhe=servico,
                                    extra={"txt": txt})
    return list(out.values())


# ---------------------------------------------------------------- SSDP
M_SEARCH = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
            "MX: 2\r\nST: ssdp:all\r\n\r\n").encode()


def ler_ssdp(pkt: bytes) -> dict[str, str]:
    linhas = pkt.decode("utf-8", "replace").split("\r\n")
    cab = {}
    for l in linhas[1:]:
        k, _, v = l.partition(":")
        if k:
            cab[k.strip().lower()] = v.strip()
    return cab


def achados_ssdp(pacotes: list[tuple[bytes, str]]) -> list[Achado]:
    out: dict[tuple[str, str], Achado] = {}
    for pkt, ip in pacotes:
        cab = ler_ssdp(pkt)
        texto = " ".join([cab.get("st", ""), cab.get("usn", ""), cab.get("server", "")]).lower()
        for padrao, marca in SSDP_MARCAS:
            if re.search(padrao, texto):
                chave = (marca, ip)
                if chave not in out:
                    out[chave] = Achado(marca=marca, nome="", ip=ip, como="ssdp", detalhe=cab.get("server", "")[:80],
                                        extra={"location": cab.get("location", "")})
                break
    return list(out.values())


async def _nome_upnp(a: Achado) -> None:
    """Lê o nome amigável ("TV da sala") na descrição UPnP do próprio aparelho, só na rede local."""
    import httpx
    loc = a.extra.get("location", "")
    m = re.match(r"^http://([\d.]+)(:\d+)?/", loc)
    if not m or not _local(m.group(1)) or m.group(1) != a.ip:
        return
    try:
        async with httpx.AsyncClient(timeout=1.5) as c:
            r = await c.get(loc)
        xml = r.text[:20000]
        nome = re.search(r"<friendlyName>([^<]{1,80})</friendlyName>", xml)
        fab = re.search(r"<manufacturer>([^<]{1,60})</manufacturer>", xml)
        if nome:
            a.nome = _limpo(nome.group(1))
        if fab:
            a.detalhe = fab.group(1)
    except Exception:
        pass


async def buscar_ssdp(espera: float = ESPERA_S) -> list[Achado]:
    achados = achados_ssdp(await _udp(SSDP, [M_SEARCH, M_SEARCH], espera))
    await asyncio.gather(*(_nome_upnp(a) for a in achados[:20]))
    return achados


# ---------------------------------------------------------------- Tuya na rede
def ler_tuya(pkt: bytes) -> dict[str, Any] | None:
    """Anúncio de um aparelho Tuya (protocolo 3.1 em texto, 3.3 cifrado com a chave pública)."""
    if len(pkt) < 28 or pkt[:4] != b"\x00\x00\x55\xaa" or pkt[-4:] != b"\x00\x00\xaa\x55":
        return None
    tamanho = struct.unpack("!I", pkt[12:16])[0]
    corpo = pkt[16:16 + tamanho - 8]   # tira o CRC e o final
    if corpo[:4] == b"\x00\x00\x00\x00":   # código de retorno
        corpo = corpo[4:]
    for tentativa in ("texto", "aes"):
        try:
            bruto = corpo if tentativa == "texto" else aes.ecb_decifrar(TUYA_CHAVE, corpo)
            if tentativa == "aes" and bruto and 1 <= bruto[-1] <= 16:   # tira o preenchimento PKCS7
                bruto = bruto[:-bruto[-1]]
            j = json.loads(bruto.decode("utf-8").strip("\x00"))
            if isinstance(j, dict) and j.get("gwId"):
                return j
        except Exception:
            continue
    return None


async def buscar_tuya(espera: float = 5.5) -> list[Achado]:
    out: dict[str, Achado] = {}

    async def ouvir(porta: int) -> None:
        try:
            pacotes = await _udp(("255.255.255.255", porta), [], espera, porta_local=porta, broadcast=True)
        except OSError:
            log.info("descoberta: porta %s ocupada, pulando anúncios Tuya nela", porta)
            return
        for pkt, ip in pacotes:
            j = ler_tuya(pkt)
            if j:
                out.setdefault(j["gwId"], Achado(marca="tuya", nome="Aparelho Tuya", ip=j.get("ip") or ip, como="tuya",
                                                 detalhe=f"versão {j.get('version', '?')}", extra={"id": j["gwId"]}))
    await asyncio.gather(ouvir(6666), ouvir(6667))
    return list(out.values())


# ---------------------------------------------------------------- juntando tudo
def _local(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def _limpo(nome: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f<>]", "", nome or "")).strip()[:60]


async def _gree() -> list[Achado]:
    from ..integrations import gree
    try:
        aps = await gree.procurar(espera=2.5)
    except Exception:
        return []
    return [Achado(marca="gree", nome=(a.nome if a.nome and not re.fullmatch(r"[0-9a-fA-F]{12}", a.nome) else "Ar Gree"),
                   ip=a.ip, como="gree") for a in aps]


async def _motor() -> list[Achado]:
    from .motor import motor
    out = []
    for f in await motor.descobertos():
        out.append(Achado(marca=f["dominio"], nome=f.get("nome") or "", como="motor", flow_id=f.get("flow_id") or ""))
    return out


async def buscar() -> dict[str, Any]:
    """Procura tudo ao mesmo tempo. Devolve {"achados": [...], "erros": [...]}, um aparelho por linha."""
    tarefas = {"mdns": buscar_mdns(), "ssdp": buscar_ssdp(), "tuya": buscar_tuya(), "gree": _gree(), "motor": _motor()}
    res = await asyncio.gather(*tarefas.values(), return_exceptions=True)
    achados: list[Achado] = []
    erros = []
    for nome, r in zip(tarefas, res):
        if isinstance(r, BaseException):
            log.warning("descoberta %s: %s", nome, r)
            erros.append(nome)
        else:
            achados.extend(r)
    # um aparelho só uma vez por marca+IP (o motor e o mDNS podem achar a mesma ponte Hue)
    unicos: dict[tuple[str, str], Achado] = {}
    for a in achados:
        chave = (a.marca, a.ip or a.flow_id or a.nome)
        atual = unicos.get(chave)
        if atual is None or (a.flow_id and not atual.flow_id):
            unicos[chave] = a
    # Matter já pareado
    from .matter import servidor
    lista = [a.para_menu() for a in unicos.values()]
    for d in servidor.dispositivos():
        lista.append({"marca": "matter", "nome": d.nome, "ip": "", "como": "matter", "detalhe": "já pareado",
                      "flow_id": "", "ja_conectado": True})
    from .tuya import conta
    if conta.conectada():
        try:
            await conta.atualizar(forcar=True)
            ids_nuvem = {d.id.split(":", 1)[1] for d in conta.dispositivos()}
            for item in lista:
                if item["marca"] == "tuya" and item.get("aparelho_id"):
                    item["ja_conectado"] = item["aparelho_id"] in ids_nuvem
        except Exception:
            pass
    return {"achados": lista, "erros": erros}
