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
from .text import _WAKE_FILLERS, _edit_distance, _phonetic, norm, wake_word_score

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


def ligado() -> bool:
    return config.APRENDER


# ---------------------------------------------------------------- rótulo automático
def _parecida(palavra: str) -> bool:
    """Soa parecido com "Kora" (agora, cara, hora, Cora, coro…): a transcrição costuma trocar."""
    p = _phonetic(palavra)
    return p in _PARECIDAS or (3 <= len(p) <= 5 and _edit_distance(p, "kora") <= 1)


# como a transcrição costuma escrever "Kora" (agora, cara, hora…), em _phonetic
_PARECIDAS = {"agora", "ora", "oras", "kara", "gora", "kola", "kura", "koura", "kore", "korra", "kora", "akora", "aora"}


def rotular(texto: str, nota: float | None = None, chrome: bool | None = None) -> tuple[str, str]:
    """Decide o que foi um disparo do modelo, pela transcrição da nuvem.

    kora      a frase começa com "Kora" (ou o Chrome também ouviu "Kora"): acerto certo
    provavel  começa com uma palavra parecida (agora, cara, hora…) seguida de pausa ou
              pontuação e o modelo estava confiante (80%+): quase sempre é "Kora" mal transcrito
    nao       nada parecido com "Kora" nas primeiras palavras: falso disparo
    duvida    todo o resto (transcrição vazia, parecida sem pausa, "Kora" só no meio…).
              Dúvida nunca vira exemplo negativo.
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
    if wake_word_score(primeira) >= 0.85:
        return "kora", f"começa com “{primeira.strip(',.?!;:')}”"
    if _parecida(primeira):
        pausa = bool(re.search(r"[,.?!;:…]$", primeira)) or len(palavras) == i + 1
        if pausa and nota is not None and nota >= 0.8:
            return "provavel", f"começa com “{primeira.strip(',.?!;:')}” e uma pausa, e o modelo deu {round(nota * 100)}%"
        return "duvida", f"começa com “{primeira.strip(',.?!;:')}”, que soa parecido com Kora"
    if any(wake_word_score(p) >= 0.85 or _parecida(p) for p in palavras[:4]):
        return "duvida", "tem algo parecido com Kora logo no começo"
    return "nao", f"começa com “{primeira.strip(',.?!;:')}”, nada parecido com Kora"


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
    pasta.mkdir(parents=True, exist_ok=True)
    ident = f"{agora.strftime('%H%M%S')}-{agora.microsecond // 1000:03d}-{secrets.token_hex(2)}"
    meta = {"id": ident, "quando": agora.isoformat(timespec="seconds"), "dur_s": round(_dur_wav(wav), 3), **meta}
    tmp = pasta / f".{ident}.tmp"
    tmp.write_bytes(wav)
    os.replace(tmp, pasta / f"{ident}.wav")
    (pasta / f"{ident}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    return ident


def registrar_disparo(wav: bytes, texto: str, nota: float | None = None, disparo_s: float | None = None,
                      chrome: bool | None = None) -> dict | None:
    """O modelo acordou e a nuvem transcreveu: guarda com o rótulo automático."""
    if not ligado():
        return None
    try:
        rotulo, motivo = rotular(texto, nota, chrome)
        dur = _dur_wav(wav)
        if disparo_s is not None and not 0 <= disparo_s <= dur + 0.1:
            disparo_s = None
        meta = {"tipo": "disparo", "rotulo": rotulo, "motivo": motivo, "texto": texto,
                "nota": None if nota is None else round(float(nota), 3),
                "disparo_s": None if disparo_s is None else round(float(disparo_s), 3), "chrome": chrome}
        meta["id"] = salvar(wav, meta)
        log.info("aprender: disparo guardado como %s (%s)", rotulo, motivo)
        return meta
    except Exception:
        log.exception("aprender: não consegui guardar o disparo")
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
    log.info("aprender: acerto perdido guardado (%r, maior nota %s)", texto, meta["nota"])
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
def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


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
        "ultimo_treino": hist[-1] if hist else None,
        "treinando": bool(_treinando and not _treinando.done()),
        "hora_treino": config.APRENDER_HORA,
    }


# ---------------------------------------------------------------- retreino agendado
def atividade() -> None:
    """Chamado a cada pedido: o retreino espera a casa ficar quieta."""
    global _ultima_atividade
    _ultima_atividade = time.time()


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
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(SCRIPT), "treinar", stdout=fh, stderr=asyncio.subprocess.STDOUT, env=env,
            cwd=str(config.BASE_DIR), preexec_fn=(lambda: os.nice(10)) if hasattr(os, "nice") else None)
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
    while True:
        try:
            agora = datetime.now(config.tz())
            agenda = _ler(AGENDA)
            hoje = agora.strftime("%Y-%m-%d")
            mudou = False
            if agenda.get("ultima_limpeza") != hoje and USO.exists():   # limpa mesmo com o aprendizado desligado
                n = limpar()
                if n:
                    log.info("aprender: apaguei %d trechos com mais de %d dias", n, config.APRENDER_DIAS)
                agenda["ultima_limpeza"], mudou = hoje, True
            if ligado():
                ok, _ = hora_de_treinar(agora, agenda, _ultima_atividade, _novos_desde_ultimo())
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
