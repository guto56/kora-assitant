"""Aparelhos da casa: tudo o que liga a Kora a lâmpadas, tomadas, ar, TVs e afins.

Três caminhos, que se completam:
  - matter.py:  Matter (padrão aberto). A Kora é o "controlador": pareia pelo QR code ou
                código de 11 dígitos do aparelho. Roda o servidor aberto do matter.js.
  - tuya.py:    conta Tuya / Smart Life pelo login oficial (OAuth). Funciona pela nuvem,
                então controla aparelhos de outras casas também.
  - motor.py:   as integrações do Home Assistant "por baixo": a Kora instala e cuida de um
                Home Assistant só dela, escondido, e cada marca vira um cartão no menu.
Mais:
  - catalogo.py:   a lista de marcas que aparece no menu (com a busca).
  - descoberta.py: o botão "Buscar dispositivos" (procura na rede de casa).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

TIPOS = ("luz", "tomada", "ar", "ventilador", "cortina", "fechadura", "tv", "sensor", "outro")


@dataclass
class Dispositivo:
    id: str                    # "matter:5", "tuya:eb12..."
    origem: str                # matter | tuya
    nome: str
    tipo: str = "outro"        # um de TIPOS
    ligado: bool | None = None
    online: bool = True
    brilho: int | None = None  # 0-100, só luz com dimmer
    temp: int | None = None    # ar: temperatura pedida

    def para_menu(self) -> dict[str, Any]:
        return asdict(self)


def todos() -> list[Dispositivo]:
    """Aparelhos que a Kora controla direto (Matter + Tuya). Os do Home Assistant ficam no
    cache do `ha`, que a skill Casa já usa."""
    from . import matter, tuya
    out: list[Dispositivo] = []
    for fonte in (matter.servidor, tuya.conta):
        try:
            out.extend(fonte.dispositivos())
        except Exception:
            pass
    return out
