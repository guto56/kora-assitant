// Leitura da resposta da nuvem (NDJSON, uma linha por evento). Rode com: node tests/ndjson.test.js
const path = require("path");
const { LeitorNdjson } = require(path.join(__dirname, "..", "static", "device", "ndjson.js"));

let fail = 0;
const check = (ok, name, extra = "") => { if (!ok) fail++; console.log(ok ? "ok  " : "FAIL", name, extra); };

let L = new LeitorNdjson();
let ev = L.push('{"t":"heard","d":"oi"}\n{"t":"se');
check(ev.length === 1 && ev[0].t === "heard", "evento inteiro sai na hora", JSON.stringify(ev));
ev = L.push('nt","d":"Olá."}\n');
check(ev.length === 1 && ev[0].d === "Olá.", "evento cortado no meio do pedaço junta com o próximo", JSON.stringify(ev));

L = new LeitorNdjson();
ev = L.push('{"t":"sent","d":"a"}\n{quebrado\n\n   \n{"t":"done","reply":"a"}\n');
check(ev.map((e) => e.t).join() === "sent,done", "linha estragada é pulada, o resto continua", JSON.stringify(ev));
check(L.ruins === 1, "conta as linhas estragadas", String(L.ruins));

L = new LeitorNdjson();
ev = L.push('{"t":"sent","d":"a"}\n{"t":"done","reply":"a"}');
check(ev.length === 1, "a última linha sem \\n espera o fim");
ev = L.fim();
check(ev.length === 1 && ev[0].t === "done", "no fim da resposta, a última linha sem \\n não se perde", JSON.stringify(ev));
check(L.fim().length === 0, "fim duas vezes não repete");

L = new LeitorNdjson();
check(L.push('[1,2]\n"texto"\nnull\n42\n').length === 0, "só objetos viram eventos");

process.exit(fail ? 1 : 0);
