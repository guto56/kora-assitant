"""AES-128 em Python puro: ECB (ar Gree antigo) e GCM (ar Gree com firmware novo).

Os pacotes do ar-condicionado têm poucas centenas de bytes, então Python puro é rápido o
bastante e a Kora não precisa de biblioteca nativa nenhuma (funciona em qualquer Python).
Conferido com os vetores do FIPS-197 e da especificação do GCM (tests/test_ar.py).
"""
from __future__ import annotations


def _xtime(a: int) -> int:
    a <<= 1
    return (a ^ 0x1B) & 0xFF if a & 0x100 else a


def _mul(a: int, b: int) -> int:
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _tabela_sbox() -> tuple[list[int], list[int]]:
    """Gera a S-box (inverso no GF(2^8) + transformação afim) em vez de copiar 256 números."""
    sbox, inv = [0] * 256, [0] * 256
    for x in range(256):
        y = 0 if x == 0 else next(c for c in range(1, 256) if _mul(x, c) == 1)
        s = y
        for k in range(1, 5):
            s ^= ((y << k) | (y >> (8 - k))) & 0xFF
        s ^= 0x63
        sbox[x] = s
        inv[s] = x
    return sbox, inv


SBOX, INV_SBOX = _tabela_sbox()


def _expandir(chave: bytes) -> list[list[int]]:
    if len(chave) != 16:
        raise ValueError("a chave AES-128 tem 16 bytes")
    w = [list(chave[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _xtime(rcon)
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    return [sum(w[r * 4:r * 4 + 4], []) for r in range(11)]


def _shift(s: list[int], inverso: bool = False) -> list[int]:
    # estado em colunas: byte i = linha i % 4, coluna i // 4
    out = [0] * 16
    for c in range(4):
        for r in range(4):
            if inverso:
                out[r + 4 * ((c + r) % 4)] = s[r + 4 * c]
            else:
                out[r + 4 * c] = s[r + 4 * ((c + r) % 4)]
    return out


def _mix(s: list[int], inverso: bool = False) -> list[int]:
    m = (14, 11, 13, 9) if inverso else (2, 3, 1, 1)
    out = [0] * 16
    for c in range(4):
        col = s[4 * c:4 * c + 4]
        for r in range(4):
            out[4 * c + r] = (_mul(col[0], m[(0 - r) % 4]) ^ _mul(col[1], m[(1 - r) % 4]) ^
                              _mul(col[2], m[(2 - r) % 4]) ^ _mul(col[3], m[(3 - r) % 4]))
    return out


class AES128:
    def __init__(self, chave: bytes) -> None:
        self._k = _expandir(bytes(chave))

    def cifra_bloco(self, bloco: bytes) -> bytes:
        s = [a ^ b for a, b in zip(bloco, self._k[0])]
        for rodada in range(1, 11):
            s = _shift([SBOX[b] for b in s])
            if rodada != 10:
                s = _mix(s)
            s = [a ^ b for a, b in zip(s, self._k[rodada])]
        return bytes(s)

    def decifra_bloco(self, bloco: bytes) -> bytes:
        s = [a ^ b for a, b in zip(bloco, self._k[10])]
        for rodada in range(9, -1, -1):
            s = [INV_SBOX[b] for b in _shift(s, inverso=True)]
            s = [a ^ b for a, b in zip(s, self._k[rodada])]
            if rodada:
                s = _mix(s, inverso=True)
        return bytes(s)


# ---------------------------------------------------------------- ECB (com PKCS#7)
def ecb_cifrar(chave: bytes, dados: bytes) -> bytes:
    n = 16 - len(dados) % 16
    dados = dados + bytes([n]) * n
    a = AES128(chave)
    return b"".join(a.cifra_bloco(dados[i:i + 16]) for i in range(0, len(dados), 16))


def ecb_decifrar(chave: bytes, dados: bytes) -> bytes:
    """Devolve o texto sem tirar o preenchimento (alguns aparelhos preenchem errado)."""
    if len(dados) % 16:
        raise ValueError("tamanho inválido")
    a = AES128(chave)
    return b"".join(a.decifra_bloco(dados[i:i + 16]) for i in range(0, len(dados), 16))


# ---------------------------------------------------------------- GCM
_R = 0xE1 << 120


def _gmul(x: int, y: int) -> int:
    z, v = 0, x
    for i in range(127, -1, -1):
        if (y >> i) & 1:
            z ^= v
        v = (v >> 1) ^ _R if v & 1 else v >> 1
    return z


def _ghash(h: int, aad: bytes, cifrado: bytes) -> int:
    y = 0
    for parte in (aad, cifrado):
        for i in range(0, len(parte), 16):
            bloco = parte[i:i + 16].ljust(16, b"\0")
            y = _gmul(y ^ int.from_bytes(bloco, "big"), h)
    tamanhos = ((len(aad) * 8) << 64) | (len(cifrado) * 8)
    return _gmul(y ^ tamanhos, h)


def _ctr(a: AES128, j0: bytes, dados: bytes) -> bytes:
    base, contador = j0[:12], int.from_bytes(j0[12:], "big")
    out = bytearray()
    for i in range(0, len(dados), 16):
        contador = (contador + 1) & 0xFFFFFFFF
        fluxo = a.cifra_bloco(base + contador.to_bytes(4, "big"))
        out += bytes(x ^ y for x, y in zip(dados[i:i + 16], fluxo))
    return bytes(out)


def _j0(nonce: bytes) -> bytes:
    if len(nonce) != 12:
        raise ValueError("este GCM usa nonce de 12 bytes")
    return nonce + b"\0\0\0\1"


def gcm_cifrar(chave: bytes, nonce: bytes, dados: bytes, aad: bytes = b"") -> tuple[bytes, bytes]:
    """(cifrado, tag de 16 bytes)"""
    a = AES128(chave)
    h = int.from_bytes(a.cifra_bloco(bytes(16)), "big")
    j0 = _j0(nonce)
    cifrado = _ctr(a, j0, dados)
    s = _ghash(h, aad, cifrado)
    tag = bytes(x ^ y for x, y in zip(a.cifra_bloco(j0), s.to_bytes(16, "big")))
    return cifrado, tag


def gcm_decifrar(chave: bytes, nonce: bytes, cifrado: bytes, tag: bytes, aad: bytes = b"") -> bytes:
    a = AES128(chave)
    h = int.from_bytes(a.cifra_bloco(bytes(16)), "big")
    j0 = _j0(nonce)
    s = _ghash(h, aad, cifrado)
    esperado = bytes(x ^ y for x, y in zip(a.cifra_bloco(j0), s.to_bytes(16, "big")))
    diff = 0
    for x, y in zip(esperado, tag):
        diff |= x ^ y
    if diff or len(tag) != 16:
        raise ValueError("tag GCM não confere")
    return _ctr(a, j0, cifrado)
