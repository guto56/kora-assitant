"""Computador: liga e desliga a conexão da Kora com o Orla no Mac (kora/computador.py).

"Kora, conecta no meu computador", "conecta no Orla", "acessa meu computador" e parecidas ligam a sessão. "Kora, desconecta"
desliga. "Conecta no meu computador e liga o modo conversa" faz as duas coisas.

Modo livre (18/12): "Kora, ativa o modo livre" (ou "conecta no meu computador e ativa o modo livre") liga o
modo livre no Orla e o modo conversa da Kora (sem dizer "Kora"). Enquanto está ligado, tudo o que a
pessoa fala vai para o Orla fazer na tela do Mac, e a Kora fala o que ele respondeu. "Para", "sai do modo
livre" ou "desconecta" desligam; sozinho, desliga com 1 minuto sem pedido ou no máximo 3 minutos depois de
ligar, e a caixinha sai do modo conversa junto. Sem o Orla aberto, "modo livre de 3 minutos" continua sendo o
modo conversa.

Pedidos para o Mac (18/12, noite): "conecta no meu computador e fecha o WhatsApp" conecta e manda "fecha o
WhatsApp" para o Orla. Já conectada (sem o modo livre), um pedido que é claramente do Mac (verbo como abre, fecha,
clica, digita, manda, pesquisa + um app, site, aba, janela, arquivo…) vai para o Orla também. Desde 19/12 esses
pedidos soltos não ligam o modo livre da Kora nem o modo conversa da caixinha: a Kora fala só a resposta do Orla. Sem isso a frase caía na IA, que não tem o computador e dizia "não entendi".
"""
from __future__ import annotations

import re

from .. import computador
from ..text import norm
from . import Ctx, Resposta, Skill, ativa as skill_ativa, get as skill_get, restaura
from .conversa import SEGUNDOS as CONVERSA_SEGUNDOS, ligada_agora as conversa_ligada

_PC = r"(?:computador|pc|mac|macbook|notebook|note|maquina|orla|ola|olla|horla|orlla)"   # "conecta no Orla" (o app do Mac) também; 19/12: a transcrição ouviu "conecta no Ola"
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
    r"^(?:(?:ja |tambem |pode |quero )?(?:liga|ligar|ativa|ativar|entra|entrar|inicia|iniciar|coloca|poe|bota|abre|abrir)"
    r"(?: o| no| em)? |quero (?:o )?)?modo livre(?: (?:no|na|do|da|pelo|pela) (?:meu |minha |o |a )?" + _PC + r")?"
    r"(?: (?:de|por) (?:3|tres) minutos)?(?: (?:tambem|agora|por favor|ai|pra mim))*$")
_LIVRE_DESLIGA = re.compile(
    r"^(?:desliga|desligar|desativa|desativar|sai|sair|saia|encerra|encerrar|termina|terminar|para|parar|fecha)"
    r"(?: d?o| no)? modo livre(?: (?:agora|por favor))*$")
_PARA = re.compile(r"^(?:para|pare|parar|chega|pode parar|para tudo|cancela|cancelar|stop|"
                   r"para de mexer|para de fazer|deixa|esquece)$")
_STATUS = re.compile(
    r"^(?:o )?(?:meu )?" + _PC + r" (?:esta|ta) conectado$"
    r"|^(?:voce )?(?:esta|ta) conectada (?:no|ao|com o|com) (?:meu )?" + _PC + r"$"
    r"|^(?:voce )?(?:esta|ta) (?:vendo|enxergando|acessando) (?:o )?(?:meu )?" + _PC + r"$")

# pedido que é claramente do Mac: verbo de ação no começo + um app, site ou peça do computador na frase
_MAC_VERBO = (r"(?:abre|abrir|abra|fecha|fechar|feche|minimiza|minimizar|minimize|maximiza|maximizar|esconde|esconder|"
              r"clica|clicar|clique|digita|digitar|digite|escreve|escrever|escreva|manda|mandar|mande|envia|enviar|envie|"
              r"pesquisa|pesquisar|pesquise|procura|procurar|procure|rola|rolar|role|copia|copiar|copie|cola|colar|cole|"
              r"seleciona|selecionar|entra|entrar|entre|inicia|iniciar|inicie|comeca|comecar|comece|cria|criar|crie|"
              r"responde|responder|responda|le|ler|leia|mostra|mostrar|mostre|salva|salvar|salve|baixa|baixar|baixe|"
              r"atualiza|atualizar|atualize|recarrega|recarregar|volta|voltar|avanca|avancar|troca|trocar|muda|mudar)")
