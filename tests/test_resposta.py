"""Tamanho da resposta e corte da primeira frase para a voz.

Rodar:  python tests/test_resposta.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
__import__("os").environ.setdefault("KORA_DADOS", __import__("tempfile").mkdtemp(prefix="kora-teste-"))  # não mexe nos seus ajustes

from kora import router  # noqa: E402
from kora.text import SentenceSplitter  # noqa: E402


def chunks(text: str, step: int = 3) -> list[str]:
    """Simula o LLM mandando o texto aos pedacinhos."""
    sp, out = SentenceSplitter(), []
    for i in range(0, len(text), step):
        out += sp.feed(text[i:i + step])
    return out + sp.flush()


def test_curta_por_padrao() -> None:
    for t in ["qual a capital da França", "quanto é 7 vezes 8", "vai chover amanhã", "quem ganhou o jogo",
              "por que o céu é azul", "acende a luz da sala"]:
        assert not router.wants_long(t), t


def test_longa_quando_pede() -> None:
    for t in ["me explica como funciona a fotossíntese", "explica melhor", "receita de bolo de cenoura",
              "como faço arroz", "passo a passo pra trocar o pneu", "me ensina a fazer café",
              "quais são os ingredientes do brigadeiro", "conta uma história", "fala mais sobre isso",
              "quero mais detalhes", "como funciona um motor turbo"]:
        assert router.wants_long(t), t


def test_prompt_muda_com_o_tamanho() -> None:
    curto = router.build_messages("oi", [], [])[0]["content"]
    longo = router.build_messages("explica", [], [], long=True)[0]["content"]
    assert router.STYLE_SHORT in curto and router.STYLE_LONG not in curto
    assert router.STYLE_LONG in longo


def test_primeiro_pedaco_sai_cedo() -> None:
    out = chunks("Paris é a capital da França e fica no norte do país.")
    assert out[0] == "Paris é a capital da França", out
    assert " ".join(out) == "Paris é a capital da França e fica no norte do país."
    out = chunks("A capital da França é Paris, uma cidade linda.")
    assert out[0] == "A capital da França é Paris,", out


def test_nao_corta_depois_de_palavra_solta() -> None:
    out = chunks("Hoje a previsão para a cidade de Cuiabá é de muito calor.")
    assert out[0].split()[-1].lower() not in {"a", "de", "para", "que", "e", "o"}, out


def test_frase_curta_inteira() -> None:
    assert chunks("Pronto.") == ["Pronto."]
    assert chunks("Sim, claro.") == ["Sim, claro."]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok  ", name)
    print("todos passaram")
