"""Contas e conversões, como a Alexa: "quanto é 7 vezes 8", "15% de 80", "raiz quadrada de 144",
"quantos centímetros tem um metro", "converte 10 km em milhas", "30 graus Celsius em Fahrenheit",
"quantas colheres de sopa tem uma xícara". Tudo calculado aqui, sem IA e sem internet.

Só responde quando entende a conta inteira: se sobrar palavra que não é número nem operação,
devolve None e o pedido segue para as outras skills (ou para a IA).
"""
from __future__ import annotations

import math
import re

from ..text import norm
from . import Ctx, Resposta, Skill
from .numeros import numeros_em_digitos

# ---------------------------------------------------------------- números falados
_GRANDES = {"mil": 1000, "milhao": 10**6, "milhoes": 10**6, "bilhao": 10**9, "bilhoes": 10**9}


def _junta_grandes(words: list[str]) -> list[str]:
    """['2', 'mil', 'e', '500'] -> ['2500']; ['1', 'milhao'] -> ['1000000']."""
    out: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        comeca = w == "mil" or (w.isdigit() and i + 1 < len(words) and words[i + 1] in _GRANDES)
        if not comeca:
            out.append(w)
            i += 1
            continue
        total, cur, j = 0, 0, i
        while j < len(words):
            x = words[j]
            if x.isdigit():
                if cur:
                    break
                cur = int(x)
                j += 1
            elif x in _GRANDES and (cur or x == "mil"):
                total += (cur or 1) * _GRANDES[x]
                cur = 0
                j += 1
            elif x == "e" and total and j + 1 < len(words) and words[j + 1].isdigit():
                j += 1
            else:
                break
        out.append(str(total + cur))
        i = j
    return out


def prepara(texto: str) -> str:
    """Texto falado -> normalizado, com números em dígitos e decimais com ponto.

    'Quanto é 2,5 + 3?' -> 'quanto e 2.5 mais 3'; 'dois mil e quinhentos' -> '2500'."""
    s = texto
    s = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", "", s)              # 1.000 -> 1000 (separador de milhar)
    s = re.sub(r"(?<=\d)[,.](?=\d)", " virgula ", s)            # 2,5 ou 2.5
    s = s.replace("+", " mais ").replace("×", " vezes ").replace("*", " vezes ").replace("÷", " dividido por ")
    s = s.replace("^", " elevado a ")
    s = re.sub(r"(?<=\d)\s*/\s*(?=\d)", " dividido por ", s)
    s = re.sub(r"(?<=\d)\s*[-−–]\s*(?=\d)", " menos ", s)
    s = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", " vezes ", s)
    s = re.sub(r"(^|\s)[-−]\s*(?=\d)", r"\1 menos ", s)
    s = re.sub(r"\bpor ?cento\b", "%", norm(s))                 # antes dos números: "cento" viraria 100
    s = numeros_em_digitos(s)
    words = _junta_grandes(s.split())
    s = " ".join(words)
    s = re.sub(r"\b(\d+) virgula (\d+)\b", r"\1.\2", s)
    s = re.sub(r"\b(\d+) e (meio|meia)\b", lambda m: str(int(m.group(1)) + 0.5), s)
    s = re.sub(r"\b(\d+) ([a-z]+) e (meio|meia)\b", lambda m: f"{int(m.group(1)) + 0.5} {m.group(2)}", s)
    s = re.sub(r"(\d)\s*%", r"\1 %", s)
    return re.sub(r"\s+", " ", s).strip()


def numero(x: float) -> str:
    """56 -> '56'; 2.5 -> '2,5'; 1/3 -> '0,333'; -3 -> 'menos 3'."""
    if x != x or math.isinf(x):
        return "indefinido"
    neg = x < 0
    x = abs(x)
    if abs(x - round(x)) < 1e-9 * max(1.0, x):
        s = str(int(round(x)))
    elif x >= 100:
        s = f"{x:.1f}"
    elif x >= 1:
        s = f"{x:.2f}"
    elif x >= 0.001:
        s = f"{x:.3g}" if "e" not in f"{x:.3g}" else f"{x:.4f}"
    else:
        s = "0"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    s = s.replace(".", ",")
    return f"menos {s}" if neg and s != "0" else s


# ---------------------------------------------------------------- contas
_PREFIXO = re.compile(
    r"^(?:(?:kora|ei|me (?:diz|fala|responde)|voce sabe|sabe|por favor) )*"
    r"(?:quanto (?:que )?(?:e|eh|da|sao|fica|seria|vai dar|daria)|calcula|calcule|calcular|faz a conta(?: de)?|faca a conta(?: de)?|"
    r"qual (?:e )?(?:o )?resultado (?:de|da|do)|resolve|resolva|qual e|e)?\s*")
