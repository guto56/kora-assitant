"""Computador: liga e desliga a conexão da Kora com o Orla no Mac (kora/computador.py).

"Kora, conecta no meu computador", "conecta no Orla", "acessa meu computador" e parecidas ligam a sessão. "Kora, desconecta"
desliga. "Conecta no meu computador e liga o modo conversa" faz as duas coisas.

Modo livre (18/12): "Kora, ativa o modo livre" (ou "conecta no meu computador e ativa o modo livre") liga o
modo livre no Orla e o modo conversa da Kora (sem dizer "Kora"). Enquanto está ligado, tudo o que a
pessoa fala vai para o Orla fazer na tela do Mac, e a Kora fala o que ele respondeu. "Para", "sai do modo
livre" ou "desconecta" desligam; sozinho, desliga com 1 minuto sem pedido ou no máximo 3 minutos depois de
ligar, e a caixinha sai do modo conversa junto. Sem o Orla aberto, "modo livre de 3 minutos" continua sendo o
modo conversa.
"""
from __future__ import annotations

import re

from .. import computador
from . import Ctx, Resposta, Skill, ativa as skill_ativa, get as skill_get
from .conversa import SEGUNDOS as CONVERSA_SEGUNDOS, ligada_agora as conversa_ligada

_PC = r"(?:computador|pc|mac|macbook|notebook|note|maquina|orla)"   # "conecta no Orla" (o app do Mac) também
_CONECTA = re.compile(
    r"^(?:(?:pode|consegue|quero que voce|voce pode|da pra|preciso que voce) )?(?:se )?"
    r"(?:conecta|conectar|conecte|acessa|acessar|acesse|entra|entrar|entre|controla|controlar|controle|"
    r"assume|assumir|assuma)(?: se)?"
    r"(?: (?:no|ao|o|na|a|em|com o|com a|pelo|ate o|la no))? (?:meu |minha |o |esse |este )?" + _PC +
    r"(?: (?:agora|por favor|pra mim))*$")
_CONVERSA = re.compile(
    r"^(?:ja |tambem )?(?:liga|ligar|ativa|ativar|entra|entrar|inicia|iniciar|coloca|poe|bota|abre|abrir)"
    r"(?: o| no| em)? modo (?:de )?(?:conversa|livre)(?: livre)?"
    r"(?: (?:de|por) (?:3|tres) minutos)?(?: (?:tambem|agora|por favor))*$")
_DESCONECTA = re.compile(
    r"^(?:(?:pode |ja pode )?(?:desconecta|desconectar|desconecte)(?: se)?"
    r"(?:(?: d?o| d?a| de| do seu| do meu)? (?:meu |minha |o )?" + _PC + r")?"
    r"|(?:pode )?(?:sai|sair|saia|larga|solta|para de acessar|para de controlar)(?: d?o| de)? (?:meu |minha |o )?" + _PC +
    r"|(?:encerra|encerrar|termina|terminar|corta|cortar)(?: a)? conexao(?: com o (?:meu )?" + _PC + r")?"
    r")(?: (?:agora|por favor))*$")
_LIVRE_LIGA = re.compile(
    r"^(?:(?:ja |tambem |pode )?(?:liga|ligar|ativa|ativar|entra|entrar|inicia|iniciar|coloca|poe|bota|abre|abrir)"
    r"(?: o| no| em)? )?modo livre(?: (?:no|na|do|da|pelo|pela) (?:meu |o |a )?" + _PC + r")?"
    r"(?: (?:de|por) (?:3|tres) minutos)?(?: (?:tambem|agora|por favor))*$")
_LIVRE_DESLIGA = re.compile(
    r"^(?:desliga|desligar|desativa|desativar|sai|sair|saia|encerra|encerrar|termina|terminar|para|parar|fecha)"
    r"(?: d?o| no)? modo livre(?: (?:agora|por favor))*$")
_PARA = re.compile(r"^(?:para|pare|parar|chega|pode parar|para tudo|cancela|cancelar|stop|"
                   r"para de mexer|para de fazer|deixa|esquece)$")
_STATUS = re.compile(
    r"^(?:o )?(?:meu )?" + _PC + r" (?:esta|ta) conectado$"
    r"|^(?:voce )?(?:esta|ta) conectada (?:no|ao|com o|com) (?:meu )?" + _PC + r"$"
    r"|^(?:voce )?(?:esta|ta) (?:vendo|enxergando|acessando) (?:o )?(?:meu )?" + _PC + r"$")

