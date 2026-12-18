"""Rotas do menu Skills > "Aparelhos da casa". Como o resto do menu, só abrem neste computador
(o GuardaSkills do server.py cobre /api/aparelhos)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import skills
from . import catalogo, descoberta
from .matter import ErroMatter, servidor as matter
from .motor import motor
from .tuya import conta as tuya

log = logging.getLogger("kora.aparelhos")
rotas = APIRouter(prefix="/api/aparelhos")


def iniciar() -> None:
    """Na subida da Kora: liga o Matter e o motor só se já foram usados antes."""
    if matter.usado() and matter.disponivel()[0]:
        matter.iniciar_fundo()
    if motor.instalado():
        motor.iniciar_fundo()


async def parar() -> None:
    for parte in (matter, motor):
        try:
            await parte.parar()
        except Exception:
            log.warning("aparelhos: parar", exc_info=True)


def _cartao(m: catalogo.Marca, ativadas: list[dict[str, Any]]) -> dict[str, Any]:
    c = m.para_menu()
    situacao, texto = "ativar", ""
    if m.como == "ar":
        ar = skills.get("ar")
        if ar and ar.conectada():
            situacao, texto = "ativa", ar.conta_nome()
    elif m.como == "tuya":
        if not tuya.disponivel():
            situacao, texto = "indisponivel", "Ainda não disponível nesta Kora."
        elif tuya.conectada():
            n = len(tuya.dispositivos())
            situacao, texto = "ativa", f"{tuya.conta()}: {n} aparelho{'s' if n != 1 else ''}"
    elif m.como == "matter":
        ok, motivo = matter.disponivel()
        n = len(matter.dispositivos())
        if not ok:
            situacao, texto = "indisponivel", motivo
        elif n:
            situacao, texto = "ativa", f"{n} aparelho{'s' if n != 1 else ''} pareado{'s' if n != 1 else ''}"
    else:
        ok, motivo = motor.disponivel()
        minhas = [a for a in ativadas if a["dominio"] == m.dominio]
        if minhas:
            situacao, texto = "ativa", ", ".join(str(a["titulo"]) for a in minhas)
            c["entradas"] = minhas
        elif not ok:
            situacao, texto = "indisponivel", motivo
    c.update(situacao=situacao, texto=texto)
    return c


async def _ativadas() -> list[dict[str, Any]]:
    try:
        return await motor.ativadas()
    except Exception:
        log.warning("motor: não listou as marcas ativadas", exc_info=True)
        return []


@rotas.get("")
async def tudo() -> dict[str, Any]:
    ativadas = await _ativadas()
    vistas = {m.id for m in catalogo.procurar("")}
    marcas = [_cartao(m, ativadas) for m in catalogo.procurar("")]
    # marcas ativadas que não estão em destaque também aparecem
    for a in ativadas:
        m = catalogo.por_dominio(a["dominio"])
        if m and m.id not in vistas:
            vistas.add(m.id)
            marcas.append(_cartao(m, ativadas))
    return {"marcas": marcas, "motor": motor.para_menu(), "matter": matter.para_menu(),
            "tuya": {"disponivel": tuya.disponivel(), "conectada": tuya.conectada(),
                     "aparelhos": [d.para_menu() for d in tuya.dispositivos()]}}


@rotas.get("/marcas")
async def marcas(q: str = "") -> dict[str, Any]:
    ativadas = await _ativadas()
    return {"marcas": [_cartao(m, ativadas) for m in catalogo.procurar(q[:60])]}


@rotas.post("/buscar")
async def buscar() -> dict[str, Any]:
    r = await descoberta.buscar()
    ativadas = {a["dominio"] for a in await _ativadas()}
    for item in r["achados"]:
        m = catalogo.get(item["marca"]) or catalogo.por_dominio(item["marca"])
        item["marca_nome"] = m.nome if m else item["marca"]
        item["conhecida"] = bool(m)
        item["como_ativar"] = m.como if m else ""
        if m and m.como == "motor" and m.dominio in ativadas and not item.get("flow_id"):
            item["ja_conectado"] = True
        if not item.get("nome"):
            item["nome"] = item["marca_nome"]
    return r


# ---------------------------------------------------------------- motor (marcas)
@rotas.get("/motor")
async def motor_estado() -> dict[str, Any]:
    return motor.para_menu()


@rotas.post("/motor/ligar")
async def motor_ligar() -> dict[str, Any]:
    """Instala (na primeira vez) e liga o motor em segundo plano; o menu acompanha por /motor."""
    ok, motivo = motor.disponivel()
    if not ok:
        raise HTTPException(400, motivo)
    motor.iniciar_fundo()
    return motor.para_menu()


@rotas.post("/marca/{dominio}/ativar")
async def marca_ativar(dominio: str) -> dict[str, Any]:
    if motor.estado != "pronto":
        return {"tipo": "precisa_motor", "motor": motor.para_menu()}
    try:
        return await motor.fluxo_iniciar(dominio)
    except Exception as exc:
        raise HTTPException(400, f"Não deu para ativar: {exc}") from None


class Valores(BaseModel):
    valores: dict[str, Any] = {}


@rotas.get("/fluxo/{flow_id}")
async def fluxo_ver(flow_id: str) -> dict[str, Any]:
    try:
        return await motor.fluxo_ver(flow_id)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from None


@rotas.post("/fluxo/{flow_id}")
async def fluxo_enviar(flow_id: str, req: Valores) -> dict[str, Any]:
    try:
        r = await motor.fluxo_enviar(flow_id, req.valores)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from None
    if r.get("tipo") == "pronto":
        from .motor import aplicar_ha
        await aplicar_ha()
    return r


@rotas.delete("/fluxo/{flow_id}")
async def fluxo_cancelar(flow_id: str) -> dict[str, Any]:
    await motor.fluxo_cancelar(flow_id)
    return {"ok": True}


@rotas.delete("/entrada/{entry_id}")
async def entrada_remover(entry_id: str) -> dict[str, Any]:
    try:
        await motor.remover(entry_id)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True}


# ---------------------------------------------------------------- Matter
class Pareamento(BaseModel):
    codigo: str
    wifi_nome: str = ""
    wifi_senha: str = ""


@rotas.post("/matter/parear")
async def matter_parear(req: Pareamento) -> dict[str, Any]:
    try:
        d = await matter.parear(req.codigo[:200], req.wifi_nome[:64], req.wifi_senha[:128])
    except ErroMatter as exc:
        raise HTTPException(400, str(exc)) from None
    return {"mensagem": f"Pronto: {d.nome} pareado.", "aparelho": d.para_menu(), "matter": matter.para_menu()}


class Nome(BaseModel):
    nome: str


@rotas.post("/matter/{node_id}/nome")
async def matter_nome(node_id: int, req: Nome) -> dict[str, Any]:
    if node_id not in matter.nodes:
        raise HTTPException(404, "aparelho não existe")
    matter.renomear(node_id, req.nome)
    return matter.para_menu()


@rotas.delete("/matter/{node_id}")
async def matter_remover(node_id: int) -> dict[str, Any]:
    try:
        await matter.remover(node_id)
    except ErroMatter as exc:
        raise HTTPException(400, str(exc)) from None
    return matter.para_menu()


@rotas.post("/tuya/atualizar")
async def tuya_atualizar() -> dict[str, Any]:
    try:
        await tuya.atualizar(forcar=True)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from None
    return {"aparelhos": [d.para_menu() for d in tuya.dispositivos()]}

