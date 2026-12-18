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

// alarme que repete (0 = segunda … 6 = domingo): ao parar, vai para o próximo dia marcado
{
  const st = new Mem();
  // sexta, 18/12/2026, 07:00 no horário daqui da máquina
  const sexta7 = new Date(2026, 11, 18, 7, 0, 0).getTime();
  let tt = sexta7 - 60_000;
  const R = new Timers({ storage: st, now: () => tt });
  R.add({ id: "u", alarme: true, nome: "dias úteis", fim: sexta7, repetir: [0, 1, 2, 3, 4, 4, 9, "x"] });
  check(R.items[0].repetir.join() === "0,1,2,3,4", "dias da repetição limpos", R.items[0].repetir.join());
  tt = sexta7 + 5000;
  check(R.tick().length === 1 && R.ringing().length === 1, "alarme dos dias úteis toca na sexta");
  R.stopRinging();
  const prox = new Date(R.items[0].fim);
  check(R.items.length === 1 && prox.getDay() === 1 && prox.getDate() === 21 && prox.getHours() === 7 && prox.getMinutes() === 0,
        "parou: vai para segunda às 7, sem sair da lista", prox.toString());
  check(R.tick().length === 0 && R.ringing().length === 0, "não toca de novo na hora");
  // tocou sem ninguém parar: desiste e também passa para o próximo dia
  tt = R.items[0].fim + RING_MAX_MS + 1000;
  R.tick();
  check(new Date(R.items[0].fim).getDate() === 22, "desistiu de tocar: vai para terça", new Date(R.items[0].fim).toString());
  // página fechada por dias: não toca do nada, mas continua marcado
  tt = new Date(2026, 11, 26, 12, 0, 0).getTime();   // sábado
  const R2 = new Timers({ storage: st, now: () => tt });
  const p2 = new Date(R2.items[0].fim);
  check(R2.items.length === 1 && R2.missed.length === 1 && p2.getDay() === 1 && p2.getDate() === 28,
        "página fechada por dias: continua marcado para a próxima segunda", p2.toString());
  // fim de semana
  R2.add({ id: "f", alarme: true, nome: "fim de semana", fim: new Date(2026, 11, 27, 9, 0).getTime(), repetir: [5, 6] });
  tt = new Date(2026, 11, 27, 9, 0, 10).getTime();
  R2.tick(); R2.stopRinging();
  check(new Date(R2.items.find((i) => i.id === "f").fim).getDate() === 2, "domingo -> sábado seguinte (2/1)");
  check(R2.cancel(["u", "f"]) === 2 && R2.items.length === 0, "cancelar tira o alarme que repete");
}

console.log(fail ? `${fail} falha(s)` : "todos passaram");
process.exit(fail ? 1 : 0);