SEM_PAREAR = ("Ainda não tem computador pareado. Abra o Orla no Mac, pegue o código em Ajustes › Kora e "
              "digite nos Ajustes da Kora.")
APP_FECHADO = "O Orla não está aberto no computador. Abra ele e me peça de novo."
JA_CONECTADA = "Já estou conectada no seu computador."
CONECTOU = "Conectei no seu computador."
DESCONECTOU = "Desconectei do computador."
NAO_CONECTADA = "Não estou conectada no computador."
SEM_ORLA = ("O modo livre é pra eu mexer no seu Mac pelo Orla, e ele não está conectado. Abra o Orla e "
            "pareie com a Kora em Ajustes › Kora.")
LIGOU_LIVRE = "Modo livre ligado. Pode pedir que eu faço no seu Mac."
JA_LIVRE = "O modo livre já está ligado."
SAIU_LIVRE = "Saí do modo livre."
NAO_LIVRE = "O modo livre não está ligado."
AINDA_FAZENDO = "Ainda estou fazendo no computador. O resultado aparece lá."
ORLA_PAROU = "O Orla parou antes de terminar."
FIM_PARADO = "Fiquei um minuto sem pedido. Saí do modo livre."
FIM_TEMPO = "Deu 3 minutos. Saí do modo livre."


def fim_livre(motivo: str) -> str:
    """Frase da caixinha quando o modo livre acaba sozinho (ou no Mac)."""
    if motivo == "parado":
        return FIM_PARADO
    if motivo == "tempo":
        return FIM_TEMPO
    return SAIU_LIVRE


def _limpo(ctx: Ctx) -> str:
    return re.sub(r"^(?:ei |oi |ok )?(?:kora|cora) (?:e )?", "", ctx.t).strip(" .,!?")


def _sem_nome(texto: str) -> str:
    """O pedido como a pessoa falou (com acentos), sem o "Kora," do começo: é o que vai para o Orla."""
    return re.sub(r"^\s*(?:(?:ei|oi|ok)\s+)?(?:kora|cora)\b[\s,.!]*(?:e\s+)?", "", str(texto or ""), flags=re.I).strip()


def _partes(t: str) -> tuple[bool, str]:
    """(pede para conectar, o que pede junto: "" | "conversa" | "livre")."""
    if _CONECTA.match(t):
        return True, ""
    m = re.match(r"^(.+?) e (.+)$", t)
    if m and _CONECTA.match(m.group(1)):
        if _LIVRE_LIGA.match(m.group(2)):
            return True, "livre"
        if _CONVERSA.match(m.group(2)):
            return True, "conversa"
    return False, ""


