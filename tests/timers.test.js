// Timers da caixinha. Rode com: node tests/timers.test.js
const path = require("path");
const { Timers, KEY, RING_MAX_MS, LATE_MS } = require(path.join(__dirname, "..", "static", "device", "timers.js"));

let fail = 0;
const check = (ok, name, extra = "") => { if (!ok) fail++; console.log(ok ? "ok  " : "FAIL", name, extra); };

class Mem { constructor() { this.d = {}; } getItem(k) { return this.d[k] ?? null; } setItem(k, v) { this.d[k] = String(v); } }

let t = 1_000_000;
const now = () => t;
const store = new Mem();
let T = new Timers({ storage: store, now });

T.add({ id: "a", nome: "arroz", fim: t + 60_000, dur: 60 });
T.add({ id: "b", nome: "ovo", fim: t + 30_000, dur: 30 });
check(T.running().map((i) => i.id).join() === "b,a", "vários timers ao mesmo tempo, em ordem de fim");
check(JSON.parse(store.getItem(KEY)).length === 2, "fica guardado no aparelho");

// recarregar a página: continua contando
T = new Timers({ storage: store, now });
check(T.running().length === 2, "sobrevive a recarregar a página");

t += 31_000;
let started = T.tick();
check(started.length === 1 && started[0].id === "b", "o do ovo começa a tocar na hora", JSON.stringify(started));
check(T.tick().length === 0, "não avisa duas vezes");
check(T.ringing().length === 1 && T.running().length === 1, "um tocando, outro contando");

// recarregou enquanto tocava: continua tocando
T = new Timers({ storage: store, now });
check(T.ringing().length === 1, "recarregar não cala o que está tocando");

const parados = T.stopRinging();
check(parados.length === 1 && T.ringing().length === 0 && T.running().length === 1, "para cala só o que está tocando");

check(T.cancel(["a"]) === 1 && T.items.length === 0, "cancelar pelo id");

// tocou tempo demais: desiste
T.add({ id: "c", fim: t + 1000 });
t += 2000 + RING_MAX_MS;
T.tick();
check(T.items.length === 0, "desiste depois de tocar 10 minutos");

// acabou com a página fechada há muito tempo: não toca, vira "perdido"
T.add({ id: "d", alarme: true, fim: t + 1000 });
t += LATE_MS + 5000;
T = new Timers({ storage: store, now });
check(T.items.length === 0 && T.missed.length === 1, "alarme perdido com a página fechada não toca do nada");

check(Timers.left({ fim: t + 3_725_000 }, t) === "1:02:05", "tempo que falta formatado");
check(Timers.label({ nome: "arroz" }) === "Timer do arroz" && Timers.label({ alarme: true, nome: "" }) === "Alarme", "rótulos");

store.setItem(KEY, "lixo{");
check(new Timers({ storage: store, now }).items.length === 0, "dado estragado não quebra");

console.log(fail ? `${fail} falha(s)` : "todos passaram");
process.exit(fail ? 1 : 0);
