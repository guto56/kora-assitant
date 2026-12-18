/* Timers e alarmes da caixinha. Ficam aqui, no aparelho, como na Alexa: contam e tocam sem
 * internet e continuam depois de recarregar a página (localStorage). A nuvem só manda a ordem:
 *   {"t":"acao","tipo":"timer","id":"…","nome":"arroz","alarme":false,"fim":<ms>,"dur":600}
 *   {"t":"acao","tipo":"cancelar_timer","ids":["…"]}
 * Alarme que repete leva "repetir":[0,1,2,3,4] (0 = segunda … 6 = domingo): ao parar de tocar,
 * em vez de sair da lista, ele se marca para o próximo desses dias, na mesma hora.
 * e recebe de volta, em cada pedido, a lista dos que estão correndo (para "quanto falta?").
 */
(function (root) {
  "use strict";

  const KEY = "kora.timers";
  const RING_MAX_MS = 10 * 60 * 1000;   // toca no máximo 10 minutos, depois desiste sozinho
  const LATE_MS = 10 * 60 * 1000;       // acabou com a página fechada há mais que isso: descarta

  class Timers {
    constructor({ storage, now, onChange } = {}) {
      this.storage = storage || (typeof localStorage !== "undefined" ? localStorage : null);
      this.now = now || (() => Date.now());
      this.onChange = onChange || (() => {});
      this.items = this._load();
      this.missed = [];                  // acabaram com a página fechada (há mais de 10 min)
      const t = this.now();
      this.items = this.items.filter((i) => {
        if (i.fim + LATE_MS < t) {
          this.missed.push({ ...i });
          if (i.repetir.length) { i.fim = Timers.proximo(i, t); return true; }   // repete: vai para a próxima
          return false;
        }
        return true;
      });
      if (this.missed.length) this._save();
    }

    _load() {
      try {
        const v = JSON.parse((this.storage && this.storage.getItem(KEY)) || "[]");
        return Array.isArray(v) ? v.filter((i) => i && i.id && Number.isFinite(+i.fim)).map((i) => ({
          id: String(i.id), nome: String(i.nome || ""), alarme: !!i.alarme, fim: +i.fim, dur: +i.dur || 0,
          repetir: Timers.dias(i.repetir),
        })) : [];
      } catch { return []; }
    }
    _save() {
      if (this.storage) this.storage.setItem(KEY, JSON.stringify(this.items));
      this.onChange();
    }

    add(acao) {
      const item = { id: String(acao.id || Math.random().toString(36).slice(2)), nome: String(acao.nome || ""),
                     alarme: !!acao.alarme, fim: +acao.fim, dur: +acao.dur || 0, repetir: Timers.dias(acao.repetir) };
      if (!Number.isFinite(item.fim)) return null;
      this.items = this.items.filter((i) => i.id !== item.id).concat(item).sort((a, b) => a.fim - b.fim);
      this._save();
      return item;
    }

    cancel(ids) {
      const set = new Set((ids || []).map(String));
      const before = this.items.length;
      this.items = this.items.filter((i) => !set.has(i.id));
      if (this.items.length !== before) this._save();
      return before - this.items.length;
    }

    /** Os que ainda estão contando (vão junto com cada pedido para a nuvem). */
    running() {
      const t = this.now();
      return this.items.filter((i) => i.fim > t);
    }

    /** Os que já acabaram e estão tocando. */
    ringing() {
      const t = this.now();
      return this.items.filter((i) => i.fim <= t);
    }

    /** "Kora, para" ou o botão: cala tudo o que está tocando (e tira da lista). */
    stopRinging() {
      const r = this.ringing();
      if (r.length) this._acabou(r);
      return r;
    }

    /* Os que tocaram: os que repetem vão para o próximo dia marcado, os outros saem da lista. */
    _acabou(lista) {
      const t = this.now();
      const ids = new Set(lista.map((i) => i.id));
      this.items = this.items.flatMap((i) => {
        if (!ids.has(i.id)) return [i];
        if (!i.repetir.length) return [];
        return [{ ...i, fim: Timers.proximo(i, t), _notified: false }];
      }).sort((a, b) => a.fim - b.fim);
      this._save();
    }

    /** Chamado a cada ~250 ms: desiste dos que tocaram tempo demais. Devolve os que começaram a tocar agora. */
    tick() {
      const t = this.now();
      const gaveUp = this.items.filter((i) => i.fim + RING_MAX_MS < t);
      if (gaveUp.length) this._acabou(gaveUp);
      const started = this.items.filter((i) => i.fim <= t && !i._notified);
      started.forEach((i) => { i._notified = true; });
      return started;
    }

    /** Dias da semana válidos (0 = segunda … 6 = domingo), sem repetir. */
    static dias(v) {
      return Array.isArray(v) ? [...new Set(v.map(Number).filter((d) => Number.isInteger(d) && d >= 0 && d <= 6))].sort() : [];
    }

    /** Próxima vez de um alarme que repete, depois de `depois` (ms), na mesma hora do relógio daqui. */
    static proximo(i, depois) {
      const d = new Date(i.fim);
      for (let n = 0; n < 4000; n++) {      // ~10 anos de folga para página esquecida fechada
        if (d.getTime() > depois && i.repetir.includes((d.getDay() + 6) % 7)) return d.getTime();
        d.setDate(d.getDate() + 1);
      }
      return depois + 24 * 3600 * 1000;
    }

    static label(i) {
      if (i.alarme) return i.nome ? `Alarme ${i.nome}` : "Alarme";
      return i.nome ? `Timer do ${i.nome}` : "Timer";
    }

    static left(i, now) {
      const s = Math.max(0, Math.round((i.fim - now) / 1000));
      const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
      const pad = (n) => String(n).padStart(2, "0");
      return h ? `${h}:${pad(m)}:${pad(ss)}` : `${m}:${pad(ss)}`;
    }
  }

  const api = { Timers, KEY, RING_MAX_MS, LATE_MS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.KoraTimers = api;
})(typeof window !== "undefined" ? window : globalThis);