class Computador(Skill):
    id = "computador"
    nome = "Computador (Mac)"
    descricao = ("Conecta a Kora no Orla, o assistente do seu Mac. Pareie uma vez: o Orla mostra um código em "
                 "Ajustes › Kora e você digita aqui. No modo livre a Kora manda o que você fala e o Orla faz na "
                 "tela do Mac (clica, digita, pesquisa).")
    exemplos = ["Kora, conecta no meu computador", "Kora, ativa o modo livre",
                "Kora, conecta no meu computador e ativa o modo livre", "Para", "Kora, sai do modo livre",
                "Kora, desconecta", "Kora, você está conectada no computador?"]
    ordem = 4                  # antes do modo conversa: "conecta ... e liga o modo conversa" é daqui

    def reconhece(self, ctx: Ctx) -> bool:
        t = _limpo(ctx)
        return _partes(t)[0] or bool(_DESCONECTA.match(t) or _STATUS.match(t) or _LIVRE_LIGA.match(t)
                                     or _LIVRE_DESLIGA.match(t))

    async def _ligar_livre(self, ctx: Ctx, t: str, fala_antes: str = "") -> Resposta | None:
        hub = computador.hub
        if not hub.executores():
            if not fala_antes and re.search(r"(?:de|por) (?:3|tres) minutos", t):
                return None            # sem o Orla: "modo livre de 3 minutos" é o modo conversa, como antes
            if fala_antes:
                return Resposta(f"{fala_antes} Mas o modo livre precisa do Orla aberto e pareado no Mac.")
            return Resposta(SEM_PAREAR if not hub.pareados() else SEM_ORLA)
        ja = hub.livre
        if not ja:
            await hub.definir_livre(True, "voz")
        fala = JA_LIVRE if ja else LIGOU_LIVRE
        if fala_antes:
            fala = f"{fala_antes[:-1]} e liguei o modo livre. Pode pedir que eu faço no seu Mac."
        acoes = []
        if skill_ativa("conversa") and not (ja and conversa_ligada(ctx)):
            # a caixinha ouve sem "Kora" pelos mesmos 3 minutos do modo livre e para junto com ele
            acoes = [{"tipo": "conversa", "ligar": True, "segundos": computador.LIVRE_MAX_S, "livre": True}]
        return Resposta(fala, acoes=acoes)

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = _limpo(ctx)
        hub = computador.hub
        if hub.livre and not hub.executores():
            await hub.definir_livre(False, "voz")
        if hub.livre:
            # modo livre: tudo vai para o Orla, menos parar, sair, desconectar e perguntar se está conectada
            if _PARA.match(t) or _LIVRE_DESLIGA.match(t):
                await hub.parar()
                await hub.definir_livre(False, "voz")
                return Resposta(SAIU_LIVRE, acoes=[{"tipo": "conversa", "ligar": False}])
            if _DESCONECTA.match(t):
                await hub.parar()
                await hub.definir_sessao(False, "voz")
                return Resposta(DESCONECTOU, acoes=[{"tipo": "conversa", "ligar": False}])
            if not (_STATUS.match(t) or _LIVRE_LIGA.match(t) or _partes(t)[0]):
                r = await hub.pedir(_sem_nome(ctx.text))
                if r is None:
                    return Resposta(AINDA_FAZENDO)
                return Resposta(r or ORLA_PAROU)
        if _LIVRE_DESLIGA.match(t):
            return Resposta(NAO_LIVRE)
        if _LIVRE_LIGA.match(t):
            return await self._ligar_livre(ctx, t)
        if _STATUS.match(t):
            if hub.sessao:
                return Resposta(f"Sim, estou conectada no {hub.nome_online() or 'seu computador'}.")
            if hub.online():
                return Resposta("O app está aberto, mas não estou conectada. É só pedir “conecta no meu computador”.")
            return Resposta(NAO_CONECTADA if hub.pareados() else SEM_PAREAR)
        if _DESCONECTA.match(t):
            if not hub.sessao:
                return Resposta(NAO_CONECTADA)
            await hub.definir_sessao(False, "voz")
            return Resposta(DESCONECTOU)
        conecta, junto = _partes(t)
        if not conecta:
            return None
        if not hub.pareados():
            return Resposta(SEM_PAREAR)
        if not hub.online():
            return Resposta(APP_FECHADO)
        ja = hub.sessao
        if not ja:
            await hub.definir_sessao(True, "voz")
        fala = JA_CONECTADA if ja else CONECTOU
        if junto == "livre":
            if hub.executores() or not re.search(r"(?:de|por) (?:3|tres) minutos", t):
                return await self._ligar_livre(ctx, t, fala)
            # sem o Orla, "conecta ... e ativa o modo livre de 3 minutos" continua ligando o modo conversa
        if not junto:
            return Resposta(fala)
        conversa = skill_get("conversa")
        if not skill_ativa("conversa"):
            return Resposta(f"{fala} O {conversa.nome if conversa else 'modo conversa'} está desligado no menu Skills.")
        if conversa_ligada(ctx):
            return Resposta(f"{fala} O modo conversa já está ligado.")
        return Resposta(f"{fala[:-1]} e liguei o modo conversa. Pode falar à vontade.",
                        acoes=[{"tipo": "conversa", "ligar": True, "segundos": CONVERSA_SEGUNDOS}])

    def status(self):
        hub = computador.hub
        if not hub.pareados():
            return {"pronta": False, "texto": "nenhum Mac pareado: abra o Orla em Ajustes › Kora e digite o código aqui"}
        if hub.livre:
            return {"pronta": True, "texto": f"modo livre ligado no {hub.nome_online()}"}
        if hub.sessao:
            return {"pronta": True, "texto": f"conectada no {hub.nome_online()}"}
        if hub.online():
            return {"pronta": True, "texto": f"app aberto no {hub.nome_online()}"}
        return {"pronta": True, "texto": "Mac pareado, app fechado agora"}


SKILL = Computador()