_SUFIXO = re.compile(r"\s*(?:por favor|pra mim|ai|kora)$")

_OPS = [  # (frase normalizada, token)
    ("multiplicado por", "*"), ("dividido por", "/"), ("divido por", "/"), ("elevado ao", "^"), ("elevado a", "^"),
    ("elevado na", "^"), ("ao quadrado", "²"), ("ao cubo", "³"), ("raiz quadrada de", "√"), ("raiz quadrada do", "√"),
    ("raiz quadrada da", "√"), ("raiz cubica de", "∛"), ("raiz cubica do", "∛"), ("raiz de", "√"), ("raiz do", "√"),
    ("raiz quadrada", "√"), ("mais", "+"), ("menos", "-"), ("vezes", "*"), ("x", "*"), ("sobre", "/"),
]
_FALA_OP = {"+": "mais", "-": "menos", "*": "vezes", "/": "dividido por", "^": "elevado a"}


def _tokens(s: str) -> list[str] | None:
    toks: list[str] = []
    words = s.split()
    i = 0
    while i < len(words):
        w = words[i]
        if re.fullmatch(r"\d+(\.\d+)?", w):
            toks.append(w)
            i += 1
            continue
        for frase, tok in _OPS:
            fw = frase.split()
            if words[i:i + len(fw)] == fw:
                toks.append(tok)
                i += len(fw)
                break
        else:
            return None
    return toks


def _calcula(toks: list[str]) -> float:
    """Avalia com precedência (^, depois * /, depois + -), sem eval."""
    pos = 0

    def olha() -> str | None:
        return toks[pos] if pos < len(toks) else None

    def pega() -> str:
        nonlocal pos
        t = toks[pos]
        pos += 1
        return t

    def primario() -> float:
        t = olha()
        if t is None:
            raise ValueError("faltou número")
        if t == "-":
            pega()
            return -primario()
        if t in ("√", "∛"):
            pega()
            v = potencia()
            if t == "√":
                if v < 0:
                    raise ValueError("raiz de negativo")
                return math.sqrt(v)
            return math.copysign(abs(v) ** (1 / 3), v)
        if re.fullmatch(r"\d+(\.\d+)?", t):
            pega()
            v = float(t)
            while olha() in ("²", "³"):
                v = v ** (2 if pega() == "²" else 3)
            return v
        raise ValueError(f"inesperado: {t}")

    def potencia() -> float:
        base = primario()
        if olha() == "^":
            pega()
            exp = potencia()
            if abs(exp) > 1000:
                raise OverflowError
            return base ** exp
        return base

    def termo() -> float:
        v = potencia()
        while olha() in ("*", "/"):
            op = pega()
            d = potencia()
            if op == "*":
                v *= d
            else:
                if d == 0:
                    raise ZeroDivisionError
                v /= d
        return v

    def expr() -> float:
        v = termo()
        while olha() in ("+", "-"):
            op = pega()
            d = termo()
            v = v + d if op == "+" else v - d
        return v

    v = expr()
    if pos != len(toks):
        raise ValueError("sobrou")
    return v


def _fala_expr(toks: list[str]) -> str:
    partes: list[str] = []
    for i, t in enumerate(toks):
        if re.fullmatch(r"\d+(\.\d+)?", t):
            partes.append(numero(float(t)))
        elif t == "²":
            partes.append("ao quadrado")
        elif t == "³":
            partes.append("ao cubo")
        elif t == "√":
            partes.append("a raiz quadrada de" if i == 0 else "raiz quadrada de")
        elif t == "∛":
            partes.append("a raiz cúbica de" if i == 0 else "raiz cúbica de")
        else:
            partes.append(_FALA_OP[t])
    return " ".join(partes)


_PORCENTO = r"(?:%|por cento|porcento)"
_NUM = r"(\d+(?:\.\d+)?)"
_PCT_DE = re.compile(rf"^{_NUM} {_PORCENTO} (?:de|do|da|em cima de|sobre) {_NUM}$")
_PCT_DESCONTO = re.compile(rf"^{_NUM} (?:com|menos) (?:um )?(?:desconto de )?{_NUM} {_PORCENTO}(?: de desconto)?$")
_PCT_AUMENTO = re.compile(rf"^{_NUM} (?:mais|com (?:um )?(?:aumento|acrescimo|juros) de) {_NUM} {_PORCENTO}$")
_PCT_QUANTO = re.compile(rf"^{_NUM} (?:e|representa|equivale a) quantos? {_PORCENTO} de {_NUM}$|"
                         rf"^quantos? {_PORCENTO} (?:e|representa) {_NUM} de {_NUM}$")


