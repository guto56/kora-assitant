"""O "motor" de casa inteligente: um Home Assistant só da Kora, escondido.

A pessoa só vê cartões de marca ("Philips Hue", "Samsung TV") com o botão Ativar. Por baixo, a
Kora instala o Home Assistant (código aberto, Apache 2.0) na pasta .kora/motor na primeira vez
que alguém ativa uma marca, liga ele só neste computador (127.0.0.1:8124), faz o cadastro
inicial sozinha (usuário e senha aleatórios que ninguém precisa saber) e conversa com ele pela
API: as telas de configuração de cada marca viram o formulário do cartão, já em português e
sem o nome "Home Assistant".

Quem já tem um Home Assistant próprio e conectou na skill Casa continua usando o dele: os
aparelhos do motor só valem quando a Casa não está conectada.

Variáveis (opcionais, no .env):
  KORA_MOTOR_VERSAO  versão do Home Assistant (padrão: a testada com a Kora)
  KORA_MOTOR_PORTA   porta local (padrão 8124)
  KORA_MOTOR_PYTHON  Python 3.13+ para o motor, se o do sistema for mais velho
  KORA_MOTOR_VENV    usar um ambiente já instalado em outro lugar (testes)
"""
from __future__ import annotations

import asyncio
import glob
import json
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from .. import dados

log = logging.getLogger("kora.motor")

VERSAO = os.getenv("KORA_MOTOR_VERSAO", "2026.2.3").strip()
PORTA = int(os.getenv("KORA_MOTOR_PORTA", "8124") or 8124)
TAMANHO = "uns 650 MB"
ARQUIVO = "motor.json"            # tokens do motor (só neste computador, 0600)
ESPERA_SUBIR_S = 240              # primeira subida instala peças: pode demorar
SISTEMA = {"backup", "sun", "go2rtc", "met", "radio_browser", "shopping_list", "google_translate", "analytics",
           "homeassistant_alerts", "hassio", "cloud", "onboarding", "default_config"}
TIPOS_OK = {"hub", "device", "service"}
SEM_CREDENCIAL = ("Essa marca precisa de uma chave do fabricante que ainda não foi configurada nesta Kora. "
                  "Por enquanto ela está indisponível.")


def _pasta() -> Path:
    return dados.caminho("motor")


def _venv() -> Path:
    return Path(os.getenv("KORA_MOTOR_VENV") or (_pasta() / "venv"))


def _bin(nome: str) -> Path:
    v = _venv()
    return v / ("Scripts" if os.name == "nt" else "bin") / nome


def _versao_python(exe: str) -> tuple[int, int] | None:
    try:
        out = subprocess.run([exe, "-c", "import sys;print(sys.version_info[0], sys.version_info[1])"],
                             capture_output=True, text=True, timeout=10).stdout.split()
        return int(out[0]), int(out[1])
    except Exception:
        return None


_python_cache: list[str] = []


def achar_python() -> str:
    """Um Python 3.13+ para o motor (o Home Assistant pede essa versão). Vazio se não tiver."""
    if _python_cache:
        return _python_cache[0]
    for c in (os.getenv("KORA_MOTOR_PYTHON", ""), sys.executable, "python3.14", "python3.13", "python3"):
        exe = c if (c and os.path.isabs(c)) else (shutil.which(c) if c else None)
        v = _versao_python(exe) if exe else None
        if v and v >= (3, 13):
            _python_cache.append(exe)   # type: ignore[arg-type]
            return exe   # type: ignore[return-value]
    return ""


def _pasta_ha() -> Path | None:
    """Onde o pacote homeassistant está instalado no motor (para ler traduções e a lista de marcas)."""
    achados = glob.glob(str(_venv() / "lib" / "python3*" / "site-packages" / "homeassistant"))
    achados += glob.glob(str(_venv() / "Lib" / "site-packages" / "homeassistant"))
    return Path(achados[0]) if achados else None


