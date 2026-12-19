"""Clima pelo Open-Meteo (grátis, sem chave, sem conta). Cidade padrão nos ajustes (Cuiabá).

"Kora, como tá o tempo?", "vai chover amanhã?", "quantos graus em São Paulo?".
Se a internet ou o Open-Meteo falhar, ela diz que não conseguiu: nunca inventa a previsão.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

import httpx

from . import Ajuste, Ctx, Resposta, Skill
from .. import rede
from ..text import norm

log = logging.getLogger("kora.clima")

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
TEMPO_URL = "https://api.open-meteo.com/v1/forecast"
CACHE_S = 600            # previsão guardada por 10 min: a segunda pergunta sai na hora

FALHOU = "Não consegui ver o clima agora."

_http = rede.cliente(timeout=httpx.Timeout(4.0, connect=3.0))  # TLS compartilhado (kora/rede.py)

# Códigos WMO que o Open-Meteo usa.
WMO = {
    0: "céu limpo", 1: "quase sem nuvens", 2: "parcialmente nublado", 3: "nublado",
    45: "neblina", 48: "neblina", 51: "garoa fraca", 53: "garoa", 55: "garoa forte",
    56: "garoa gelada", 57: "garoa gelada", 61: "chuva fraca", 63: "chuva", 65: "chuva forte",
    66: "chuva gelada", 67: "chuva gelada", 71: "neve fraca", 73: "neve", 75: "neve forte", 77: "granizo fino",
    80: "pancadas de chuva fracas", 81: "pancadas de chuva", 82: "pancadas de chuva fortes",
    85: "neve", 86: "neve forte", 95: "trovoada", 96: "trovoada com granizo", 99: "trovoada com granizo",
}

_CHUVA = r"vai chover|chover|chove|chovendo|chuva|guarda chuva"
_TEMP = r"temperatura|quantos graus|(ta|esta|vai fazer|faz|fazendo|vai estar|vai ta) (muito )?(calor|frio)"
_CLIMA = re.compile(
    rf"\b({_CHUVA}|{_TEMP}|clima|previsao do tempo|previsao( (pra|para|de) (hoje|amanha|depois de amanha))?$|"
    r"que tempo|como (esta|ta|vai estar|vai ta|vai ficar|fica) o tempo|"
    r"tempo (hoje|amanha|agora|em|no|na|la|pra|para)|umidade|(ta|esta|vai fazer) sol)\b"
)
_NAO = re.compile(r"^(o que (e|significa|quer dizer)|explica|me explica|define|significado)\b|"
                  r"\b(forno|agua|corpo|febre|geladeira|freezer|piscina|cpu|processador|placa|motor|oleo|bebe)\b")
_DIA = re.compile(r"\b(depois de amanha|amanha|hoje|agora)\b")
_CIDADE = re.compile(r"\b(?:em|no|na|de|pra|para) ([a-z][a-z ]*?)(?: (?:hoje|amanha|depois de amanha|agora|a tarde|a noite|de manha))*$")
_NAO_CIDADE = re.compile(r"^(hoje|amanha|depois|agora|semana|fim de semana|rua|hora|tarde|noite|manha|madrugada|"
                         r"tempo|chuva|calor|frio|sol|o tempo|a semana|essa semana|esta semana|ai|aqui|casa)\b")

# 19/12: "e amanhã?", "e em São Paulo?" logo depois de uma resposta do clima: continua no clima (antes ia para a IA,
# que inventava a previsão).
_SEGUE = re.compile(r"^e (?:pra |para |no |na |em )?(?:hoje|amanha|depois de amanha|agora|a noite|a tarde|de noite)\b.*$|"
                    r"^e (?:em|no|na|pra|para) [a-z][a-z ]*$")
_FOI_CLIMA = re.compile(r"\b(graus|chance de chuva|maxima|minima)\b")

_geo: dict[str, dict[str, Any] | None] = {}
_prev: dict[tuple[float, float], tuple[float, dict[str, Any]]] = {}


def descreve(code: Any) -> str:
    try:
        return WMO.get(int(code), "")
    except (TypeError, ValueError):
        return ""


def _n(x: Any) -> int | None:
    try:
        return round(float(x))
    except (TypeError, ValueError):
        return None


def entende(t: str) -> dict[str, Any]:
    """'vai chover amanha em sao paulo' -> {'tipo': 'chuva', 'dia': 1, 'cidade': 'sao paulo'}"""
    m = _DIA.search(t)
    dia = {"depois de amanha": 2, "amanha": 1}.get(m.group(1), 0) if m else 0
    tipo = "chuva" if re.search(rf"\b({_CHUVA})\b", t) else "temp" if re.search(rf"\b({_TEMP})\b", t) else "geral"
    cidade = ""
    c = _CIDADE.search(t)
    if c:
        cand = c.group(1).strip()
        if cand and not _NAO_CIDADE.search(cand) and not re.search(rf"\b({_CHUVA}|{_TEMP}|clima|previsao)\b", cand):
            cidade = cand
    return {"tipo": tipo, "dia": dia, "cidade": cidade}


async def achar_cidade(nome: str) -> dict[str, Any] | None:
    chave = nome.strip().lower()
    if chave in _geo:
        return _geo[chave]
    r = await _http.get(GEO_URL, params={"name": nome, "count": 5, "language": "pt", "format": "json"})
    r.raise_for_status()
    achados = r.json().get("results") or []
    # Preferir o Brasil quando o nome existe em vários países ("Cuiabá", "Natal", "Vitória"...).
    lugar = next((x for x in achados if x.get("country_code") == "BR"), achados[0] if achados else None)
    _geo[chave] = lugar
    return lugar


async def previsao(lat: float, lon: float) -> dict[str, Any]:
    chave = (round(lat, 3), round(lon, 3))
    guardada = _prev.get(chave)
    if guardada and time.time() - guardada[0] < CACHE_S:
        return guardada[1]
    r = await _http.get(TEMPO_URL, params={
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 3,
        "current": "temperature_2m,apparent_temperature,weather_code,relative_humidity_2m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
    })
    r.raise_for_status()
    dados = r.json()
    _prev[chave] = (time.time(), dados)
    return dados


def frase(dados: dict[str, Any], cidade: str, tipo: str, dia: int) -> str:
    atual = dados.get("current") or {}
    diario = dados.get("daily") or {}

    def d(campo: str) -> Any:
        valores = diario.get(campo) or []
        return valores[dia] if len(valores) > dia else None

    maxima, minima = _n(d("temperature_2m_max")), _n(d("temperature_2m_min"))
    chuva = _n(d("precipitation_probability_max"))
    ceu = descreve(d("weather_code"))
    quando = ["Hoje", "Amanhã", "Depois de amanhã"][dia]

    if tipo == "chuva":
        if chuva is None:
            return f"Não tenho a chance de chuva para {quando.lower()} em {cidade}."
        if chuva < 15:
            return f"{quando} em {cidade} não deve chover, só {chuva} por cento de chance."
        return f"{quando} em {cidade} a chance de chuva é de {chuva} por cento."

    agora_t, sensacao = _n(atual.get("temperature_2m")), _n(atual.get("apparent_temperature"))
    if tipo == "temp":
        if dia == 0 and agora_t is not None:
            extra = f", com sensação de {sensacao}" if sensacao is not None and abs(sensacao - agora_t) >= 3 else ""
            return f"Agora faz {agora_t} graus em {cidade}{extra}."
        if maxima is not None and minima is not None:
            return f"{quando} em {cidade} a máxima é {maxima} e a mínima {minima} graus."
        return FALHOU

    partes = []
    if dia == 0 and agora_t is not None:
        ceu_agora = descreve(atual.get("weather_code"))
        partes.append(f"Em {cidade} agora faz {agora_t} graus" + (f", {ceu_agora}." if ceu_agora else "."))
        if maxima is not None and minima is not None:
            partes.append(f"Hoje a máxima é {maxima} e a mínima {minima}"
                          + (f", com {chuva} por cento de chance de chuva." if chuva is not None else "."))
    else:
        if maxima is None or minima is None:
            return FALHOU
        partes.append(f"{quando} em {cidade}: " + (f"{ceu}, " if ceu else "") + f"máxima de {maxima} e mínima de {minima}"
                      + (f", com {chuva} por cento de chance de chuva." if chuva is not None else "."))
    return " ".join(partes) if partes else FALHOU


async def resumo_de_hoje(cidade: str = "") -> str:
    """Uma frase com o tempo de hoje, para a rotina de bom dia. Vazio se não deu."""
    try:
        lugar = await achar_cidade(cidade or SKILL.ajuste("cidade"))
        if not lugar:
            return ""
        return frase(await previsao(lugar["latitude"], lugar["longitude"]), lugar.get("name") or cidade, "geral", 0)
    except Exception:
        log.warning("clima: falhou no resumo", exc_info=True)
        return ""


class Clima(Skill):
    id = "clima"
    nome = "Clima"
    descricao = "Previsão do tempo pelo Open-Meteo, grátis e sem conta. Hoje, amanhã e depois de amanhã."
    exemplos = ["Kora, como tá o tempo?", "Kora, vai chover amanhã?", "Kora, quantos graus em São Paulo?"]
    ordem = 40
    ajustes = [Ajuste("cidade", "Cidade padrão", env="KORA_CIDADE", padrao="Cuiabá",
                      ajuda="Usada quando você não fala a cidade.")]

    def reconhece(self, ctx: Ctx) -> bool:
        return (bool(_CLIMA.search(ctx.t)) and not _NAO.search(ctx.t)) or self._seguida(ctx)

    @staticmethod
    def _seguida(ctx: Ctx) -> bool:
        t = ctx.t.strip(" ?.!")
        return bool(_SEGUE.match(t)) and bool(_FOI_CLIMA.search(norm(ctx.ultima_resposta())))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        if not self.reconhece(ctx):
            return None
        pedido = entende(ctx.t.strip(" ?.!"))
        if self._seguida(ctx) and not _CLIMA.search(ctx.t):
            antes = norm(ctx.ultima_resposta())
            if "chance de chuva" in antes and "maxima" not in antes:
                pedido["tipo"] = "chuva"   # "vai chover amanhã?" … "e depois de amanhã?"
            if not pedido["cidade"]:
                m = re.search(r"\bem ([a-z][a-z ]*?)(?= agora| a chance| faz| com| amanha| hoje|$)", antes)
                if m and not _NAO_CIDADE.search(m.group(1)):
                    pedido["cidade"] = m.group(1)
        nome = pedido["cidade"] or self.ajuste("cidade")
        try:
            lugar = await achar_cidade(nome)
            if not lugar:
                return Resposta(f"Não achei a cidade {nome}.")
            dados = await previsao(lugar["latitude"], lugar["longitude"])
        except Exception:
            log.warning("clima: falhou", exc_info=True)
            return Resposta(FALHOU)
        return Resposta(frase(dados, lugar.get("name") or nome, pedido["tipo"], pedido["dia"]))

    def status(self):
        return {"pronta": True, "texto": f"cidade padrão: {self.ajuste('cidade')}"}

    async def ao_mudar(self) -> None:
        _prev.clear()


SKILL = Clima()
