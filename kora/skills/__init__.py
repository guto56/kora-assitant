"""Skills da Kora, como no app da Alexa: cada coisa que ela sabe fazer é uma skill, com nome,
exemplos de frases, liga/desliga, ajustes e, quando precisa, uma conta conectada.

Para criar uma skill nova:
  1. crie kora/skills/minha.py com uma classe que herda de Skill (veja hora.py, a mais simples);
  2. implemente responder(ctx): devolva Resposta(...) quando o pedido for dela, ou None;
  3. registre em carregar() lá embaixo.
Ela aparece sozinha no menu Skills (/skills) e no roteador, na ordem de `ordem`.

O que fica guardado (ligada/desligada, ajustes, tokens) vai para .kora/ neste computador
(kora/dados.py). Campo do tipo "senha" nunca volta para o navegador, só "definido: sim/não".
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any

from .. import dados
from ..text import norm

log = logging.getLogger("kora.skills")

ARQUIVO = "skills.json"


@dataclass
class Ctx:
    """O pedido, já sem o "Kora" do começo."""
    text: str
    history: list[dict[str, str]] = field(default_factory=list)
    estado: dict[str, Any] = field(default_factory=dict)   # o que a caixinha mandou: timers, tocando, falando…

    @property
    def t(self) -> str:
        return norm(self.text)

    def ultima_resposta(self) -> str:
        for msg in reversed(self.history):
            if msg.get("role") == "assistant" and msg.get("content"):
                return str(msg["content"])
        return ""


@dataclass
class Resposta:
    fala: str = ""                                          # vazio = não fala nada (ex.: "para", "mais alto")
    acoes: list[dict[str, Any]] = field(default_factory=list)   # ordens para a caixinha (timer, volume, parar…)
    rota: str = "local"                                     # "local" responde aqui; "web" manda pesquisar


@dataclass
class Ajuste:
    id: str
    rotulo: str
    tipo: str = "texto"                  # texto | senha | opcoes
    env: str = ""                        # variável do .env usada quando o campo está vazio
    padrao: str = ""
    ajuda: str = ""
    opcoes: list[tuple[str, str]] = field(default_factory=list)
    oculto: bool = False   # credencial do dono da Kora (vem do .env): não aparece nem muda pelo menu


INDISPONIVEL = "Ainda não está disponível nesta Kora."


class Skill:
    id = ""
    nome = ""
    descricao = ""
    exemplos: list[str] = []
    ordem = 50
    ajustes: list[Ajuste] = []
    conta = ""                           # "oauth" quando tem botão Conectar conta
    padrao_ativa = True
    no_roteador = True                   # False: skill da caixinha (modo conversa), não responde pedidos

    # ---------- pedidos
    def reconhece(self, ctx: Ctx) -> bool:
        """O pedido é desta skill? Usado para avisar quando ela está desligada."""
        return False

    async def responder(self, ctx: Ctx) -> Resposta | None:
        return None

    # ---------- menu
    def status(self) -> dict[str, Any]:
        """{"pronta": bool, "texto": "..."}: o que aparece no cartão."""
        return {"pronta": True, "texto": ""}

    def conectada(self) -> bool | None:
        """None quando a skill não tem conta."""
        return None

    conta_campo: dict[str, str] | None = None   # um campo antes do Conectar (ex.: endereço da casa)

    def disponivel(self) -> bool:
        """False quando falta a credencial do app no .env do dono: o botão vira "Indisponível"."""
        return True

    def conta_nome(self) -> str:
        """Nome da conta conectada ("Conectado como ...")."""
        return ""

    async def conectar(self, base_url: str, extra: dict[str, Any] | None = None) -> str:
        """Devolve o endereço de login (OAuth)."""
        raise RuntimeError("Esta skill não tem conta para conectar.")

    async def callback(self, code: str, state: str, base_url: str) -> None:
        """Volta do login (OAuth): troca o código pelo token."""
        raise RuntimeError("Esta skill não tem conta para conectar.")

    async def desconectar(self) -> None:
        return None

    async def ao_mudar(self) -> None:
        """Chamada depois que os ajustes mudam."""
        return None

    # ---------- ajustes guardados
    def ajuste(self, chave: str) -> str:
        valor = str(_carregar()["ajustes"].get(self.id, {}).get(chave) or "").strip()
        if valor:
            return valor
        aj = next((a for a in self.ajustes if a.id == chave), None)
        if aj and aj.env:
            v = os.getenv(aj.env, "").strip()
            if v:
                return v
        return aj.padrao if aj else ""

    def ativa(self) -> bool:
        return bool(_carregar()["ativas"].get(self.id, self.padrao_ativa))

    def para_menu(self) -> dict[str, Any]:
        guardados = _carregar()["ajustes"].get(self.id, {})
        campos = []
        for a in self.ajustes:
            if a.oculto:
                continue
            campo: dict[str, Any] = {"id": a.id, "rotulo": a.rotulo, "tipo": a.tipo, "ajuda": a.ajuda,
                                     "opcoes": [{"valor": v, "rotulo": r} for v, r in a.opcoes]}
            if a.tipo == "senha":
                campo["definido"] = bool(self.ajuste(a.id))
                campo["no_env"] = bool(a.env and os.getenv(a.env, "").strip() and not guardados.get(a.id))
            else:
                campo["valor"] = self.ajuste(a.id)
            campos.append(campo)
        try:
            st = self.status()
        except Exception as exc:  # um cartão com erro não pode derrubar o menu
            st = {"pronta": False, "texto": f"erro: {exc}"}
        conectada = self.conectada()
        try:
            nome_conta = self.conta_nome() if conectada else ""
        except Exception:
            nome_conta = ""
        return {"id": self.id, "nome": self.nome, "descricao": self.descricao, "exemplos": self.exemplos,
                "ativa": self.ativa(), "status": st, "ajustes": campos, "conta": self.conta,
                "conectada": conectada, "disponivel": self.disponivel(), "conta_nome": nome_conta,
                "conta_campo": self.conta_campo}


def restaura(trecho: str, original: str) -> str:
    """Devolve os acentos a um trecho tirado do texto normalizado: 'comprar pao' -> 'comprar pão',
    pegando cada palavra como a pessoa falou."""
    mapa: dict[str, str] = {}
    for w in re.findall(r"[^\W_]+", original.lower()):
        mapa.setdefault(norm(w), w)
    return " ".join(mapa.get(w, w) for w in trecho.split())


# ---------------------------------------------------------------- guardar
_cache: dict[str, Any] | None = None


def _carregar() -> dict[str, Any]:
    global _cache
    if _cache is None:
        d = dados.ler(ARQUIVO, {})
        _cache = {"ativas": dict(d.get("ativas") or {}), "ajustes": dict(d.get("ajustes") or {})}
    return _cache


def _salvar() -> None:
    dados.gravar(ARQUIVO, _carregar())


def recarregar() -> None:
    """Esquece o que está em memória (os testes trocam a pasta)."""
    global _cache
    _cache = None


def ligar(skill_id: str, ativa: bool) -> None:
    _carregar()["ativas"][skill_id] = bool(ativa)
    _salvar()


def guardar_ajustes(skill: Skill, valores: dict[str, Any]) -> None:
    validos = {a.id: a for a in skill.ajustes}
    atuais = _carregar()["ajustes"].setdefault(skill.id, {})
    for chave, valor in valores.items():
        a = validos.get(chave)
        if not a or a.oculto:
            continue
        valor = "" if valor is None else str(valor).strip()[:2000]
        if a.tipo == "senha" and valor == "" and chave not in valores.get("_limpar", []):
            continue  # senha em branco no formulário = manter a que já existe
        if a.opcoes and valor and valor not in {v for v, _ in a.opcoes}:
            continue
        atuais[chave] = valor
    for chave in valores.get("_limpar", []) or []:
        if chave in validos:
            atuais.pop(chave, None)
    _salvar()


# ---------------------------------------------------------------- registro
REGISTRO: list[Skill] = []


def registrar(skill: Skill) -> Skill:
    REGISTRO[:] = [s for s in REGISTRO if s.id != skill.id] + [skill]
    REGISTRO.sort(key=lambda s: s.ordem)
    return skill


def get(skill_id: str) -> Skill | None:
    return next((s for s in REGISTRO if s.id == skill_id), None)


def ativa(skill_id: str) -> bool:
    s = get(skill_id)
    return bool(s and s.ativa())


def desligada_msg(skill: Skill) -> str:
    return f"A skill {skill.nome} está desligada. Dá pra ligar no menu Skills."


async def atender(ctx: Ctx) -> Resposta | None:
    """Passa o pedido pelas skills, na ordem. A primeira que responder ganha."""
    for skill in REGISTRO:
        if not skill.no_roteador:
            continue
        if not skill.ativa():
            try:
                if skill.reconhece(ctx):
                    return Resposta(desligada_msg(skill))
            except Exception:
                log.exception("skill %s: reconhece falhou", skill.id)
            continue
        try:
            r = await skill.responder(ctx)
        except Exception:
            log.exception("skill %s falhou", skill.id)
            return Resposta(f"A skill {skill.nome} teve um problema agora.")
        if r is not None:
            return r
    return None


# Duas ações numa frase (18/12): "liga um timer de 5 minutos e toca rádio", "apaga a luz, depois toca jazz".
# Só divide antes de um verbo de pedido, para não quebrar "luz da sala e da cozinha" nem "rock e pop".
_VERBOS = (r"(?:liga|desliga|toca|coloca|poe|bota|abre|fecha|apaga|acende|para|pausa|continua|aumenta|abaixa|diminui|"
           r"cria|adiciona|anota|me lembra|lembra|marca|agenda|manda|envia|pesquisa|procura|mostra|me diz|me fala|"
           r"minimiza|clica|digita|tira|inicia|comeca|ativa|desativa|conecta|desconecta|confere|define|programa|"
           r"cancela|remove|desmarca|pula|repete)")
# 19/12: também antes de uma pergunta que uma skill responde ("que horas são e como tá o tempo" perdia a hora).
_PERGUNTAS = (r"(?:que horas|que dia|como (?:ta|esta|vai estar|vai ficar) o (?:tempo|clima|ar)|vai chover|"
              r"qual (?:e )?(?:a|o) (?:temperatura|previsao|cotacao)|quanto (?:e|ta|esta|custa|vale)|o que tem na lista)")
_DIVIDE = re.compile(r"(?:\s*,\s*(?:e\s+)?(?:depois\s+)?|\s+e\s+depois\s+|\s+depois\s+|\s+e\s+tambem\s+|\s+e\s+)"
                     r"(?=" + _VERBOS + r"\b|" + _PERGUNTAS + r"\b)")
_VIRGULA = " qvirgulaq "
MAX_PARTES = 3
NAO_ENTENDI_PARTE = "A parte “{}” eu não entendi."


def dividir(t: str) -> list[str]:
    """Partes de um pedido (texto normalizado) com mais de uma ação; uma só = não divide."""
    partes = [p.strip(" ,") for p in _DIVIDE.split(t) if p and p.strip(" ,")]
    if len(partes) < 2 or len(partes) > MAX_PARTES:
        return [t]
    return partes


async def atender_partes(ctx: Ctx) -> Resposta | None:
    """Uma frase com duas ou três ações: cada parte passa pelas skills. A primeira sem dono devolve None (a frase
    vai inteira pelo caminho de sempre, nada foi feito); uma parte depois sem dono vira um aviso, já que as
    anteriores já rodaram."""
    # norm() apaga a vírgula, que separa ações ("timer de 3 minutos, toca jazz e aumenta o volume")
    t = norm(re.sub(r"\s*,\s*", _VIRGULA, ctx.text)).replace(_VIRGULA.strip(), ",").replace(" ,", ",")
    partes = [p for p in (x.strip(" ,") for x in dividir(t)) if p]
    if len(partes) < 2:
        return None
    from . import computador
    if computador.fica_inteiro(ctx.t):
        return None            # vai inteira para o Orla (modo livre, "conecta … e …", pedido do Mac): ele faz em passos
    falas: list[str] = []
    acoes: list[dict[str, Any]] = []
    estado = dict(ctx.estado)
    for i, parte in enumerate(partes):
        sub = Ctx(restaura(parte, ctx.text), ctx.history, estado)
        r = await atender(sub)
        if r is None or r.rota == "web":
            if i == 0:
                return None
            falas.append(NAO_ENTENDI_PARTE.format(sub.text))
            continue
        if r.fala:
            falas.append(r.fala)
        acoes.extend(r.acoes)
        # a parte seguinte enxerga o que a anterior ligou ("toca rádio e desliga daqui 30 minutos")
        for a in r.acoes:
            if a.get("tipo") == "midia" and a.get("ordem") in ("radio", "som"):
                estado["midia"] = {"tipo": a["ordem"], "nome": a.get("nome", ""), "som": a.get("som", ""), "ate": 0}
            elif a.get("tipo") == "timer":
                estado["timers"] = [*(estado.get("timers") or []), {k: a.get(k) for k in
                                    ("id", "nome", "alarme", "fim", "repetir")}]
    log.info("pedido com %d partes", len(partes))
    return Resposta(" ".join(falas), acoes=acoes)


async def iniciar() -> None:
    """Na subida do servidor: aplica os ajustes guardados (ex.: endereço do Home Assistant)."""
    for skill in REGISTRO:
        try:
            await skill.ao_mudar()
        except Exception:
            log.exception("skill %s: ao iniciar", skill.id)


def carregar() -> None:
    from . import (agenda, ar, bomdia, casa, clima, comandos, computador, conversa, hora, lembretes, listas, musica,
                   pesquisa, timers)
    for mod in (comandos, ar, timers, lembretes, listas, clima, musica, agenda, bomdia, hora, casa, pesquisa, conversa,
                computador):
        registrar(mod.SKILL)
    from . import contas, datas, moedas, noticias, radio, sorteios, wikipedia   # skills tipo Alexa
    for mod in (contas, datas, sorteios, moedas, wikipedia, noticias, radio):
        registrar(mod.SKILL)
    from . import aparelhos, tuya   # Matter e conta Tuya (menu Skills > Aparelhos da casa)
    registrar(aparelhos.SKILL)
    registrar(tuya.SKILL)


carregar()