# ---------------------------------------------------------------- textos (traduções)
def _juntar(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    for k, v in b.items():
        out[k] = _juntar(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


_trad: dict[str, dict[str, Any]] = {}


def traducoes(dominio: str) -> dict[str, Any]:
    """Textos da tela de configuração da marca, em português (o que faltar fica em inglês)."""
    if dominio in _trad:
        return _trad[dominio]
    base = _pasta_ha()
    out: dict[str, Any] = {}
    if base and re.fullmatch(r"[a-z0-9_]+", dominio):
        for lingua in ("en", "pt-BR"):
            try:
                d = json.loads((base / "components" / dominio / "translations" / f"{lingua}.json").read_text("utf-8"))
                out = _juntar(out, d.get("config") or {})
                if d.get("selector"):
                    out = _juntar(out, {"_selector": d["selector"]})
            except (OSError, ValueError):
                pass
    _trad[dominio] = out
    return out


def _sem_marca(texto: str) -> str:
    """O nome "Home Assistant" não aparece para a pessoa."""
    t = re.sub(r"\bo Home Assistant\b", "a Kora", texto or "")
    t = re.sub(r"\bno Home Assistant\b", "na Kora", t)
    t = re.sub(r"\bdo Home Assistant\b", "da Kora", t)
    return re.sub(r"\bHome Assistant\b", "Kora", t)


def _formata(texto: str, ph: dict[str, Any] | None) -> str:
    t = texto or ""
    for k, v in (ph or {}).items():
        t = t.replace("{" + str(k) + "}", str(v))
    return _sem_marca(re.sub(r"\{[a-z_]+\}", "", t)).strip()


_SENHA = re.compile(r"pass|senha|token|secret|api_key|apikey|pin\b|code", re.I)


def _campo(item: dict[str, Any], tr_passo: dict[str, Any], tr_sel: dict[str, Any] | None = None) -> dict[str, Any]:
    nome = str(item.get("name") or "")
    rotulos = tr_passo.get("data") or {}
    ajudas = tr_passo.get("data_description") or {}
    c: dict[str, Any] = {"nome": nome, "rotulo": _sem_marca(rotulos.get(nome) or nome.replace("_", " ").capitalize()),
                         "ajuda": _sem_marca(ajudas.get(nome, "")), "obrigatorio": bool(item.get("required")),
                         "tipo": "texto", "opcoes": []}
    if "default" in item and not isinstance(item["default"], (dict, list)):
        c["padrao"] = item["default"]
    tipo, sel = item.get("type"), item.get("selector") or {}
    if tipo == "boolean" or "boolean" in sel:
        c["tipo"] = "booleano"
    elif tipo in ("integer", "float") or "number" in sel:
        c["tipo"] = "numero"
    elif tipo == "select" or "select" in sel:
        c["tipo"] = "opcoes"
        brutas = item.get("options") or (sel.get("select") or {}).get("options") or []
        chave_tr = (sel.get("select") or {}).get("translation_key") or nome
        nomes_tr = ((tr_sel or {}).get(chave_tr) or {}).get("options") or {}
        for o in brutas:
            if isinstance(o, (list, tuple)) and len(o) == 2:
                c["opcoes"].append({"valor": o[0], "rotulo": str(o[1])})
            elif isinstance(o, dict):
                c["opcoes"].append({"valor": o.get("value"), "rotulo": str(o.get("label", o.get("value")))})
            else:
                c["opcoes"].append({"valor": o, "rotulo": str(o)})
        for o in c["opcoes"]:
            if str(o["valor"]) in nomes_tr:
                o["rotulo"] = _sem_marca(str(nomes_tr[str(o["valor"])]))
    elif (sel.get("text") or {}).get("type") == "password" or (tipo == "string" and _SENHA.search(nome)):
        c["tipo"] = "senha"
    return c


def passo_para_menu(r: dict[str, Any]) -> dict[str, Any]:
    """Resposta do motor (um passo da configuração da marca) no formato do cartão."""
    dominio = str(r.get("handler") or "")
    tr = traducoes(dominio)
    tipo = r.get("type")
    ph = r.get("description_placeholders") or {}
    out: dict[str, Any] = {"flow_id": r.get("flow_id", ""), "dominio": dominio}
    if tipo == "form":
        trp = (tr.get("step") or {}).get(r.get("step_id") or "", {})
        erros_tr = tr.get("error") or {}
        out.update(tipo="form", titulo=_formata(trp.get("title", ""), ph), descricao=_formata(trp.get("description", ""), ph),
                   campos=[_campo(i, trp, tr.get("_selector")) for i in (r.get("data_schema") or []) if isinstance(i, dict) and i.get("name")],
                   erros={k: _sem_marca(erros_tr.get(v, v)) for k, v in (r.get("errors") or {}).items()})
    elif tipo == "create_entry":
        out.update(tipo="pronto", mensagem=f"Pronto: {r.get('title') or 'ativado'}.")
    elif tipo == "abort":
        motivo = str(r.get("reason") or "")
        if motivo in ("missing_credentials", "missing_configuration", "oauth_error", "missing_implementation"):
            msg = SEM_CREDENCIAL
        else:
            msg = _formata((tr.get("abort") or {}).get(motivo, "") or motivo.replace("_", " "), ph)
        out.update(tipo="abortado", motivo=motivo, mensagem=msg or "Não deu para ativar.")
    elif tipo == "external":
        out.update(tipo="externo", url=str(r.get("url") or ""),
                   descricao="Abra a página do fabricante, entre na sua conta e volte aqui.")
    elif tipo == "menu":
        trp = (tr.get("step") or {}).get(r.get("step_id") or "", {})
        rot = trp.get("menu_options") or {}
        opcoes = r.get("menu_options") or []
        if isinstance(opcoes, dict):
            opcoes = list(opcoes)
        out.update(tipo="menu", titulo=_formata(trp.get("title", ""), ph), descricao=_formata(trp.get("description", ""), ph),
                   opcoes=[{"valor": o, "rotulo": _sem_marca(rot.get(o, o.replace("_", " ").capitalize()))} for o in opcoes])
    elif tipo in ("progress", "external_done", "show_progress", "show_progress_done"):
        out.update(tipo="progresso", mensagem="Configurando…")
    else:
        out.update(tipo="abortado", mensagem="Não deu para ativar.", motivo=str(tipo))
    return out


# ---------------------------------------------------------------- o motor
class _Bearer(httpx.Auth):
    def __init__(self, motor: "Motor") -> None:
        self.motor = motor

    async def async_auth_flow(self, request: httpx.Request):
        request.headers["Authorization"] = f"Bearer {await self.motor.token()}"
        yield request


class Motor:
    def __init__(self) -> None:
        self.estado = "parado"            # parado | instalando | iniciando | pronto | erro
        self.mensagem = ""
        self.url = f"http://127.0.0.1:{PORTA}"
        self.client_id = f"http://127.0.0.1:{PORTA}/kora"
        self.transporte: httpx.AsyncBaseTransport | None = None   # testes trocam por um falso
        self._http: httpx.AsyncClient | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._tarefa: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._integracoes: dict[str, str] | None = None
        self.passos_pip = 0

    # ---------- situação
    def instalado(self) -> bool:
        return _bin("hass").exists() or self.transporte is not None

    def disponivel(self) -> tuple[bool, str]:
        if self.instalado():
            return True, ""
        if not achar_python():
            return False, ("Para ativar marcas, este computador precisa do Python 3.13 ou mais novo "
                           "(no Mac: brew install python@3.13).")
        return True, ""

    def para_menu(self) -> dict[str, Any]:
        ok, motivo = self.disponivel()
        return {"estado": self.estado if self.instalado() or self.estado != "parado" else "nao_instalado",
                "mensagem": self.mensagem, "disponivel": ok, "motivo": motivo, "tamanho": TAMANHO}

    def integracoes(self) -> dict[str, str]:
        """{domínio: nome} das ~1000 marcas que o motor sabe configurar (vazio sem o motor)."""
        if self._integracoes is not None:
            return self._integracoes
        base = _pasta_ha()
        out: dict[str, str] = {}
        if base:
            try:
                d = json.loads((base / "generated" / "integrations.json").read_text("utf-8"))["integration"]
                for dom, info in d.items():
                    filhos = info.get("integrations") or {dom: info}
                    for fd, fi in filhos.items():
                        if fi.get("config_flow") and fi.get("integration_type", "hub") in TIPOS_OK and fd not in SISTEMA:
                            out[fd] = fi.get("name") or info.get("name") or fd
            except (OSError, ValueError, KeyError):
                log.warning("motor: não leu a lista de integrações", exc_info=True)
            self._integracoes = out
        return out

    # ---------- instalar
    async def instalar(self) -> None:
        """Baixa o motor na primeira vez (alguns minutos). Roda em segundo plano."""
        async with self._lock:
            if _bin("hass").exists():
                return
            py = achar_python()
            if not py:
                raise RuntimeError(self.disponivel()[1])
            self.estado, self.mensagem, self.passos_pip = "instalando", "Baixando o motor de casa inteligente…", 0
            dados.pasta_privada(_pasta())
            try:
                await self._rodar([py, "-m", "venv", str(_venv())])
                await self._rodar([str(_bin("python")), "-m", "pip", "install", "--disable-pip-version-check",
                                   f"homeassistant=={VERSAO}"], contar=True)
            except Exception as exc:
                self.estado, self.mensagem = "erro", f"Não deu para baixar o motor: {exc}"
                shutil.rmtree(_venv(), ignore_errors=True)
                raise
            self._integracoes = None
            self.estado, self.mensagem = "parado", ""

    async def _rodar(self, cmd: list[str], contar: bool = False) -> None:
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        ultimas: list[str] = []
        assert proc.stdout
        async for linha in proc.stdout:
            s = linha.decode(errors="replace").strip()
            ultimas = (ultimas + [s])[-5:]
            if contar and s.startswith(("Collecting", "Downloading")):
                self.passos_pip += 1
                self.mensagem = f"Baixando o motor de casa inteligente… ({self.passos_pip} peças)"
        if await proc.wait() != 0:
            raise RuntimeError(ultimas[-1] if ultimas else "falhou")

    # ---------- ligar / desligar
    def _config(self) -> Path:
        pasta = dados.pasta_privada(_pasta() / "config")
        arq = pasta / "configuration.yaml"
        if not arq.exists():
            fuso = os.getenv("TZ") or _fuso_local()
            arq.write_text(
                "# Gerado pela Kora. O motor só ouve este computador.\n"
                "homeassistant:\n  name: Kora\n  unit_system: metric\n"
                f"  time_zone: {fuso}\n  country: BR\n  language: pt-BR\n"
                f"http:\n  server_host: 127.0.0.1\n  server_port: {PORTA}\n"
                "api:\nconfig:\nonboarding:\nnetwork:\nzeroconf:\nssdp:\n", "utf-8")
        return pasta

    async def iniciar(self) -> None:
        async with self._lock:
            if self.estado == "pronto" and (self.transporte or (self._proc and self._proc.returncode is None)):
                return
            self.estado, self.mensagem = "iniciando", "Ligando o motor…"
            try:
                if self.transporte is None and not await self._responde():
                    if not _bin("hass").exists():
                        raise RuntimeError("o motor não está instalado")
                    pasta = self._config()
                    logf = open(_pasta() / "motor.log", "ab")
                    self._proc = await asyncio.create_subprocess_exec(
                        str(_bin("hass")), "-c", str(pasta), stdout=logf, stderr=logf, start_new_session=True)
                    logf.close()
                    fim = time.monotonic() + ESPERA_SUBIR_S
                    while not await self._responde():
                        if self._proc.returncode is not None:
                            raise RuntimeError("o motor fechou ao ligar (veja .kora/motor/motor.log)")
                        if time.monotonic() > fim:
                            raise RuntimeError("o motor demorou demais para ligar")
                        await asyncio.sleep(1.5)
                await self._cadastro()
                self.estado, self.mensagem = "pronto", ""
            except Exception as exc:
                self.estado, self.mensagem = "erro", f"O motor não ligou: {exc}"
                log.warning("motor: %s", exc)
                raise
        await aplicar_ha()

    def iniciar_fundo(self) -> None:
        if self._tarefa and not self._tarefa.done():
            return

        async def _vai() -> None:
            try:
                if not self.instalado():
                    await self.instalar()
                await self.iniciar()
            except Exception:
                log.warning("motor: não ligou em segundo plano", exc_info=True)
        self._tarefa = asyncio.get_running_loop().create_task(_vai())

    async def parar(self) -> None:
        p, self._proc = self._proc, None
        if p and p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, AttributeError):
                p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 20)
            except asyncio.TimeoutError:
                p.kill()
        if self._http:
            await self._http.aclose()
            self._http = None
        if self.estado == "pronto":
            self.estado = "parado"

    def _cliente(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(base_url=self.url, timeout=httpx.Timeout(60.0, connect=5.0),
                                           transport=self.transporte)
        return self._http

    async def _responde(self) -> bool:
        try:
            r = await self._cliente().get("/api/onboarding")
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def _cadastro(self) -> None:
        """Primeira vez: cria o usuário do motor (senha aleatória, ninguém precisa saber) e guarda o acesso."""
        d = dados.ler(ARQUIVO, {})
        c = self._cliente()
        passos = {p["step"]: p["done"] for p in (await c.get("/api/onboarding")).json()}
        if not passos.get("user"):
            r = await c.post("/api/onboarding/users", json={
                "client_id": self.client_id, "name": "Kora", "username": "kora",
                "password": secrets.token_urlsafe(32), "language": "pt-BR"})
            r.raise_for_status()
            t = await c.post("/auth/token", data={"grant_type": "authorization_code", "code": r.json()["auth_code"],
                                                  "client_id": self.client_id})
            t.raise_for_status()
            self._guardar(t.json())
            # marca a análise de uso como vista (fica desligada); não ativa nada da internet
            await c.post("/api/onboarding/analytics", json={}, headers={"Authorization": f"Bearer {await self.token()}"})
        elif not d.get("refresh_token"):
            raise RuntimeError("o motor já tem cadastro, mas a Kora perdeu o acesso. Apague .kora/motor/config para recomeçar.")

    def _guardar(self, j: dict[str, Any]) -> None:
        d = dados.ler(ARQUIVO, {})
        d.update(access_token=j["access_token"], refresh_token=j.get("refresh_token") or d.get("refresh_token", ""),
                 expira=time.time() + int(j.get("expires_in") or 1800) - 60)
        dados.gravar(ARQUIVO, d)

    async def token(self) -> str:
        d = dados.ler(ARQUIVO, {})
        if d.get("access_token") and d.get("expira", 0) > time.time():
            return d["access_token"]
        r = await self._cliente().post("/auth/token", data={
            "grant_type": "refresh_token", "refresh_token": d.get("refresh_token", ""), "client_id": self.client_id})
        if r.status_code >= 400:
            raise RuntimeError("o motor recusou o acesso da Kora")
        self._guardar(r.json())
        return dados.ler(ARQUIVO, {})["access_token"]

    async def _api(self, metodo: str, caminho: str, **kw: Any) -> Any:
        if self.estado != "pronto":
            await self.iniciar()
        r = await self._cliente().request(metodo, caminho, auth=_Bearer(self), **kw)
        if r.status_code == 400 and "errors" in r.text:
            return r.json()
        if r.status_code >= 400:
            raise RuntimeError(f"o motor respondeu {r.status_code}: {r.text[:120]}")
        return r.json() if r.content else {}

    # ---------- ativar marcas (telas de configuração)
    async def fluxo_iniciar(self, dominio: str) -> dict[str, Any]:
        if not re.fullmatch(r"[a-z0-9_]+", dominio):
            raise RuntimeError("marca inválida")
        r = await self._api("POST", "/api/config/config_entries/flow", json={"handler": dominio, "show_advanced_options": False})
        return passo_para_menu(r)

    async def fluxo_enviar(self, flow_id: str, valores: dict[str, Any]) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", flow_id):
            raise RuntimeError("tela inválida")
        r = await self._api("POST", f"/api/config/config_entries/flow/{flow_id}", json=valores)
        if "errors" in r and "type" not in r:   # campo com formato errado
            atual = await self._api("GET", f"/api/config/config_entries/flow/{flow_id}")
            p = passo_para_menu(atual)
            p["erros"] = {k: "Valor inválido." for k in (r.get("errors") or {})}
            return p
        return passo_para_menu(r)

    async def fluxo_ver(self, flow_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", flow_id):
            raise RuntimeError("tela inválida")
        return passo_para_menu(await self._api("GET", f"/api/config/config_entries/flow/{flow_id}"))

    async def fluxo_cancelar(self, flow_id: str) -> None:
        if re.fullmatch(r"[A-Za-z0-9_-]+", flow_id):
            try:
                await self._api("DELETE", f"/api/config/config_entries/flow/{flow_id}")
            except RuntimeError:
                pass

    async def ativadas(self) -> list[dict[str, Any]]:
        """Marcas já ativadas no motor: [{entry_id, dominio, titulo, estado}]."""
        if self.estado != "pronto":
            return []
        out = []
        for e in await self._api("GET", "/api/config/config_entries/entry"):
            if e.get("domain") in SISTEMA or e.get("source") in ("system", "ignore"):
                continue
            out.append({"entry_id": e.get("entry_id"), "dominio": e.get("domain"), "titulo": e.get("title"),
                        "estado": e.get("state")})
        return out

    async def remover(self, entry_id: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", entry_id):
            raise RuntimeError("item inválido")
        await self._api("DELETE", f"/api/config/config_entries/entry/{entry_id}")

    async def descobertos(self) -> list[dict[str, Any]]:
        """O que o motor achou sozinho na rede e espera confirmação (ex.: uma ponte Hue)."""
        if self.estado != "pronto":
            return []
        try:
            import websockets
        except ImportError:
            return []
        ws_url = self.url.replace("http", "ws", 1) + "/api/websocket"
        try:
            async with websockets.connect(ws_url, open_timeout=5) as ws:
                await asyncio.wait_for(ws.recv(), 5)
                await ws.send(json.dumps({"type": "auth", "access_token": await self.token()}))
                if json.loads(await asyncio.wait_for(ws.recv(), 5)).get("type") != "auth_ok":
                    return []
                await ws.send(json.dumps({"id": 1, "type": "config_entries/flow/progress"}))
                r = json.loads(await asyncio.wait_for(ws.recv(), 10))
        except Exception:
            log.warning("motor: não leu os descobertos", exc_info=True)
            return []
        out = []
        for f in r.get("result") or []:
            ctx = f.get("context") or {}
            nome = (ctx.get("title_placeholders") or {}).get("name") or ""
            out.append({"flow_id": f.get("flow_id"), "dominio": f.get("handler"), "nome": str(nome)})
        return out


def _fuso_local() -> str:
    try:
        alvo = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in alvo:
            return alvo.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return "America/Sao_Paulo"


motor = Motor()


def integracoes() -> dict[str, str]:
    return motor.integracoes()


async def aplicar_ha() -> None:
    """Liga o `ha` (usado pela skill Casa e pelo ar) no motor, se a pessoa não conectou um
    Home Assistant próprio. O próprio sempre ganha."""
    from ..integrations.homeassistant import ha
    from ..skills import casa
    if casa.SKILL.conexao_propria():
        return
    if motor.estado == "pronto":
        await ha.configurar(motor.url, "", provedor=motor.token)
        try:
            await ha.refresh(force=True)
        except Exception:
            pass
    elif ha.provedor == motor.token:
        await ha.configurar("", "")
