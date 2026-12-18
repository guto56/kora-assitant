"""Aprender com o uso: a caixinha guarda os disparos reais da wake word e retreina sozinha.

O que acontece:
  1. Cada vez que o modelo acorda a caixinha, o áudio já vai para a nuvem e é transcrito.
     Aqui ele é guardado com um rótulo automático (`rotular`): acerto, provável, falso disparo
     ou dúvida. Dúvida nunca entra no treino como negativo.
  2. Quando o reconhecimento do Chrome (o "professor") ouve "Kora" e o modelo não acordou,
     a caixinha manda o trecho para cá como "perdido" (um acerto que o modelo deixou passar).
  3. Uma vez por dia, de madrugada (ou na primeira hora parada depois disso, se o Mac estava
     dormindo), o servidor roda `wakeword/aprender.py treinar`, que ajusta o modelo com esses
     trechos e só troca o modelo da caixinha se o novo for melhor num conjunto separado.

Tudo fica só neste computador, em wakeword/dados/ (fora do git), e é apagado depois de
KORA_APRENDER_DIAS dias (30). DELETE /api/aprender apaga tudo na hora.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import re
import secrets
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import config
from .text import _WAKE_FILLERS, _edit_distance, _phonetic, norm, wake_at_start, wake_word_score
from .seguranca import fala_log

log = logging.getLogger("kora.aprender")

DADOS = Path(os.getenv("KORA_DADOS_APRENDER") or config.BASE_DIR / "wakeword" / "dados")
USO = DADOS / "uso"                        # USO/AAAA-MM-DD/<id>.wav + <id>.json
MODELO_DIR = DADOS / "modelo"
MODELO_APRENDIDO = MODELO_DIR / "kora.onnx"  # o modelo retreinado (quando existe e é válido, é ele que a caixinha usa)
ESTADO = MODELO_DIR / "estado.json"          # escrito pelo treino: de qual modelo base veio, histórico
AGENDA = MODELO_DIR / "agenda.json"          # escrito aqui: quando tentou treinar e limpar
TREINO_LOG = MODELO_DIR / "treino.log"
MODELO_BASE = config.BASE_DIR / "static" / "device" / "models" / "kora.onnx"
SCRIPT = config.BASE_DIR / "wakeword" / "aprender.py"

POSITIVOS = {"kora", "provavel", "perdido"}
NEGATIVOS = {"nao"}
ROTULOS = ("kora", "provavel", "perdido", "nao", "duvida")

_ultima_atividade = 0.0
_treinando: asyncio.Task | None = None
# último disparo em que a nuvem confiou no modelo sem "Kora" no texto: (json, quando). Se a conversa
# continuar logo depois, era mesmo "Kora" (conversa_seguiu).
_pendente: tuple[Path, float] | None = None
SEGUIU_S = 45.0


def ligado() -> bool:
    return config.APRENDER


# ---------------------------------------------------------------- rótulo automático
def confiante(nota: float | None, limiar: float | None) -> bool:
    """Mesma regra da checagem do servidor: com a nota pelo menos `KORA_WAKE_MARGEM` acima do limiar
    da sensibilidade, a nuvem confia no modelo e não procura "Kora" no texto."""
    if nota is None:
        return False
    lim = limiar if limiar is not None else config.WAKE_LIMIAR_PADRAO
    return round(float(nota), 3) >= round(lim + config.WAKE_MARGEM, 3)


def _parecida(palavra: str) -> bool:
    """Soa parecido com "Kora" (agora, cara, hora, Cora, coro…): a transcrição costuma trocar."""
    p = _phonetic(palavra)
    return p in _PARECIDAS or (3 <= len(p) <= 5 and _edit_distance(p, "kora") <= 1)


# como a transcrição costuma escrever "Kora" (agora, cara, hora…), em _phonetic
_PARECIDAS = {"agora", "ora", "oras", "kara", "gora", "kola", "kura", "koura", "kore", "korra", "kora", "akora", "aora"}


def rotular(texto: str, nota: float | None = None, chrome: bool | None = None,
            limiar: float | None = None) -> tuple[str, str]:
    """Decide o que foi um disparo do modelo, pela transcrição da nuvem, com a mesma regra da checagem.

    kora      a frase começa com "Kora" (ou o Chrome também ouviu "Kora"): acerto certo
    provavel  começa com uma palavra parecida (agora, cara, hora…) seguida de pausa ou
              pontuação e o modelo estava confiante (80%+): quase sempre é "Kora" mal transcrito
    nao       só o que a checagem barrou de verdade: nota perto do limiar e nada parecido com
              "Kora" no começo do texto
    duvida    todo o resto (transcrição vazia, parecida sem pausa, "Kora" só no meio, ou nota alta
              com o texto sem "Kora", em que a Kora respondeu). Dúvida nunca vira exemplo negativo.
              Se a conversa continuar logo depois, a dúvida de nota alta vira "kora" (conversa_seguiu).
    """
    if chrome is True:   # o Chrome não ouvir "Kora" não prova nada (ele também erra): só vale o sim
        return "kora", "o reconhecimento do Chrome também ouviu “Kora”"
    palavras = (texto or "").strip().split()
    if not palavras:
        return "duvida", "a transcrição veio vazia"
    i = 0
    while i < min(len(palavras), 3) - 1 and norm(palavras[i]) in _WAKE_FILLERS:
        i += 1
    primeira = palavras[i]
    p1 = primeira.strip(",.?!;:")
    if wake_word_score(primeira) >= 0.85:
        return "kora", f"começa com “{p1}”"
    if _parecida(primeira):
        pausa = bool(re.search(r"[,.?!;:…]$", primeira)) or len(palavras) == i + 1
        if pausa and nota is not None and nota >= 0.8:
            return "provavel", f"começa com “{p1}” e uma pausa, e o modelo deu {round(nota * 100)}%"
        return "duvida", f"começa com “{p1}”, que soa parecido com Kora"
    if any(wake_word_score(p) >= 0.85 or _parecida(p) for p in palavras[:4]):
        return "duvida", "tem algo parecido com Kora logo no começo"
    if confiante(nota, limiar):
        return "duvida", (f"nada parecido com Kora no texto, mas o modelo deu {round(nota * 100)}% "
                          "(com folga acima do limiar) e a Kora respondeu")
    if wake_at_start(texto, after_trigger=True):
        return "duvida", "a checagem aceitou o começo como Kora"
    return "nao", f"começa com “{p1}”, nada parecido com Kora, e a nota estava perto do limiar"


def remarcar_confiantes() -> int:
    """Trechos guardados como "não Kora" com nota alta (pela regra nova) passam a "dúvida".
    Antes da checagem confiar no modelo, um "Kora" que a transcrição comeu virava negativo."""
    n = 0
    for j in sorted(USO.glob("*/*.json")) if USO.exists() else []:
        try:
            m = json.loads(j.read_text())
        except (OSError, ValueError):
            continue
        if m.get("rotulo") == "nao" and m.get("tipo") == "disparo" and confiante(m.get("nota"), m.get("limiar")):
            m["rotulo"] = "duvida"
            m["motivo"] = f"remarcado: o modelo deu {round(m['nota'] * 100)}%, com folga acima do limiar (antes: {m.get('motivo')})"
            _gravar_json(j, m)
            n += 1
    if n:
        log.info("aprender: remarquei %d trechos de nota alta de não Kora para dúvida", n)
    return n


def _gravar_json(j: Path, m: dict) -> None:
    tmp = j.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False))
    os.replace(tmp, j)


# ---------------------------------------------------------------- guardar
def _dur_wav(wav: bytes) -> float:
    try:
        import io
        import wave
        with wave.open(io.BytesIO(wav)) as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return 0.0


def salvar(wav: bytes, meta: dict, agora: datetime | None = None) -> str:
    """Grava o trecho e o rótulo. Devolve o id."""
    agora = agora or datetime.now()
    pasta = USO / agora.strftime("%Y-%m-%d")
    from .dados import pasta_privada
    for p in (DADOS, USO, pasta):  # trechos de voz da casa: só o seu usuário lê
        pasta_privada(p)
    ident = f"{agora.strftime('%H%M%S')}-{agora.microsecond // 1000:03d}-{secrets.token_hex(2)}"
    meta = {"id": ident, "quando": agora.isoformat(timespec="seconds"), "dur_s": round(_dur_wav(wav), 3), **meta}
    tmp = pasta / f".{ident}.tmp"
    tmp.write_bytes(wav)
    os.replace(tmp, pasta / f"{ident}.wav")
    (pasta / f"{ident}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    for f in (pasta / f"{ident}.wav", pasta / f"{ident}.json"):
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
    return ident


def registrar_disparo(wav: bytes, texto: str, nota: float | None = None, disparo_s: float | None = None,
                      chrome: bool | None = None, limiar: float | None = None) -> dict | None:
    """O modelo acordou e a nuvem transcreveu: guarda com o rótulo automático."""
    global _pendente
    if not ligado():
        return None
    _pendente = None   # um disparo novo encerra a espera pelo anterior
    try:
        rotulo, motivo = rotular(texto, nota, chrome, limiar)
        dur = _dur_wav(wav)
        if disparo_s is not None and not 0 <= disparo_s <= dur + 0.1:
            disparo_s = None
        meta = {"tipo": "disparo", "rotulo": rotulo, "motivo": motivo, "texto": texto,
                "nota": None if nota is None else round(float(nota), 3),
                "disparo_s": None if disparo_s is None else round(float(disparo_s), 3), "chrome": chrome,
                "limiar": None if limiar is None else round(float(limiar), 3)}
        meta["id"] = salvar(wav, meta)
        if rotulo == "duvida" and texto.strip() and confiante(nota, limiar):
            _pendente = (_json_do(meta["id"]), time.monotonic())
        log.info("aprender: disparo guardado como %s (%s)", rotulo, motivo)
        return meta
    except Exception:
        log.exception("aprender: não consegui guardar o disparo")
        return None


def _json_do(ident: str) -> Path | None:
    return next(iter(USO.glob(f"*/{ident}.json")), None)


def conversa_seguiu(texto: str) -> dict | None:
    """Chegou um pedido sem "Kora" logo depois (a conversa continuou): o disparo de nota alta sem
    "Kora" no texto, guardado como dúvida, era mesmo "Kora"."""
    global _pendente
    if not _pendente or not (texto or "").strip():
        return None
    j, quando = _pendente
    _pendente = None
    if j is None or time.monotonic() - quando > SEGUIU_S:
        return None
    try:
        m = json.loads(j.read_text())
        if m.get("rotulo") != "duvida":
            return None
        m["rotulo"], m["seguiu"] = "kora", True
        m["motivo"] = f"{m.get('motivo')}; a conversa continuou logo depois"
        _gravar_json(j, m)
        log.info("aprender: disparo %s virou acerto (a conversa continuou)", m.get("id"))
        return m
    except (OSError, ValueError):
        return None


def registrar_perdido(wav: bytes, texto: str, nota_max: float | None = None) -> dict | None:
    """O Chrome ouviu "Kora" no começo da frase e o modelo não acordou: acerto perdido."""
    if not ligado():
        return None
    palavras = (texto or "").strip().split()
    i = 0
    while i < min(len(palavras), 3) - 1 and norm(palavras[i]) in _WAKE_FILLERS:
        i += 1
    if not palavras or wake_word_score(palavras[i]) < 0.85:
        return None
    meta = {"tipo": "perdido", "rotulo": "perdido", "motivo": "o Chrome ouviu “Kora” e o modelo não acordou",
            "texto": texto, "nota": None if nota_max is None else round(float(nota_max), 3)}
    meta["id"] = salvar(wav, meta)
    log.info("aprender: acerto perdido guardado (%s, maior nota %s)", fala_log(texto), meta["nota"])
    return meta


def exemplos() -> list[dict]:
    """Todos os trechos guardados (metadados), do mais velho ao mais novo."""
    out = []
    for j in sorted(USO.glob("*/*.json")):
        try:
            m = json.loads(j.read_text())
        except (OSError, ValueError):
            continue
        if (j.with_suffix(".wav")).exists():
            m["_wav"] = str(j.with_suffix(".wav"))
            out.append(m)
    return out


def limpar(dias: int | None = None, hoje: datetime | None = None) -> int:
    """Apaga os dias mais velhos que `dias`. Devolve quantos trechos saíram."""
    dias = config.APRENDER_DIAS if dias is None else dias
    limite = (hoje or datetime.now()).date() - timedelta(days=dias)
    n = 0
    for pasta in USO.glob("*"):
        try:
            dia = datetime.strptime(pasta.name, "%Y-%m-%d").date()
        except ValueError:
            continue
        if dia < limite:
            n += len(list(pasta.glob("*.wav")))
            shutil.rmtree(pasta, ignore_errors=True)
    return n


def apagar_tudo() -> int:
    """Apaga todos os trechos guardados (o modelo aprendido não guarda áudio e fica)."""
    n = len(list(USO.glob("*/*.wav")))
    shutil.rmtree(USO, ignore_errors=True)
    return n


def voltar_ao_original() -> bool:
    """Esquece o modelo aprendido: a caixinha volta a usar o kora.onnx do repositório."""
    existia = MODELO_APRENDIDO.exists()
    MODELO_APRENDIDO.unlink(missing_ok=True)
    estado = _ler(ESTADO)
    if estado:
        estado.pop("base_hash", None)
        estado.pop("trocado_em", None)
        estado["historico"] = (estado.get("historico", []) + [{
            "quando": datetime.now().isoformat(timespec="seconds"), "trocou": False,
            "resultado": "voltei ao modelo original (pedido na caixinha)"}])[-30:]
        ESTADO.write_text(json.dumps(estado, ensure_ascii=False, indent=1))
    return existia


# ---------------------------------------------------------------- modelo servido para a caixinha
_hashes: dict[tuple[str, int, int], str] = {}


def _hash(path: Path) -> str:
    """sha256 do arquivo, guardado enquanto ele não muda (o /api/health pergunta a cada 3 s)."""
    st = path.stat()
    chave = (str(path), st.st_mtime_ns, st.st_size)
    if chave not in _hashes:
        if len(_hashes) > 16:
            _hashes.clear()
        _hashes[chave] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    return _hashes[chave]


def _ler(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def modelo_servido() -> Path:
    """O aprendido, se existe e veio do modelo base que está no repositório agora. Se o modelo
    base mudou (alguém treinou de novo e mandou pelo git), o aprendido antigo deixa de valer."""
    if MODELO_APRENDIDO.exists() and MODELO_BASE.exists():
        if _ler(ESTADO).get("base_hash") == _hash(MODELO_BASE):
            return MODELO_APRENDIDO
    return MODELO_BASE


def versao_modelo() -> str:
    p = modelo_servido()
    try:
        st = p.stat()
    except OSError:
        return "0"
    return hashlib.sha1(f"{p}:{st.st_mtime_ns}:{st.st_size}".encode()).hexdigest()[:10]


FALTA_PRONTA = "Preparando o aprendizado…"
FALTA_AINDA = "Não foi possível treinar agora, vou tentar de novo."
_tentou_falta: str | None = None   # "quando" da falha por peça faltando que já tentei de novo


def dependencias_ok() -> bool:
    """O retreino só precisa do numpy no Python do servidor (o mesmo que roda o script)."""
    importlib.invalidate_caches()   # o ./kora.sh pode ter instalado depois que o servidor subiu
    return importlib.util.find_spec("numpy") is not None


def _faltou_peca(item: dict | None) -> bool:
    if not item or item.get("trocou"):
        return False
    return bool(item.get("falta")) or "falta instalar" in str(item.get("resultado", ""))


def _para_tela(item: dict | None) -> dict | None:
    """O resumo vai para a tela da caixinha: nunca mostra comando de instalação."""
    if not _faltou_peca(item):
        return item
    item = dict(item)
    item["resultado"] = FALTA_PRONTA if dependencias_ok() else FALTA_AINDA
    return item


def resumo() -> dict:
    ex = exemplos()
    cont = {r: 0 for r in ROTULOS}
    for m in ex:
        cont[m.get("rotulo", "duvida")] = cont.get(m.get("rotulo", "duvida"), 0) + 1
    estado = _ler(ESTADO)
    hist = estado.get("historico", [])
    servido = modelo_servido()
    bytes_ = sum(Path(m["_wav"]).stat().st_size for m in ex if Path(m["_wav"]).exists())
    return {
        "ligado": ligado(),
        "dias_guardados": config.APRENDER_DIAS,
        "trechos": len(ex),
        "rotulos": cont,
        "mb": round(bytes_ / 1e6, 1),
        "modelo": "aprendido" if servido == MODELO_APRENDIDO else "original",
        "modelo_desde": estado.get("trocado_em") if servido == MODELO_APRENDIDO else None,
        "versao": versao_modelo(),
        "ultimo_treino": _para_tela(hist[-1]) if hist else None,
        "treinando": bool(_treinando and not _treinando.done()),
        "hora_treino": config.APRENDER_HORA,
    }


# ---------------------------------------------------------------- retreino agendado
def atividade() -> None:
    """Chamado a cada pedido: o retreino espera a casa ficar quieta."""
    global _ultima_atividade
    _ultima_atividade = time.time()


def tentar_de_novo_falta(ultimo: dict | None, ultima_atividade: float) -> bool:
    """O último treino falhou por falta de uma peça e agora ela existe: tenta de novo sem esperar
    a madrugada (com a caixinha parada há 10 min) e só uma vez por falha, para não ficar em laço."""
    if not _faltou_peca(ultimo) or ultimo.get("quando") == _tentou_falta:
        return False
    if time.time() - ultima_atividade < 600:
        return False
    return dependencias_ok()


def hora_de_treinar(agora: datetime, agenda: dict, ultima_atividade: float, novos: int) -> tuple[bool, str]:
    """Uma vez por dia, a partir de KORA_APRENDER_HORA (3 h), com a caixinha parada há 10 min
    e com trechos novos desde o último treino."""
    hoje = agora.strftime("%Y-%m-%d")
    if agenda.get("ultima_tentativa") == hoje:
        return False, "já tentou hoje"
    if agora.hour < config.APRENDER_HORA:
        return False, "ainda não é madrugada"
    if time.time() - ultima_atividade < 600:
        return False, "a caixinha foi usada há pouco"
    if novos <= 0:
        return False, "nada novo desde o último treino"
    return True, "ok"


def _novos_desde_ultimo() -> int:
    hist = _ler(ESTADO).get("historico", [])
    desde = hist[-1]["quando"] if hist else ""
    return sum(1 for m in exemplos() if m.get("rotulo") != "duvida" and m.get("quando", "") > desde)


async def treinar_agora(motivo: str = "manual") -> dict:
    """Roda o retreino num processo separado (não trava a caixinha). Devolve o fim do log."""
    MODELO_DIR.mkdir(parents=True, exist_ok=True)
    log.info("aprender: retreino começou (%s)", motivo)
    env = dict(os.environ, KORA_DADOS_APRENDER=str(DADOS))
    with open(TREINO_LOG, "a") as fh:
        fh.write(f"\n==== {datetime.now().isoformat(timespec='seconds')} ({motivo})\n")
        fh.flush()
        # Prioridade baixa (os.nice) é o próprio script que pede: preexec_fn não é seguro com as
        # threads do servidor (o processo filho pode travar antes de começar).
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(SCRIPT), "treinar", stdout=fh, stderr=asyncio.subprocess.STDOUT, env=env,
            cwd=str(config.BASE_DIR))
        code = await proc.wait()
    ultimo = (_ler(ESTADO).get("historico") or [None])[-1]
    log.info("aprender: retreino terminou (código %s): %s", code, (ultimo or {}).get("resultado"))
    return {"codigo": code, "ultimo": ultimo}


def disparar_treino(motivo: str) -> bool:
    """Começa um retreino se não houver outro rodando."""
    global _treinando
    if _treinando and not _treinando.done():
        return False
    _treinando = asyncio.create_task(treinar_agora(motivo))
    return True


async def agendador(intervalo: float = 300) -> None:
    """Tarefa de fundo do servidor: limpa os trechos velhos e retreina uma vez por dia."""
    global _tentou_falta
    try:
        await asyncio.to_thread(remarcar_confiantes)
    except Exception:
        log.exception("aprender: não consegui remarcar os trechos antigos")
    while True:
        try:
            agora = datetime.now(config.tz())
            agenda = _ler(AGENDA)
            hoje = agora.strftime("%Y-%m-%d")
            mudou = False
            if agenda.get("ultima_limpeza") != hoje and USO.exists():   # limpa mesmo com o aprendizado desligado
                n = await asyncio.to_thread(limpar)   # ler e apagar arquivos fora do laço da caixinha
                if n:
                    log.info("aprender: apaguei %d trechos com mais de %d dias", n, config.APRENDER_DIAS)
                agenda["ultima_limpeza"], mudou = hoje, True
            if ligado():
                ultimo = (_ler(ESTADO).get("historico") or [None])[-1]
                if tentar_de_novo_falta(ultimo, _ultima_atividade) and disparar_treino("faltava uma peça, agora tem"):
                    _tentou_falta = ultimo.get("quando")
                novos = await asyncio.to_thread(_novos_desde_ultimo)
                ok, _ = hora_de_treinar(agora, agenda, _ultima_atividade, novos)
                if ok and disparar_treino("madrugada"):
                    agenda["ultima_tentativa"], mudou = hoje, True
            if mudou:
                MODELO_DIR.mkdir(parents=True, exist_ok=True)
                AGENDA.write_text(json.dumps(agenda))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("aprender: erro no agendador")
        await asyncio.sleep(intervalo)
