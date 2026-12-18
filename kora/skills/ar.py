"""Ar-condicionado por voz: liga, desliga, temperatura, modo, ventilação, swing, sleep, turbo,
timer para desligar e "como está o ar?".

Dois caminhos, nesta ordem:
  1. Ar Gree na rede de casa (Gree+ / EWPE Smart): a Kora acha sozinha, sem conta e sem chave
     (kora/integrations/gree.py). Se não achar, dá pra digitar o IP no cartão da skill.
  2. Home Assistant conectado (skill Casa) com uma entidade climate: usa ela.

Só responde pedidos que falam do ar ("liga o ar", "ar em 22", "como está o ar?"). Logo depois de
um comando do ar, "mais frio", "mais quente" e "coloca em 23" também valem, sem repetir "ar".
O timer de desligar roda aqui no servidor (a Kora precisa estar ligada na hora).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Any

from .. import dados
from ..integrations import gree
from ..integrations.homeassistant import ha
from . import Ctx, Resposta, Skill
from .numeros import duracao, falar_duracao, numeros_em_digitos, sem_duracao

log = logging.getLogger("kora.ar")

ARQUIVO = "ar.json"
TMIN, TMAX = 16, 30
SEGUIDA_S = 120            # "mais frio" sem dizer "ar" vale até 2 min depois do último comando do ar
PROCURA_S = 60             # não procura na rede mais de uma vez por minuto quando ninguém achou

NAO_ACHEI = "Não achei o ar na rede. Ele precisa estar no mesmo Wi-Fi; dá pra procurar no menu Skills."
NAO_RESPONDEU = "O ar não respondeu. Confere se ele está ligado na tomada e no mesmo Wi-Fi."

MODOS = {0: "automático", 1: "frio", 2: "seco", 3: "ventilar", 4: "quente"}
HA_MODOS = {0: "auto", 1: "cool", 2: "dry", 3: "fan_only", 4: "heat"}
VENTOS = {0: "automática", 1: "baixa", 2: "média baixa", 3: "média", 4: "média alta", 5: "alta"}

# ---------------------------------------------------------------- entender o pedido
_AR = re.compile(r"\b(ar condicionado|ar condicionados|condicionado|split|ar)\b")
_NAO_AR = re.compile(r"\b(ar livre|ao ar|ar puro|ar fresco|tomar (um )?ar|qualidade do ar|umidade do ar|pressao do ar|"
                     r"poluicao do ar|corrente de ar|esta no ar|ta no ar|fora do ar|massa de ar|"
                     r"quanto custa|preco|comprar|vale a pena|consome|consumo|gasta|instalar|instalacao|limpar|"
                     r"limpeza|manutencao|o que e|como funciona|qual o melhor|qual melhor)\b")
_DESLIGA = re.compile(r"^(?:pode |por favor |agora )?(desliga|desligar|desligue|desativa|desativar|apaga|apague)\b")
_LIGA = re.compile(r"^(?:pode |por favor |agora )?(liga|ligar|ligue|ativa|ativar|aciona|acionar|acende)\b")
_CANCELA_TIMER = re.compile(r"\b(cancela|cancelar|cancele|tira|tirar|desativa|desliga|apaga|remove)\b.*\b(timer|temporizador|"
                            r"programacao|desligamento|desligar automatico)\b")
_TIMER = re.compile(r"\b(timer|temporizador|programa|programar|agenda|agendar)\b|\b(desliga|desligar|desligue|apaga)\b.*"
                    r"\b(daqui a|daqui|em|dentro de|depois de|por)\b")
_STATUS = re.compile(r"\b(como (esta|ta|que ta|que esta)|qual (e )?(a )?(temperatura|o modo|a velocidade)|"
                     r"em quanto|em quantos graus|quantos graus|esta ligado|ta ligado|esta desligado|ta desligado|"
                     r"ficou ligado|ta funcionando|esta funcionando|estado|status)\b")
_MAIS_FRIO = re.compile(r"\b(mais (frio|fria|gelado|gelada|fresco|fresquinho)|esfria|esfriar|esfrie|gela mais|"
                        r"abaixa|abaixar|baixa|baixar|diminui|diminuir|desce|descer|reduz|reduzir)\b")
_MAIS_QUENTE = re.compile(r"\b(mais (quente|quentinho|morno)|menos (frio|gelado)|esquenta|esquentar|aumenta|aumentar|"
                          r"sobe|subir)\b")
_GRAUS = re.compile(r"\b(\d{1,2})( graus?| grau)?\b")
_MODO_FRIO = re.compile(r"\b(modo )?(frio|gelar|resfriar|refrigerar|cool)\b")
_MODO_SECO = re.compile(r"\b(seco|desumidifica\w*|dry|tirar a umidade)\b")
_MODO_VENTILA = re.compile(r"\b(modo (ventilar|ventilacao|ventilador|vento)|so (ventilar|ventilacao|vento|ventilador)|"
                           r"ventilar so|fan)\b")
_MODO_AUTO = re.compile(r"\b(modo )?(automatico|auto)\b")
_MODO_QUENTE = re.compile(r"\b(modo (quente|aquecer|aquecimento)|aquecer|aquecimento|esquentar o quarto)\b")
_VENTO = re.compile(r"\b(ventilacao|velocidade|vento|ventilador|ventoinha|ventania)\b")
_VENTO_PALAVRAS = [
    (0, re.compile(r"\b(automatica|automatico|auto)\b")),
    (1, re.compile(r"\b(baixa|baixo|minima|minimo|fraca|fraco|devagar|lenta|lento)\b")),
    (5, re.compile(r"\b(alta|alto|maxima|maximo|forte|rapida|rapido)\b")),
    (3, re.compile(r"\b(media|medio|meio)\b")),
]
_VENTO_NUM = re.compile(r"\b([1-5])\b")
_MAIS_VENTO = re.compile(r"\b(mais (vento|ventilacao|forte)|(aumenta|sobe) (a |o )?(ventilacao|vento|velocidade))\b")
_MENOS_VENTO = re.compile(r"\b(menos (vento|ventilacao)|(diminui|abaixa|baixa|reduz) (a |o )?(ventilacao|vento|velocidade))\b")
_SWING = re.compile(r"\b(swing|suingue|oscila\w*|aleta|aletas|palheta|movimento|balanc\w*|mexer|mexendo)\b")
_HORIZONTAL = re.compile(r"\b(horizontal|lados|lado a lado|esquerda|direita)\b")
_SLEEP = re.compile(r"\b(sleep|modo dormir|modo sono|modo noturno|modo noite|pra dormir|para dormir)\b")
_TURBO = re.compile(r"\b(turbo|potencia maxima|maxima potencia)\b")
_SILENCIO = re.compile(r"\b(silencioso|silencio|quiet|sem barulho)\b")
_LUZ = re.compile(r"\b(luz|luzes|luzinha) do (ar|split|aparelho)\b|\b(display|visor|painel)\b")
_TIRA = re.compile(r"\b(desliga|desligar|desligue|desativa|desativar|tira|tirar|sem|para|parar|pare|apaga|apague|fixa|"
                   r"fixar|trava|travar)\b")
_TA_FRIO = re.compile(r"\b(ta|esta|tá|ficou|fica) (muito |meio |bem |um pouco |mt )?(frio|gelado|fria|gelada)\b")
_TA_QUENTE = re.compile(r"\b(ta|esta|ficou|fica) (muito |meio |bem |um pouco |mt )?(quente|abafado)\b|\b(calor|calorao)\b")
_LEMBRETE = re.compile(r"\b(me lembra|lembra|lembrete|me avisa|avisa|lista)\b")
_AJUSTE = re.compile(r"^(em|no|na|pra|para) |\b(coloca|coloque|poe|ponha|bota|deixa|deixe|muda|mude|ajusta|ajuste|seta|"
                     r"aumenta|abaixa|diminui|sobe|baixa|desce|esfria|esquenta|mais|menos|modo|ventilacao|velocidade)\b")
_CONTEXTO_TEMP = re.compile(r"\b(temperatura|em|no|na|pra|para|deixa|coloca|poe|bota|ajusta|muda|seta)\b")


def menciona_ar(t: str) -> bool:
    return bool(_AR.search(t)) and not _NAO_AR.search(t)


def _nivel_vento(s: str, numeros: bool = True) -> int | None:
    for nivel, rx in _VENTO_PALAVRAS:
        if rx.search(s):
            return nivel
    m = _VENTO_NUM.search(s) if numeros else None
    return int(m.group(1)) if m else None


def entender(t: str) -> dict[str, Any] | None:
    """Texto normalizado -> o que mudar. None = não é um pedido do ar que eu entenda.
    Chaves: ligar (bool), temp (int), delta (int), modo, vento, vento_delta, swing, swing_h, sleep, turbo,
    silencio, luz, desligar_em (s), cancelar_timer, status, fora (temperatura fora de 16..30)."""
    t = numeros_em_digitos(t)
    if _LEMBRETE.search(t):
        return None   # "me lembra de desligar o ar" é da skill de lembretes
    if _CANCELA_TIMER.search(t):
        return {"cancelar_timer": True}
    p: dict[str, Any] = {}
    d = duracao(t) if _TIMER.search(t) else None
    if d and re.search(r"\b(desliga\w*|apaga\w*|timer|temporizador|programa\w*)\b", t):
        p["desligar_em"] = d[0]
        t = sem_duracao(t)

    recurso = next((nome for nome, rx in (("sleep", _SLEEP), ("turbo", _TURBO), ("silencio", _SILENCIO),
                                          ("swing", _SWING), ("luz", _LUZ)) if rx.search(t)), None)
    tira = bool(_TIRA.search(t))
    if recurso:
        p["swing_h" if recurso == "swing" and _HORIZONTAL.search(t) else recurso] = not tira
        if not tira:
            p["ligar"] = True
    elif _DESLIGA.search(t) and "desligar_em" not in p:
        return {"ligar": False}
    elif _LIGA.search(t):
        p["ligar"] = True

    if _MODO_VENTILA.search(t):
        p["modo"] = 3
    elif _VENTO.search(t):
        if _MAIS_VENTO.search(t):
            p["vento_delta"] = 1
        elif _MENOS_VENTO.search(t):
            p["vento_delta"] = -1
        else:
            nivel = _nivel_vento(t[_VENTO.search(t).end():])
            nivel = _nivel_vento(t, numeros=False) if nivel is None else nivel
            if nivel is not None:
                p["vento"] = nivel
    if "modo" not in p:
        if _MODO_SECO.search(t):
            p["modo"] = 2
        elif _MODO_QUENTE.search(t):
            p["modo"] = 4
        elif _MODO_AUTO.search(t) and "vento" not in p:
            p["modo"] = 0
        elif _MODO_FRIO.search(t) and not _TA_FRIO.search(t) and not re.search(r"\bmais (frio|fria)\b", t):
            p["modo"] = 1

    if "vento" not in p and "vento_delta" not in p:
        m = _GRAUS.search(t)
        if m and (m.group(2) or _CONTEXTO_TEMP.search(t)):
            n = int(m.group(1))
            relativo = re.search(r"\b(mais|menos|aumenta|abaixa|diminui|sobe|baixa|desce)\b", t)
            if relativo and n <= 5:
                p["delta"] = -n if (_MAIS_FRIO.search(t) or re.search(r"\bmenos\b", t)) else n
            elif TMIN <= n <= TMAX:
                p["temp"] = n
            else:
                p["fora"] = n
        if not any(k in p for k in ("temp", "delta", "fora")) and recurso is None:
            if _TA_FRIO.search(t):
                p["delta"] = 1
            elif _TA_QUENTE.search(t):
                p["delta"] = -1
            elif _MAIS_FRIO.search(t):
                p["delta"] = -1
            elif _MAIS_QUENTE.search(t):
                p["delta"] = 1
    if not p and _STATUS.search(t):
        return {"status": True}
    return p or None


# ---------------------------------------------------------------- guardar
def _ler() -> dict[str, Any]:
    d = dados.ler(ARQUIVO, {})
    return d if isinstance(d, dict) else {}


def _gravar(**mudancas: Any) -> None:
    d = _ler()
    d.update(mudancas)
    dados.gravar(ARQUIVO, d)


def _ar_de_outro_jeito() -> bool:
    """Tem um ar pareado por Matter ou pela conta Tuya (skill Aparelhos)?"""
    try:
        from ..aparelhos import todos
        return any(d.tipo == "ar" for d in todos())
    except Exception:
        return False


def _aparelho() -> gree.Aparelho | None:
    a = _ler().get("aparelho")
    return gree.Aparelho.de_dict(a) if isinstance(a, dict) else None


def _nome(ap: gree.Aparelho) -> str:
    n = ap.nome if ap.nome and not re.fullmatch(r"[0-9a-fA-F]{12}", ap.nome) else "Ar Gree"
    return f"{n} ({ap.ip})"


def _graus(n: int) -> str:
    return f"{n} grau" if n == 1 else f"{n} graus"


# ---------------------------------------------------------------- caminhos (Gree e Home Assistant)
class _Gree:
    """Ar Gree na rede local."""

    def __init__(self, ap: gree.Aparelho) -> None:
        self.ap = ap

    async def _com_reconexao(self, fn):
        try:
            return await fn(self.ap)
        except gree.SemResposta:
            # IP pode ter mudado (DHCP) ou a chave caducou: procura pelo MAC e conecta de novo.
            achados = await gree.procurar()
            novo = next((a for a in achados if a.mac == self.ap.mac), None)
            if not novo:
                raise
            novo.nome = novo.nome or self.ap.nome
            self.ap = await gree.vincular(novo)
            _gravar(aparelho=self.ap.para_dict())
            return await fn(self.ap)

    async def estado(self) -> dict[str, Any]:
        st = await self._com_reconexao(gree.estado)
        return {"ligado": bool(st.get("Pow")), "modo": st.get("Mod"), "temp": st.get("SetTem"),
                "vento": st.get("WdSpd"), "ambiente": gree.temperatura_ambiente(st),
                "swing": bool(st.get("SwUpDn")), "sleep": bool(st.get("SwhSlp")), "turbo": bool(st.get("Tur")),
                "silencio": bool(st.get("Quiet")), "bruto": st}

    async def aplicar(self, mud: dict[str, Any]) -> None:
        v: dict[str, Any] = {}
        if "ligar" in mud:
            v["Pow"] = 1 if mud["ligar"] else 0
        if "modo" in mud:
            v["Mod"] = mud["modo"]
        if "temp" in mud:
            v.update({"TemUn": 0, "SetTem": mud["temp"], "TemRec": 0})
        if "vento" in mud:
            v["WdSpd"] = mud["vento"]
        if "swing" in mud:
            v["SwUpDn"] = 1 if mud["swing"] else 0
        if "swing_h" in mud:
            v["SwingLfRig"] = 1 if mud["swing_h"] else 0
        if "sleep" in mud:
            v.update({"SwhSlp": 1 if mud["sleep"] else 0, "SlpMod": 1 if mud["sleep"] else 0})
        if "turbo" in mud:
            v["Tur"] = 1 if mud["turbo"] else 0
        if "silencio" in mud:
            v["Quiet"] = 1 if mud["silencio"] else 0
        if "luz" in mud:
            v["Lig"] = 1 if mud["luz"] else 0
        if v:
            await self._com_reconexao(lambda ap: gree.mandar(ap, v))


class _HA:
    """Entidade climate do Home Assistant (skill Casa conectada)."""

    def __init__(self, entity_id: str) -> None:
        self.eid = entity_id

    @staticmethod
    def achar() -> "_HA | None":
        if not ha.enabled:
            return None
        climas = [e for e in ha.entities.values() if e.domain == "climate"]
        return _HA(climas[0].entity_id) if climas else None

    async def _ler(self) -> dict[str, Any]:
        r = await ha.http.get(f"/api/states/{self.eid}")
        r.raise_for_status()
        return r.json()

    async def estado(self) -> dict[str, Any]:
        s = await self._ler()
        a = s.get("attributes") or {}
        modo = next((k for k, v in HA_MODOS.items() if v == s.get("state")), None)
        if s.get("state") == "heat_cool":
            modo = 0
        temp = a.get("temperature")
        amb = a.get("current_temperature")
        return {"ligado": s.get("state") not in ("off", "unavailable", "unknown"), "modo": modo,
                "temp": round(temp) if isinstance(temp, (int, float)) else None,
                "vento": None, "vento_txt": a.get("fan_mode"),
                "ambiente": round(amb) if isinstance(amb, (int, float)) else None,
                "swing": a.get("swing_mode") not in (None, "off"), "preset": a.get("preset_mode"),
                "atributos": a}

    async def _servico(self, servico: str, **dados_: Any) -> None:
        res = await ha.call_service("climate", servico, {"entity_id": self.eid, **dados_})
        if res != "ok":
            raise RuntimeError(res)

    @staticmethod
    def _escolhe(opcoes: list[str], desejos: list[str]) -> str | None:
        baixas = {o.lower(): o for o in opcoes or []}
        return next((baixas[d] for d in desejos if d in baixas), None)

    async def aplicar(self, mud: dict[str, Any]) -> None:
        a = (await self._ler()).get("attributes") or {}
        if mud.get("ligar") is False:
            await self._servico("turn_off")
            return
        if "modo" in mud:
            await self._servico("set_hvac_mode", hvac_mode=HA_MODOS[mud["modo"]])
        elif mud.get("ligar"):
            await self._servico("turn_on")
        if "temp" in mud:
            await self._servico("set_temperature", temperature=mud["temp"])
        if "vento" in mud:
            desejo = {0: ["auto"], 1: ["low", "quiet", "baixo"], 2: ["medium low", "low"], 3: ["medium", "middle", "mid"],
                      4: ["medium high", "high"], 5: ["high", "turbo", "strong", "max"]}[mud["vento"]]
            fm = self._escolhe(a.get("fan_modes") or [], desejo)
            if not fm:
                raise RuntimeError("velocidade não disponível")
            await self._servico("set_fan_mode", fan_mode=fm)
        for chave, liga, desliga in (("swing", ["vertical", "on", "both", "swing"], ["off"]),
                                     ("swing_h", ["horizontal", "both"], ["off"])):
            if chave in mud:
                sm = self._escolhe(a.get("swing_modes") or [], liga if mud[chave] else desliga)
                if not sm:
                    raise RuntimeError("swing não disponível")
                await self._servico("set_swing_mode", swing_mode=sm)
        for chave, preset in (("sleep", ["sleep"]), ("turbo", ["boost", "turbo"]), ("silencio", ["quiet", "eco"])):
            if chave in mud:
                pm = self._escolhe(a.get("preset_modes") or [], preset if mud[chave] else ["none", "comfort", "home"])
                if not pm:
                    raise RuntimeError(f"{chave} não disponível")
                await self._servico("set_preset_mode", preset_mode=pm)


# ---------------------------------------------------------------- a skill
class ArCondicionado(Skill):
    id = "ar"
    nome = "Ar-condicionado"
    descricao = ("Liga, desliga e ajusta o ar-condicionado Gree pela rede de casa (acha sozinho, sem conta). "
                 "Com o Home Assistant conectado, também controla o ar de lá.")
    exemplos = ["Kora, liga o ar", "Kora, ar em 22 graus", "Kora, deixa o ar mais frio", "Kora, ar no modo seco",
                "Kora, ventilação do ar no máximo", "Kora, liga o swing do ar", "Kora, modo sleep no ar",
                "Kora, desliga o ar daqui a 1 hora", "Kora, como está o ar?", "Kora, desliga o ar"]
    ordem = 12
    conta = "aparelho"
    conta_campo = {"id": "ip", "rotulo": "IP do ar (só se ele não aparecer sozinho)", "placeholder": "192.168.0.20"}

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._ultimo = float("-inf")     # último comando do ar ("mais frio" sem dizer "ar"); -inf: monotonic() é pequeno logo depois de ligar
        self._procurou = float("-inf")   # nunca procurou: procura já no primeiro pedido
        self._achados: list[gree.Aparelho] = []
        self._procurando = False
        self._erro = ""
        self._timer: asyncio.Task | None = None

    # ---------- pedidos
    def _e_comigo(self, ctx: Ctx) -> dict[str, Any] | None:
        t = ctx.t
        if menciona_ar(t):
            return entender(t)
        if time.monotonic() - self._ultimo < SEGUIDA_S and not _NAO_AR.search(t) and _AJUSTE.search(t):
            p = entender(t)   # logo depois de um comando do ar: "mais frio", "coloca em 23", "ventilação alta"
            permitido = {"temp", "delta", "fora", "vento", "vento_delta"} | ({"modo"} if "modo" in t else set())
            if p and set(p) <= permitido:
                return p
        return None

    def reconhece(self, ctx: Ctx) -> bool:
        return bool(menciona_ar(ctx.t) and entender(ctx.t))

    async def _caminho(self) -> _Gree | _HA | None:
        """Ar Gree já conectado; senão o ar do Home Assistant; senão procura na rede (no máximo 1x/min)."""
        ap = _aparelho()
        if ap and ap.chave:
            return _Gree(ap)
        await ha.refresh()
        h = _HA.achar()
        if h:
            return h
        if time.monotonic() - self._procurou > PROCURA_S:
            await self._procurar(ap.ip if ap else os.getenv("KORA_AR_IP", "").strip())
            ap = _aparelho()
            if ap and ap.chave:
                return _Gree(ap)
        return None

    async def responder(self, ctx: Ctx) -> Resposta | None:
        pedido = self._e_comigo(ctx)
        if not pedido:
            return None
        if "fora" in pedido:
            return Resposta(f"Dá pra colocar o ar entre {TMIN} e {TMAX} graus.")
        async with self._lock:
            caminho = await self._caminho()
            if caminho is None:
                if ha.enabled or _ar_de_outro_jeito():
                    return None   # deixa a skill Casa (Home Assistant) ou a de Aparelhos (Matter/Tuya) tentar
                return Resposta(NAO_ACHEI)
            self._ultimo = time.monotonic()
            try:
                return Resposta(await self._executar(caminho, pedido))
            except gree.SemResposta:
                return Resposta(NAO_RESPONDEU)
            except RuntimeError as exc:
                log.warning("ar: %s", exc)
                if "não disponível" in str(exc):
                    return Resposta("Esse ar não tem essa opção.")
                return Resposta("Não consegui mudar o ar agora.")

    async def _executar(self, c: _Gree | _HA, p: dict[str, Any]) -> str:
        if p.get("cancelar_timer"):
            if not _ler().get("desligar_em"):
                return "O ar não tinha timer."
            self._cancelar_timer()
            return "Timer do ar cancelado."
        if p.get("status"):
            return self._falar_estado(await c.estado())

        mud = {k: v for k, v in p.items() if k not in ("delta", "vento_delta", "desligar_em")}
        precisa_estado = "delta" in p or "vento_delta" in p or any(k in p for k in ("turbo", "silencio", "sleep"))
        st = await c.estado() if precisa_estado else {}
        if "delta" in p:
            base = st.get("temp") if isinstance(st.get("temp"), int) else 24
            alvo = max(TMIN, min(TMAX, base + p["delta"]))
            if alvo == base:
                return f"O ar já está em {_graus(base)}, o {'mínimo' if p['delta'] < 0 else 'máximo'}."
            mud["temp"] = alvo
            if not st.get("ligado"):
                mud["ligar"] = True
        if "vento_delta" in p:
            atual = st.get("vento") if isinstance(st.get("vento"), int) else 3
            atual = 3 if atual == 0 else atual
            mud["vento"] = max(1, min(5, atual + 2 * p["vento_delta"]))
        modo = mud.get("modo", st.get("modo"))
        if mud.get("turbo") and modo not in (1, 2, None):
            return "O turbo só funciona no modo frio ou seco."
        if mud.get("silencio") and modo in (2, 3):
            return "O modo silencioso não funciona no seco nem no ventilar."
        if mud.get("sleep") and modo in (0, 3):
            return "O sleep não funciona no automático nem no ventilar."

        if mud:
            await c.aplicar(mud)
        partes = self._confirmacao(mud)
        if "desligar_em" in p:
            seg = max(60, int(p["desligar_em"]))
            self._agendar(time.time() + seg)
            partes.append(f"desliga em {falar_duracao(seg)}" if partes else f"o ar desliga em {falar_duracao(seg)}")
        if not partes:
            return "Pronto."
        frase = ", ".join(partes)
        return frase[0].upper() + frase[1:] + "."

    @staticmethod
    def _confirmacao(m: dict[str, Any]) -> list[str]:
        if m.get("ligar") is False:
            return ["ar desligado"]
        partes = []
        if m.get("ligar") and not any(k in m for k in ("sleep", "turbo", "silencio", "swing", "swing_h", "luz")):
            partes.append("ar ligado")
        if "temp" in m:
            partes.append(f"{_graus(m['temp'])}" if partes else f"ar em {_graus(m['temp'])}")
        if "modo" in m:
            partes.append(f"modo {MODOS[m['modo']]}")
        if "vento" in m:
            partes.append(f"ventilação {VENTOS[m['vento']]}")
        for chave, nome in (("swing", "swing"), ("swing_h", "swing horizontal"), ("sleep", "modo sleep"),
                            ("turbo", "turbo"), ("silencio", "modo silencioso"), ("luz", "luz do ar")):
            if chave in m:
                partes.append(f"{nome} {'ligado' if m[chave] else 'desligado'}" if chave != "luz"
                              else f"{nome} {'acesa' if m[chave] else 'apagada'}")
        return partes

    def _falar_estado(self, st: dict[str, Any]) -> str:
        amb = st.get("ambiente")
        ambiente = f" A temperatura ambiente é {_graus(amb)}." if amb else ""
        timer = ""
        fim = _ler().get("desligar_em") or 0
        if fim and fim > time.time():
            timer = f" Desliga em {falar_duracao(max(60, round((fim - time.time()) / 60) * 60))}."
        if not st.get("ligado"):
            return f"O ar está desligado.{ambiente}"
        partes = ["O ar está ligado"]
        if st.get("modo") in MODOS:
            partes.append(f"no {MODOS[st['modo']]}" if st["modo"] != 3 else "no ventilar")
        if isinstance(st.get("temp"), int) and st.get("modo") != 3:
            partes.append(f"em {_graus(st['temp'])}")
        extras = []
        if st.get("turbo"):
            extras.append("turbo")
        if st.get("sleep"):
            extras.append("sleep")
        frase = ", ".join(partes) + (f", com {' e '.join(extras)}" if extras else "") + "."
        return frase + ambiente + timer

    # ---------- timer para desligar
    def _agendar(self, quando: float) -> None:
        _gravar(desligar_em=quando)
        self._iniciar_timer()

    def _cancelar_timer(self) -> None:
        _gravar(desligar_em=0)
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _iniciar_timer(self) -> None:
        if self._timer:
            self._timer.cancel()
        fim = _ler().get("desligar_em") or 0
        if not fim:
            return
        if fim < time.time() - 300:   # a Kora estava desligada na hora: não desliga o ar do nada depois
            _gravar(desligar_em=0)
            return
        try:
            self._timer = asyncio.get_running_loop().create_task(self._esperar(fim))
        except RuntimeError:
            self._timer = None

    async def _esperar(self, fim: float) -> None:
        await asyncio.sleep(max(0.0, fim - time.time()))
        if (_ler().get("desligar_em") or 0) != fim:
            return
        _gravar(desligar_em=0)
        try:
            async with self._lock:
                c = await self._caminho()
                if c:
                    await c.aplicar({"ligar": False})
                    log.info("ar: desligado pelo timer")
        except Exception:
            log.warning("ar: o timer não conseguiu desligar o ar", exc_info=True)

    # ---------- procurar na rede
    async def _procurar(self, ip: str = "") -> gree.Aparelho | None:
        self._procurou = time.monotonic()
        self._procurando = True
        self._erro = ""
        try:
            achados = await gree.procurar([ip] if ip else None)
            if ip and not achados:   # o IP digitado não respondeu: tenta a rede toda
                achados = await gree.procurar()
            self._achados = achados
            if not achados:
                self._erro = "nao_achou"
                return None
            antigo = _aparelho()
            escolhido = next((a for a in achados if ip and a.ip == ip), None) or \
                next((a for a in achados if antigo and a.mac == antigo.mac), None) or achados[0]
            try:
                escolhido = await gree.vincular(escolhido)
            except gree.SemResposta:
                self._erro = "nao_conectou"
                _gravar(aparelho={**escolhido.para_dict(), "chave": ""})
                return None
            _gravar(aparelho=escolhido.para_dict())
            log.info("ar: conectado a %s", _nome(escolhido))
            return escolhido
        except OSError as exc:
            log.warning("ar: procura falhou: %s", exc)
            self._erro = "rede"
            return None
        finally:
            self._procurando = False

    async def _procurar_fundo(self) -> None:
        try:
            async with self._lock:
                if not (_aparelho() or gree.Aparelho("", "")).chave:
                    await self._procurar(os.getenv("KORA_AR_IP", "").strip())
        except Exception:
            log.warning("ar: procura na subida falhou", exc_info=True)

    async def ao_mudar(self) -> None:
        """Na subida: retoma o timer e, se ainda não tem ar, procura na rede sem segurar a Kora."""
        self._iniciar_timer()
        if not (_aparelho() or gree.Aparelho("", "")).chave and self.ativa():
            self._fundo = asyncio.get_running_loop().create_task(self._procurar_fundo())

    # ---------- menu
    def conectada(self) -> bool | None:
        ap = _aparelho()
        return bool((ap and ap.chave) or _HA.achar())

    def conta_nome(self) -> str:
        ap = _aparelho()
        if ap and ap.chave:
            return _nome(ap)
        h = _HA.achar()
        if h:
            e = ha.entities.get(h.eid)
            return f"Home Assistant: {e.name if e else h.eid}"
        return ""

    def status(self) -> dict[str, Any]:
        ap = _aparelho()
        if self._procurando:
            return {"pronta": False, "texto": "Procurando o ar na rede…"}
        if ap and ap.chave:
            outros = len([a for a in self._achados if a.mac != ap.mac])
            extra = f" Achei mais {outros} na rede; para trocar, digite o IP e aperte Procurar." if outros else ""
            return {"pronta": True, "texto": f"Conectado: {_nome(ap)}.{extra}"}
        if ap and self._erro == "nao_conectou":
            return {"pronta": False, "texto": f"Encontrado: {_nome(ap)}, mas ele não aceitou conectar. Tente Procurar de novo."}
        if _HA.achar():
            return {"pronta": True, "texto": "Usando o ar do Home Assistant."}
        if self._erro:
            return {"pronta": False, "texto": "Não encontrei o ar na rede. Ele precisa estar no mesmo Wi-Fi deste computador."}
        return {"pronta": False, "texto": "Aperte Procurar para achar o ar na rede."}

    async def conectar(self, base_url: str, extra: dict[str, Any] | None = None) -> str:
        ip = str((extra or {}).get("ip") or "").strip()
        if ip and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
            raise RuntimeError("Digite só o IP, tipo 192.168.0.20.")
        async with self._lock:
            ap = await self._procurar(ip)
        if ap:
            return f"Conectado: {_nome(ap)}."
        if self._erro == "nao_conectou":
            raise RuntimeError("Achei o ar, mas ele não aceitou conectar. Tente de novo em alguns segundos.")
        raise RuntimeError("Não achei o ar. Confira se ele está no mesmo Wi-Fi deste computador e pareado no app "
                           "Gree+ ou EWPE Smart. Se souber o IP dele, digite e aperte Procurar.")

    async def desconectar(self) -> None:
        self._cancelar_timer()
        _gravar(aparelho=None)
        self._achados, self._erro = [], ""


SKILL = ArCondicionado()