_MAC_ALVO = (r"\b(?:whatsapp|whats|zap|chrome|safari|firefox|navegador|finder|terminal|vscode|vs code|youtube|google|"
             r"gmail|email|e mail|meet|zoom|teams|discord|slack|telegram|instagram|notion|word|excel|powerpoint|pdf|"
             r"aba|abas|janela|janelas|app|aplicativo|site|pagina|pasta|arquivo|arquivos|documento|planilha|tela|"
             r"reuniao|mensagem|mensagens|mac|macbook|computador|orla)\b")
_MAC = re.compile(r"^(?:(?:pode|consegue|quero que voce|preciso que voce|da pra|voce pode) )?(?:me )?" + _MAC_VERBO +
                  r"\b.*" + _MAC_ALVO)

# 19/12: sem pareamento e Orla fechado são coisas diferentes (antes os dois viravam "o Orla não está aberto")
SEM_PAREAR = "Ainda não estou pareada com o Orla. Abra Ajustes › Kora no Orla e toque em Parear."
APP_FECHADO = "O Orla está fechado no Mac."
APP_ANTIGO = "Esse Orla não faz pedidos. Atualize o Orla no Mac."
JA_CONECTADA = "Já estou conectada no seu computador."
CONECTOU = "Conectei no seu computador."
DESCONECTOU = "Desconectei do computador."
NAO_CONECTADA = "Não estou conectada no computador."
LIGOU_LIVRE = "Modo livre ligado."
JA_LIVRE = "O modo livre já está ligado."
SAIU_LIVRE = "Saí do modo livre."
NAO_LIVRE = "O modo livre não está ligado."
AINDA_FAZENDO = "Ainda estou fazendo no computador. Te aviso quando terminar."
TERMINOU = "Terminei no computador."
ORLA_PAROU = "O Orla parou antes de terminar."
FIM_PARADO = "Fiquei um minuto sem pedido. Saí do modo livre."
FIM_TEMPO = "Deu 3 minutos. Saí do modo livre."


def falta() -> str:
    """Por que o Orla não pode fazer agora: sem pareamento ou fechado ("" = pode)."""
    sit = computador.hub.situacao()
    return {"online": "", "sem_par": SEM_PAREAR, "antigo": APP_ANTIGO}.get(sit, APP_FECHADO)


def terminou(texto: str) -> str:
    """Frase da caixinha para a resposta que o Orla mandou depois dos 45 s (computador.hub.avisos)."""
    texto = (texto or "").strip()
    if not texto or texto.lower().rstrip(".!") in ("feito", "pronto"):
        return TERMINOU
    return f"{TERMINOU} {texto}"


def fim_livre(motivo: str) -> str:
    """Frase da caixinha quando o modo livre acaba sozinho (ou no Mac)."""
    if motivo == "parado":
        return FIM_PARADO
    if motivo == "tempo":
        return FIM_TEMPO
    return SAIU_LIVRE


def _limpo(ctx: Ctx) -> str:
    return re.sub(r"^(?:ei |oi |ok )?(?:kora|cora|core|korah|korra|quora|koora) (?:e )?", "", ctx.t).strip(" .,!?")


def _sem_nome(texto: str) -> str:
    """O pedido como a pessoa falou (com acentos), sem o "Kora," do começo: é o que vai para o Orla."""
    return re.sub(r"^\s*(?:(?:ei|oi|ok)\s+)?(?:kora|cora|core|korah|korra|quora|koora)\b[\s,.!]*(?:e\s+)?", "", str(texto or ""), flags=re.I).strip()


def _partes(t: str) -> tuple[bool, str]:
    """(pede para conectar, o que pede junto: "" | "conversa" | "livre" | "pedido")."""
    conecta, junto, _ = _partes_resto(t)
    return conecta, junto


def _partes_resto(t: str) -> tuple[bool, str, str]:
    """Como _partes, mais o resto da frase quando é um pedido para o Mac ("conecta … e fecha o WhatsApp")."""
    if _CONECTA.match(t):
        return True, "", ""
    m = re.match(r"^(.+?) e (.+)$", t)
    if m and _CONECTA.match(m.group(1)):
        resto = m.group(2).strip()
        if _LIVRE_LIGA.match(resto):
            return True, "livre", ""
        if _CONVERSA.match(resto):
            return True, "conversa", ""
        if len(resto.split()) >= 2 or _MAC.match(resto):
            return True, "pedido", resto
    return False, "", ""


def pedido_mac(t: str) -> bool:
    """O texto (normalizado) é claramente um pedido para fazer no Mac?"""
    return bool(_MAC.match(t))


