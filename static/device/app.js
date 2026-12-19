/* Interface do app da Kora: abas, saudação, estado do Mac, atividade e o campo de texto.
 * Só tela: o que a caixinha faz (microfone, wake, VAD, nuvem) fica no firmware.js, que expõe
 * window.KoraDevice e avisa cada conversa terminada com o evento "kora:turno". */
(function () {
  "use strict";
  const K = window.KoraDevice;
  const $ = (id) => document.getElementById(id);
  const esc = (t) => String(t).replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));

  /* ------------------------------------------------------------ abas (#inicio, #atividade, #computador, #ajustes) */
  const TELAS = ["inicio", "atividade", "computador", "ajustes"];
  function abrir() {
    const nome = TELAS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "inicio";
    document.querySelectorAll(".tela").forEach((el) => { el.hidden = el.dataset.tela !== nome; });
    document.querySelectorAll(".aba").forEach((a) => {
      if (a.dataset.aba === nome) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    document.title = nome === "inicio" ? "Kora" : `${{ atividade: "Atividade", computador: "Computador", ajustes: "Ajustes" }[nome]} · Kora`;
    if (nome === "atividade") desenhaAtividade();
    window.scrollTo(0, 0);
  }
  window.addEventListener("hashchange", abrir);
  abrir();

  /* ------------------------------------------------------------ saudação */
  function saudacao() {
    const d = new Date(), h = d.getHours();
    const s = h < 5 ? "Boa noite" : h < 12 ? "Bom dia" : h < 18 ? "Boa tarde" : "Boa noite";
    if ($("saudacao").textContent !== s) $("saudacao").textContent = s;
    const hoje = d.toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long" });
    const txt = hoje.charAt(0).toUpperCase() + hoje.slice(1);
    if ($("hoje").textContent !== txt) $("hoje").textContent = txt;
  }

  /* ------------------------------------------------------------ estado do Mac (Orla) e da conexão */
  // A única tabela de textos do estado do Mac: chip do Início, cartão do Início, aba Computador.
  const TEXTOS_PC = {
    nenhum:  { chip: "Mac não vinculado", titulo: "Nenhum Mac vinculado", texto: "Vincule o Orla para a Kora pedir coisas no Mac." },
    fechado: { chip: "Orla fechado", titulo: "Orla fechado no Mac", texto: "Abra o Orla no Mac para conectar." },
    aberto:  { chip: "Orla aberto", titulo: "Orla aberto no Mac", texto: "Diga “Kora, conecta no meu computador”." },
    sessao:  { chip: "Conectada ao Mac", titulo: "Conectada ao Mac", texto: "Diga “Kora, ativa o modo livre” para pedir coisas no Mac." },
    livre:   { chip: "Modo livre", titulo: "Modo livre ligado", texto: "O que você falar, o Orla faz. Diga “para” para sair." },
    erro:    { chip: "", titulo: "Sem resposta do servidor", texto: "Tentando de novo…" },
  };
  const CLASSE_PC = { livre: "livre", sessao: "sessao", aberto: "on" };
  function estadoPc() {
    const h = K.S.health;
    const pc = (h && h.computador) || K.S.computador;
    let id;
    if (!pc) id = "erro";
    else if (!pc.pareados) id = "nenhum";
    else if (!pc.online) id = "fechado";
    else if (pc.sessao && h && h.computador && h.computador.livre) id = "livre";
    else if (pc.sessao) id = "sessao";
    else id = "aberto";
    return { id, ...TEXTOS_PC[id] };
  }

  // aba Computador (o firmware chama ao atualizar a lista de Macs; aqui também, a cada segundo)
  function desenhaPc() {
    const pc = estadoPc();
    const card = $("pc");
    if (card.dataset.estado === pc.id) return;
    card.dataset.estado = pc.id;
    $("pcInfo").textContent = pc.titulo;
    $("pcSub").textContent = pc.texto;
  }

  let chipsHtml = "";
  function desenhaEstado() {
    const pc = estadoPc();
    const chips = [];
    if (!K.S.server) chips.push('<span class="chip aviso"><i></i>Sem conexão</span>');
    if (pc.chip) {
      chips.push(`<a class="chip ${CLASSE_PC[pc.id] === "on" ? "ok" : CLASSE_PC[pc.id] || ""}" href="#computador" aria-label="Computador: ${esc(pc.chip)}"><i></i>${esc(pc.chip)}</a>`);
    }
    const html = chips.join("");
    if (html !== chipsHtml) { $("chips").innerHTML = html; chipsHtml = html; }

    const mini = $("pcMini");
    if (mini.dataset.estado !== pc.id) {
      mini.dataset.estado = pc.id;
      $("pcMiniTitulo").textContent = pc.id === "livre" || pc.id === "sessao" ? pc.titulo : "Computador";
      $("pcMiniTexto").textContent = pc.id === "livre" || pc.id === "sessao" ? pc.texto : pc.titulo;
      $("abaPcPonto").className = "aba-ponto " + (CLASSE_PC[pc.id] || "");
    }
    desenhaPc();
  }
  window.KoraUI = { estadoPc, desenhaPc };

  /* ------------------------------------------------------------ atividade (fica só neste navegador) */
  const CHAVE = "kora.atividade";
  const lerAtividade = () => { try { return JSON.parse(localStorage.getItem(CHAVE) || "[]"); } catch { return []; } };
  window.addEventListener("kora:turno", (e) => {
    const { voce, kora } = e.detail || {};
    if (!kora) return;
    const itens = [...lerAtividade(), { v: String(voce || ""), k: String(kora), t: Date.now() }].slice(-100);
    try { localStorage.setItem(CHAVE, JSON.stringify(itens)); } catch { /* cheio: tudo bem */ }
    if (!$("v-atividade").hidden) desenhaAtividade();
    desenhaRecentes();
  });

  function desenhaRecentes() {
    const itens = lerAtividade().slice(-3).reverse();
    $("recentesCartao").hidden = !itens.length;
    $("recentes").innerHTML = itens.map((i) => {
      const hora = new Date(i.t).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
      const sistema = /^\(.*\)$/.test(i.v.trim());
      const voce = sistema ? i.v.trim().slice(1, -1).replace(/^./, (c) => c.toUpperCase()) : i.v;
      return `<li><span class="rec-voce">${esc(voce)}</span><span class="rec-kora">${esc(i.k)}</span><time>${hora}</time></li>`;
    }).join("");
  }

  function dia(t) {
    const d = new Date(t), hoje = new Date();
    const ontem = new Date(); ontem.setDate(hoje.getDate() - 1);
    if (d.toDateString() === hoje.toDateString()) return "Hoje";
    if (d.toDateString() === ontem.toDateString()) return "Ontem";
    return d.toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long" });
  }
  function desenhaAtividade() {
    const itens = lerAtividade().slice().reverse();
    let ultimo = "";
    $("atividade").innerHTML = itens.map((i) => {
      const d = dia(i.t);
      const cab = d !== ultimo ? `<li class="dia" role="presentation">${esc(d)}</li>` : "";
      ultimo = d;
      const sistema = /^\(.*\)$/.test(i.v.trim());
      const voce = sistema ? i.v.trim().slice(1, -1).replace(/^./, (c) => c.toUpperCase()) : i.v;
      const hora = new Date(i.t).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
      return `${cab}<li class="item"><time datetime="${new Date(i.t).toISOString()}">${hora}</time>` +
        `<p class="item-voce${sistema ? " sistema" : ""}">${esc(voce)}</p><p class="item-kora">${esc(i.k)}</p></li>`;
    }).join("");
    $("atividadeVazia").hidden = itens.length > 0;
    $("atividadeLimpar").hidden = itens.length === 0;
  }
  $("atividadeLimpar").onclick = (e) => {
    const b = e.currentTarget;
    if (b.dataset.armed !== "1") {
      b.dataset.armed = "1"; const l = b.textContent; b.textContent = b.dataset.confirm;
      setTimeout(() => { b.dataset.armed = ""; b.textContent = l; }, 4000);
      return;
    }
    b.dataset.armed = ""; b.textContent = "Apagar";
    localStorage.removeItem(CHAVE);
    desenhaAtividade();
    desenhaRecentes();
  };

  /* ------------------------------------------------------------ escrever um pedido */
  $("textoForm").onsubmit = (e) => {
    e.preventDefault();
    const input = $("textoCmd");
    const texto = input.value.trim();
    if (!texto) return;
    if (!K.S.on || !K.S.speaker) {
      input.placeholder = "A Kora ainda está ligando…";
      setTimeout(() => { input.placeholder = "Escreva um pedido…"; }, 2500);
      K.powerOn();
      return;
    }
    input.value = "";
    // no modo conversa/livre o texto vai pelo mesmo caminho da fala (conversa: true; com o modo livre,
    // o servidor manda para o Orla), como o firmware faz com a fala sem "Kora"
    const conversa = K.S.liveUntil > Date.now();
    K.send({ text: texto, conversa }, "/api/kora", texto, performance.now());
  };

  saudacao();
  desenhaEstado();
  desenhaRecentes();
  setInterval(desenhaEstado, 1000);
  setInterval(saudacao, 60000);
})();
