"""As marcas que aparecem no menu Skills ("Aparelhos da casa"), com a busca por nome.

Cada marca tem um jeito de ativar:
  - "ar":     o ar Gree que a Kora já acha sozinha na rede (skill ar);
  - "tuya":   botão Conectar conta (login oficial da Tuya / Smart Life);
  - "matter": parear pelo QR code ou código de 11 dígitos;
  - "motor":  integração do Home Assistant por baixo (a pessoa nunca vê esse nome).

Os ícones são a inicial da marca numa bolinha colorida: logotipos de marca têm dono, então a
Kora não os copia.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from ..text import norm


@dataclass
class Marca:
    id: str
    nome: str
    categoria: str
    como: str                      # ar | tuya | matter | motor
    dominio: str = ""              # integração do Home Assistant (como == "motor")
    descricao: str = ""
    palavras: list[str] = field(default_factory=list)
    destaque: bool = False         # aparece sem precisar buscar

    @property
    def sigla(self) -> str:
        partes = [p for p in self.nome.replace("+", " ").split() if p[:1].isalnum()]
        if len(partes) >= 2 and partes[1][:1].isupper():
            return (partes[0][0] + partes[1][0]).upper()
        return self.nome[:1].upper()

    @property
    def cor(self) -> str:
        paleta = ["#2563eb", "#0d9488", "#d97706", "#16a34a", "#dc2626", "#7c3aed", "#ea580c", "#db2777", "#475569"]
        return paleta[int(hashlib.md5(self.id.encode()).hexdigest(), 16) % len(paleta)]

    def para_menu(self) -> dict[str, Any]:
        return {"id": self.id, "nome": self.nome, "categoria": self.categoria, "como": self.como,
                "dominio": self.dominio, "descricao": self.descricao, "sigla": self.sigla, "cor": self.cor,
                "destaque": self.destaque}


M = Marca
MARCAS: list[Marca] = [
    # ---- caminhos próprios da Kora
    M("gree", "Gree", "Ar-condicionado", "ar", descricao="Ar-condicionado Gree pela rede de casa, sem conta.",
      palavras=["ar condicionado", "ewpe", "gree+", "split"], destaque=True),
    M("tuya", "Smart Life / Tuya", "Várias", "tuya",
      descricao="Lâmpadas, tomadas, ar e sensores dos apps Smart Life e Tuya Smart. Funciona até em outra casa.",
      palavras=["smart life", "smartlife", "tuya smart", "positivo", "positivo casa inteligente", "intelbras izy",
                "ekaza", "nova digital", "lampada wifi", "tomada wifi", "novadigital", "elsys", "geonav"],
      destaque=True),
    M("matter", "Matter", "Várias", "matter",
      descricao="Qualquer aparelho com o selo Matter: pareia pelo QR code da caixa.",
      palavras=["matter", "thread", "qr code", "homekit", "google home", "alexa", "selo matter"], destaque=True),
    # ---- integrações do motor (Home Assistant por baixo)
    M("hue", "Philips Hue", "Luzes", "motor", "hue", "Lâmpadas Hue pela ponte (bridge) de casa.", ["philips", "lampada"], True),
    M("cast", "Google Cast", "TV e som", "motor", "cast", "Chromecast, Google TV e caixinhas Nest.",
      ["chromecast", "google tv", "nest", "google home"], True),
    M("samsungtv", "Samsung TV", "TV e som", "motor", "samsungtv", "TVs Samsung Smart TV (Tizen).", ["samsung", "televisao", "tv"], True),
    M("webostv", "LG TV", "TV e som", "motor", "webostv", "TVs LG com webOS.", ["lg", "webos", "televisao", "tv"], True),
    M("smartthings", "SmartThings", "Várias", "motor", "smartthings", "Aparelhos Samsung SmartThings (pela conta).",
      ["samsung", "geladeira", "lavadora", "ar samsung"]),
    M("lg_thinq", "LG ThinQ", "Eletrodomésticos", "motor", "lg_thinq", "Ar, geladeira e lavadora LG pela conta ThinQ.",
      ["lg", "thinq", "ar lg", "lavadora", "geladeira"]),
    M("xiaomi_miio", "Xiaomi Mi Home", "Várias", "motor", "xiaomi_miio", "Robôs, purificadores e lâmpadas Xiaomi.",
      ["xiaomi", "mi home", "mijia", "roborock", "aspirador"]),
    M("yeelight", "Yeelight", "Luzes", "motor", "yeelight", "Lâmpadas Yeelight pela rede.", ["xiaomi", "lampada"]),
    M("tplink", "TP-Link Kasa / Tapo", "Tomadas", "motor", "tplink", "Tomadas, lâmpadas e câmeras Kasa e Tapo.",
      ["tapo", "kasa", "tomada", "tp link"], True),
    M("sonos", "Sonos", "TV e som", "motor", "sonos", "Caixas de som Sonos.", ["caixa de som"]),
    M("roku", "Roku", "TV e som", "motor", "roku", "Roku TV e Roku Express.", ["tv", "aoc", "semp"]),
    M("androidtv_remote", "Android TV", "TV e som", "motor", "androidtv_remote", "TVs e TV boxes com Android TV / Google TV.",
      ["tcl", "philco", "xiaomi tv", "mi box", "tv box"]),
    M("apple_tv", "Apple TV", "TV e som", "motor", "apple_tv", "Apple TV e AirPlay.", ["airplay", "apple"]),
    M("broadlink", "Broadlink", "Controle remoto", "motor", "broadlink", "Controle universal infravermelho (RM mini, RM4).",
      ["infravermelho", "controle remoto", "ir", "rm mini"]),
    M("shelly", "Shelly", "Tomadas", "motor", "shelly", "Relés e tomadas Shelly.", ["rele", "interruptor"]),
    M("sonoff", "Sonoff (eWeLink)", "Tomadas", "motor", "sonoff", "Interruptores e tomadas Sonoff.", ["ewelink", "rele"]),
    M("wiz", "WiZ", "Luzes", "motor", "wiz", "Lâmpadas WiZ (Philips/Signify).", ["philips", "lampada"]),
    M("lifx", "LIFX", "Luzes", "motor", "lifx", "Lâmpadas LIFX.", ["lampada"]),
    M("nanoleaf", "Nanoleaf", "Luzes", "motor", "nanoleaf", "Painéis e fitas Nanoleaf.", ["painel", "fita led"]),
    M("govee_light_local", "Govee", "Luzes", "motor", "govee_light_local", "Luzes Govee pela rede local.", ["fita led", "lampada"]),
    M("roborock", "Roborock", "Robôs", "motor", "roborock", "Robôs aspiradores Roborock.", ["aspirador", "robo"]),
    M("ecovacs", "Ecovacs", "Robôs", "motor", "ecovacs", "Robôs aspiradores Deebot.", ["deebot", "aspirador", "robo"]),
    M("daikin", "Daikin", "Ar-condicionado", "motor", "daikin", "Ar-condicionado Daikin com Wi-Fi.", ["ar condicionado"]),
    M("ring", "Ring", "Câmeras", "motor", "ring", "Campainhas e câmeras Ring.", ["campainha", "camera"]),
    M("ezviz", "EZVIZ", "Câmeras", "motor", "ezviz", "Câmeras EZVIZ.", ["camera", "hikvision"]),
    M("homekit_controller", "HomeKit", "Várias", "motor", "homekit_controller",
      "Aparelhos compatíveis com Apple HomeKit pela rede.", ["apple", "homekit"]),
    M("esphome", "ESPHome", "Várias", "motor", "esphome", "Placas ESP32/ESP8266 com ESPHome.", ["esp32", "esp8266", "diy"]),
    M("denonavr", "Denon / Marantz", "TV e som", "motor", "denonavr", "Receivers Denon e Marantz.", ["receiver", "home theater"]),
    M("yamaha_musiccast", "Yamaha MusicCast", "TV e som", "motor", "yamaha_musiccast", "Som Yamaha MusicCast.", ["yamaha"]),
    M("zha", "Zigbee (pendrive)", "Várias", "motor", "zha", "Sensores e lâmpadas Zigbee com um pendrive Zigbee.",
      ["zigbee", "sensor", "sonoff zigbee"]),
]

_POR_ID = {m.id: m for m in MARCAS}
_POR_DOMINIO = {m.dominio: m for m in MARCAS if m.dominio}


def get(marca_id: str) -> Marca | None:
    return _POR_ID.get(marca_id)


def por_dominio(dominio: str) -> Marca | None:
    """Marca do catálogo para uma integração; as que não estão no catálogo (mas o motor tem)
    viram um cartão genérico com o nome da integração."""
    if dominio in _POR_DOMINIO:
        return _POR_DOMINIO[dominio]
    from . import motor
    nome = motor.integracoes().get(dominio)
    if nome:
        return Marca(dominio, nome, "Outras", "motor", dominio, "")
    return None


def _pontos(m: Marca, q: str) -> float:
    nome, palavras = norm(m.nome), [norm(p) for p in m.palavras]
    if nome == q or q in (norm(m.id), norm(m.dominio)):
        return 3
    if nome.startswith(q) or any(p == q for p in palavras):
        return 2
    if q in nome or any(q in p for p in palavras) or q in norm(m.categoria):
        return 1
    return 0


def procurar(q: str, limite: int = 30) -> list[Marca]:
    """Busca por marca ("gree", "lampada", "samsung"). Sem texto: as que ficam em destaque.
    Com o motor instalado, procura também nas ~1000 integrações dele."""
    q = norm(q or "").strip()
    if not q:
        return [m for m in MARCAS if m.destaque]
    achadas = sorted(((p, m) for m in MARCAS if (p := _pontos(m, q))), key=lambda x: -x[0])
    out = [m for _, m in achadas]
    if len(out) < limite:
        from . import motor
        ja = {m.dominio for m in out} | {m.id for m in out}
        for dominio, nome in motor.integracoes().items():
            if dominio in ja:
                continue
            n = norm(nome)
            if q in n or q == dominio:
                out.append(por_dominio(dominio))   # type: ignore[arg-type]
                if len(out) >= limite:
                    break
    return out[:limite]