def fica_inteiro(t: str) -> bool:
    """A frase não é dividida em partes (kora/skills/__init__.py, atender_partes): é do Orla inteira."""
    t = re.sub(r"^(?:ei |oi |ok )?(?:kora|cora|core|korah|korra|quora|koora) (?:e )?", "", t).strip(" .,!?")
    hub = computador.hub
    return bool(_partes(t)[0] or (hub.executores() and (hub.livre or (hub.sessao and _MAC.match(t)))))


def _original(resto: str, texto: str) -> str:
    """O resto da frase como a pessoa falou (com acentos e maiúsculas), para o Orla."""
    orig = _sem_nome(texto)
    m = re.match(r"^(.+?)\s+e\s+(.+)$", orig, flags=re.I | re.S)
    if m and norm(m.group(2)) == resto:
        return m.group(2).strip(" .!")
    return restaura(resto, orig)


class Computador(Skill):
    id = "computador"
    nome = "Computador (Mac)"
    descricao = ("Conecta a Kora no Orla, o assistente do seu Mac. Pareie uma vez: o Orla mostra um código em "
                 "Ajustes › Kora e você digita aqui. No modo livre a Kora manda o que você fala e o Orla faz na "
                 "tela do Mac (clica, digita, pesquisa).")
    exemplos = ["Kora, conecta no meu computador", "Kora, conecta no meu computador e fecha o WhatsApp",
                "Kora, ativa o modo livre",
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
            return Resposta(f"{fala_antes} {falta()}".strip())
        ja = hub.livre
        if not ja:
            await hub.definir_livre(True, "voz")
        fala = JA_LIVRE if ja else LIGOU_LIVRE
        if fala_antes:
            fala = f"{fala_antes[:-1]} e liguei o modo livre."
        acoes = []
        if skill_ativa("conversa") and not (ja and conversa_ligada(ctx)):
            # a caixinha ouve sem "Kora" pelos mesmos 3 minutos do modo livre e para junto com ele
            acoes = [{"tipo": "conversa", "ligar": True, "segundos": computador.LIVRE_MAX_S, "livre": True}]
        return Resposta(fala, acoes=acoes)

    async def fazer(self, ctx: Ctx, pedido: str) -> Resposta:
        """Manda um pedido solto para o Orla e fala só o que ele respondeu.

        19/12: antes ligava o modo livre (e o modo conversa da caixinha) por 3 minutos para um pedido só; agora o
        modo livre continua como estava (o Orla liga o dele só durante o pedido e desliga ao terminar)."""
        sem = falta()
        if sem:
            return Resposta(sem)
        r = await computador.hub.pedir(pedido)
        return Resposta(AINDA_FAZENDO if r is None else (r or ORLA_PAROU))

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
                return Resposta("Não, mas o Orla está aberto. É só pedir “conecta no meu computador”.")
            return Resposta(falta() or NAO_CONECTADA)
        if _DESCONECTA.match(t):
            if not hub.sessao:
                return Resposta(NAO_CONECTADA)
            await hub.definir_sessao(False, "voz")
            return Resposta(DESCONECTOU)
        conecta, junto, resto = _partes_resto(t)
        if not conecta:
            # já conectada e o pedido é claramente do Mac: liga o modo livre e manda para o Orla
            if hub.sessao and hub.executores() and _MAC.match(t):
                return await self.fazer(ctx, _sem_nome(ctx.text))
            return None
        if not hub.online():
            return Resposta(falta() or APP_FECHADO)
        ja = hub.sessao
        if not ja:
            await hub.definir_sessao(True, "voz")
        fala = JA_CONECTADA if ja else CONECTOU
        if junto == "pedido":
            # a Kora não acrescenta nada: fala só o que o Orla respondeu ("Abri o YouTube.")
            return await self.fazer(ctx, _original(resto, ctx.text))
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
        if not hub.pareados() or (hub.sem_pareamento() and not hub.online()):
            return {"pronta": False, "texto": "Orla sem pareamento: no Orla, Ajustes › Kora › Parear, e digite o código aqui"}
        if hub.livre:
            return {"pronta": True, "texto": f"modo livre ligado no {hub.nome_online()}"}
        if hub.sessao:
            return {"pronta": True, "texto": f"conectada no {hub.nome_online()}"}
        if hub.online():
            return {"pronta": True, "texto": f"app aberto no {hub.nome_online()}"}
        return {"pronta": True, "texto": "Mac pareado, app fechado agora"}


SKILL = Computador()
