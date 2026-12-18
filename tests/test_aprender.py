"""Aprender o "Kora" com o uso: rótulo automático, guardar/limpar/apagar, agenda do retreino,
decisão de trocar o modelo e o caminho no servidor (com a nuvem falsa, sem internet).

Tudo roda numa pasta temporária: não mexe nos trechos de verdade em wakeword/dados/.

Rodar:  python tests/test_aprender.py
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
fail = 0


def ok(cond: bool, msg: str) -> None:
    global fail
    fail += not cond
    print("ok  " if cond else "FAIL", msg)


def wav_bytes(seconds: float = 1.0) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"\x00\x01" * int(16000 * seconds))
    return b.getvalue()


def unidade() -> None:
    from kora import aprender, config

    # ---- rótulo automático (os casos do log do teste de 18/12 e outros)
    casos = [
        ("Agora. Que dia é hoje?", 0.70, None, "duvida"),   # parecida com pausa, mas o modelo não estava confiante
        ("Cara, que dia é hoje?", 0.89, None, "provavel"),
        ("Agora? Que horas são?", 0.87, None, "provavel"),
        ("Agora? Que horas são?", 0.74, None, "duvida"),
        ("agora não", 0.95, None, "duvida"),                 # sem pausa: pode ser fala normal, não vira negativo
        ("Kora, que horas são?", 0.75, None, "kora"),
        ("ei Kora toca música", 0.9, None, "kora"),
        ("Cora acende a luz", 0.8, None, "kora"),
        ("a gente vai no mercado amanhã", 0.71, None, "nao"),   # nota perto do limiar: a checagem barrou
        ("a gente vai no mercado amanhã", 0.8, None, "duvida"),  # nota com folga: a Kora respondeu, nunca negativo
        ("Me lembra daqui a 10 segundos de lavar a louça.", 0.84, None, "duvida"),   # o caso do log de 18/12
        ("Me lembra daqui a 10 segundos de lavar a louça.", 0.84, 0.9, "nao"),       # limiar 0,9: nota perto/abaixo
        ("toca música", 0.55, None, "nao"),
        ("toca música", 0.55, 0.5, "duvida"),                  # sensibilidade alta (limiar 0,5): 0,55 tem folga
        ("Coral, timer de 10 segundos", 0.71, None, "duvida"),  # a checagem aceita "Coral,": não é negativo
        ("toca música", 0.72, None, "nao"),
        ("que horas são Kora", 0.8, None, "duvida"),         # Kora no fim: não é negativo
        ("", 0.9, None, "duvida"),
        ("", 0.9, True, "kora"),                             # o Chrome ouviu "Kora": acerto mesmo sem transcrição
        ("Cara, que dia é hoje?", 0.6, True, "kora"),
        ("toca música", 0.71, False, "nao"),                 # o Chrome não ouvir não muda nada
    ]
    for texto, nota, extra, esperado in casos:
        chrome = extra if isinstance(extra, bool) or extra is None else None
        limiar = extra if isinstance(extra, float) else None
        r, motivo = aprender.rotular(texto, nota, chrome, limiar)
        ok(r == esperado, f"rótulo {texto!r} nota={nota} {extra=} -> {r} ({motivo})")

    # ---- guardar, contar, limpar, apagar
    ok(aprender.DADOS == Path(os.environ["KORA_DADOS_APRENDER"]), "usa a pasta temporária do teste")
    m = aprender.registrar_disparo(wav_bytes(2.0), "Cara, que dia é hoje?", 0.89, 0.9)
    ok(m and m["rotulo"] == "provavel" and m["disparo_s"] == 0.9, f"disparo guardado: {m and m['rotulo']}")
    m2 = aprender.registrar_disparo(wav_bytes(2.0), "toca música", 0.8, 9.0)
    ok(m2 and m2["disparo_s"] is None, "momento do disparo fora do áudio é descartado")
    ok(aprender.registrar_perdido(wav_bytes(1.5), "Kora, que horas são", 0.31)["rotulo"] == "perdido", "perdido guardado")
    ok(aprender.registrar_perdido(wav_bytes(1.5), "agora vou sair", 0.31) is None, "perdido sem Kora no começo é recusado")
    velho = datetime(2020, 1, 1, 10, 0)
    aprender.salvar(wav_bytes(1.0), {"tipo": "disparo", "rotulo": "nao"}, velho)
    ex = aprender.exemplos()
    ok(len(ex) == 4, f"4 trechos guardados ({len(ex)})")
    wavs = list(aprender.USO.glob("*/*.wav"))
    ok(all(w.with_suffix(".json").exists() for w in wavs), "cada áudio tem o seu rótulo ao lado")
    ok(aprender.limpar(30, datetime(2026, 12, 18)) == 1 and len(aprender.exemplos()) == 3, "limpar tira só o que tem mais de 30 dias")
    r = aprender.resumo()
    ok(r["trechos"] == 3 and r["rotulos"]["provavel"] == 1 and r["rotulos"]["perdido"] == 1 and r["modelo"] == "original", f"resumo {r['rotulos']}")

    # ---- agenda do retreino
    madrugada = datetime(2026, 12, 19, 3, 30)
    ok(aprender.hora_de_treinar(madrugada, {}, time.time() - 3600, 5)[0], "treina de madrugada com a caixinha parada")
    ok(not aprender.hora_de_treinar(datetime(2026, 12, 19, 1, 0), {}, 0, 5)[0], "não treina antes da hora")
    ok(not aprender.hora_de_treinar(madrugada, {}, time.time() - 60, 5)[0], "não treina com a caixinha em uso")
    ok(not aprender.hora_de_treinar(madrugada, {"ultima_tentativa": "2026-12-19"}, 0, 5)[0], "uma vez por dia")
    ok(not aprender.hora_de_treinar(madrugada, {}, 0, 0)[0], "não treina sem trechos novos")
    ok(aprender.hora_de_treinar(datetime(2026, 12, 19, 9, 0), {}, 0, 5)[0], "Mac dormiu de madrugada: treina depois")

    # ---- modelo servido: o aprendido só vale se veio do modelo base atual
    aprender.MODELO_DIR.mkdir(parents=True, exist_ok=True)
    aprender.MODELO_APRENDIDO.write_bytes(b"modelo-aprendido")
    ok(aprender.modelo_servido() == aprender.MODELO_BASE, "sem estado.json, serve o original")
    aprender.ESTADO.write_text(json.dumps({"base_hash": "outro"}))
    ok(aprender.modelo_servido() == aprender.MODELO_BASE, "aprendido de outro modelo base não vale")
    aprender.ESTADO.write_text(json.dumps({"base_hash": aprender._hash(aprender.MODELO_BASE), "historico": []}))
    ok(aprender.modelo_servido() == aprender.MODELO_APRENDIDO, "aprendido do modelo base atual é servido")
    v = aprender.versao_modelo()
    ok(aprender.voltar_ao_original() and aprender.modelo_servido() == aprender.MODELO_BASE and aprender.versao_modelo() != v,
       "voltar ao original muda a versão (a caixinha baixa de novo)")

    ok(aprender.apagar_tudo() == 3 and aprender.exemplos() == [], "apagar tudo")

    # ---- faltou uma peça (numpy) no treino: a tela nunca mostra comando e tenta de novo sozinha
    velho_txt = {"quando": "2026-12-17T22:18:00", "trocou": False,
                 "resultado": "falta instalar numpy (pip install -r wakeword/requirements-aprender.txt)"}
    aprender.ESTADO.write_text(json.dumps({"historico": [velho_txt]}))
    u = aprender.resumo()["ultimo_treino"]
    ok("pip" not in u["resultado"] and "instalar" not in u["resultado"], f"resumo sem comando de pip ({u['resultado']})")
    ok(u["resultado"] == aprender.FALTA_PRONTA, "peça já existe: mostra que está preparando")
    dep = aprender.dependencias_ok
    aprender.dependencias_ok = lambda: False
    ok(aprender.resumo()["ultimo_treino"]["resultado"] == aprender.FALTA_AINDA, "peça ainda falta: vai tentar de novo")
    ok(not aprender.tentar_de_novo_falta(velho_txt, 0), "sem a peça não tenta treinar")
    aprender.dependencias_ok = dep
    ok(aprender.tentar_de_novo_falta(velho_txt, 0), "a peça apareceu: tenta treinar de novo sem esperar a madrugada")
    ok(not aprender.tentar_de_novo_falta(velho_txt, time.time()), "mas espera a caixinha ficar parada")
    aprender._tentou_falta = velho_txt["quando"]
    ok(not aprender.tentar_de_novo_falta(velho_txt, 0), "uma tentativa por falha (sem laço)")
    aprender._tentou_falta = None
    ok(not aprender.tentar_de_novo_falta({"quando": "x", "trocou": False, "resultado": "mantive o modelo: pior"}, 0),
       "outros resultados não disparam treino extra")
    novo_txt = {"quando": "2026-12-18T01:00:00", "trocou": False, "falta": "numpy", "resultado": "qualquer"}
    ok(aprender.tentar_de_novo_falta(novo_txt, 0), "o formato novo (campo falta) também tenta de novo")
    aprender.ESTADO.write_text(json.dumps({"historico": []}))
    with tempfile.TemporaryDirectory() as td:   # o script de treino sem numpy: registra a falta, sem comando
        cod = ("import sys; sys.modules['numpy'] = None; sys.argv = ['aprender.py', 'treinar']; "
               f"sys.path.insert(0, {str(ROOT / 'wakeword')!r}); import aprender; sys.exit(aprender.main())")
        r = subprocess.run([sys.executable, "-c", cod], env=dict(os.environ, KORA_DADOS_APRENDER=td),
                           capture_output=True, text=True)
        h = json.loads((Path(td) / "modelo" / "estado.json").read_text())["historico"][-1]
        ok(r.returncode == 1 and h.get("falta") == "numpy" and "pip" not in h["resultado"],
           f"treino sem numpy guarda a falta sem comando ({h.get('resultado')})")

    # ---- nota alta sem "Kora" no texto: dúvida, e vira acerto se a conversa continuar
    louca = "Me lembra daqui a 10 segundos de lavar a louça."
    m = aprender.registrar_disparo(wav_bytes(2.0), louca, 0.84, 2.0, None, 0.7)
    ok(m and m["rotulo"] == "duvida" and m["limiar"] == 0.7, f"nota alta sem Kora no texto guardada como dúvida ({m and m['rotulo']})")
    ok(aprender.conversa_seguiu("") is None, "fala vazia depois não conta como conversa")
    m = aprender.registrar_disparo(wav_bytes(2.0), louca, 0.84, 2.0, None, 0.7)
    s2 = aprender.conversa_seguiu("e depois me avisa de novo")
    ok(s2 and s2["rotulo"] == "kora" and s2["seguiu"], "a conversa continuou: o disparo vira acerto")
    ok(next(e for e in aprender.exemplos() if e["id"] == m["id"])["rotulo"] == "kora", "o rótulo novo ficou gravado")
    ok(aprender.conversa_seguiu("mais uma coisa") is None, "só o disparo da vez sobe para acerto")
    seguiu_s = aprender.SEGUIU_S
    aprender.SEGUIU_S = -1
    m = aprender.registrar_disparo(wav_bytes(2.0), louca, 0.84, 2.0, None, 0.7)
    ok(aprender.conversa_seguiu("e depois?") is None and
       next(e for e in aprender.exemplos() if e["id"] == m["id"])["rotulo"] == "duvida", "conversa muito depois não conta")
    aprender.SEGUIU_S = seguiu_s
    m = aprender.registrar_disparo(wav_bytes(2.0), "toca música", 0.71, 2.0, None, 0.7)
    ok(m["rotulo"] == "nao" and aprender.conversa_seguiu("e agora?") is None, "disparo barrado não espera conversa")

    # ---- trechos antigos: "não Kora" de nota alta vira dúvida
    aprender.apagar_tudo()
    a1 = aprender.salvar(wav_bytes(1.0), {"tipo": "disparo", "rotulo": "nao", "nota": 0.84, "texto": louca})
    a2 = aprender.salvar(wav_bytes(1.0), {"tipo": "disparo", "rotulo": "nao", "nota": 0.71, "texto": "toca música"})
    a3 = aprender.salvar(wav_bytes(1.0), {"tipo": "disparo", "rotulo": "nao", "nota": 0.55, "limiar": 0.5, "texto": "x"})
    ok(aprender.remarcar_confiantes() == 2, "remarcou os dois de nota alta")
    rot = {e["id"]: e["rotulo"] for e in aprender.exemplos()}
    ok(rot == {a1: "duvida", a2: "nao", a3: "duvida"}, f"rótulos depois de remarcar: {rot}")
    ok(aprender.remarcar_confiantes() == 0, "remarcar de novo não muda nada")
    aprender.apagar_tudo()
    ok(config.APRENDER_DIAS == 30, "guarda 30 dias por padrão")

    # ---- decisão de trocar o modelo (wakeword/aprender.py)
    sys.path.insert(0, str(ROOT / "wakeword"))
    import aprender as treino  # noqa: E402  (o script de treino, não o kora.aprender)
    base = {"n_pos": 5, "n_neg": 8, "acerto": 0.6, "falsos": 0.25, "separacao": 0.4,
            "fixtures": {"so-kora.wav": 0.93, "fala-kora.wav": 0.95}}
    def novo(**kw):
        return {**base, **kw}
    ok(treino.decidir(base, novo(acerto=0.8))[0], "troca quando acerta mais")
    ok(treino.decidir(base, novo(falsos=0.0))[0], "troca quando dispara menos")
    ok(not treino.decidir(base, novo(acerto=1.0, falsos=0.5))[0], "não troca se acertar mais mas disparar mais")
    ok(not treino.decidir(base, novo(acerto=0.4, falsos=0.0))[0], "não troca se disparar menos mas acertar menos")
    ok(not treino.decidir(base, novo())[0], "não troca se ficou igual")
    ok(treino.decidir(base, novo(separacao=0.5))[0], "troca com os mesmos acertos se separar bem melhor")
    ok(not treino.decidir(base, novo(acerto=1.0, fixtures={"so-kora.wav": 0.5, "fala-kora.wav": 0.95}))[0],
       "não troca se deixar de reconhecer a voz de referência")
    ok(not treino.decidir(base, novo(acerto=1.0, n_pos=1))[0], "não troca com poucos trechos de teste")
    ok(not treino.decidir({**base, "falsos_por_hora_sintetico": 10}, novo(acerto=1.0, falsos_por_hora_sintetico=30))[0],
       "não troca se disparar muito mais na fala sintética")
    ok(sum(treino.no_teste(f"id{i}") for i in range(400)) in range(70, 131), "cerca de 1 em 4 trechos fica para o teste")
    ok(treino.no_teste("abc") == treino.no_teste("abc"), "o teste é sempre o mesmo")


def servidor() -> None:
    import httpx

    import server
    from kora import aprender, stt, tts

    transcript = {"text": "Cara, que dia é hoje?"}

    def fake(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "speech-to-text" in url:
            return httpx.Response(200, json=dict(transcript))
        if "text-to-speech" in url:
            return httpx.Response(200, content=b"\x01\x00" * 2400)
        return httpx.Response(200, json={})

    tts.http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    assert stt.PROVIDER == "elevenlabs"
    wav = (ROOT / "tests" / "fixtures" / "fala-kora.wav").read_bytes()

    async def run() -> None:
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://localhost")
        body = {"audio": base64.b64encode(wav).decode(), "wake_check": True, "wake_score": 0.89, "wake_at": 1.6}
        r = await c.post("/api/kora/voz", json=body)
        assert r.status_code == 200, r.text
        for _ in range(50):                      # o trecho é guardado em paralelo, sem atrasar a resposta
            if aprender.exemplos():
                break
            await asyncio.sleep(0.05)
        ex = aprender.exemplos()
        ok(len(ex) == 1 and ex[0]["rotulo"] == "provavel" and ex[0]["disparo_s"] == 1.6 and ex[0]["nota"] == 0.89,
           f"disparo do modelo guardado com rótulo e momento ({ex and ex[0]['rotulo']})")

        transcript["text"] = "a gente vai no mercado amanhã"
        # nota perto do limiar: a nuvem confere o "Kora" no texto (com folga, confia no modelo)
        r = await c.post("/api/kora/voz", json={**body, "wake_score": 0.72, "wake_threshold": 0.7})
        ok('"nowake"' in r.text, "falso disparo perto do limiar continua ignorado na resposta")
        await asyncio.sleep(0.3)
        ok(sorted(m["rotulo"] for m in aprender.exemplos()) == ["nao", "provavel"], "falso disparo guardado como negativo")

        await c.post("/api/kora/voz", json={**body, "aprender": False})
        await c.post("/api/kora/voz", json={**body, "wake_check": False})
        await asyncio.sleep(0.3)
        ok(len(aprender.exemplos()) == 2, "não guarda com aprender=false nem sem disparo do modelo")

        transcript["text"] = "toca música"
        await c.post("/api/kora/voz", json={**body, "chrome_kora": True})
        await asyncio.sleep(0.3)
        ok(sum(m["rotulo"] == "kora" for m in aprender.exemplos()) == 1, "o Chrome ouviu Kora: vira acerto")

        p = await c.post("/api/aprender/perdido", json={"audio": base64.b64encode(wav_bytes(1.5)).decode(),
                                                        "texto": "Kora, que horas são", "nota": 0.3})
        ok(p.status_code == 200 and p.json()["ok"], "perdido pelo Chrome guardado")
        p = await c.post("/api/aprender/perdido", json={"audio": base64.b64encode(wav_bytes(1.5)).decode(),
                                                        "texto": "vamos embora", "nota": 0.3})
        ok(p.status_code == 200 and not p.json()["ok"], "perdido sem Kora é recusado")
        p = await c.post("/api/aprender/perdido", json={"audio": base64.b64encode(wav_bytes(0.1)).decode(), "texto": "Kora"})
        ok(p.status_code == 400, "perdido curto demais é recusado")

        r = (await c.get("/api/aprender")).json()
        ok(r["trechos"] == 4 and r["rotulos"]["perdido"] == 1 and r["modelo"] == "original", f"resumo: {r['rotulos']}")
        h = (await c.get("/api/health")).json()
        ok(h["aprender"] is True and h["wakeword"]["aprendido"] is False and h["wakeword"]["versao"], "health mostra o modelo")
        m = await c.get("/api/wakeword/kora.onnx")
        ok(m.status_code == 200 and m.content == aprender.MODELO_BASE.read_bytes(), "serve o kora.onnx original")

        d = (await c.delete("/api/aprender")).json()
        ok(d["apagados"] == 4 and (await c.get("/api/aprender")).json()["trechos"] == 0, "apagar tudo pela caixinha")
        ok(not list(Path(os.environ["KORA_DADOS_APRENDER"]).glob("uso/*/*.wav")), "nenhum áudio sobrou no disco")

        # nota com folga e sem "Kora" no texto (o caso do log): a Kora responde, guarda como dúvida,
        # e a resposta seguinte sem "Kora" mostra que a conversa continuou: vira acerto
        transcript["text"] = "Me lembra daqui a 10 segundos de lavar a louça."
        r = await c.post("/api/kora/voz", json={**body, "wake_score": 0.84, "wake_threshold": 0.7})
        ok('"nowake"' not in r.text, "nota alta: a Kora responde mesmo sem Kora no texto")
        await asyncio.sleep(0.3)
        ex = aprender.exemplos()
        ok(len(ex) == 1 and ex[0]["rotulo"] == "duvida", f"guardado como dúvida, não negativo ({ex and ex[0]['rotulo']})")
        transcript["text"] = "pode ser às oito"
        await c.post("/api/kora/voz", json={**body, "wake_check": False})
        await asyncio.sleep(0.3)
        ex = aprender.exemplos()
        ok(len(ex) == 1 and ex[0]["rotulo"] == "kora", f"a conversa continuou: virou acerto ({ex and ex[0]['rotulo']})")

    asyncio.run(run())


if __name__ == "__main__":
    if len(sys.argv) > 1:                       # processo filho, com a configuração do teste
        sys.path.insert(0, str(ROOT))
        {"unidade": unidade, "servidor": servidor}[sys.argv[1]]()
        sys.exit(1 if fail else 0)
    falhou = False
    for etapa in ("unidade", "servidor"):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and not k.startswith("KORA_")}
            env.update({"ELEVENLABS_API_KEY": "chave-falsa", "CARTESIA_API_KEY": "", "OPENROUTER_API_KEY": "",
                        "KORA_TTS_PROVIDER": "auto", "KORA_STT_PROVIDER": "auto", "HA_URL": "",
                        "KORA_APRENDER": "on", "KORA_APRENDER_DIAS": "30", "KORA_APRENDER_HORA": "3",
                        "KORA_DADOS_APRENDER": tmp, "KORA_DADOS": os.path.join(tmp, "ajustes")})   # não grava no .kora/ de verdade
            falhou |= subprocess.run([sys.executable, __file__, etapa], env=env, cwd=ROOT).returncode != 0
    print("FALHOU" if falhou else "todos passaram")
    sys.exit(1 if falhou else 0)
