"""Aparelhos da casa: catálogo de marcas, Buscar dispositivos, Matter, conta Tuya, motor e voz.

Tudo com aparelhos e servidores de mentira, sem internet:
  - Matter: um servidor WebSocket falso que fala o protocolo do matter-server (matter.js);
  - Tuya: a nuvem falsa responde pelo httpx.MockTransport e confere a assinatura de cada pedido;
  - motor: as telas de configuração vêm de um transporte falso no formato do Home Assistant;
  - rede: pacotes mDNS, SSDP e de anúncio Tuya montados aqui e lidos pelo código da busca.

Rodar:  python tests/test_aparelhos.py
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import struct
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-aparelhos-")
for k in ("ELEVENLABS_API_KEY", "CARTESIA_API_KEY", "HA_URL", "HA_TOKEN", "OPENROUTER_API_KEY", "KORA_AR_IP",
          "TUYA_CLIENT_ID", "TUYA_CLIENT_SECRET", "TUYA_LOGIN_URL", "KORA_MATTER_URL"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"
os.environ["KORA_MOTOR_VENV"] = str(Path(os.environ["KORA_DADOS"]) / "sem-motor")

import httpx  # noqa: E402

from kora import dados  # noqa: E402
from kora.aparelhos import Dispositivo, catalogo, descoberta, matter, motor, tuya  # noqa: E402
from kora.integrations import aes  # noqa: E402
from kora.skills import Ctx  # noqa: E402
from kora.skills import aparelhos as voz  # noqa: E402


def limpar() -> None:
    for f in Path(os.environ["KORA_DADOS"]).glob("*.json"):
        f.unlink()


# ---------------------------------------------------------------- catálogo
def test_catalogo_busca_por_marca():
    assert [m.id for m in catalogo.procurar("gree")] == ["gree"]
    assert catalogo.procurar("Gree")[0].como == "ar"          # o Gree de antes entra no mesmo cartão
    assert "samsungtv" in [m.id for m in catalogo.procurar("samsung")]
    assert catalogo.procurar("smart life")[0].id == "tuya"
    assert catalogo.procurar("positivo")[0].id == "tuya"      # marcas vendidas no Brasil que usam a Tuya
    assert catalogo.procurar("lâmpada"), "busca por tipo de aparelho"
    destaque = [m.id for m in catalogo.procurar("")]
    assert destaque[:3] == ["gree", "tuya", "matter"], destaque
    for m in catalogo.MARCAS:
        c = m.para_menu()
        assert c["sigla"] and c["cor"].startswith("#") and c["nome"], c
        assert "home assistant" not in json.dumps(c).lower(), c


def test_sem_nome_home_assistant():
    assert motor._sem_marca("Conecte o Home Assistant à ponte") == "Conecte a Kora à ponte"
    assert motor._sem_marca("Já está no Home Assistant") == "Já está na Kora"


# ---------------------------------------------------------------- Buscar dispositivos (pacotes)
def _nome(n: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in n.split(".")) + b"\x00"


def _rr(nome: str, tipo: int, dado: bytes) -> bytes:
    return _nome(nome) + struct.pack("!HHIH", tipo, 1, 120, len(dado)) + dado


def test_mdns_pergunta_e_resposta():
    q = descoberta.pergunta_mdns(["_hue._tcp", "_googlecast._tcp"])
    assert struct.unpack("!H", q[4:6])[0] == 2 and b"\x04_hue\x04_tcp\x05local\x00" in q
    txt = b"".join(bytes([len(x)]) + x for x in (b"fn=TV da Sala", b"md=Chromecast"))
    resp = (struct.pack("!HHHHHH", 0, 0x8400, 0, 3, 0, 0)
            + _rr("_googlecast._tcp.local", 12, _nome("Chromecast-abc._googlecast._tcp.local"))
            + _rr("Chromecast-abc._googlecast._tcp.local", 16, txt)
            + _rr("_hue._tcp.local", 12, _nome("Philips Hue - 1A2B._hue._tcp.local")))
    achados = {a.marca: a for a in descoberta.achados_mdns([(resp, "192.168.0.20")])}
    assert achados["cast"].nome == "TV da Sala" and achados["cast"].ip == "192.168.0.20", achados
    assert achados["hue"].nome.startswith("Philips Hue"), achados
    assert descoberta.achados_mdns([(b"lixo", "1.2.3.4")]) == []


def test_ssdp_marcas():
    pkt = (b"HTTP/1.1 200 OK\r\nST: urn:samsung.com:device:RemoteControlReceiver:1\r\n"
           b"LOCATION: http://192.168.0.30:9197/dmr\r\nSERVER: Samsung-Tizen\r\nUSN: uuid:1\r\n\r\n")
    a = descoberta.achados_ssdp([(pkt, "192.168.0.30"), (pkt, "192.168.0.30")])
    assert len(a) == 1 and a[0].marca == "samsungtv" and a[0].extra["location"].endswith("/dmr"), a


def _quadro_tuya(corpo: bytes) -> bytes:
    cab = b"\x00\x00\x55\xaa" + struct.pack("!III", 0, 0x13, len(corpo) + 8)
    return cab + corpo + b"\x00\x00\x00\x00" + b"\x00\x00\xaa\x55"


def test_anuncio_tuya_texto_e_cifrado():
    j = {"ip": "192.168.0.40", "gwId": "bf12345abcde", "productKey": "key", "version": "3.3"}
    texto = _quadro_tuya(json.dumps(j).encode())
    assert descoberta.ler_tuya(texto)["gwId"] == "bf12345abcde"
    cifrado = _quadro_tuya(b"\x00\x00\x00\x00" + aes.ecb_cifrar(descoberta.TUYA_CHAVE, json.dumps(j).encode()))
    assert descoberta.ler_tuya(cifrado)["ip"] == "192.168.0.40"
    assert descoberta.ler_tuya(b"\x00" * 40) is None


def test_achado_para_menu():
    a = descoberta.Achado(marca="tuya", nome="Tomada", ip="1.2.3.4", como="tuya", extra={"id": "bf1"})
    m = a.para_menu()
    assert m["aparelho_id"] == "bf1" and "extra" not in m


# ---------------------------------------------------------------- Tuya (nuvem falsa)
CID, SEC = "cliente-teste", "segredo-teste"


class NuvemTuya:
    def __init__(self):
        self.pedidos: list[httpx.Request] = []
        self.comandos: list[dict] = []
        self.ligado = False

    def conferir(self, req: httpx.Request) -> None:
        h = req.headers
        token = h.get("access_token", "")
        caminho = req.url.raw_path.decode()
        esperado = tuya.assinar(CID, SEC, req.method, caminho, req.content or b"", token, h["t"], h["nonce"])
        assert h["sign"] == esperado, (caminho, h["sign"], esperado)
        assert h["client_id"] == CID

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.pedidos.append(req)
        self.conferir(req)
        p = req.url.path
        ok = lambda r: httpx.Response(200, json={"success": True, "result": r, "t": 1})  # noqa: E731
        if p == "/v1.0/token" and req.url.params.get("code") == "codigo-bom":
            assert req.url.host == "openapi.tuyaus.com", req.url
            return ok({"access_token": "at1", "refresh_token": "rt1", "expire_time": 7200, "uid": "az123"})
        if p == "/v1.0/token/rt1":
            return ok({"access_token": "at2", "refresh_token": "rt2", "expire_time": 7200, "uid": "az123"})
        if p == "/v1.0/users/az123/infos":
            return ok({"nick_name": "Augusto"})
        if p == "/v1.0/users/az123/devices":
            return ok([
                {"id": "bfar01", "name": "Ar do quarto do pai", "category": "kt", "online": True,
                 "status": [{"code": "switch", "value": self.ligado}, {"code": "temp_set", "value": 24}]},
                {"id": "bfluz1", "name": "Luz da varanda", "category": "dj", "online": True,
                 "status": [{"code": "switch_led", "value": True}, {"code": "bright_value_v2", "value": 500}]},
            ])
        if p.startswith("/v1.0/devices/") and p.endswith("/commands"):
            self.comandos.append({"id": p.split("/")[3], **json.loads(req.content)})
            return ok(True)
        return httpx.Response(200, json={"success": False, "code": 1106, "msg": "permission deny"})


def test_tuya_conta_login_aparelhos_e_comandos():
    limpar()
    os.environ["TUYA_CLIENT_ID"], os.environ["TUYA_CLIENT_SECRET"] = CID, SEC
    try:
        nuvem = NuvemTuya()
        conta = tuya.Tuya()
        conta.transporte = httpx.MockTransport(nuvem)
        assert conta.disponivel() and not conta.conectada()
        url = conta.url_login("http://127.0.0.1:8000/oauth/tuya/callback", "st4te")
        q = parse_qs(urlparse(url).query)
        assert q["client_id"] == [CID] and q["state"] == ["st4te"], url
        assert q["redirect_uri"] == ["http://127.0.0.1:8000/oauth/tuya/callback"]
        assert tuya.base_valida("https://evil.example.com") == ""
        assert tuya.base_valida("https://openapi.tuyaus.com") == "https://openapi.tuyaus.com"

        async def rodar():
            await conta.trocar_codigo("codigo-bom", "https://openapi.tuyaus.com")
            assert conta.conectada() and conta.conta() == "Augusto"
            await conta.atualizar(forcar=True)
            aps = {d.nome: d for d in conta.dispositivos()}
            ar, luz = aps["Ar do quarto do pai"], aps["Luz da varanda"]
            assert ar.tipo == "ar" and ar.ligado is False and ar.temp == 24, ar
            assert luz.tipo == "luz" and luz.brilho == 50, luz
            await conta.ligar(ar, True)
            await conta.temperatura(ar, 22)
            await conta.brilho(luz, 30)
            # token vencido: renova sozinho com o refresh token
            d = dados.ler(tuya.ARQUIVO, {})
            d["expira"] = 0
            dados.gravar(tuya.ARQUIVO, d)
            await conta.atualizar(forcar=True)
            assert dados.ler(tuya.ARQUIVO, {})["refresh_token"] == "rt2"
            try:
                await conta.pedir("GET", "/v1.0/proibido")
                raise AssertionError("devia recusar")
            except tuya.ErroTuya as exc:
                assert "1106" in str(exc)

        asyncio.run(rodar())
        assert nuvem.comandos[0] == {"id": "bfar01", "commands": [{"code": "switch", "value": True}]}, nuvem.comandos
        assert nuvem.comandos[1]["commands"] == [{"code": "temp_set", "value": 22}]
        assert nuvem.comandos[2]["commands"] == [{"code": "switch_led", "value": True},
                                                 {"code": "bright_value_v2", "value": 300}]
        assert oct(dados.caminho(tuya.ARQUIVO).stat().st_mode & 0o777) == "0o600"
        conta.desconectar()
        assert not conta.conectada()
    finally:
        os.environ["TUYA_CLIENT_ID"] = os.environ["TUYA_CLIENT_SECRET"] = ""


def test_tuya_sem_chave_fica_indisponivel():
    assert not tuya.Tuya().disponivel()
    from kora.skills import tuya as skill_tuya
    assert not skill_tuya.SKILL.disponivel()


# ---------------------------------------------------------------- Matter (servidor falso)
class ServidorMatter:
    """Fala como o matter-server: server_info, start_listening, parse, commission, comandos e eventos."""

    def __init__(self):
        self.recebidos: list[dict] = []
        self.porta = 0
        self.nodes: list[dict] = []
        self._srv = None
        self._clientes = set()

    async def __aenter__(self):
        import websockets
        self._srv = await websockets.serve(self._atender, "127.0.0.1", 0)
        self.porta = self._srv.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *a):
        self._srv.close()
        await self._srv.wait_closed()

    async def _atender(self, ws):
        self._clientes.add(ws)
        await ws.send(json.dumps({"fabric_id": 1, "compressed_fabric_id": 2, "schema_version": 11,
                                  "sdk_version": "matter.js", "wifi_credentials_set": False}))
        async for bruto in ws:
            m = json.loads(bruto)
            self.recebidos.append(m)
            cmd, args, mid = m["command"], m.get("args") or {}, m["message_id"]
            if cmd == "start_listening":
                r = self.nodes
            elif cmd == "parse_onboarding_payload":
                if not args["code"].startswith("MT:") and len(args["code"]) not in (11, 21):
                    await ws.send(json.dumps({"message_id": mid, "error_code": 1, "details": "invalid"}))
                    continue
                r = {"discriminator": 3840, "passcode": 20202021}
            elif cmd == "commission_with_code":
                node = {"node_id": 7, "available": True, "attributes": {
                    "0/40/3": "Smart Plug", "0/40/1": "Eve", "1/6/0": False}}
                self.nodes.append(node)
                await ws.send(json.dumps({"event": "node_added", "data": node}))
                r = node
            elif cmd == "device_command":
                r = None
                valor = args["command_name"] == "on"
                await ws.send(json.dumps({"event": "attribute_updated", "data": [args["node_id"], "1/6/0", valor]}))
            elif cmd in ("write_attribute", "remove_node", "set_wifi_credentials"):
                r = None
                if cmd == "remove_node":
                    await ws.send(json.dumps({"event": "node_removed", "data": args["node_id"]}))
            else:
                await ws.send(json.dumps({"message_id": mid, "error_code": 2, "details": "unknown"}))
                continue
            await ws.send(json.dumps({"message_id": mid, "result": r}))


def test_matter_codigo():
    assert matter.normalizar_codigo("3497-011-2332") == "34970112332"
    assert matter.normalizar_codigo(" MT:Y.K9042C00KA0648G00 ") == "MT:Y.K9042C00KA0648G00"
    assert matter.normalizar_codigo("123") == ""
    assert matter.normalizar_codigo("abc def") == ""


def test_matter_parear_ligar_renomear_remover():
    limpar()

    async def rodar():
        async with ServidorMatter() as falso:
            m = matter.Matter()
            m.url_externa = f"ws://127.0.0.1:{falso.porta}/ws"
            assert m.disponivel()[0]
            try:
                await m.parear("12")
                raise AssertionError("código curto devia falhar")
            except matter.ErroMatter:
                pass
            d = await m.parear("3497-011-2332")
            assert d.nome == "Smart Plug" and d.tipo == "tomada" and d.ligado is False, d
            cmds = [r["command"] for r in falso.recebidos]
            assert cmds[:3] == ["start_listening", "parse_onboarding_payload", "commission_with_code"], cmds
            comm = falso.recebidos[2]["args"]
            assert comm == {"code": "34970112332", "network_only": True}, comm
            await m.ligar(d, True)
            for _ in range(50):
                if m.dispositivos()[0].ligado:
                    break
                await asyncio.sleep(0.02)
            assert m.dispositivos()[0].ligado is True
            ult = falso.recebidos[-1]
            assert ult["command"] == "device_command" and ult["args"]["cluster_id"] == 6, ult
            m.renomear(7, "Tomada da cafeteira")
            assert m.dispositivos()[0].nome == "Tomada da cafeteira"
            await m.remover(7)
            assert m.dispositivos() == []
            await m.parar()

    asyncio.run(rodar())


def test_matter_tipos():
    m = matter.Matter()
    m.nodes = {
        1: {"node_id": 1, "attributes": {"0/40/3": "Lâmpada", "1/6/0": True, "1/8/0": 127, "1/768/0": 0}},
        2: {"node_id": 2, "attributes": {"0/40/3": "Ar", "1/513/17": 2300, "1/513/28": 3}},
        3: {"node_id": 3, "available": False, "attributes": {"0/40/3": "Sensor", "1/1026/0": 2400}},
    }
    luz, ar, sensor = m.dispositivos()
    assert luz.tipo == "luz" and luz.brilho == 50 and luz.ligado, luz
    assert ar.tipo == "ar" and ar.temp == 23, ar
    assert sensor.tipo == "sensor" and not sensor.online, sensor


# ---------------------------------------------------------------- motor (telas das marcas)
class MotorFalso:
    def __init__(self):
        self.entradas = [{"entry_id": "e1", "domain": "met", "title": "Casa", "state": "loaded", "source": "user"}]
        self.vistos: list[tuple[str, str]] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.vistos.append((req.method, req.url.path))
        p = req.url.path
        if p == "/auth/token":
            return httpx.Response(200, json={"access_token": "novo", "expires_in": 1800})
        assert req.headers.get("authorization", "").startswith("Bearer "), p
        if p == "/api/config/config_entries/flow" and req.method == "POST":
            h = json.loads(req.content)["handler"]
            if h == "hue":
                return httpx.Response(200, json={
                    "type": "form", "flow_id": "f1", "handler": "hue", "step_id": "manual",
                    "data_schema": [{"name": "host", "required": True, "type": "string"}], "errors": {}})
            if h == "smartthings":
                return httpx.Response(200, json={"type": "abort", "flow_id": "f2", "handler": h,
                                                 "reason": "missing_credentials"})
        if p == "/api/config/config_entries/flow/f1" and req.method == "POST":
            host = json.loads(req.content).get("host")
            if host == "192.168.0.10":
                self.entradas.append({"entry_id": "e2", "domain": "hue", "title": "Ponte da sala",
                                      "state": "loaded", "source": "user"})
                return httpx.Response(200, json={"type": "create_entry", "flow_id": "f1", "handler": "hue",
                                                 "title": "Ponte da sala"})
            return httpx.Response(200, json={"type": "form", "flow_id": "f1", "handler": "hue", "step_id": "manual",
                                             "data_schema": [{"name": "host", "required": True, "type": "string"}],
                                             "errors": {"base": "cannot_connect"}})
        if p == "/api/config/config_entries/entry":
            return httpx.Response(200, json=self.entradas)
        if p.startswith("/api/config/config_entries/entry/") and req.method == "DELETE":
            self.entradas = [e for e in self.entradas if e["entry_id"] != p.rsplit("/", 1)[1]]
            return httpx.Response(200, json={"require_restart": False})
        return httpx.Response(404, text="nada")


def test_motor_telas_das_marcas():
    limpar()
    falso = MotorFalso()
    mt = motor.Motor()
    mt.transporte = httpx.MockTransport(falso)
    mt.estado = "pronto"
    dados.gravar(motor.ARQUIVO, {"access_token": "velho", "refresh_token": "rt", "expira": 0})

    async def rodar():
        p = await mt.fluxo_iniciar("hue")
        assert p["tipo"] == "form" and p["campos"][0]["nome"] == "host" and p["campos"][0]["obrigatorio"], p
        p = await mt.fluxo_enviar("f1", {"host": "127.0.0.9"})
        assert p["tipo"] == "form" and p["erros"], p
        p = await mt.fluxo_enviar("f1", {"host": "192.168.0.10"})
        assert p == {"flow_id": "f1", "dominio": "hue", "tipo": "pronto", "mensagem": "Pronto: Ponte da sala."}, p
        ativ = await mt.ativadas()
        assert [a["dominio"] for a in ativ] == ["hue"], ativ    # "met" é do sistema e não aparece
        p = await mt.fluxo_iniciar("smartthings")
        assert p["tipo"] == "abortado" and p["mensagem"] == motor.SEM_CREDENCIAL, p
        await mt.remover("e2")
        assert await mt.ativadas() == []
        for ruim in ("../x", "a b"):
            try:
                await mt.fluxo_iniciar(ruim)
                raise AssertionError("marca inválida passou")
            except RuntimeError:
                pass

    asyncio.run(rodar())
    assert ("POST", "/auth/token") in falso.vistos   # renovou o acesso vencido


def test_motor_campos():
    c = motor._campo({"name": "password", "type": "string", "required": True}, {})
    assert c["tipo"] == "senha"
    c = motor._campo({"name": "modo", "selector": {"select": {"options": ["a", "b"], "translation_key": "modo"}}},
                     {"data": {"modo": "Modo"}}, {"modo": {"options": {"a": "Automático"}}})
    assert c["tipo"] == "opcoes" and c["rotulo"] == "Modo" and c["opcoes"][0]["rotulo"] == "Automático", c
    c = motor._campo({"name": "port", "type": "integer", "default": 80}, {})
    assert c["tipo"] == "numero" and c["padrao"] == 80
    p = motor.passo_para_menu({"type": "menu", "flow_id": "x", "handler": "z", "menu_options": ["auto", "manual"]})
    assert [o["valor"] for o in p["opcoes"]] == ["auto", "manual"]


# ---------------------------------------------------------------- voz
class FonteFalsa:
    def __init__(self, aparelhos):
        self.aparelhos = aparelhos
        self.feito: list[tuple] = []

    def dispositivos(self):
        return self.aparelhos

    async def ligar(self, d, ligado):
        self.feito.append(("ligar", d.nome, ligado))

    async def brilho(self, d, pct):
        self.feito.append(("brilho", d.nome, pct))

    async def temperatura(self, d, graus):
        self.feito.append(("temp", d.nome, graus))


def _casa():
    return [Dispositivo("matter:1", "matter", "Luz do quarto", "luz", ligado=False),
            Dispositivo("matter:2", "matter", "Luz da sala", "luz", ligado=True),
            Dispositivo("matter:3", "matter", "Ar do quarto do pai", "ar", ligado=False),
            Dispositivo("matter:4", "matter", "Tomada da cafeteira", "tomada", ligado=True, online=False)]


def test_voz_escolher():
    casa = _casa()
    assert [d.nome for d in voz.escolher("a luz do quarto", casa)] == ["Luz do quarto"]
    assert [d.nome for d in voz.escolher("ar do quarto do pai", casa)] == ["Ar do quarto do pai"]
    assert len(voz.escolher("todas as luzes", casa)) == 2
    assert [d.nome for d in voz.escolher("o ar", casa)] == ["Ar do quarto do pai"]   # só existe um ar
    assert voz.escolher("a luz", casa) == []          # duas luzes: não chuta
    assert voz.escolher("a geladeira", casa) == []


def test_voz_comandos():
    fonte = FonteFalsa(_casa())
    antes = matter.servidor
    matter.servidor = fonte
    try:
        async def falar(t):
            r = await voz.SKILL.responder(Ctx(t))
            return r.fala if r else None

        async def rodar():
            assert "Luz do quarto" in await falar("acende a luz do quarto")
            assert "30%" in await falar("luz da sala em 30%")
            assert "23 graus" in await falar("ar do quarto do pai em 23 graus")
            assert "entre 16 e 30" in await falar("ar do quarto do pai em 40 graus")
            assert "desconectado" in await falar("desliga a tomada da cafeteira")
            assert await falar("liga a geladeira") is None   # não é daqui: passa a vez
            r = await falar("a luz da sala está acesa?")
            assert r and "Luz da sala" in r, r

        asyncio.run(rodar())
        assert fonte.feito == [("ligar", "Luz do quarto", True), ("brilho", "Luz da sala", 30),
                               ("temp", "Ar do quarto do pai", 23)], fonte.feito
    finally:
        matter.servidor = antes


# ---------------------------------------------------------------- servidor (menu Skills)
def test_rotas_do_menu():
    limpar()
    import server
    from fastapi.testclient import TestClient
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        r = client.get("/api/aparelhos")
        assert r.status_code == 200, r.text
        j = r.json()
        cartoes = {m["id"]: m for m in j["marcas"]}
        assert cartoes["gree"]["situacao"] == "ativar" and cartoes["gree"]["como"] == "ar"
        assert cartoes["tuya"]["situacao"] == "indisponivel"     # sem as chaves no .env
        assert "home assistant" not in r.text.lower()
        r = client.get("/api/aparelhos/marcas", params={"q": "gree"})
        assert [m["id"] for m in r.json()["marcas"]] == ["gree"]
        r = client.post("/api/aparelhos/marca/hue/ativar", json={})
        assert r.json()["tipo"] == "precisa_motor", r.text
        r = client.post("/api/aparelhos/matter/parear", json={"codigo": "123"})
        assert r.status_code == 400
        # o menu só abre neste computador / desta origem
        r = client.get("/api/aparelhos", headers={"Origin": "http://evil.example.com"})
        assert r.status_code == 403
        r = client.get("/skills")
        assert r.status_code == 200 and 'id="buscarRede"' in r.text and 'id="busca"' in r.text


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                import traceback
                traceback.print_exc()
                print("FALHOU", name, type(exc).__name__, exc)
    sys.exit(1 if failed else 0)
