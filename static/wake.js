/* Kora wake word: two-stage detector over the browser's speech transcript.

   Same idea as Siri and Alexa, adapted to what a web page can do for free:
   - Stage 1 scores each opening word by how it SOUNDS (pt-BR phonetic key +
     edit distance), not by a fixed list, so "Cora", "Quora", "Korra" all match.
   - Stage 2 only wakes if the score clears the threshold of the chosen
     sensitivity AND the wake word opens the phrase (fillers like "ei", "ok"
     allowed before it). Common words that sound close ("cara", "hora",
     "agora", "cola") score low, so "cara, que calor" does not wake Kora.
   - "Second chance" (Siri): a near miss does not wake, but for a few seconds
     the next attempt is accepted with a lower threshold.

   Pure functions, no DOM: also loaded by Node for tests. */
(function (root) {
  "use strict";

  const TARGET = "kora";

  const norm = (t) => String(t || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .replace(/[^\w\s%]/g, " ").replace(/\s+/g, " ").trim();

  // How the speech engine tends to write "Kora" when it mishears it.
  const KNOWN_MISHEARINGS = new Set(["gora", "kola", "karol", "coura", "koura", "korá", "kore", "core", "korah", "cora"]);
  // Everyday Portuguese words close to "Kora": never wake on these at normal sensitivity.
  const COMMON_WORDS = new Set(["cara", "hora", "horas", "ora", "agora", "cola", "nora", "coro", "cura", "cor", "corda",
    "gorda", "bora", "fora", "mora", "dora", "aurora", "coral", "corpo", "conta"]);
  // Words people say before the wake word ("Ei Kora", "Ok Kora").
  const FILLERS = new Set(["ei", "ey", "hey", "oi", "ok", "okay", "e", "ah", "o", "alo", "ola", "psiu", "opa"]);

  const SENSITIVITY = {
    //          wakes at   near miss (second chance) from
    baixa: { wake: 0.95, near: 0.80 },
    media: { wake: 0.80, near: 0.60 },
    alta:  { wake: 0.65, near: 0.40 },
  };

  /* pt-BR phonetic key: letters that sound alike become the same symbol. */
  function phonetic(word) {
    let s = norm(word).replace(/[^a-z]/g, "");
    s = s.replace(/^h/, "")              // "hora" -> "ora"
      .replace(/qu(?=[aeiou])/g, "k")    // "quora" -> "kora"
      .replace(/q/g, "k")
      .replace(/c(?=[aou])/g, "k")       // "cora" -> "kora"
      .replace(/ch/g, "x")
      .replace(/rr/g, "r")               // "korra" -> "kora"
      .replace(/([a-z])\1+/g, "$1")      // double letters
      .replace(/h$/, "")                 // "korah" -> "kora"
      .replace(/ou/g, "o");              // "koura" -> "kora"
    return s;
  }

  function editDistance(a, b) {
    const d = Array.from({ length: a.length + 1 }, (_, i) => [i]);
    for (let j = 1; j <= b.length; j++) d[0][j] = j;
    for (let i = 1; i <= a.length; i++) {
      for (let j = 1; j <= b.length; j++) {
        d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      }
    }
    return d[a.length][b.length];
  }

  /* 0..1: how much this single word sounds like "Kora". */
  function wordScore(word) {
    const n = norm(word);
    if (!n) return 0;
    if (COMMON_WORDS.has(n)) return 0.35;   // below every threshold: never wakes
    const p = phonetic(n);
    if (p === TARGET) return 1;
    if (KNOWN_MISHEARINGS.has(n)) return 0.85;
    const dist = editDistance(p, TARGET);
    if (dist === 1 && p.length >= 3) return 0.7;
    if (dist === 2 && p.length >= 4) return 0.4;
    return 0;
  }

  /* Looks for the wake word at the start of a transcript.
     opts: { sensitivity: "baixa"|"media"|"alta", secondChance: bool, confidence: 0..1 }
     Returns { wake, near, score, word, cmd }:
       wake  -> wake Kora; cmd is what came after the wake word ("" if nothing yet)
       near  -> a near miss: open the second-chance window */
  function detect(text, opts = {}) {
    const level = SENSITIVITY[opts.sensitivity] || SENSITIVITY.media;
    const words = String(text || "").trim().split(/\s+/).filter(Boolean);
    let best = { score: 0, index: -1 };
    for (let i = 0; i < Math.min(words.length, 3); i++) {
      const s = wordScore(words[i]);
      if (s > best.score) best = { score: s, index: i };
      if (!FILLERS.has(norm(words[i]))) break;   // only fillers may come before the wake word
    }
    let score = best.score;
    // A final result the engine itself doubts counts a bit less.
    if (typeof opts.confidence === "number" && opts.confidence > 0 && opts.confidence < 0.4) score -= 0.1;
    const threshold = opts.secondChance ? level.near : level.wake;
    const wake = best.index >= 0 && score >= threshold;
    const near = !wake && best.index >= 0 && score >= level.near;
    const cmd = wake ? words.slice(best.index + 1).join(" ").replace(/^[\s,.:;!?-]+/, "").trim() : "";
    return { wake, near, score: Math.round(score * 100) / 100, word: best.index >= 0 ? words[best.index] : "", cmd };
  }

  /* True when a text names Kora: used to ignore her own voice saying "Kora". */
  function mentionsWake(text) {
    return String(text || "").split(/\s+/).some((w) => wordScore(w) >= 0.85);
  }

  const api = { detect, wordScore, phonetic, mentionsWake, norm, SENSITIVITY };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.KoraWake = api;
})(typeof window !== "undefined" ? window : globalThis);
