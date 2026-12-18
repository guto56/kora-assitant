/* Leitura da resposta da nuvem: NDJSON, um evento JSON por linha, chegando em pedaços.
 * Uma linha estragada é pulada (e contada) em vez de derrubar a resposta inteira, e a última
 * linha sem "\n" no fim não se perde.
 */
(function (root) {
  "use strict";

  class LeitorNdjson {
    constructor() { this.buf = ""; this.ruins = 0; }

    /** Junta um pedaço de texto e devolve os eventos das linhas que ficaram completas. */
    push(texto) {
      this.buf += texto;
      const out = [];
      let nl;
      while ((nl = this.buf.indexOf("\n")) >= 0) {
        this._linha(this.buf.slice(0, nl), out);
        this.buf = this.buf.slice(nl + 1);
      }
      return out;
    }

    /** A resposta acabou: o que sobrou sem "\n" também conta. */
    fim() {
      const out = [];
      this._linha(this.buf, out);
      this.buf = "";
      return out;
    }

    _linha(linha, out) {
      if (!linha.trim()) return;
      let ev;
      try { ev = JSON.parse(linha); } catch { this.ruins++; return; }
      if (ev && typeof ev === "object" && !Array.isArray(ev)) out.push(ev);
      else this.ruins++;
    }
  }

  const api = { LeitorNdjson };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.KoraNdjson = api;
})(typeof window !== "undefined" ? window : globalThis);