# 19/12: "qual o dobro de 37", "a metade de 90", "30% de desconto em 250" iam para a IA (lento, e às vezes ambíguo).
_VEZES = {"dobro": (2, "o dobro"), "triplo": (3, "o triplo"), "quadruplo": (4, "o quádruplo"),
          "metade": (0.5, "a metade"), "terco": (1 / 3, "um terço"), "quarto": (0.25, "um quarto")}
_MULT = re.compile(rf"^(?:qual (?:e )?)?(?:o |a |um )?(dobro|triplo|quadruplo|metade|terco|quarto) (?:de|do|da) {_NUM}$")
_PCT_DESC_EM = re.compile(rf"^(?:qual (?:e )?)?(?:o )?{_NUM} {_PORCENTO} de desconto (?:em|sobre|de|no|na) {_NUM}$")


def conta(texto: str) -> str | None:
    """A resposta falada da conta, ou None se não for uma conta que dá pra fazer aqui."""
    s = _SUFIXO.sub("", prepara(texto))
    s = _PREFIXO.sub("", s, count=1).strip()
    s = re.sub(r"^(?:a|o) (?=raiz)", "", s)
    if not s or not re.search(r"\d", s):
        return None
    try:
        m = _MULT.match(s)
        if m:
            k, nome = _VEZES[m.group(1)]
            v = float(m.group(2))
            return f"{nome[0].upper() + nome[1:]} de {numero(v)} é {numero(v * k)}."
        m = _PCT_DESC_EM.match(s)
        if m:
            p, b = float(m.group(1)), float(m.group(2))
            return f"{numero(b)} com {numero(p)} por cento de desconto fica {numero(b * (1 - p / 100))}."
        m = _PCT_DE.match(s)
        if m:
            p, b = float(m.group(1)), float(m.group(2))
            return f"{numero(p)} por cento de {numero(b)} é {numero(p * b / 100)}."
        m = _PCT_DESCONTO.match(s)
        if m:
            b, p = float(m.group(1)), float(m.group(2))
            return f"{numero(b)} com {numero(p)} por cento de desconto fica {numero(b * (1 - p / 100))}."
        m = _PCT_AUMENTO.match(s)
        if m:
            b, p = float(m.group(1)), float(m.group(2))
            return f"{numero(b)} mais {numero(p)} por cento fica {numero(b * (1 + p / 100))}."
        m = _PCT_QUANTO.match(s)
        if m:
            a, b = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            a, b = float(a), float(b)
            if b == 0:
                return "Não dá pra dividir por zero."
            return f"{numero(a)} é {numero(a / b * 100)} por cento de {numero(b)}."
        toks = _tokens(s)
        if not toks or not any(t in "+-*/^²³√∛" for t in toks):
            return None
        v = _calcula(toks)
    except ZeroDivisionError:
        return "Não dá pra dividir por zero."
    except OverflowError:
        return "Esse número é grande demais pra mim."
    except ValueError as exc:
        if "raiz de negativo" in str(exc):
            return "Não existe raiz quadrada de número negativo nos números reais."
        return None
    if isinstance(v, complex) or v != v:
        return None
    if abs(v) > 1e15:
        return "Esse número é grande demais pra mim."
    fala = _fala_expr(toks)
    return f"{fala[0].upper() + fala[1:]} é {numero(v)}."


