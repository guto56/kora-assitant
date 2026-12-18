"""Skill do ar-condicionado Gree: AES, protocolo pela rede (com um ar de mentira), frases e menu.

Sem ar de verdade e sem internet: um "ar Gree" falso responde em 127.0.0.1, nas duas
criptografias (firmware antigo e novo). Os dados vão para uma pasta temporária (KORA_DADOS).

Rodar:  python tests/test_ar.py
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-ar-")
for k in ("ELEVENLABS_API_KEY", "CARTESIA_API_KEY", "HA_URL", "HA_TOKEN", "OPENROUTER_API_KEY", "KORA_AR_IP"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"

from kora import dados, skills  # noqa: E402
from kora.integrations import aes, gree  # noqa: E402
from kora.skills import Ctx  # noqa: E402
from kora.skills import ar  # noqa: E402
from kora.skills.numeros import numeros_em_digitos  # noqa: E402
from kora.text import norm  # noqa: E402


# ---------------------------------------------------------------- ar Gree de mentira
class ArFalso:
    """Responde como um ar Gree: scan, bind, status e cmd, em UDP, numa porta qualquer do 127.0.0.1."""

    def __init__(self, versao: int = 1, mac: str = "f4911e2c3a10", nome: str = "Ar da Sala"):
        self.versao = versao
        self.mac = mac
        self.nome = nome
        self.chave = b"Kq9Zx2Lm7Pw4Rt1Y"
        self.estado = {"Pow": 0, "Mod": 1, "SetTem": 24, "TemUn": 0, "WdSpd": 0, "SwUpDn": 0, "SwingLfRig": 0,
                       "Tur": 0, "Quiet": 0, "SwhSlp": 0, "SlpMod": 0, "Lig": 1, "TemSen": 67, "TemRec": 0}
        self.recebidos: list[dict] = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.porta = self.sock.getsockname()[1]
        self._parar = False
        self._t = threading.Thread(target=self._rodar, daemon=True)

    def __enter__(self):
        self._antes = gree.PORTA
        gree.PORTA = self.porta
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._parar = True
        self._t.join(2)
        self.sock.close()
        gree.PORTA = self._antes

    def _env(self, obj: dict, chave: bytes, i: int = 0) -> bytes:
        env = {"t": "pack", "i": i, "uid": 0, "cid": self.mac, "tcid": "app"}
        env.update(gree.cifrar(obj, chave, self.versao))
        return json.dumps(env).encode()

    def _generica(self) -> bytes:
        return gree.CHAVE_V2 if self.versao == 2 else gree.CHAVE_V1

    def _rodar(self) -> None:
        while not self._parar:
            try:
                dado, addr = self.sock.recvfrom(4096)
            except (socket.timeout, OSError):
                continue
            try:
                self.sock.sendto(self._responder(json.loads(dado)), addr)
            except Exception:  # noqa: BLE001 - pacote que o ar de verdade ignoraria
                continue

    def _responder(self, msg: dict) -> bytes:
        if msg.get("t") == "scan":
            return self._env({"t": "dev", "cid": self.mac, "mac": self.mac, "name": self.nome,
                              "ver": "V1.2.1", "bc": "gree"}, self._generica(), i=1)
        chave = self._generica() if msg.get("i") == 1 else self.chave
        pack = gree.decifrar(msg["pack"], chave, self.versao, msg.get("tag"))
        self.recebidos.append(pack)
        if pack["t"] == "bind":
            assert pack["mac"] == self.mac
            return self._env({"t": "bindok", "mac": self.mac, "key": self.chave.decode(), "r": 200},
                             self._generica(), i=1)
        if pack["t"] == "status":
            cols = pack["cols"]
            return self._env({"t": "dat", "mac": self.mac, "r": 200, "cols": cols,
                              "dat": [self.estado.get(c, 0) for c in cols]}, self.chave)
        if pack["t"] == "cmd":
            for k, v in zip(pack["opt"], pack["p"]):
                self.estado[k] = v
            return self._env({"t": "res", "mac": self.mac, "r": 200, "opt": pack["opt"], "p": pack["p"],
                              "val": pack["p"]}, self.chave)
        raise ValueError(pack)


def limpar() -> None:
    dados.gravar(ar.ARQUIVO, {})
    # -inf, como no código: monotonic() é pequeno num Mac/VM recém-ligado (no GitHub, 0.0 fazia não procurar)
    ar.SKILL._achados, ar.SKILL._erro, ar.SKILL._procurou = [], "", float("-inf")
    ar.SKILL._ultimo = float("-inf")
    ar.SKILL._cancelar_timer()


def falar(texto: str, history: list | None = None) -> str:
    async def ir():
        r = await skills.atender(Ctx(texto, history or []))
        return r.fala if r else None
    return asyncio.run(ir())


# ---------------------------------------------------------------- criptografia
def test_aes_vetor_oficial():
    chave = bytes(range(16))
    claro = bytes.fromhex("00112233445566778899aabbccddeeff")
    c = aes.AES128(chave)
    assert c.cifra_bloco(claro).hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"
    assert c.decifra_bloco(c.cifra_bloco(claro)) == claro


def test_aes_gcm_vetor_nist():
    # NIST GCM, caso 3 (chave e nonce do padrão)
    chave = bytes.fromhex("feffe9928665731c6d6a8f9467308308")
    nonce = bytes.fromhex("cafebabefacedbaddecaf888")
    claro = bytes.fromhex("d9313225f88406e5a55909c5aff5269a86a7a9531534f7da2e4c303d8a318a721c3c0c95956809532fcf0e2449a6b525b16aedf5aa0de657ba637b391aafd255")
    ct, tag = aes.gcm_cifrar(chave, nonce, claro, b"")
    assert ct.hex().startswith("42831ec2217774244b7221b784d0d49c")
    assert tag.hex() == "4d5c2af327cd64a62cf35abd2ba6fab4"
    assert aes.gcm_decifrar(chave, nonce, ct, tag, b"") == claro
    try:
        aes.gcm_decifrar(chave, nonce, ct, bytes(16), b"")
        raise AssertionError("tag errada passou")
    except ValueError:
        pass


def test_pacote_ida_e_volta():
    obj = {"t": "status", "mac": "abc", "cols": ["Pow"]}
    for v, chave in ((1, gree.CHAVE_V1), (2, gree.CHAVE_V2)):
        p = gree.cifrar(obj, chave, v)
        assert ("tag" in p) == (v == 2)
        assert gree.decifrar(p["pack"], chave, v, p.get("tag")) == obj
    # o formato antigo é o mesmo AES-ECB do app oficial: confere com a chave pública conhecida
    p = gree.cifrar({"t": "scan"}, gree.CHAVE_V1, 1)
    assert aes.ecb_decifrar(gree.CHAVE_V1, base64.b64decode(p["pack"])).startswith(b'{"t":')


# ---------------------------------------------------------------- protocolo com o ar falso
def _protocolo(versao: int) -> None:
    with ArFalso(versao) as falso:
        async def ir():
            achados = await gree.procurar(["127.0.0.1"], espera=1.5)
            assert len(achados) == 1, achados
            a = achados[0]
            assert a.mac == falso.mac and a.nome == "Ar da Sala" and a.versao == versao
            a = await gree.vincular(a)
            assert a.chave == falso.chave.decode()
            st = await gree.estado(a)
            assert st["Pow"] == 0 and st["SetTem"] == 24
            assert gree.temperatura_ambiente(st) == 27
            await gree.mandar(a, {"Pow": 1, "SetTem": 21})
            assert falso.estado["Pow"] == 1 and falso.estado["SetTem"] == 21
        asyncio.run(ir())


def test_protocolo_firmware_antigo():
    _protocolo(1)


def test_protocolo_firmware_novo():
    _protocolo(2)


def test_procurar_sem_ar_volta_vazio():
    with ArFalso() as falso:
        falso._parar = True
        time.sleep(0.3)

        async def ir():
            return await gree.procurar(["127.0.0.1"], espera=0.5)
        assert asyncio.run(ir()) == []


# ---------------------------------------------------------------- frases
def entende(texto: str):
    return ar.entender(numeros_em_digitos(norm(texto)))


def test_frases():
    casos = {
        "liga o ar": {"ligar": True},
        "desliga o ar condicionado": {"ligar": False},
        "desliga o ar-condicionado": {"ligar": False},
        "coloca o ar em 22 graus": {"temp": 22},
        "liga o ar em vinte e três": {"ligar": True, "temp": 23},
        "deixa o ar mais frio": {"delta": -1},
        "o ar tá muito frio": {"delta": 1},
        "o ar tá muito quente": {"delta": -1},
        "coloca o ar no modo seco": {"modo": 2},
        "liga o ar no modo ventilar": {"ligar": True, "modo": 3},
        "ar no automático": {"modo": 0},
        "ventilação do ar no máximo": {"vento": 5},
        "ar na velocidade baixa": {"vento": 1},
        "aumenta a ventilação do ar": {"vento_delta": 1},
        "abaixa a ventilação do ar": {"vento_delta": -1},
        "desliga o ar em trinta minutos": {"desligar_em": 1800},
        "desliga o ar daqui a 1 hora": {"desligar_em": 3600},
        "cancela o timer do ar": {"cancelar_timer": True},
        "como está o ar?": {"status": True},
        "qual a temperatura do ar": {"status": True},
        "tira o turbo do ar": {"turbo": False},
        "desliga a luz do ar": {"luz": False},
        "ar em 35 graus": {"fora": 35},
    }
    for frase, esperado in casos.items():
        r = entende(frase)
        assert r is not None, frase
        for k, v in esperado.items():
            assert r.get(k) == v, (frase, r)
    assert entende("liga o swing do ar")["swing"] is True
    assert entende("modo sleep no ar")["sleep"] is True
    assert entende("turbo no ar")["turbo"] is True
    assert entende("silencioso no ar")["silencio"] is True


def test_frases_que_nao_sao_comigo():
    for frase in ("me lembra de desligar o ar", "quanto gasta um ar condicionado", "que horas são",
                  "toca música", "como está o tempo"):
        t = numeros_em_digitos(norm(frase))
        assert not (ar.menciona_ar(t) and ar.entender(t)), frase


# ---------------------------------------------------------------- skill inteira, falando
def test_conversa_com_o_ar():
    limpar()
    with ArFalso(2) as falso:
        os.environ["KORA_AR_IP"] = "127.0.0.1"
        try:
            r = falar("liga o ar")
            assert falso.estado["Pow"] == 1, (r, falso.estado)
            assert "lig" in r.lower() and len(r) < 80, r
            assert (dados.ler(ar.ARQUIVO, {}) or {}).get("aparelho", {}).get("mac") == falso.mac

            r = falar("coloca o ar em 20 graus")
            assert falso.estado["SetTem"] == 20 and "20" in r, r

            r = falar("deixa o ar mais frio")
            assert falso.estado["SetTem"] == 19, falso.estado

            falar("ar em 16 graus")
            falar("deixa o ar mais frio")
            assert falso.estado["SetTem"] == 16          # não passa do mínimo

            falar("coloca o ar no modo seco")
            assert falso.estado["Mod"] == 2

            falar("ventilação do ar no máximo")
            assert falso.estado["WdSpd"] == 5

            falar("liga o swing do ar")
            assert falso.estado["SwUpDn"] == 1

            r = falar("como está o ar?")
            assert "16" in r and "27" in r, r

            r = falar("ar em 35 graus")
            assert "16" in r and "30" in r and falso.estado["SetTem"] == 16, r

            r = falar("desliga o ar")
            assert falso.estado["Pow"] == 0 and "deslig" in r.lower(), r
        finally:
            os.environ["KORA_AR_IP"] = ""
            limpar()


def test_ar_sumiu_da_resposta_curta():
    limpar()
    ar.SKILL._procurou = time.monotonic()     # acabou de procurar: não procura de novo agora
    r = falar("liga o ar")
    assert r and "não achei" in r.lower() and "wi-fi" in r.lower(), r
    assert len(r) < 160 and "UDP" not in r and "Exception" not in r, r
    limpar()


def test_timer_desliga():
    limpar()
    with ArFalso(1) as falso:
        os.environ["KORA_AR_IP"] = "127.0.0.1"
        try:
            falar("liga o ar")
            r = falar("desliga o ar daqui a 30 minutos")
            assert "30 minutos" in r, r
            fim = (dados.ler(ar.ARQUIVO, {}) or {}).get("desligar_em")
            assert fim and 1790 < fim - time.time() < 1810
            assert falso.estado["Pow"] == 1          # ainda ligado

            async def dispara():
                fim = time.time() + 0.1
                ar._gravar(desligar_em=fim)
                await ar.SKILL._esperar(fim)
            asyncio.run(dispara())
            assert falso.estado["Pow"] == 0
            assert not (dados.ler(ar.ARQUIVO, {}) or {}).get("desligar_em")

            falar("liga o ar")
            falar("desliga o ar em 1 hora")
            r = falar("cancela o timer do ar")
            assert not (dados.ler(ar.ARQUIVO, {}) or {}).get("desligar_em"), r
        finally:
            os.environ["KORA_AR_IP"] = ""
            limpar()


def test_menu_procurar_e_esquecer():
    from fastapi.testclient import TestClient
    import server
    limpar()
    with ArFalso(1) as falso, TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        r = client.get("/api/skills")
        card = next(s for s in r.json()["skills"] if s["id"] == "ar")
        assert card["conta"] == "aparelho" and not card["conectada"]
        assert card["conta_campo"]["id"] == "ip"

        r = client.post("/api/skills/ar/conectar", json={"ip": "ip errado"})
        assert r.status_code == 400

        r = client.post("/api/skills/ar/conectar", json={"ip": "127.0.0.1"})
        assert r.status_code == 200, r.text
        corpo = r.json()
        assert corpo["skill"]["conectada"] and "Ar da Sala" in corpo["mensagem"], corpo
        assert "Ar da Sala" in corpo["skill"]["conta_nome"]

        r = client.post("/api/skills/ar/desconectar", json={})
        assert r.status_code == 200 and not r.json()["conectada"]
    limpar()


def test_logo_depois_de_ligar_o_computador():
    """time.monotonic() é pequeno logo depois de ligar (ex.: CI): "timer de 5 minutos" não pode virar pedido do ar."""
    real = time.monotonic
    try:
        ar.time.monotonic = lambda: 30.0
        s = ar.ArCondicionado()
        for frase in ("coloca um timer", "coloca um timer de 5 minutos", "alarme às 6 e meia", "coloca 5", "volume 5"):
            ctx = Ctx(frase)
            assert s._e_comigo(ctx) is None, frase
    finally:
        ar.time.monotonic = real


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print("FALHOU", name, type(exc).__name__, exc)
    sys.exit(1 if failed else 0)
