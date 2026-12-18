"""Cotação de moedas pela AwesomeAPI (economia.awesomeapi.com.br): grátis e sem chave.

"Kora, quanto tá o dólar?", "cotação do euro", "quanto vale o bitcoin?", "converte 50 dólares em reais",
"100 reais em euro". Respondida aqui, sem IA. Se a AwesomeAPI não responder, o pedido vai para a
pesquisa na web (quando ela está ligada); sem pesquisa, diz numa frase que não conseguiu. Nunca chuta.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

import httpx

from .. import rede
from . import Ctx, Resposta, Skill, get
from .contas import numero, prepara

log = logging.getLogger("kora.moedas")

API = "https://economia.awesomeapi.com.br/json/last/"
CACHE_S = 60
FALHOU = "Não consegui ver a cotação agora."

_http = rede.cliente(timeout=httpx.Timeout(3.5, connect=2.5), headers={"User-Agent": "Kora/1.0 (assistente de voz)"})
_cache: dict[str, tuple[float, dict[str, Any]]] = {}

# formas faladas -> (código na AwesomeAPI, nome com artigo, singular, plural, feminino)
MOEDAS: list[tuple[tuple[str, ...], str, str, str, str]] = [
    (("dolar turismo",), "USD-BRLT", "o dólar turismo", "dólar", "dólares"),
    (("dolar canadense", "dolares canadenses"), "CAD", "o dólar canadense", "dólar canadense", "dólares canadenses"),
    (("dolar australiano", "dolares australianos"), "AUD", "o dólar australiano", "dólar australiano", "dólares australianos"),
    (("dolar", "dolares", "dolar americano", "dolares americanos", "dolar comercial"), "USD", "o dólar", "dólar", "dólares"),
    (("euro", "euros"), "EUR", "o euro", "euro", "euros"),
    (("libra esterlina", "libras esterlinas", "libra", "libras"), "GBP", "a libra", "libra", "libras"),
    (("peso argentino", "pesos argentinos"), "ARS", "o peso argentino", "peso argentino", "pesos argentinos"),
    (("peso chileno", "pesos chilenos"), "CLP", "o peso chileno", "peso chileno", "pesos chilenos"),
    (("peso mexicano", "pesos mexicanos"), "MXN", "o peso mexicano", "peso mexicano", "pesos mexicanos"),
    (("iene", "ienes", "iene japones"), "JPY", "o iene", "iene", "ienes"),
    (("yuan", "iuane", "yuans", "iuanes", "renminbi"), "CNY", "o yuan", "yuan", "yuans"),
    (("franco suico", "francos suicos"), "CHF", "o franco suíço", "franco suíço", "francos suíços"),
    (("bitcoin", "bitcoins", "btc"), "BTC", "o bitcoin", "bitcoin", "bitcoins"),
    (("ethereum", "eth", "ether"), "ETH", "o ethereum", "ethereum", "ethereums"),
    (("real", "reais"), "BRL", "o real", "real", "reais"),
]
_FORMAS = sorted(((f, m) for m in MOEDAS for f in m[0]), key=lambda x: -len(x[0]))
_MOEDA_RE = re.compile(r"\b(" + "|".join(re.escape(f) for f, _ in _FORMAS) + r")\b")
_POR_FORMA = {f: m for f, m in _FORMAS}

_COTACAO = re.compile(r"\b(cotacao|cotacoes|quanto (ta|esta|e|eh|vale|custa|ficou|fechou|tá)|valor|preco|"
                      r"(ta|esta) (a |em )?quanto|a quanto (ta|esta)|como (ta|esta)|quanto que (ta|esta|e))\b")
_CONVERTE = re.compile(r"\b(em|para|pra|da quantos|dao quantos|sao quantos|e quantos|quantos|quantas|converte\w*)\b")
_NAO = re.compile(r"\b(real (madrid|sociedad|betis)|de verdade|na real|realidade|realmente|o que e|significa|historia|"
                  r"inventou|criou|quem)\b|\blibras? de (?!esterlina)")


def _achar(t: str) -> list[tuple[tuple, float | None]]:
    """Moedas faladas, na ordem, com o número logo antes de cada uma ('50 dolares' -> 50)."""
    out = []
    for m in _MOEDA_RE.finditer(t):
        antes = t[:m.start()].split()
        num = float(antes[-1]) if antes and re.fullmatch(r"\d+(\.\d+)?", antes[-1]) else None
        out.append((_POR_FORMA[m.group(1)], num))
    return out


def entende(texto: str) -> dict[str, Any] | None:
    """{'tipo': 'cotacao', 'moeda': ...} ou {'tipo': 'conversao', 'de': ..., 'para': ..., 'valor': n}."""
    t = prepara(texto)
    if _NAO.search(t):
        return None
    achadas = _achar(t)
    if not achadas:
        return None
    if len(achadas) >= 2 and _CONVERTE.search(t):
        (a, na), (b, nb) = achadas[0], achadas[1]
        if a[1] == b[1]:
            return None
        if t.startswith(("quanto", "quantos", "quantas")) and na is None and nb is not None:
            return {"tipo": "conversao", "de": b, "para": a, "valor": nb}      # "quantos reais são 50 dólares"
        if na is not None or nb is None:
            return {"tipo": "conversao", "de": a, "para": b, "valor": na if na is not None else 1.0}
        return {"tipo": "conversao", "de": b, "para": a, "valor": nb}
    (a, na) = achadas[0]
    if a[1] == "BRL":
        return None
    if na is not None and re.search(r"\b(em reais|quanto|quantos reais)\b", t):
        return {"tipo": "conversao", "de": a, "para": _POR_FORMA["real"], "valor": na}
    resto = _MOEDA_RE.sub(" ", re.sub(r"\b(o|a|hoje|agora|e|do|da)\b", " ", t)).strip()
    if _COTACAO.search(t) or not resto:   # "quanto tá o dólar", "cotação do euro", "dólar hoje"
        return {"tipo": "cotacao", "moeda": a}
    return None


async def cotacoes(codigos: list[str]) -> dict[str, dict[str, Any]]:
    """{'USD': {...}} com o 'bid' em reais. Guarda por 1 minuto (a AwesomeAPI também guarda)."""
    pares = sorted({c if "-" in c else f"{c}-BRL" for c in codigos if c != "BRL"})
    chave = ",".join(pares)
    agora = time.time()
    guardado = _cache.get(chave)
    if guardado and agora - guardado[0] < CACHE_S:
        return guardado[1]
    r = await _http.get(API + chave)
    r.raise_for_status()
    dados = r.json()
    out: dict[str, dict[str, Any]] = {}
    for par in pares:
        item = dados.get(par.replace("-", ""))
        if not item or float(item.get("bid") or 0) <= 0:
            raise ValueError(f"sem cotação para {par}")
        out[par.split("-")[0] if par.endswith("-BRL") else par] = item
    _cache[chave] = (agora, out)
    return out


def reais(v: float) -> str:
    """5.4321 -> '5 reais e 43 centavos'; 512345.6 -> '512346 reais'; 0.0352 -> '3,5 centavos'."""
    if v >= 1000:
        return f"{round(v)} reais"
    inteiro = int(v)
    cent = round((v - inteiro) * 100)
    if cent == 100:
        inteiro, cent = inteiro + 1, 0
    if inteiro == 0:
        c = v * 100
        return f"{numero(round(c, 1))} centavo{'s' if c >= 2 else ''}" if c >= 0.1 else "menos de 1 centavo"
    base = f"{inteiro} rea{'l' if inteiro == 1 else 'is'}"
    return base + (f" e {cent} centavo{'s' if cent > 1 else ''}" if cent else "")


def _quantia(v: float, moeda: tuple) -> str:
    if moeda[1] == "BRL":
        return reais(v)
    if v >= 1000:
        n = str(round(v))
    elif v >= 0.01:
        n = f"{v:.2f}".removesuffix(".00").replace(".", ",")    # dinheiro com 2 casas: 15,70 euros
    else:
        n = numero(v)
    return f"{n} {moeda[3] if abs(v) < 2 else moeda[4]}"


def _bid(c: dict[str, dict[str, Any]], moeda: tuple) -> float:
    return 1.0 if moeda[1] == "BRL" else float(c[moeda[1]]["bid"])


def frase_cotacao(moeda: tuple, item: dict[str, Any]) -> str:
    v = float(item["bid"])
    s = f"{moeda[2][:1].upper() + moeda[2][1:]} está a {reais(v)}"
    try:
        pct = float(item.get("pctChange") or 0)
    except ValueError:
        pct = 0.0
    if abs(pct) >= 0.1:
        s += f", {'subiu' if pct > 0 else 'caiu'} {numero(round(abs(pct), 2))} por cento no dia"
    return s + "."


class Moedas(Skill):
    id = "moedas"
    nome = "Cotação de moedas"
    descricao = ("Cotação do dólar, euro, libra, peso, bitcoin e outras, e conversão para reais, pela AwesomeAPI "
                 "(grátis, sem conta).")
    exemplos = ["Kora, quanto tá o dólar?", "Kora, cotação do euro", "Kora, quanto vale o bitcoin?",
                "Kora, converte 50 dólares em reais", "Kora, 100 reais em euro"]
    ordem = 45

    def reconhece(self, ctx: Ctx) -> bool:
        return entende(ctx.text) is not None

    async def responder(self, ctx: Ctx) -> Resposta | None:
        pedido = entende(ctx.text)
        if not pedido:
            return None
        try:
            if pedido["tipo"] == "cotacao":
                m = pedido["moeda"]
                c = await cotacoes([m[1]])
                return Resposta(frase_cotacao(m, c[m[1]]))
            de, para, valor = pedido["de"], pedido["para"], pedido["valor"]
            c = await cotacoes([de[1], para[1]])
            r = valor * _bid(c, de) / _bid(c, para)
            verbo = "é" if abs(valor) < 2 else "são"
            return Resposta(f"{_quantia(valor, de)} {verbo} {_quantia(r, para)}.")
        except Exception:
            log.warning("moedas: AwesomeAPI falhou", exc_info=True)
            pesquisa = get("pesquisa")
            if pesquisa and pesquisa.ativa() and pesquisa.status().get("pronta"):
                return Resposta(rota="web")      # a pesquisa na web tenta no lugar
            return Resposta(FALHOU)

    def status(self):
        return {"pronta": True, "texto": "AwesomeAPI, grátis e sem conta"}


SKILL = Moedas()