# ---------------------------------------------------------------- conversões
# (formas faladas, singular, plural, grandeza, quanto vale na unidade base)
_UNIDADES: list[tuple[tuple[str, ...], str, str, str, float]] = [
    (("milimetro", "milimetros", "mm"), "milímetro", "milímetros", "comp", 0.001),
    (("centimetro", "centimetros", "cm"), "centímetro", "centímetros", "comp", 0.01),
    (("metro", "metros"), "metro", "metros", "comp", 1.0),
    (("quilometro", "quilometros", "kilometro", "kilometros", "km"), "quilômetro", "quilômetros", "comp", 1000.0),
    (("polegada", "polegadas"), "polegada", "polegadas", "comp", 0.0254),
    (("pe", "pes"), "pé", "pés", "comp", 0.3048),
    (("jarda", "jardas"), "jarda", "jardas", "comp", 0.9144),
    (("milha", "milhas"), "milha", "milhas", "comp", 1609.344),
    (("miligrama", "miligramas", "mg"), "miligrama", "miligramas", "massa", 0.001),
    (("grama", "gramas", "g"), "grama", "gramas", "massa", 1.0),
    (("quilo", "quilos", "quilograma", "quilogramas", "kilo", "kilos", "kg"), "quilo", "quilos", "massa", 1000.0),
    (("tonelada", "toneladas"), "tonelada", "toneladas", "massa", 1e6),
    (("arroba", "arrobas"), "arroba", "arrobas", "massa", 15000.0),
    (("libra", "libras"), "libra", "libras", "massa", 453.59237),
    (("onca", "oncas"), "onça", "onças", "massa", 28.349523125),
    (("mililitro", "mililitros", "ml"), "mililitro", "mililitros", "vol", 1.0),
    (("litro", "litros"), "litro", "litros", "vol", 1000.0),
    (("xicara", "xicaras", "xicara de cha", "xicaras de cha"), "xícara", "xícaras", "vol", 240.0),
    (("colher de sopa", "colheres de sopa", "colher", "colheres"), "colher de sopa", "colheres de sopa", "vol", 15.0),
    (("colher de sobremesa", "colheres de sobremesa"), "colher de sobremesa", "colheres de sobremesa", "vol", 10.0),
    (("colher de cha", "colheres de cha", "colherzinha", "colherzinhas"), "colher de chá", "colheres de chá", "vol", 5.0),
    (("copo americano", "copos americanos"), "copo americano", "copos americanos", "vol", 190.0),
    (("galao", "galoes"), "galão", "galões", "vol", 3785.411784),
    (("metro cubico", "metros cubicos"), "metro cúbico", "metros cúbicos", "vol", 1e6),
    (("metro quadrado", "metros quadrados", "m2"), "metro quadrado", "metros quadrados", "area", 1.0),
    (("quilometro quadrado", "quilometros quadrados", "km2"), "quilômetro quadrado", "quilômetros quadrados", "area", 1e6),
    (("hectare", "hectares"), "hectare", "hectares", "area", 1e4),
    (("segundo", "segundos"), "segundo", "segundos", "tempo", 1.0),
    (("minuto", "minutos"), "minuto", "minutos", "tempo", 60.0),
    (("hora", "horas"), "hora", "horas", "tempo", 3600.0),
    (("dia", "dias"), "dia", "dias", "tempo", 86400.0),
    (("semana", "semanas"), "semana", "semanas", "tempo", 604800.0),
    (("ano", "anos"), "ano", "anos", "tempo", 365 * 86400.0),
    (("quilometro por hora", "quilometros por hora", "km por hora", "km h", "kmh"), "quilômetro por hora",
     "quilômetros por hora", "vel", 1 / 3.6),
    (("milha por hora", "milhas por hora"), "milha por hora", "milhas por hora", "vel", 0.44704),
    (("metro por segundo", "metros por segundo"), "metro por segundo", "metros por segundo", "vel", 1.0),
    (("no", "nos"), "nó", "nós", "vel", 0.514444),
    (("byte", "bytes"), "byte", "bytes", "dados", 1.0),
    (("kilobyte", "kilobytes", "kb", "quilobyte", "quilobytes"), "kilobyte", "kilobytes", "dados", 1024.0),
    (("megabyte", "megabytes", "mega", "megas", "mb"), "megabyte", "megabytes", "dados", 1024.0 ** 2),
    (("gigabyte", "gigabytes", "giga", "gigas", "gb"), "gigabyte", "gigabytes", "dados", 1024.0 ** 3),
    (("terabyte", "terabytes", "tera", "teras", "tb"), "terabyte", "terabytes", "dados", 1024.0 ** 4),
    (("graus celsius", "grau celsius", "celsius", "graus centigrados", "centigrados"), "grau Celsius", "graus Celsius",
     "temp", 0.0),
    (("graus fahrenheit", "grau fahrenheit", "fahrenheit", "farenheit", "graus farenheit"), "grau Fahrenheit",
     "graus Fahrenheit", "temp", 0.0),
    (("kelvin", "kelvins", "graus kelvin"), "kelvin", "kelvins", "temp", 0.0),
    (("graus", "grau"), "grau Celsius", "graus Celsius", "temp", 0.0),   # "graus" sozinho = Celsius
]
_FORMAS = sorted(((f, u) for u in _UNIDADES for f in u[0]), key=lambda x: -len(x[0]))
_FORMA_RE = re.compile(r"\b(" + "|".join(re.escape(f) for f, _ in _FORMAS) + r")\b")
_POR_FORMA = {f: u for f, u in _FORMAS}
# Formas curtas que só valem quando vêm logo depois de um número ("10 km em milhas", não "no" ou "g").
_SO_COM_NUMERO = {"mm", "cm", "km", "mg", "g", "kg", "ml", "m2", "km2", "km h", "kmh", "no", "nos", "kb", "mb",
                  "gb", "tb", "mega", "megas", "giga", "gigas", "tera", "teras", "pe", "pes", "grau", "graus",
                  "colher", "colheres", "dia", "dias", "ano", "anos"}
