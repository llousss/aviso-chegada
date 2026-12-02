'use strict';
// Página "Posição do veículo": placa + horário (+ cliente) → veredito (esteve no cliente? de que horas a que horas?),
// conferência das fontes (GPS × cerca do rastreador × V2), linha do tempo, planta da cerca com o cartão da posição
// selecionada, gráfico de distância e paradas. Um cursor só, compartilhado por linha do tempo, planta, gráfico e paradas.
// O endereço guarda a consulta para compartilhar:
//   modo instante: ?placa=&quando=&cliente=
//   modo visita:   ?placa=&inicio=&fim=&cliente=&visita=  (fim vazio = visita em aberto; da chegada −30 min à saída +30 min)
(function () {
  const $ = (id) => document.getElementById(id);
  const { ms, iso, HORA, MIN, metros, hhmm, ddmm, duracao, maisPerto } = Trajeto;
  const SVG = 'http://www.w3.org/2000/svg';
  const PLACA = /^[A-Z0-9]{6,8}$/;
  const SEMANA = ['domingo', 'segunda', 'terça', 'quarta', 'quinta', 'sexta', 'sábado'];
  // período em volta do horário pedido (modo instante) ou folga em volta da visita (modo visita)
  const JANELAS = { '2 h': 2 * HORA, '6 h': 6 * HORA, '12 h': 12 * HORA, '24 h': 24 * HORA };
  const JANELAS_VISITA = { Visita: 30 * MIN, '± 2 h': 2 * HORA, '± 6 h': 6 * HORA };
  const AO_VIVO_MIN = 30;      // última posição até 30 min antes de agora: "ainda lá" / "está" valem
  const SEM_SINAL_MIN = 15;    // sem posição nova há mais que isso (janela até agora): selo de atenção
  const LIMITE_DIF_MIN = 15;   // diferença entre fontes (GPS × cerca × V2) acima disso fica destacada
  const DIAS_V2 = 7;           // o controle da V2 guarda 7 dias (DIAS_HISTORICO do app)
  const RECARREGAR_MS = 2 * MIN;  // o rastreador manda posição a cada ~2 min
  const SITUACAO_V2 = { no_cliente: 'no cliente, contando', aberta: 'em aberto, aguardando a saída', saida_email: 'saída com cobrança (e-mail enviado)',
    saida_curta: 'saída sem cobrança', substituida: 'registro substituído', sem_visita: 'a V2 concluiu que não esteve no cliente',
    motorista_sim: 'sem cobrança (motorista chamado)' };
  const ORIGEM_SAIDA = { DOC: 'pelo CT-e/OST', VIEW: 'pelo painel (view)', GPS: 'pelo rastreador (GPS)', DUPLICADA: 'pelo outro registro da mesma visita',
    SEM_SINAL: 'pelo rastreador, antes de uma falha de sinal' };
  const NOME_EMAIL = { chegada: 'chegada', '1h': '1 h', '2h': '2 h', '3h': '3 h', saida: 'saída', chamado: 'motorista chamado' };
  const ESTADOS = { andando: 'andando', parado: 'parado fora do cliente', dentro: 'dentro do cliente', sem_sinal: 'sem sinal' };
  const diasCache = new Map();    // dia -> { em, visitas } (V2)
  const cobrancasCache = new Map();  // id da visita -> cobrança local (ou null)
  const relogio = { banco: NaN, local: 0 };  // hora do banco (sem fuso) e quando foi lida, para saber "agora"
  let zoom = 'cliente';
  let clienteEscolhido = false;  // o usuário mexeu no campo do cliente: não troca mais sozinho
  let clientesVistos = new Map();  // código -> nome (visitados pela placa no dia)
  let clientesAchados = [];        // última busca por nome no cadastro do ERP
  let st = null;  // consulta atual: { modo, placa, cliente, quando, aoVivo, visita, janelaNome, janela, dados, cursor, v2, ... }
  // mapa de ruas: Leaflet do cdnjs com versão fixa e SRI (a CSP da página libera só o cdnjs e os tiles do OSM)
  const LEAFLET = {
    js: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.js',
    jsSri: 'sha384-cxOPjt7s7Iz04uaHJceBmS+qpjv2JkIHNVcuOrM+YHwZOmJGBXI00mdUXEq65HTH',
    css: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.css',
    cssSri: 'sha384-sHL9NAb7lN7rfvG5lfHpm643Xkcjzp4jFvuavGOndn6pjVqS6ny56CAt3nsEVT4H',
  };
  const MAPA_ESPERA_MS = 10000;   // sem resposta do cdnjs ou dos tiles nesse tempo: planta
  let leaflet = null;             // promessa do carregamento do Leaflet
  const mapa = { obj: null, camadas: null, cercas: null, cursor: null, dados: null, falhou: false };
  let vista = 'mapa';             // 'mapa' (ruas) | 'planta'
  try { if (localStorage.getItem('posicao.vista') === 'planta') vista = 'planta'; } catch (e) { /* sem armazenamento: mapa */ }
  let grafico = null;  // SVG do gráfico de distância (tem .posicionar)
  let linha = null;    // SVG da linha do tempo (tem .posicionar)

  function el(tag, attrs, ...filhos) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : v);
    }
    for (const f of filhos.flat()) {
      if (f === null || f === undefined || f === false) continue;
      n.append(f instanceof Node ? f : document.createTextNode(String(f)));
    }
    return n;
  }
  function s(tag, attrs, ...filhos) {
    const n = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'text') n.textContent = v; else n.setAttribute(k, v);
    }
    for (const f of filhos.flat()) if (f) n.append(f);
    return n;
  }
  const codPlaca = (t) => (t || '').replace(/[\s-]/g, '').toUpperCase();
  const agoraMs = () => relogio.banco + (Date.now() - relogio.local);
  function acertarRelogio(texto) {
    const t = ms(texto);
    if (!Number.isNaN(t)) { relogio.banco = t; relogio.local = Date.now(); }
  }
  const dur = (min) => duracao(Math.max(0, Math.round(min)));  // "2h37" / "28 min"
  const minEntre = (a, b) => Math.round((b - a) / MIN);
  // horário curto; com a data quando não é o dia de referência
  const hora = (t, ref) => (ref !== undefined && ddmm(t) === ddmm(ref) ? hhmm(t) : `${ddmm(t)} ${hhmm(t)}`);
  const dia = (t) => iso(t).slice(0, 10);
  function diaMais(texto, n) { const [a, m, d] = texto.split('-').map(Number); return dia(Date.UTC(a, m - 1, d + n)); }
  const sinal = (min) => `${min > 0 ? '+' : min < 0 ? '−' : ''}${dur(Math.abs(min))}`;
  // nome do cliente sem a forma jurídica (LTDA, S/A...), para caber na frase
  function nomeCurto(nome) {
    const n = (nome || '').replace(/\s+(LTDA\.?|S\/A|S\.A\.?|SA|EIRELI|ME|EPP)\.?$/i, '').replace(/\s+-\s*$/, '').trim();
    return n.length > 42 ? `${n.slice(0, 40).trim()}…` : n;
  }
  function movimento(p) {
    const m = [p.vel ? `andando a ${p.vel} km/h` : 'parado'];
    if (p.ign !== null) m.push(`ignição ${p.ign ? 'ligada' : 'desligada'}`);
    return m.join(', ');
  }
  // onde estava em relação ao cliente, sem jargão
  function ondeTexto(d, p) {
    if (d.modo !== 'distancia' || p.dist === null) return p.ref ? `em ${p.ref}` : (p.lat === null ? 'sem coordenada' : 'sem cliente de referência');
    const a = d.alvos[p.alvo];
    if (p.dentro) return a.tipo === 'cerca' && d.alvos.length > 1 ? `dentro do cliente (cerca ${a.nome})` : 'dentro do cliente';
    if (a.forma === 'poligono') return `a ${metros(p.dist)} da cerca do cliente`;
    return a.tipo === 'cerca' ? `a ${metros(p.dist)} do centro da cerca do cliente` : `a ${metros(p.dist)} do endereço do cadastro`;
  }
  const fimVisivel = (d) => { const a = ms(d.agora), i = ms(d.inicio); return a > i + 10 * MIN ? Math.min(ms(d.fim), a) : ms(d.fim); };

  // ---------- V2: visitas do dia (sugestões de cliente e conferência) ----------
  async function visitasDoDia(texto) {
    const guardado = diasCache.get(texto);
    const hoje = !texto || texto === dia(agoraMs());
    if (guardado && (!hoje || Date.now() - guardado.em < 60000)) return guardado.visitas;
    let visitas = [];
    try {
      const r = await fetch(`/api/dia?data=${encodeURIComponent(texto)}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (r.status === 401) { window.location.href = '/login'; return []; }
      if (r.ok) {
        const j = await r.json();
        visitas = j.visitas || [];
        if (!texto) acertarRelogio(j.agora);
      }
    } catch (e) { /* sem V2: a consulta de posições continua funcionando */ }
    diasCache.set(texto, { em: Date.now(), visitas });
    return visitas;
  }

  // ---------- campo do cliente: visitados no dia primeiro, depois a busca por nome no cadastro do ERP ----------
  // o campo guarda "NOME (código)"; o código também pode ser digitado direto. Vazio = sem cliente.
  const rotuloCliente = (cod, nome) => (nome ? `${nome.trim()} (${cod})` : String(cod));
  function codigoCliente() {
    const v = $('p-cliente').value.trim();
    if (!v) return '';
    const m = /\((\d{1,9})\)\s*$/.exec(v) || /^(\d{1,9})$/.exec(v);
    return m ? m[1] : null;  // null = texto que não é cliente da lista
  }
  function definirCliente(cod, nome) {
    $('p-cliente').value = cod ? rotuloCliente(cod, nome) : '';
  }
  // opções da lista: visitados pela placa no dia (no topo) + o resultado da última busca por nome
  function preencherClientes() {
    const vistos = [...clientesVistos].map(([c, nome]) => el('option', { value: rotuloCliente(c, nome), label: 'visitado pela placa neste dia' }));
    const achados = clientesAchados.filter((c) => !clientesVistos.has(c.codpag))
      .map((c) => el('option', { value: rotuloCliente(c.codpag, c.nome), label: [c.cidade, c.ctes_90d ? `${c.ctes_90d} CT-e em 90 dias` : null].filter(Boolean).join(' · ') }));
    $('p-clientes').replaceChildren(...vistos, ...achados);
  }

  async function atualizarClientes() {
    const diaTxt = ($('p-quando').value || '').slice(0, 10);
    const cod = codPlaca($('p-placa').value);
    clientesVistos = new Map();
    if (diaTxt && PLACA.test(cod)) {
      for (const v of await visitasDoDia(diaTxt)) if (codPlaca(v.placa) === cod && v.codcli && !clientesVistos.has(v.codcli)) clientesVistos.set(v.codcli, v.cliente);
    }
    preencherClientes();
    // quem não escolheu o cliente: sugere o primeiro visitado no dia
    if (!clienteEscolhido) definirCliente(...(clientesVistos.size ? [...clientesVistos][0] : ['']));
    $('p-cliente-dica').textContent = clientesVistos.size
      ? `${clientesVistos.size === 1 ? 'Cliente visitado' : `${clientesVistos.size} clientes visitados`} pela placa neste dia; digite o nome para buscar outro.`
      : 'Digite o nome ou o código para buscar no cadastro (nenhuma visita desta placa no dia nos 7 que a V2 guarda).';
  }

  // busca por nome no cadastro de clientes do ERP (mesma rota da tela Clientes), com espera entre as teclas
  let buscaClienteTimer = null, buscaClienteSeq = 0;
  function buscarClientes() {
    clearTimeout(buscaClienteTimer);
    const texto = $('p-cliente').value.trim();
    if (texto.length < 2 || codigoCliente()) return;
    buscaClienteTimer = setTimeout(async () => {
      const seq = ++buscaClienteSeq;
      try {
        const r = await fetch(`/api/erp/clientes?q=${encodeURIComponent(texto.slice(0, 60))}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
        if (r.status === 401) { window.location.href = '/login'; return; }
        const j = r.ok ? await r.json() : null;
        if (seq !== buscaClienteSeq || !j) return;
        clientesAchados = (j.clientes || []).slice(0, 30);
        preencherClientes();
      } catch (e) { /* sem busca: os visitados continuam na lista */ }
    }, 300);
  }

  // visitas da V2 desta placa neste cliente, dos dias que o período toca (e do dia anterior: pernoite)
  async function carregarV2() {
    if (!st.cliente) { st.v2 = null; return; }
    const hoje = dia(agoraMs());
    const limite = diaMais(hoje, -DIAS_V2);
    const [ini, fim] = st.janela;
    const dias = [];
    for (let d = diaMais(dia(ini), -1); d <= dia(Math.min(fim, agoraMs())); d = diaMais(d, 1)) if (d >= limite && d <= hoje) dias.push(d);
    const consulta = st;
    const seq = (st.v2seq || 0) + 1;
    st.v2seq = seq;
    const listas = await Promise.all(dias.map(visitasDoDia));
    if (consulta !== st || seq !== st.v2seq) return;
    const vistas = new Map();
    for (const v of listas.flat()) if (codPlaca(v.placa) === st.placa && String(v.codcli) === String(st.cliente)) vistas.set(v.id, v);
    st.v2 = { visitas: [...vistas.values()].filter((v) => v.chegada), fora: dia(ini) < limite, semDias: !dias.length };
  }

  const cobrancasPedidas = new Map();  // id da visita -> promessa (uma busca só por visita)
  function cobrancaDaVisita(id) {
    if (!cobrancasPedidas.has(id)) {
      cobrancasPedidas.set(id, (async () => {
        let c = null;
        try {
          const r = await fetch(`/api/cobrancas/por-visita/${encodeURIComponent(id)}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
          if (r.ok) c = (await r.json()).cobranca;
        } catch (e) { /* sem link para a cobrança */ }
        cobrancasCache.set(id, c);
        return c;
      })());
    }
    return cobrancasPedidas.get(id);
  }

  // placas consultadas há pouco (só neste navegador, conveniência para a lista de sugestões)
  function placasRecentes() {
    try { return JSON.parse(localStorage.getItem('posicao.placas') || '[]').filter((p) => PLACA.test(p)).slice(0, 8); } catch (e) { return []; }
  }
  function lembrarPlaca(cod) {
    try { localStorage.setItem('posicao.placas', JSON.stringify([cod, ...placasRecentes().filter((p) => p !== cod)].slice(0, 8))); } catch (e) { /* sem armazenamento */ }
  }

  // ---------- período e busca ----------
  const janelasDoModo = () => (st.modo === 'visita' ? JANELAS_VISITA : JANELAS);
  function calcularJanela(nome) {
    const agora = agoraMs();
    if (st.modo === 'visita') {  // da chegada − folga até a saída (ou agora) + folga, sem passar de agora
      const f = JANELAS_VISITA[nome];
      return Trajeto.janela(st.visita.ini - f, Math.min((st.visita.fim || agora) + f, agora), !st.visita.fim);
    }
    const span = JANELAS[nome];  // em volta do horário pedido, sem passar de agora (o que sobra vai para trás)
    const centro = st.aoVivo ? agora : st.quando;
    let ini = centro - span / 2, fim = centro + span / 2;
    if (fim > agora) { fim = agora; ini = agora - span; }
    return Trajeto.janela(ini, fim, true);
  }
  // a visita passa da borda do período: o próximo tamanho
  function maiorJanela() {
    const nomes = Object.keys(janelasDoModo());
    return nomes[nomes.indexOf(st.janelaNome) + 1] || null;
  }
  function trocarJanela(nome) {
    st.recarga = false;
    st.janelaNome = nome;
    st.janela = calcularJanela(nome);
    st.manterCursor = true;
    buscar();
  }

  // horário de referência: o pedido; "agora" (ou visita em aberto) acompanha a última posição; visita encerrada = saída
  function focoT() {
    const d = st.dados;
    if (st.aoVivo && d && d.posicoes.length) return ms(d.posicoes[d.posicoes.length - 1].t);
    return st.quando;
  }

  async function buscar() {
    const [ini, fim] = st.janela;
    const q = new URLSearchParams({ placa: st.placa, inicio: iso(ini), fim: iso(fim) });
    if (st.cliente) q.set('cliente', st.cliente);
    const seq = (st.seq || 0) + 1;  // só a busca mais recente vale (cliques rápidos no período)
    st.seq = seq;
    st.carregando = true;
    st.erro = null;
    desenharPeriodo();
    const v2 = carregarV2();  // em paralelo; o servidor guarda o dia em cache
    try {
      const r = await fetch(`/api/posicoes?${q}`, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      if (r.status === 401) { window.location.href = '/login'; return; }
      let j = null;
      try { j = await r.json(); } catch (e) { /* resposta sem JSON (proxy, erro do servidor) */ }
      if (seq !== st.seq) return;
      if (!r.ok || !j) throw new Error((j && j.erro) || `Erro ${r.status}`);
      acertarRelogio(j.agora);
      if (j.cliente && codigoCliente() === String(j.cliente.cod)) definirCliente(j.cliente.cod, j.cliente.nome);
      const tinha = st.dados;
      const noFim = tinha && st.cursor === tinha.posicoes.length - 1;
      const cursorT = tinha && st.cursor !== null && tinha.posicoes[st.cursor] ? ms(tinha.posicoes[st.cursor].t) : null;
      st.dados = j;
      const tempos = j.posicoes.map((p) => ms(p.t));
      // cursor: na recarga/troca de período, onde estava (ou na última posição, se estava nela); senão no horário de referência
      const ref = st.manterCursor && cursorT !== null && !noFim ? cursorT : focoT();
      st.cursor = !tempos.length ? null : ref === null || ref === undefined ? tempos.length - 1 : maisPerto(tempos, ref);
    } catch (e) {
      if (seq === st.seq) st.erro = e.message;
    } finally {
      if (seq === st.seq) { st.carregando = false; st.manterCursor = false; }
    }
    if (seq !== st.seq) return;
    desenharTudo();
    await v2;
    if (seq === st.seq) desenharFontes(true);
  }

  // janela que chega até agora: posição nova a cada ~2 min
  function programarRecarga() {
    clearTimeout(st.timer);
    const consulta = st;
    st.timer = setTimeout(() => {
      if (consulta !== st) return;
      if (!document.hidden && st.dados && st.janela[1] >= ms(st.dados.agora) - 10 * MIN && !st.carregando) {
        if (st.aoVivo) st.janela = calcularJanela(st.janelaNome);
        st.manterCursor = true;
        st.recarga = true;
        buscar().finally(() => { st.recarga = false; });
      } else programarRecarga();
    }, RECARREGAR_MS);
  }

  // ---------- leitura do período ----------
  const fimPass = (p) => ms(p.saida || p.ultima_dentro);
  // passagem pelo cliente que interessa: a que contém o horário de referência, senão a mais próxima dele
  function passagemDoFoco(d, t) {
    if (!d.passagens || !d.passagens.length) return null;
    const contem = d.passagens.find((p) => ms(p.entrada) <= t && t <= fimPass(p));
    if (contem) return contem;
    const dist = (p) => Math.min(Math.abs(ms(p.entrada) - t), Math.abs(fimPass(p) - t));
    return d.passagens.reduce((a, b) => (dist(b) < dist(a) ? b : a));
  }
  // modo visita: a passagem que mais se sobrepõe à visita da V2 (ou a mais próxima dela)
  function passagemDaVisita(d, agora) {
    if (!d.passagens || !d.passagens.length) return null;
    const a = st.visita.ini, b = st.visita.fim || agora;
    const nota = (p) => Math.min(fimPass(p), b) - Math.max(ms(p.entrada), a);
    return d.passagens.reduce((x, y) => (nota(y) > nota(x) ? y : x));
  }
  // o que mais se sobrepõe a [a, b] numa lista de intervalos (ou o mais próximo, até 2 h de distância)
  function maisSobreposto(lista, ini, fim, a, b) {
    let melhor = null, nota = -Infinity;
    for (const x of lista) {
      const n = Math.min(fim(x), b) - Math.max(ini(x), a);
      if (n > nota) { nota = n; melhor = x; }
    }
    return nota >= -2 * HORA ? melhor : null;
  }

  // tudo o que o veredito, os indicadores, os selos, as fontes e o "Copiar resumo" usam
  function ler(d) {
    const agora = agoraMs();
    const tempos = d.posicoes.map((p) => ms(p.t));
    const foco = focoT();
    const iFoco = tempos.length && foco !== null ? maisPerto(tempos, foco) : null;
    const p = iFoco !== null ? d.posicoes[iFoco] : null;
    const ultima = tempos.length ? tempos[tempos.length - 1] : null;
    const janelaAteAgora = ms(d.fim) >= ms(d.agora) - 10 * MIN;
    const semSinalMin = janelaAteAgora && ultima !== null ? minEntre(ultima, agora) : null;
    const ehUltima = iFoco !== null && iFoco === tempos.length - 1;
    const aoVivo = janelaAteAgora && ehUltima && semSinalMin !== null && semSinalMin <= AO_VIVO_MIN;
    let pass = null;
    if (d.modo === 'distancia') pass = st.modo === 'visita' ? passagemDaVisita(d, agora) : (p ? passagemDoFoco(d, ms(p.t)) : null);
    const passAberta = !!pass && !pass.saida && janelaAteAgora && semSinalMin !== null && semSinalMin <= AO_VIVO_MIN;
    const difMin = p && foco !== null && st.modo === 'instante' && !st.aoVivo ? minEntre(foco, Math.floor(ms(p.t) / MIN) * MIN) : 0;
    let perto = null;  // nunca entrou: a posição mais perto do cliente
    if (d.modo === 'distancia' && !(d.passagens || []).length) {
      for (const x of d.posicoes) if (x.plot !== null && (!perto || x.plot < perto.plot)) perto = x;
    }
    const buracos = d.resumo.buracos || [];
    const ctx = { agora, tempos, foco, iFoco, p, ultima, janelaAteAgora, semSinalMin, ehUltima, aoVivo, pass, passAberta, difMin, perto,
      buracos, minSemSinal: buracos.reduce((n, b) => n + b.min, 0) };
    // intervalo de referência para achar a visita da V2 e o registro da cerca correspondentes
    const ini = ms(d.inicio), fimV = fimVisivel(d);
    const ref = pass ? [ms(pass.entrada), pass.saida ? ms(pass.saida) : (passAberta ? agora : ms(pass.ultima_dentro))]
      : st.modo === 'visita' ? [st.visita.ini, st.visita.fim || agora] : [foco ?? ini, foco ?? fimV];
    const naJanela = (a, b) => b >= ini && a <= fimV;
    const v2 = st.v2 ? st.v2.visitas.filter((v) => naJanela(ms(v.chegada), v.saida ? ms(v.saida) : agora)) : [];
    const pedida = st.visita && st.visita.id && st.v2 ? st.v2.visitas.find((v) => String(v.id) === String(st.visita.id)) : null;
    const validas = v2.filter((v) => v.situacao !== 'substituida');
    ctx.v2Todas = v2;
    ctx.visita = pedida || maisSobreposto(validas.length ? validas : v2, (v) => ms(v.chegada), (v) => (v.saida ? ms(v.saida) : agora), ref[0], ref[1]);
    ctx.cerca = maisSobreposto(d.cerca_eventos, (c) => ms(c.entrada), (c) => (c.saida ? ms(c.saida) : agora), ref[0], ref[1]);
    // diferenças em relação ao GPS (só quando o GPS viu a chegada/saída dentro do período)
    const gpsCheg = pass && !pass.desde_inicio ? ms(pass.entrada) : null;
    const gpsSai = pass && pass.saida ? ms(pass.saida) : null;
    const difs = (cheg, sai) => ({ cheg: gpsCheg !== null && cheg !== null ? minEntre(gpsCheg, cheg) : null,
      sai: gpsSai !== null && sai !== null ? minEntre(gpsSai, sai) : null });
    ctx.difV2 = ctx.visita ? difs(ms(ctx.visita.chegada), ctx.visita.saida ? ms(ctx.visita.saida) : null) : { cheg: null, sai: null };
    ctx.difCerca = ctx.cerca ? difs(ms(ctx.cerca.entrada), ctx.cerca.saida ? ms(ctx.cerca.saida) : null) : { cheg: null, sai: null };
    const maior = (x) => Math.max(Math.abs(x.cheg ?? 0), Math.abs(x.sai ?? 0));
    ctx.divergeV2 = maior(ctx.difV2);
    ctx.divergeCerca = maior(ctx.difCerca);
    return ctx;
  }

  function nomeCliente(d) {
    return d.cliente ? nomeCurto(d.cliente.nome) || `cliente ${d.cliente.cod}` : null;
  }

  // chegada/saída de uma passagem em texto, honesto com as bordas do período e com a falta de sinal
  function textoEntrada(pass, ref) { return pass.desde_inicio ? `antes de ${hora(ms(pass.entrada), ref)}` : hora(ms(pass.entrada), ref); }
  function textoSaida(pass, ref, ctx) {
    if (!pass.saida) return ctx.passAberta ? 'ainda lá' : `depois de ${hora(ms(pass.ultima_dentro), ref)}`;
    const ult = ms(pass.ultima_dentro), sai = ms(pass.saida);
    return minEntre(ult, sai) > 10 ? `entre ${hora(ult, ref)} e ${hora(sai, ref)}` : hora(sai, ref);
  }
  function permanencia(pass, ctx) {
    const fim = pass.saida ? ms(pass.saida) : (ctx.passAberta ? ctx.agora : ms(pass.ultima_dentro));
    const parcial = pass.desde_inicio || (!pass.saida && !ctx.passAberta);
    return `${parcial ? 'pelo menos ' : ''}${dur(minEntre(ms(pass.entrada), fim))}`;
  }
  // "de 08:33 a 11:10 (2h37)", honesto quando a visita passa do começo ou do fim do período
  function textoIntervalo(pass, ref, ctx) {
    const sai = textoSaida(pass, ref, ctx);
    const perm = permanencia(pass, ctx);
    if (sai === 'ainda lá') return `desde ${textoEntrada(pass, ref)} (${perm} até agora)`;
    if (pass.desde_inicio && !pass.saida) return `durante todo o período, de ${hora(ms(pass.entrada), ref)} a ${hora(ms(pass.ultima_dentro), ref)} (${perm})`;
    if (pass.desde_inicio) return `desde antes de ${hora(ms(pass.entrada), ref)} até ${sai} (${perm})`;
    if (!pass.saida) return `desde ${hora(ms(pass.entrada), ref)} até pelo menos ${hora(ms(pass.ultima_dentro), ref)} (${perm})`;
    return `de ${hora(ms(pass.entrada), ref)} a ${sai} (${perm})`;
  }
  function textoVisitaV2(v, ref) {
    return `chegada ${hora(ms(v.chegada), ref)}, ${v.saida ? `saída ${hora(ms(v.saida), ref)}` : 'sem saída (em aberto)'}`;
  }

  // ---------- veredito ----------
  function fraseVeredito(d, ctx) {
    const ref = ctx.foco !== null ? ctx.foco : ms(d.inicio);
    const placa = el('b', { class: 'placa', text: d.placa });
    const cli = nomeCliente(d);
    const cliEl = (cls) => el('b', { class: `pv-cli${cls ? ` ${cls}` : ''}`, title: d.cliente ? `${d.cliente.nome} (${d.cliente.cod})` : null, text: cli });
    const { p, pass } = ctx;
    if (!p) return { frase: [placa, ' sem posição do rastreador neste período.'], sub: null, tom: 'neutro' };
    const tP = ms(p.t);
    if (d.modo !== 'distancia') {
      return { frase: [ctx.aoVivo ? '' : `Às ${hora(tP, ref)}, `, placa, ctx.aoVivo ? ' está ' : ' estava ', el('b', { text: ondeTexto(d, p) }), `, ${movimento(p)}.`],
        sub: d.cliente ? null : 'Escolha o cliente para ver se o veículo esteve lá.', tom: 'neutro' };
    }
    const aoVivoDentro = pass && ctx.aoVivo && ctx.passAberta && p.dentro;
    if (aoVivoDentro) {
      return { frase: [placa, ' está no cliente ', cliEl('ok'), ` desde ${textoEntrada(pass, ref)}`,
        pass.desde_inicio ? '' : ` (há ${dur(minEntre(ms(pass.entrada), ctx.agora))})`, '.'],
      sub: `Última posição ${hhmm(tP)} (há ${dur(ctx.semSinalMin)}): ${movimento(p)}.`, tom: 'ok' };
    }
    if (st.modo === 'visita') {  // a frase é sobre a visita, não sobre um instante
      const vis = ctx.visita ? `Visita da V2: ${textoVisitaV2(ctx.visita, ref)}.` : null;
      if (pass) return { frase: [placa, ' esteve no cliente ', cliEl('ok'), ` ${textoIntervalo(pass, ref, ctx)} pelo GPS.`], sub: vis, tom: 'ok' };
      const perto = ctx.perto;
      return { frase: [placa, ' não entrou no cliente ', cliEl(), ' durante a visita.'],
        sub: [vis, perto ? `Mais perto: ${ondeTexto(d, perto).replace(/^a /, '')} às ${hora(ms(perto.t), ref)}.` : null].filter(Boolean).join(' '), tom: 'aviso' };
    }
    if (p.dentro && pass) {
      return { frase: [placa, ' estava no cliente ', cliEl('ok'), ` às ${hora(tP, ref)}.`],
        sub: `Pelo GPS, no cliente ${textoIntervalo(pass, ref, ctx)}. Na posição: ${movimento(p)}.`, tom: 'ok' };
    }
    const onde = el('b', { text: ondeTexto(d, p) });
    if (pass) {
      return { frase: [ctx.aoVivo ? '' : `Às ${hora(tP, ref)}, `, placa, ctx.aoVivo ? ' está fora do cliente ' : ' estava fora do cliente ', cliEl(), ': ', onde, `, ${movimento(p)}.`],
        sub: `Pelo GPS, ${ctx.passAberta ? 'está' : 'esteve'} no cliente ${textoIntervalo(pass, ref, ctx)}${d.passagens.length > 1 ? ` · ${d.passagens.length} passagens no período` : ''}.`, tom: 'neutro' };
    }
    const perto = ctx.perto;
    return { frase: [placa, ' não entrou no cliente ', cliEl(), ' neste período.'],
      sub: `${ctx.aoVivo ? 'Agora' : `Às ${hora(tP, ref)}`}: ${ondeTexto(d, p)}, ${movimento(p)}.${perto && perto !== p ? ` Mais perto: ${ondeTexto(d, perto).replace(/^a /, '')} às ${hora(ms(perto.t), ref)}.` : ''}`,
      tom: 'aviso' };
  }

  function indicador(rotulo, valor, sub, tom) {
    return el('div', { class: 'indicador', 'data-tom': tom || null },
      el('span', { class: 'i-rotulo', text: rotulo }),
      el('span', { class: 'i-valor' }, el('strong', { text: valor })),
      sub ? el('span', { class: 'i-sub', text: sub }) : null);
  }

  function indicadores(d, ctx) {
    const ref = ctx.foco !== null ? ctx.foco : ms(d.inicio);
    const sinalInd = ctx.janelaAteAgora && ctx.semSinalMin !== null
      ? indicador('Sinal', ctx.semSinalMin <= 2 ? 'agora' : `há ${dur(ctx.semSinalMin)}`,
        `última posição ${hhmm(ctx.ultima)}${ctx.buracos.length ? ` · ${ctx.buracos.length} falha(s) no período` : ''}`,
        ctx.semSinalMin > SEM_SINAL_MIN ? 'aviso' : null)
      : indicador('Sinal', ctx.buracos.length ? `${ctx.buracos.length} falha${ctx.buracos.length > 1 ? 's' : ''}` : 'sem falhas',
        ctx.buracos.length ? `${dur(ctx.minSemSinal)} sem posição (mais de 10 min cada)` : `${d.resumo.n} posições no período`,
        ctx.minSemSinal >= 30 ? 'aviso' : null);
    if (d.modo !== 'distancia') {
      const p = ctx.p;
      return [indicador('Posição', p ? hora(ms(p.t), ref) : '—', p && p.ref ? p.ref : null),
        indicador('Movimento', p ? (p.vel ? `${p.vel} km/h` : 'parado') : '—'),
        indicador('Ignição', p && p.ign !== null ? (p.ign ? 'ligada' : 'desligada') : '—'), sinalInd];
    }
    const pass = ctx.pass;
    if (!pass) {
      return [indicador('Chegou (GPS)', 'não entrou', 'nenhuma posição dentro', 'aviso'), indicador('Saiu (GPS)', '—'),
        indicador('Permanência', '—'), sinalInd];
    }
    const saida = textoSaida(pass, ref, ctx);
    return [
      indicador('Chegou (GPS)', textoEntrada(pass, ref), pass.desde_inicio ? 'já estava no início do período' : 'primeira posição dentro'),
      indicador('Saiu (GPS)', saida, saida === 'ainda lá' ? `última posição ${hhmm(ctx.ultima)}` : (pass.saida ? 'primeira posição fora' : 'o período termina com ele dentro'),
        saida === 'ainda lá' ? 'ok' : null),
      indicador('Permanência', permanencia(pass, ctx), d.passagens.length > 1 ? `${d.passagens.length} passagens no período` : null),
      sinalInd];
  }

  function selos(d, ctx) {
    const lista = [];
    const cad = d.alvos.find((a) => a.tipo === 'cadastro');
    if (cad) lista.push(['aviso', `Cliente sem cerca no rastreador: usa o raio do cadastro (${metros(cad.raio)})`]);
    else if (d.alvos.length && !d.alvos.some((a) => a.forma === 'poligono')) lista.push([null, 'Cerca sem polígono: desenhada como círculo']);
    if (d.cliente && !d.alvos.length) lista.push(['aviso', 'Cliente sem cerca e sem coordenada no cadastro: não dá para medir a distância']);
    if (ctx.divergeV2 > LIMITE_DIF_MIN) lista.push(['aviso', `GPS e V2 divergem em ${dur(ctx.divergeV2)}`]);
    if (ctx.visita && d.modo === 'distancia' && !(d.passagens || []).length && ctx.visita.situacao !== 'sem_visita') {
      lista.push(['perigo', 'A V2 registrou visita, mas o GPS não entrou no cliente']);
    }
    if (ctx.janelaAteAgora && ctx.semSinalMin !== null && ctx.semSinalMin > SEM_SINAL_MIN) lista.push(['aviso', `Sem posição há ${dur(ctx.semSinalMin)}`]);
    if (ctx.minSemSinal) lista.push([ctx.minSemSinal >= 30 ? 'aviso' : null, `${dur(ctx.minSemSinal)} sem sinal no período`]);
    if (d.cortado) lista.push(['aviso', 'Período com posições demais: só as primeiras']);
    return lista;
  }

  // texto pronto para colar (cobrança, operação); não sai nada do navegador
  function textoResumo(d, ctx) {
    const ref = ctx.foco !== null ? ctx.foco : ms(d.inicio);
    const diaTxt = `${ddmm(ref)}/${iso(ref).slice(0, 4)}`;
    const cli = d.cliente ? `${nomeCliente(d)} (${d.cliente.cod})` : null;
    const partes = [];
    if (!ctx.p) partes.push(`${d.placa}: sem posição do rastreador de ${hora(ms(d.inicio))} a ${hora(fimVisivel(d), ms(d.inicio))}.`);
    else if (d.modo !== 'distancia') partes.push(`${d.placa} em ${diaTxt} às ${hhmm(ms(ctx.p.t))}: ${ondeTexto(d, ctx.p)}, ${movimento(ctx.p)}.`);
    else if (ctx.pass) {
      const sai = textoSaida(ctx.pass, ref, ctx);
      partes.push(`${d.placa} ${sai === 'ainda lá' ? 'está' : 'esteve'} no cliente ${cli} em ${diaTxt}, ${textoIntervalo(ctx.pass, ref, ctx)} pelo GPS`
        + `${sai === 'ainda lá' ? ` (última posição ${hhmm(ctx.ultima)})` : ''};`);
    } else partes.push(`${d.placa} não entrou no cliente ${cli} de ${hora(ms(d.inicio), ref)} a ${hora(fimVisivel(d), ref)} de ${diaTxt} pelo GPS;`);
    if (d.modo === 'distancia') {
      partes.push(ctx.visita ? `V2: ${textoVisitaV2(ctx.visita, ref)};` : 'V2: sem registro;');
      if (ctx.cerca) partes.push(`cerca do rastreador: entrada ${hora(ms(ctx.cerca.entrada), ref)}, ${ctx.cerca.saida ? `saída ${hora(ms(ctx.cerca.saida), ref)}` : 'sem saída'}.`);
      else partes.push(d.alvos.some((a) => a.tipo === 'cerca') ? 'cerca do rastreador: sem registro.' : 'cliente sem cerca no rastreador.');
    }
    if (ctx.minSemSinal) partes.push(`${dur(ctx.minSemSinal)} sem sinal no período.`);
    return partes.join(' ').replace(/;$/, '.');
  }

  async function copiar(texto, botao, okTexto) {
    let ok = false;
    try {  // a área de transferência moderna só existe em HTTPS/localhost; no IP da rede, cai no execCommand
      if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(texto); ok = true; }
    } catch (e) { /* tenta o jeito antigo */ }
    if (!ok) {
      const ta = el('textarea', { class: 'so-leitor', readonly: true, 'aria-hidden': 'true' });
      ta.value = texto;
      document.body.append(ta);
      ta.select();
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      ta.remove();
    }
    const antes = botao.dataset.texto || botao.textContent;
    botao.dataset.texto = antes;
    botao.textContent = ok ? okTexto : 'Não consegui copiar';
    setTimeout(() => { botao.textContent = antes; }, 1800);
  }

  function desenharVeredito() {
    const box = $('p-veredito');
    const d = st.dados;
    if (st.erro) { box.replaceChildren(el('p', { class: 'tr-erro', role: 'alert', text: `Não consegui buscar as posições: ${st.erro}` })); return; }
    if (!d) { box.replaceChildren(el('span', { class: 'esqueleto pv-esq' }), el('span', { class: 'esqueleto pv-esq curto' })); return; }
    const ctx = ler(d);
    st.ctx = ctx;
    const ref = ctx.p ? ms(ctx.p.t) : ms(d.inicio);
    const v = fraseVeredito(d, ctx);
    const filhos = [el('span', { class: 'pv-quando', text: `${SEMANA[new Date(ref).getUTCDay()]}, ${ddmm(ref)}/${iso(ref).slice(0, 4)}${st.modo === 'visita' ? ' · visita da V2' : ''}` })];
    filhos.push(el('p', { class: 'pv-frase', 'data-tom': v.tom }, v.frase));
    const notas = [];
    if (ctx.p && st.modo === 'instante' && !st.aoVivo && Math.abs(ctx.difMin) >= 1) {
      notas.push(`Posição mais próxima de ${hhmm(ctx.foco)}: ${dur(Math.abs(ctx.difMin))} ${ctx.difMin < 0 ? 'antes' : 'depois'}${ctx.ehUltima && ctx.janelaAteAgora ? ' (última posição recebida)' : ''}.`);
    } else if (ctx.p && ctx.ehUltima && ctx.janelaAteAgora && !ctx.aoVivo) {
      notas.push(`Última posição recebida às ${hhmm(ctx.ultima)} (há ${dur(ctx.semSinalMin)}).`);
    }
    if (v.sub) notas.unshift(v.sub);
    const cortada = ctx.pass && (ctx.pass.desde_inicio || (!ctx.pass.saida && !ctx.passAberta)) ? maiorJanela() : null;
    if (notas.length || cortada) {
      filhos.push(el('p', { class: 'pv-sub' }, notas.join(' '), cortada ? ' ' : null, cortada ? el('button', { type: 'button', class: 'botao pequeno pv-ampliar',
        onclick: () => trocarJanela(cortada) }, `Ampliar para ${cortada} e ver ${ctx.pass.desde_inicio ? 'a chegada' : 'a saída'}`) : null));
    }
    if (!d.posicoes.length) filhos.push(vizinhas(d));
    else filhos.push(el('div', { class: 'indicadores pv-indicadores' }, indicadores(d, ctx)));
    const ss = selos(d, ctx);
    const acoes = el('div', { class: 'pv-acoes' },
      el('button', { type: 'button', class: 'botao pequeno', onclick: (e) => copiar(window.location.href, e.currentTarget, 'Link copiado') }, 'Copiar link'),
      el('button', { type: 'button', class: 'botao pequeno', onclick: (e) => copiar(textoResumo(d, st.ctx || ctx), e.currentTarget, 'Resumo copiado') }, 'Copiar resumo'));
    filhos.push(el('div', { class: 'pv-rodape' },
      el('div', { class: 'pv-selos' }, ss.map(([tom, texto]) => el('span', { class: 'etiqueta pv-selo', 'data-tom': tom, title: texto, text: texto }))), acoes));
    box.replaceChildren(...filhos);
  }

  // sem posição no período: a última antes e a primeira depois, com botão para ir até elas
  function vizinhas(d) {
    const viz = [d.antes && ['Última posição antes', d.antes], d.depois && ['Primeira posição depois', d.depois]].filter(Boolean);
    if (!viz.length) return el('p', { class: 'pv-sub', text: 'Também não há posição nos 3 dias em volta.' });
    return el('div', { class: 'pv-vizinhas' }, viz.map(([rot, p]) => el('div', { class: 'pv-vizinha' },
      el('span', { class: 'i-rotulo', text: rot }),
      el('strong', { text: hora(ms(p.t), ms(d.inicio)) }),
      el('span', { class: 'sub', text: `${ondeTexto(d, p)}, ${movimento(p)}` }),
      el('button', { type: 'button', class: 'botao pequeno', onclick: () => irPara(ms(p.t)) }, 'Ver esse horário'))));
  }

  // nova consulta (modo instante) no mesmo veículo/cliente, centrada num horário
  function irPara(t) {
    $('p-quando').value = iso(t);
    verPosicao();
  }

  // ---------- conferência das fontes ----------
  function celulaDif(min, rotulo) {
    if (min === null || min === undefined) return null;
    return el('span', { class: `pf-dif${Math.abs(min) > LIMITE_DIF_MIN ? ' alto' : ''}`, title: `${rotulo}: diferença em relação ao GPS` },
      `${rotulo} ${min === 0 ? 'igual' : sinal(min)}`);
  }
  function linhaFonte(nome, sub, cheg, sai, perm, difs, detalhes, tom) {
    return el('div', { class: 'pf-linha', role: 'row', 'data-tom': tom || null },
      el('div', { class: 'pf-fonte', role: 'rowheader' }, el('strong', { text: nome }), sub ? el('span', { class: 'sub', text: sub }) : null),
      el('div', { class: 'pf-cel', role: 'cell', 'data-rotulo': 'Chegada' }, cheg),
      el('div', { class: 'pf-cel', role: 'cell', 'data-rotulo': 'Saída' }, sai),
      el('div', { class: 'pf-cel', role: 'cell', 'data-rotulo': 'Permanência' }, perm),
      el('div', { class: 'pf-cel pf-difs', role: 'cell', 'data-rotulo': 'Diferença do GPS' }, difs.filter(Boolean).length ? difs
        : el('span', { class: 'sub', text: nome === 'GPS' ? 'base da comparação' : '—' })),
      el('div', { class: 'pf-cel pf-det', role: 'cell', 'data-rotulo': 'Detalhes' }, detalhes));
  }
  const semRegistro = () => el('span', { class: 'pf-sem', text: 'sem registro' });

  function desenharFontes(redesenharVeredito) {
    const caixa = $('p-fontes-caixa');
    const d = st.dados;
    if (!d || !st.cliente) { caixa.hidden = true; return; }
    caixa.hidden = false;
    if (redesenharVeredito) { desenharVeredito(); desenharLinha(); desenharGrafico(); }
    const ctx = st.ctx || ler(d);
    const ref = ctx.foco !== null ? ctx.foco : ms(d.inicio);
    const linhas = [];
    // GPS
    const pass = ctx.pass;
    if (d.modo !== 'distancia') {
      linhas.push(linhaFonte('GPS', 'calculado aqui', semRegistro(), '', '', [], 'Cliente sem cerca e sem coordenada no cadastro.'));
    } else if (pass) {
      const sai = textoSaida(pass, ref, ctx);
      linhas.push(linhaFonte('GPS', 'calculado aqui', textoEntrada(pass, ref), sai, permanencia(pass, ctx), [],
        [`${d.resumo.n} posições`, ctx.minSemSinal ? ` · ${dur(ctx.minSemSinal)} sem sinal` : '', d.passagens.length > 1 ? ` · ${d.passagens.length} passagens` : ''].join('')));
    } else {
      linhas.push(linhaFonte('GPS', 'calculado aqui', el('span', { class: 'pf-sem', text: 'não entrou' }), '—', '—', [], `${d.resumo.n} posições, nenhuma dentro do cliente`, 'aviso'));
    }
    // cerca do rastreador
    const temCerca = d.alvos.some((a) => a.tipo === 'cerca');
    const c = ctx.cerca;
    if (c) {
      const fim = c.saida ? ms(c.saida) : ctx.agora;
      linhas.push(linhaFonte('Cerca', 'registro do rastreador', hora(ms(c.entrada), ref), c.saida ? hora(ms(c.saida), ref) : 'sem saída (aberta)',
        `${c.saida ? '' : 'até agora '}${dur(minEntre(ms(c.entrada), fim))}`, [celulaDif(ctx.difCerca.cheg, 'chegada'), celulaDif(ctx.difCerca.sai, 'saída')],
        `${c.cerca}${d.cerca_eventos.length > 1 ? ` · ${d.cerca_eventos.length} registros no período` : ''}`, ctx.divergeCerca > LIMITE_DIF_MIN ? 'aviso' : null));
    } else {
      linhas.push(linhaFonte('Cerca', 'registro do rastreador', semRegistro(), '', '', [],
        temCerca ? 'Nenhuma entrada na cerca neste período.' : 'Cliente sem cerca no rastreador: a SP usa o raio do cadastro.'));
    }
    // V2
    const v = ctx.visita;
    if (!st.v2) {
      linhas.push(linhaFonte('V2', 'o que a SP registrou', el('span', { class: 'sub', text: 'carregando…' }), '', '', [], ''));
    } else if (v) {
      const det = [el('span', { text: SITUACAO_V2[v.situacao] || v.situacao })];
      if (v.saida && v.origem_saida) det.push(el('span', { class: 'sub', text: ` · saída ${ORIGEM_SAIDA[v.origem_saida] || v.origem_saida}` }));
      const emails = Object.entries(v.emails || {}).filter(([, e]) => e && e.datinc).sort((a, b) => (a[1].datinc < b[1].datinc ? -1 : 1));
      if (emails.length) det.push(el('span', { class: 'pf-emails' }, 'E-mails: ', emails.map(([t, e]) => `${NOME_EMAIL[t] || t} ${hora(ms(e.datinc), ref)}`).join(' · ')));
      const cob = cobrancasCache.get(v.id);
      if (cob) det.push(el('a', { class: 'pf-cob', href: `/cobrancas?abrir=${encodeURIComponent(cob.id)}` }, `Ver a cobrança (${cob.status_texto}) ›`));
      else if (v.situacao === 'saida_email' && !cobrancasPedidas.has(v.id)) cobrancaDaVisita(v.id).then((x) => { if (x && st && st.dados === d) desenharFontes(); });
      const fim = v.saida ? ms(v.saida) : ctx.agora;
      linhas.push(linhaFonte('V2', 'o que a SP registrou', hora(ms(v.chegada), ref), v.saida ? hora(ms(v.saida), ref) : 'em aberto',
        `${v.saida ? '' : 'até agora '}${dur(minEntre(ms(v.chegada), fim))}`, [celulaDif(ctx.difV2.cheg, 'chegada'), celulaDif(ctx.difV2.sai, 'saída')],
        det, ctx.divergeV2 > LIMITE_DIF_MIN ? 'aviso' : null));
    } else {
      linhas.push(linhaFonte('V2', 'o que a SP registrou', semRegistro(), '', '', [],
        st.v2.fora ? `O período passa dos ${DIAS_V2} dias que a V2 guarda.` : 'Nenhuma visita desta placa neste cliente no período.'));
    }
    $('p-fontes').replaceChildren(el('div', { class: 'pf-tabela', role: 'table', 'aria-label': 'Chegada e saída por fonte' },
      el('div', { class: 'pf-linha pf-cab', role: 'row' }, ['Fonte', 'Chegada', 'Saída', 'Permanência', 'Diferença do GPS', 'Detalhes'].map((t) => el('div', { role: 'columnheader', text: t }))),
      linhas));
    $('p-fontes-nota').textContent = `destaque acima de ${LIMITE_DIF_MIN} min`;
  }

  // ---------- período e linha do tempo ----------
  function desenharPeriodo() {
    $('p-janelas').replaceChildren(...Object.keys(janelasDoModo()).map((nome) => el('button', {
      type: 'button', 'aria-pressed': String(st.janelaNome === nome), onclick: () => trocarJanela(nome),
    }, nome)));
    const [ini, fim] = st.janela;
    const agora = agoraMs();
    const d = st.dados;
    $('p-periodo').textContent = `${hora(ini)} → ${fim >= agora ? `agora (${hhmm(agora)})` : hora(fim, ini)}`
      + `${st.carregando ? ' · carregando…' : d ? ` · ${d.resumo.n} posições` : ''}`;
  }

  // faixa horizontal com os estados (andando / parado fora / dentro / sem sinal) e, por cima, cerca, V2, e-mails,
  // o horário pedido e o cursor. Clicar ou arrastar move o cursor; com a faixa em foco, ← → andam posição a posição.
  function desenharLinha() {
    const caixa = $('p-linha');
    const d = st.dados;
    linha = null;
    if (!d) { caixa.replaceChildren(el('span', { class: st.erro ? '' : 'esqueleto lt-esq' })); $('p-linha-legenda').replaceChildren(); return; }
    const ctx = st.ctx || ler(d);
    const W = Math.max(320, Math.round(caixa.clientWidth || 640)), E = 54, D = 12;
    const comCliente = !!st.cliente;
    const Y = { marca: 14, gps: 22, cerca: 52, v2: 68 };
    const H = comCliente ? 104 : 70;
    const yEixo = H - 18;
    const ini = ms(d.inicio), fim = fimVisivel(d);
    const x = (t) => E + ((Math.min(Math.max(t, ini), fim) - ini) / Math.max(1, fim - ini)) * (W - E - D);
    const tempos = d.posicoes.map((p) => ms(p.t));
    const id = `lt-h-${Math.random().toString(36).slice(2, 8)}`;
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'lt-svg', role: 'slider', tabindex: '0',
      'aria-label': `Linha do tempo de ${d.placa}: estados, ${comCliente ? 'registro da cerca e visita da V2' : 'sem cliente'}. Clique para escolher a posição; use as setas para andar posição a posição.`,
      'aria-valuemin': '0', 'aria-valuemax': String(Math.max(0, tempos.length - 1)) });
    svg.append(s('defs', {}, s('pattern', { id, width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' },
      s('rect', { width: 6, height: 6, class: 'lt-hachura-fundo' }), s('line', { x1: 0, y1: 0, x2: 0, y2: 6, class: 'lt-hachura' }))));
    // rótulos e fundos das linhas
    const linhasY = [['GPS', Y.gps, 22]];
    if (comCliente) linhasY.push(['Cerca', Y.cerca, 10], ['V2', Y.v2, 10]);
    for (const [rot, y, h] of linhasY) {
      svg.append(s('text', { x: E - 8, y: y + h / 2 + 4, class: 'lt-rotulo', 'text-anchor': 'end', text: rot }),
        s('rect', { x: E, y, width: W - E - D, height: h, rx: 3, class: 'lt-trilho' }));
    }
    // estados
    for (const f of d.estados || []) {
      const a = ms(f.de), b = ms(f.ate);
      if (b <= ini || a >= fim) continue;
      svg.append(s('rect', { x: x(a), y: Y.gps, width: Math.max(1, x(b) - x(a)), height: 22, class: `lt-${f.estado}`, fill: f.estado === 'sem_sinal' ? `url(#${id})` : null },
        s('title', { text: `${ESTADOS[f.estado]}: ${hora(a, ini)} a ${hora(b, ini)} (${dur(minEntre(a, b))})` })));
    }
    if (comCliente) {
      for (const c of d.cerca_eventos) {
        const a = ms(c.entrada), b = c.saida ? ms(c.saida) : fim;
        if (b < ini || a > fim) continue;
        svg.append(s('rect', { x: x(a), y: Y.cerca, width: Math.max(2, x(b) - x(a)), height: 10, rx: 3, class: `lt-cerca${c === ctx.cerca ? ' escolhida' : ''}` },
          s('title', { text: `Cerca ${c.cerca}: entrada ${hora(a, ini)}, ${c.saida ? `saída ${hora(b, ini)}` : 'sem saída (aberta)'}` })));
      }
      for (const v of ctx.v2Todas || []) {
        const a = ms(v.chegada), b = v.saida ? ms(v.saida) : fim;
        svg.append(s('rect', { x: x(a), y: Y.v2, width: Math.max(2, x(b) - x(a)), height: 10, rx: 3, class: `lt-v2${v === ctx.visita ? ' escolhida' : ''}` },
          s('title', { text: `V2: ${textoVisitaV2(v, ini)} · ${SITUACAO_V2[v.situacao] || v.situacao}` })));
        for (const [t, e] of Object.entries(v.emails || {})) {
          if (!e || !e.datinc) continue;
          const te = ms(e.datinc);
          if (te < ini || te > fim) continue;
          svg.append(s('line', { x1: x(te), x2: x(te), y1: Y.v2 - 3, y2: Y.v2 + 13, class: 'lt-email' },
            s('title', { text: `E-mail de ${NOME_EMAIL[t] || t}: ${hora(te, ini)}` })));
        }
      }
    }
    // eixo
    const span = fim - ini;
    const passo = span <= 3 * HORA ? 30 * MIN : span <= 8 * HORA ? HORA : span <= 16 * HORA ? 2 * HORA : 3 * HORA;
    for (let t = Math.ceil(ini / passo) * passo; t <= fim; t += passo) {
      svg.append(s('line', { x1: x(t), x2: x(t), y1: Y.gps, y2: yEixo, class: 'lt-grade' }),
        s('text', { x: x(t), y: H - 4, class: 'lt-eixo', 'text-anchor': x(t) > W - D - 24 ? 'end' : 'middle', text: hhmm(t) === '00:00' ? ddmm(t) : hhmm(t) }));
    }
    if (fim >= ms(d.agora) - MIN) svg.append(s('text', { x: W - D, y: Y.marca - 2, class: 'lt-agora', 'text-anchor': 'end', text: 'agora' }));
    // horário pedido (modo instante)
    if (st.modo === 'instante' && !st.aoVivo && st.quando >= ini && st.quando <= fim) {
      const xp = x(st.quando);
      svg.append(s('line', { x1: xp, x2: xp, y1: Y.marca, y2: yEixo, class: 'lt-pedido' }),
        s('text', { x: Math.min(Math.max(xp, E + 40), W - D - 70), y: Y.marca - 2, class: 'lt-pedido-txt', 'text-anchor': 'middle', text: `pedido ${hhmm(st.quando)}` }));
    }
    // cursor
    const cursor = s('g', { class: 'lt-cursor' }, s('line', { y1: Y.gps - 4, y2: yEixo }), s('circle', { r: 5, cy: Y.gps + 11 }));
    svg.append(cursor);
    function posicionar(i) {
      if (i === null || i === undefined || !d.posicoes[i]) { cursor.setAttribute('visibility', 'hidden'); return; }
      const cx = x(tempos[i]);
      cursor.removeAttribute('visibility');
      cursor.firstChild.setAttribute('x1', cx);
      cursor.firstChild.setAttribute('x2', cx);
      cursor.lastChild.setAttribute('cx', cx);
      svg.setAttribute('aria-valuenow', String(i));
      const p = d.posicoes[i];
      svg.setAttribute('aria-valuetext', `${hora(tempos[i], ini)}, ${ondeTexto(d, p)}, ${movimento(p)}`);
    }
    function peloPonteiro(ev) {
      const r = svg.getBoundingClientRect();
      if (!r.width || !tempos.length) return;
      const xv = ((ev.clientX - r.left) / r.width) * W;
      const t = ini + ((xv - E) / (W - E - D)) * (fim - ini);
      moverCursor(maisPerto(tempos, t), 'linha');
    }
    let arrastando = false;
    svg.addEventListener('pointerdown', (ev) => { arrastando = true; svg.setPointerCapture(ev.pointerId); peloPonteiro(ev); });
    svg.addEventListener('pointermove', (ev) => { if (arrastando) peloPonteiro(ev); });
    svg.addEventListener('pointerup', () => { arrastando = false; });
    svg.addEventListener('pointercancel', () => { arrastando = false; });
    svg.addEventListener('keydown', (ev) => {
      const passos = { ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10 };
      if (!tempos.length) return;
      if (ev.key in passos) moverCursor((st.cursor ?? 0) + passos[ev.key], 'linha');
      else if (ev.key === 'Home') moverCursor(0, 'linha');
      else if (ev.key === 'End') moverCursor(tempos.length - 1, 'linha');
      else return;
      ev.preventDefault();
    });
    posicionar(st.cursor);
    svg.posicionar = posicionar;
    linha = svg;
    const foco = document.activeElement && caixa.contains(document.activeElement);
    caixa.replaceChildren(svg);
    if (foco) svg.focus({ preventScroll: true });
    // legenda só com o que aparece
    const presentes = new Set((d.estados || []).map((f) => f.estado));
    const itens = Object.entries(ESTADOS).filter(([k]) => presentes.has(k)).map(([k, t]) => [`lg-${k}`, t]);
    if (comCliente && d.cerca_eventos.length) itens.push(['lg-cerca-ev', 'cerca do rastreador']);
    if (comCliente && (ctx.v2Todas || []).length) itens.push(['lg-v2', 'visita da V2']);
    if (comCliente && (ctx.v2Todas || []).some((v) => Object.values(v.emails || {}).some((e) => e && e.datinc))) itens.push(['lg-email', 'e-mail']);
    if (st.modo === 'instante' && !st.aoVivo) itens.push(['lg-pedido', 'horário pedido']);
    $('p-linha-legenda').replaceChildren(...itens.map(([cls, txt]) => el('span', {}, el('i', { class: cls }), txt)));
  }

  // ---------- mapa de ruas (Leaflet + OpenStreetMap) e planta ----------
  // Leaflet carregado sob demanda do cdnjs (versão fixa, SRI). Sem internet, script/tiles com erro ou demora: cai
  // sozinho na planta esquemática (Graficos.planta), com um aviso discreto. Só a região do mapa vai ao servidor de
  // tiles (o Referer leva só a origem do app, nunca a placa nem o horário do endereço).
  function carregarLeaflet() {
    if (leaflet) return leaflet;
    leaflet = new Promise((ok, falha) => {
      if (window.L) { ok(window.L); return; }
      const esperar = (n) => new Promise((pronto, erro) => {
        n.addEventListener('load', pronto);
        n.addEventListener('error', () => erro(new Error('não carregou')));
      });
      const css = el('link', { rel: 'stylesheet', href: LEAFLET.css, integrity: LEAFLET.cssSri, crossorigin: 'anonymous', referrerpolicy: 'no-referrer' });
      const js = el('script', { src: LEAFLET.js, integrity: LEAFLET.jsSri, crossorigin: 'anonymous', referrerpolicy: 'no-referrer' });
      const tempo = setTimeout(() => falha(new Error('demorou demais')), MAPA_ESPERA_MS);
      Promise.all([esperar(css), esperar(js)]).then(() => {
        clearTimeout(tempo);
        if (window.L) ok(window.L); else falha(new Error('sem Leaflet'));
      }, (e) => { clearTimeout(tempo); falha(e); });
      document.head.append(css, js);
    });
    leaflet.catch(() => { leaflet = null; });  // "Mapa" de novo tenta outra vez
    return leaflet;
  }

  function cairNaPlanta(motivo) {
    if (mapa.falhou) return;
    mapa.falhou = true;
    $('p-mapa-aviso').textContent = `${motivo} Mostrando a planta.`;
    desenharMapa();
  }

  function criarMapa(L) {
    if (mapa.obj) return;
    const box = $('p-mapa-ruas');
    box.hidden = false;
    // vista inicial já no começo: o círculo da cerca só calcula o tamanho (getBounds) com o mapa projetado
    const m = L.map(box, { scrollWheelZoom: false, zoomSnap: 0.5 }).setView([-23.55, -46.63], 10);
    // roda do mouse só depois de clicar no mapa (para a página continuar rolando por cima dele)
    m.on('click focus', () => m.scrollWheelZoom.enable());
    m.on('mouseout blur', () => m.scrollWheelZoom.disable());
    const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin',
      attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a>',
    }).addTo(m);
    let carregados = 0, erros = 0;
    tiles.on('tileload', () => { carregados += 1; });
    tiles.on('tileerror', () => { erros += 1; if (!carregados && erros >= 4) cairNaPlanta('O mapa de ruas não carregou (sem internet?).'); });
    setTimeout(() => { if (!carregados && mapa.obj === m) cairNaPlanta('O mapa de ruas não respondeu.'); }, MAPA_ESPERA_MS);
    mapa.obj = m;
  }

  const estadoPos = (p) => (p.dentro ? 'dentro' : p.vel ? 'andando' : 'parado');
  // o Leaflet trata string como HTML: nome de cerca e referência do rastreador vêm do banco, então vão como texto
  const texto = (t) => el('span', { text: t });

  // camadas do período (cerca, trajeto por estado, pontos, paradas e cursor); refaz só quando os dados mudam
  function desenharRuas(enquadrar) {
    const L = window.L, d = st.dados, m = mapa.obj;
    if (!d || !m) return;
    m.invalidateSize();
    if (mapa.dados !== d) {
      if (mapa.camadas) mapa.camadas.remove();
      const g = L.featureGroup().addTo(m);
      const cercas = L.featureGroup().addTo(g);
      for (const a of d.alvos) {
        if (a.poligono) L.polygon(a.poligono, { className: 'mr-cerca' }).bindTooltip(texto(`Cerca ${a.nome}`)).addTo(cercas);
        else {
          L.circle([a.lat, a.lon], { radius: a.raio || 1, className: `mr-cerca${a.tipo === 'cadastro' ? ' mr-cadastro' : ''}` })
            .bindTooltip(texto(a.tipo === 'cadastro' ? `Raio do cadastro do cliente (${metros(a.raio)})` : `Cerca ${a.nome} (círculo de ${metros(a.raio)})`)).addTo(cercas);
        }
      }
      // trajeto: um trecho por estado; mais de 10 min sem posição vira tracejado (sem sinal)
      const com = d.posicoes.map((p, i) => ({ p, i, t: ms(p.t) })).filter((x) => x.p.lat !== null);
      let trecho = [];
      const fechar = (est) => { if (trecho.length > 1) L.polyline(trecho, { className: `mr-linha mr-${est}`, interactive: false }).addTo(g); };
      com.forEach((x, k) => {
        const ant = com[k - 1];
        const ll = [x.p.lat, x.p.lon];
        if (ant && x.t - ant.t > 10 * MIN) {
          fechar(estadoPos(ant.p));
          L.polyline([[ant.p.lat, ant.p.lon], ll], { className: 'mr-linha mr-sem_sinal', interactive: false }).addTo(g);
          trecho = [ll];
        } else if (ant && estadoPos(ant.p) !== estadoPos(x.p)) {
          trecho.push(ll);
          fechar(estadoPos(ant.p));
          trecho = [ll];
        } else trecho.push(ll);
        if (k === com.length - 1) fechar(estadoPos(x.p));
      });
      for (const x of com) {
        L.circleMarker([x.p.lat, x.p.lon], { radius: 3, className: `mr-ponto ${d.modo === 'distancia' ? (x.p.dentro ? 'dentro' : 'fora') : 'neutro'}`, bubblingMouseEvents: false })
          .bindTooltip(texto(`${hora(x.t, ms(d.inicio))} · ${x.p.vel ? `${x.p.vel} km/h` : 'parado'}`), { direction: 'top' })
          .on('click', () => moverCursor(x.i, 'mapa')).addTo(g);
      }
      for (const pa of d.paradas || []) {
        if (pa.lat === null) continue;
        L.circleMarker([pa.lat, pa.lon], { radius: 9, className: `mr-parada${pa.dentro ? ' dentro' : ''}`, bubblingMouseEvents: false })
          .bindTooltip(texto(`Parada ${hora(ms(pa.de), ms(d.inicio))}–${hora(ms(pa.ate), ms(d.inicio))} (${dur(pa.min)})${pa.ref ? ` · ${pa.ref}` : ''}`))
          .on('click', () => moverCursor(pa.i_de, 'mapa')).addTo(g);
      }
      if (com.length) L.circleMarker([com[0].p.lat, com[0].p.lon], { radius: 5, className: 'mr-inicio', interactive: false }).addTo(g);
      mapa.cursor = L.circleMarker([0, 0], { radius: 8, className: 'mr-cursor', interactive: false });
      mapa.camadas = g;
      mapa.cercas = cercas;
      mapa.dados = d;
      if (!st.recarga) enquadrar = true;  // consulta ou período novo; a recarga de 2 min mantém a vista
    }
    if (enquadrar) {
      const alvo = zoom === 'cliente' && mapa.cercas.getLayers().length ? mapa.cercas.getBounds().pad(0.8) : mapa.camadas.getBounds().pad(0.08);
      if (alvo.isValid()) m.fitBounds(alvo, { maxZoom: 18 }); else m.setView([-23.55, -46.63], 10);
    }
    cursorNoMapa(false);
  }

  function cursorNoMapa(seguir) {
    const d = st.dados, p = d && st.cursor !== null ? d.posicoes[st.cursor] : null;
    if (!mapa.cursor) return;
    if (!p || p.lat === null) { mapa.cursor.remove(); return; }
    mapa.cursor.setLatLng([p.lat, p.lon]).addTo(mapa.obj).bringToFront();
    if (seguir && !mapa.obj.getBounds().contains(mapa.cursor.getLatLng())) mapa.obj.panTo(mapa.cursor.getLatLng());
  }

  // mapa de ruas (quando escolhido e disponível) ou a planta
  function desenharMapa(enquadrar) {
    const d = st.dados;
    const ruas = vista === 'mapa' && !mapa.falhou;
    const mostrarRuas = ruas && !!mapa.obj && !!d;
    $('p-mapa-ruas').hidden = !mostrarRuas;
    $('p-planta').hidden = mostrarRuas;
    $('p-mapa-titulo').textContent = mostrarRuas ? 'Mapa' : 'Planta da cerca';
    if (!ruas) $('p-mapa-aviso').textContent = mapa.falhou ? $('p-mapa-aviso').textContent : '';
    if (mostrarRuas) desenharRuas(enquadrar); else desenharPlanta();
    desenharLegenda(d, mostrarRuas);
    if (ruas && !mapa.obj && d) {
      carregarLeaflet().then((L) => {
        if (mapa.falhou || vista !== 'mapa') return;
        criarMapa(L);
        desenharMapa(true);
      }, () => cairNaPlanta('O mapa de ruas não carregou (sem internet?).'));
    }
  }

  function desenharPlanta() {
    const d = st.dados;
    const caixa = $('p-planta');
    if (!d) { caixa.replaceChildren(el('p', { class: 'sub', text: st.erro ? '' : 'Carregando…' })); return; }
    caixa.replaceChildren(Graficos.planta({ alvos: d.alvos, posicoes: d.posicoes, cursor: st.cursor, zoom: d.alvos.length ? zoom : 'tudo' }));
  }

  // legenda só com o que aparece no desenho
  function desenharLegenda(d, ruas) {
    if (!d) { $('p-legenda').replaceChildren(); return; }
    const itens = [];
    if (d.alvos.some((a) => a.forma === 'poligono')) itens.push(['lg-cerca', 'cerca do rastreador (polígono)']);
    if (d.alvos.some((a) => a.tipo === 'cerca' && a.forma === 'circulo')) itens.push(['lg-cerca', 'cerca do rastreador (círculo)']);
    if (d.alvos.some((a) => a.tipo === 'cadastro')) itens.push(['lg-cadastro', 'raio do cadastro do cliente']);
    const com = d.posicoes.filter((p) => p.lat !== null);
    if (ruas) {
      const est = new Set(com.map(estadoPos));
      if (est.has('andando')) itens.push(['lg-l-andando', 'andando']);
      if (est.has('parado')) itens.push(['lg-l-parado', 'parado fora do cliente']);
      if (est.has('dentro')) itens.push(['lg-l-dentro', 'dentro do cliente']);
      if ((d.resumo.buracos || []).length) itens.push(['lg-l-sem_sinal', 'sem sinal']);
      if ((d.paradas || []).length) itens.push(['lg-parada', 'parada (5 min ou mais)']);
    } else if (d.modo === 'distancia') {
      if (com.some((p) => p.dentro)) itens.push(['lg-dentro', 'posição dentro']);
      if (com.some((p) => p.dentro === false)) itens.push(['lg-fora', 'posição fora']);
    } else if (com.length) itens.push(['lg-neutro', 'posição']);
    if (st.cursor !== null) itens.push(['lg-cursor', 'posição selecionada']);
    $('p-legenda').replaceChildren(...itens.map(([cls, txt]) => el('span', {}, el('i', { class: cls }), txt)));
  }

  // ---------- cartão, gráfico e paradas ----------
  function desenharCartao() {
    const box = $('p-cartao');
    const d = st.dados;
    if (!d || st.cursor === null || !d.posicoes[st.cursor]) {
      box.replaceChildren(el('p', { class: 'sub', text: d && !d.posicoes.length ? 'Sem posição neste período.' : '' }));
      return;
    }
    const p = d.posicoes[st.cursor];
    const t = ms(p.t);
    const ref = focoT() !== null ? focoT() : ms(d.inicio);
    const ehFoco = st.ctx && st.ctx.iFoco === st.cursor;
    const rotulo = !ehFoco ? 'Posição selecionada' : st.aoVivo ? 'Última posição' : st.modo === 'visita' ? 'Posição mais próxima da saída da V2' : 'Posição mais próxima do horário pedido';
    const parada = (d.paradas || []).find((x) => x.i_de <= st.cursor && st.cursor <= x.i_ate);
    const linhas = [el('span', { class: 'pc-rotulo', text: rotulo }), el('strong', { class: 'pc-hora', text: hora(t, ref) })];
    if (d.modo === 'distancia' && p.dist !== null) {
      linhas.push(el('span', { class: `tr-selo ${p.dentro ? 'dentro' : 'fora'}`, text: p.dentro ? 'dentro do cliente' : 'fora do cliente' }));
      if (!p.dentro || d.alvos[p.alvo].forma !== 'poligono') linhas.push(el('span', { text: ondeTexto(d, p).replace(/^dentro do cliente/, `dentro, ${metros(p.dist)} do centro`) }));
    }
    const dl = el('dl', { class: 'pc-dados' },
      el('dt', { text: 'Movimento' }), el('dd', { text: p.vel ? `andando a ${p.vel} km/h` : 'parado' }),
      el('dt', { text: 'Ignição' }), el('dd', { text: p.ign === null ? 'sem informação' : (p.ign ? 'ligada' : 'desligada') }),
      parada ? el('dt', { text: 'Parada' }) : null,
      parada ? el('dd', { text: `${hora(ms(parada.de), ref)} a ${hora(ms(parada.ate), ref)} (${dur(parada.min)})` }) : null,
      el('dt', { text: 'Referência' }), el('dd', { text: p.ref || 'sem referência do rastreador' }));
    const passo = (n) => el('button', { type: 'button', class: 'botao pequeno', 'aria-label': n < 0 ? 'Posição anterior' : 'Próxima posição',
      disabled: (n < 0 ? st.cursor <= 0 : st.cursor >= d.posicoes.length - 1) || null, onclick: () => moverCursor(st.cursor + n, 'cartao') }, n < 0 ? '‹ anterior' : 'próxima ›');
    box.replaceChildren(el('div', { class: 'pc-topo' }, linhas), dl,
      el('div', { class: 'pc-acoes' }, passo(-1), passo(1),
        p.lat !== null ? el('a', { class: 'pc-mapa', href: Trajeto.mapa(p), target: '_blank', rel: 'noopener noreferrer', text: 'Google Maps ↗' })
          : el('span', { class: 'sub', text: 'sem coordenada' })));
  }

  function desenharGrafico() {
    const caixa = $('p-grafico');
    const d = st.dados;
    grafico = null;
    $('p-distancia-sub').textContent = d ? (d.modo === 'distancia' ? 'distância até a cerca, minuto a minuto' : 'velocidade, minuto a minuto') : '';
    if (!d || !d.posicoes.length || !$('p-distancia').open) { caixa.replaceChildren(); return; }  // fechado: desenha quando abrir
    const ctx = st.ctx || ler(d);
    const marcas = [];
    if (ctx.visita) {
      marcas.push({ t: ctx.visita.chegada, tipo: 'chegada', rotulo: 'V2 chegada' });
      if (ctx.visita.saida) marcas.push({ t: ctx.visita.saida, tipo: 'saida', rotulo: 'V2 saída' });
      for (const [t, e] of Object.entries(ctx.visita.emails || {})) if (e && e.datinc) marcas.push({ t: e.datinc, tipo: 'email', rotulo: `e-mail de ${NOME_EMAIL[t] || t}` });
    }
    const est = { dados: d, cursor: st.cursor, focoT: null };
    grafico = Trajeto.grafico(est, { marcas }, () => moverCursor(est.cursor, 'grafico'), caixa.clientWidth || 640);
    caixa.replaceChildren(grafico);
  }

  function desenharParadas() {
    const caixa = $('p-paradas');
    const d = st.dados;
    if (!d) { caixa.replaceChildren(); $('p-paradas-nota').textContent = ''; return; }
    const lista = d.paradas || [];
    const ref = focoT() !== null ? focoT() : ms(d.inicio);
    $('p-paradas-nota').textContent = lista.length ? `${lista.length} parada${lista.length > 1 ? 's' : ''} de 5 min ou mais · ${dur(lista.reduce((n, p) => n + p.min, 0))} parado` : '';
    if (!lista.length) { caixa.replaceChildren(el('p', { class: 'vazio pp-vazio', text: d.posicoes.length ? 'Nenhuma parada de 5 min ou mais neste período.' : 'Sem posição neste período.' })); return; }
    const ctx = st.ctx || ler(d);
    const cli = nomeCliente(d);
    const corpo = lista.map((p) => {
      const fimTxt = p.aberta ? (ctx.aoVivo ? 'ainda parado' : `${hora(ms(p.ate), ref)}+`) : hora(ms(p.ate), ref);
      const onde = [p.dentro ? `no cliente ${cli}` : (p.ref || 'sem referência do rastreador')];
      if (p.dentro && p.ref) onde.push(p.ref);
      const tr = el('tr', { 'data-i': String(p.i_de), onclick: () => moverCursor(p.i_de, 'paradas') },
        el('td', {}, el('button', { type: 'button', class: 'pp-ir', 'aria-label': `Ir para a parada das ${hora(ms(p.de), ref)}`, text: hora(ms(p.de), ref) })),
        el('td', { text: fimTxt }),
        el('td', { class: 'num' }, dur(p.min), p.sem_sinal_min ? el('span', { class: 'sub', text: ` (${dur(p.sem_sinal_min)} sem sinal)` }) : null),
        el('td', { class: 'pp-onde' }, onde[0], onde[1] ? el('span', { class: 'sub', text: ` · ${onde[1]}` }) : null, p.ign_desligada ? el('span', { class: 'sub', text: ' · ignição desligada' }) : null),
        el('td', {}, p.dentro === null ? '—' : el('span', { class: `tr-selo ${p.dentro ? 'dentro' : 'fora'}`, text: p.dentro ? 'sim' : 'não' })));
      return tr;
    });
    caixa.replaceChildren(el('div', { class: 'pp-rolagem' }, el('table', { class: 'pp-tabela' },
      el('thead', {}, el('tr', {}, ['Início', 'Fim', 'Duração', 'Onde', 'No cliente?'].map((t) => el('th', { scope: 'col', text: t })))),
      el('tbody', {}, corpo))));
    marcarParada();
  }
  function marcarParada() {
    const d = st.dados;
    for (const tr of $('p-paradas').querySelectorAll('tr[data-i]')) {
      const p = (d.paradas || []).find((x) => String(x.i_de) === tr.dataset.i);
      if (p && st.cursor !== null && p.i_de <= st.cursor && st.cursor <= p.i_ate) tr.setAttribute('aria-current', 'true'); else tr.removeAttribute('aria-current');
    }
  }

  function moverCursor(i, origem) {
    const d = st.dados;
    if (!d || !d.posicoes.length) return;
    st.cursor = Math.max(0, Math.min(d.posicoes.length - 1, i));
    desenharCartao();
    if (mapa.obj && !$('p-mapa-ruas').hidden) cursorNoMapa(origem !== 'mapa'); else desenharPlanta();
    desenharLegenda(d, mapa.obj && !$('p-mapa-ruas').hidden);
    marcarParada();
    if (origem !== 'grafico' && grafico) grafico.posicionar(st.cursor);
    if (linha) linha.posicionar(st.cursor);
  }

  function desenharTudo() {
    desenharVeredito();
    desenharFontes();
    desenharPeriodo();
    desenharLinha();
    desenharMapa();
    desenharCartao();
    desenharGrafico();
    desenharParadas();
    if (st.dados && st.janela[1] >= ms(st.dados.agora) - 10 * MIN) programarRecarga();
  }

  // ---------- consulta ----------
  function iniciarConsulta(nova) {
    if (st) clearTimeout(st.timer);
    st = { dados: null, cursor: null, v2: null, ...nova };
    st.janela = calcularJanela(st.janelaNome);
    $('p-vazio').hidden = true;
    $('p-resultado').hidden = false;
    $('p-pagina').classList.add('com-resultado');
    desenharTudo();
    buscar();
  }

  function verPosicao(ev) {
    if (ev) ev.preventDefault();
    const cod = codPlaca($('p-placa').value);
    const t = ms($('p-quando').value);
    const erro = !PLACA.test(cod) ? 'Digite a placa, por exemplo ABC-1D23.' : Number.isNaN(t) ? 'Escolha a data e a hora.' : null;
    $('p-erro').textContent = erro || '';
    $('p-erro').hidden = !erro;
    const cli = codigoCliente();
    const erroCli = !erro && cli === null ? 'Escolha o cliente na lista (ou digite o código), ou deixe o campo vazio.' : null;
    $('p-erro').textContent = erro || erroCli || '';
    $('p-erro').hidden = !(erro || erroCli);
    if (erro || erroCli) return;
    lembrarPlaca(cod);
    const params = new URLSearchParams({ placa: cod, quando: $('p-quando').value });
    if (cli) params.set('cliente', cli);
    history.replaceState(null, '', `${window.location.pathname}?${params}`);
    const agora = agoraMs();
    iniciarConsulta({ modo: 'instante', placa: cod, cliente: cli || null, quando: Math.min(t, agora), aoVivo: t >= agora - 5 * MIN, janelaNome: '2 h' });
  }

  // modo visita (link da tela Hoje e do recibo de Cobranças): ?placa=&inicio=&fim=&cliente=&visita=
  function abrirVisita(q) {
    const cod = codPlaca(q.get('placa'));
    const ini = ms(q.get('inicio'));
    const fim = q.get('fim') ? ms(q.get('fim')) : null;
    if (!PLACA.test(cod) || Number.isNaN(ini) || Number.isNaN(fim)) return false;
    const agora = agoraMs();
    $('p-quando').value = iso(Math.min(ini, agora));
    iniciarConsulta({ modo: 'visita', placa: cod, cliente: q.get('cliente') || null, visita: { ini, fim: fim && fim < agora ? fim : null, id: q.get('visita') },
      quando: fim && fim < agora ? fim : agora, aoVivo: !fim || fim >= agora, janelaNome: 'Visita' });
    return true;
  }

  async function iniciar() {
    const doDia = await visitasDoDia('');  // vazio = hoje pela hora do banco: traz a hora e as placas do dia
    if (Number.isNaN(relogio.banco)) acertarRelogio(iso(Date.now() - new Date().getTimezoneOffset() * MIN));  // sem o banco: hora do navegador
    const agoraTxt = iso(agoraMs());
    // placas: as consultadas há pouco neste navegador, depois as que estão na V2 hoje
    const recentes = placasRecentes();
    const doDiaPlacas = [...new Set(doDia.map((v) => v.placa))].sort().filter((p) => !recentes.includes(codPlaca(p)));
    $('p-placas').replaceChildren(...recentes.map((p) => el('option', { value: p, label: 'consultada há pouco' })),
      ...doDiaPlacas.map((p) => el('option', { value: p, label: 'na V2 hoje' })));
    const q = new URLSearchParams(window.location.search);
    $('p-quando').max = agoraTxt;
    $('p-quando').value = q.get('quando') && q.get('quando') < agoraTxt ? q.get('quando').slice(0, 16) : agoraTxt;
    $('p-quando').min = `${diaMais(agoraTxt.slice(0, 10), -90)}T00:00`;  // o servidor aceita até 90 dias para trás
    if (q.get('placa')) $('p-placa').value = q.get('placa');
    $('p-placa').addEventListener('input', atualizarClientes);
    $('p-quando').addEventListener('change', atualizarClientes);
    $('p-cliente').addEventListener('input', () => { clienteEscolhido = true; buscarClientes(); });
    // atalhos de horário: Agora / −1 h / +1 h (com uma consulta na tela, já consulta de novo)
    document.querySelectorAll('[data-atalho]').forEach((b) => b.addEventListener('click', () => {
      const agora = agoraMs();
      const base = ms($('p-quando').value);
      const t = b.dataset.atalho === 'agora' ? agora : (Number.isNaN(base) ? agora : base) + Number(b.dataset.atalho) * MIN;
      $('p-quando').value = iso(Math.min(t, agora));
      atualizarClientes();
      if (PLACA.test(codPlaca($('p-placa').value))) verPosicao();
    }));
    $('p-form').addEventListener('submit', verPosicao);
    $('p-distancia').addEventListener('toggle', () => { if (st) desenharGrafico(); });
    document.querySelectorAll('[data-zoom]').forEach((b) => b.addEventListener('click', () => {
      zoom = b.dataset.zoom;
      document.querySelectorAll('[data-zoom]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      if (st) desenharMapa(true);
    }));
    const marcarVista = () => document.querySelectorAll('[data-vista]').forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.vista === vista)));
    marcarVista();
    document.querySelectorAll('[data-vista]').forEach((b) => b.addEventListener('click', () => {
      vista = b.dataset.vista;
      try { localStorage.setItem('posicao.vista', vista); } catch (e) { /* preferência só nesta visita */ }
      if (vista === 'mapa' && mapa.falhou) { mapa.falhou = false; $('p-mapa-aviso').textContent = ''; }
      marcarVista();
      if (st) desenharMapa(true);
    }));
    const larguras = new Map();  // gráfico e linha do tempo acompanham a largura da caixa
    const observador = new ResizeObserver((entradas) => {
      for (const e of entradas) {
        const w = e.target.clientWidth;
        if (!st || !w || Math.abs(w - (larguras.get(e.target) || 0)) < 8) continue;
        larguras.set(e.target, w);
        if (st.dados && !st.carregando) { if (e.target.id === 'p-linha') desenharLinha(); else desenharGrafico(); }
      }
    });
    observador.observe($('p-grafico'));
    observador.observe($('p-linha'));
    if (q.get('cliente')) { clienteEscolhido = true; definirCliente(q.get('cliente')); }
    await atualizarClientes();
    if (q.get('cliente') && clientesVistos.has(Number(q.get('cliente')))) definirCliente(q.get('cliente'), clientesVistos.get(Number(q.get('cliente'))));
    if (q.get('placa') && q.get('inicio') && abrirVisita(q)) return;
    if (q.get('placa') && q.get('quando')) verPosicao();
    else $('p-placa').focus();
  }

  iniciar();
}());