_CONVERSAO = re.compile(r"\b(quant[oa]s?|convert\w*|em|para|pra|equivale\w*|da|dao|sao|e|tem|cabe\w*)\b")


def _para_celsius(v: float, nome: str) -> float:
    return v if "Celsius" in nome else (v - 32) * 5 / 9 if "Fahrenheit" in nome else v - 273.15


def _de_celsius(c: float, nome: str) -> float:
    return c if "Celsius" in nome else c * 9 / 5 + 32 if "Fahrenheit" in nome else c + 273.15


def _nome(u: tuple, v: float) -> str:
    return u[1] if abs(v) < 2 else u[2]


def conversao(texto: str) -> str | None:
    s = _SUFIXO.sub("", prepara(texto))
    s = re.sub(r"\b(meio|meia)(?= [a-z])", "0.5", s)
    achados = []
    for m in _FORMA_RE.finditer(s):
        forma = m.group(1)
        antes = s[:m.start()].split()
        num = antes[-1] if antes and re.fullmatch(r"\d+(\.\d+)?", antes[-1]) else None
        if forma in _SO_COM_NUMERO and num is None and not (antes and antes[-1] in ("um", "uma", "quantos", "quantas")):
            continue
        achados.append((_POR_FORMA[forma], float(num) if num else None, m.start()))
    if len(achados) != 2 or not _CONVERSAO.search(s):
        return None
    (ua, na, _), (ub, nb, _) = achados
    if ua[3] != ub[3] or ua is ub and ua[1] == ub[1]:
        return None
    if na is None and (re.match(r"^(?:\w+ )?quant[oa]s?\b", s) or s.startswith(("quant", "me diz quant", "sabe quant"))):
        origem, n, destino = ub, (nb if nb is not None else 1.0), ua      # "quantos cm tem 1 metro"
    elif na is not None:
        origem, n, destino = ua, na, ub                                   # "10 km em milhas"
    elif nb is not None:
        origem, n, destino = ub, nb, ua                                   # "milhas em 10 km" (raro)
    else:
        origem, n, destino = ua, 1.0, ub                                  # "converte metro em pés"
    if origem[3] == "temp":
        if origem[1] == destino[1]:
            return None
        r = _de_celsius(_para_celsius(n, origem[1]), destino[1])
    else:
        r = n * origem[4] / destino[4]
    verbo = "é" if abs(n) < 2 else "são"
    if origem[3] != "temp" and s.startswith("quant") and re.search(r"\b(tem|cabe\w*|ha)\b", s):
        verbo = "tem"
    return f"{numero(n)} {_nome(origem, n)} {verbo} {numero(r)} {_nome(destino, r)}."


# ---------------------------------------------------------------- skill
class Contas(Skill):
    id = "contas"
    nome = "Contas e conversões"
    descricao = ("Faz contas, porcentagens e converte medidas (distância, peso, receitas, temperatura, tempo), "
                 "na hora e sem internet.")
    exemplos = ["Kora, quanto é 7 vezes 8?", "Kora, quanto é 15% de 80?", "Kora, raiz quadrada de 144",
                "Kora, quantos centímetros tem um metro?", "Kora, converte 10 km em milhas",
                "Kora, quantas colheres de sopa tem uma xícara?", "Kora, 30 graus Celsius em Fahrenheit"]
    ordem = 38   # depois de timers/lembretes/listas ("2 quilos de arroz na lista") e antes do clima ("graus")

    def reconhece(self, ctx: Ctx) -> bool:
        return bool(conta(ctx.text) or conversao(ctx.text))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        r = conversao(ctx.text) or conta(ctx.text)
        return Resposta(r) if r else None

    def status(self):
        return {"pronta": True, "texto": "funciona sem internet"}


SKILL = Contas()
