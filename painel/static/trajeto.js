'use strict';
// Trajeto de um veículo numa janela de tempo (posições do rastreador, /api/posicoes): gráfico da distância ao
// cliente (ou da velocidade, sem cliente) ao longo do tempo, com um cursor que mostra a posição de cada minuto.
// Uso: Trajeto.secao({ chave, placa, cliente, janelas, marcas, foco }) devolve o elemento da seção. O estado
// (dados, janela e cursor) fica guardado pela chave, para sobreviver às atualizações do painel.
(function () {
  const SVG = 'http://www.w3.org/2000/svg';
  const H = 236, M = { e: 52, d: 14, t: 24, b: 34 }, PH = H - M.t - M.b;
  // largura do desenho = largura real da seção (texto do gráfico fica no mesmo tamanho no celular e no desktop)
  let W = 640, PW = W - M.e - M.d;
  function dimensionar(largura) { W = Math.max(320, Math.min(760, Math.round(largura || 640))); PW = W - M.e - M.d; }
  const MIN = 60000, HORA = 60 * MIN, DIA_MAX = 24 * HORA;
  const RECARREGAR_MS = 2 * MIN;  // janela que chega até agora: o rastreador manda posição a cada ~2 min
  const estados = new Map();      // chave -> { janela, dados, cursor, carregadoEm, ativo }

  // ---------- utilidades ----------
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
  // horários do banco vêm sem fuso ("2026-10-05T08:00:00"): tudo em UTC para o navegador não converter nada
  function ms(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(iso || '');
    return m ? Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)) : NaN;
  }
  function iso(t) {
    const d = new Date(t);
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}T${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
  }
  function hhmm(t) { return iso(t).slice(11, 16); }
  function ddmm(t) { const x = iso(t); return `${x.slice(8, 10)}/${x.slice(5, 7)}`; }
  function hora(t, ref) { return ref !== undefined && ddmm(t) === ddmm(ref) ? hhmm(t) : `${ddmm(t)} ${hhmm(t)}`; }
  function arred(t, passo, cima) { return (cima ? Math.ceil : Math.floor)(t / passo) * passo; }
  function metros(m) { return m >= 1000 ? `${(m / 1000).toFixed(m >= 10000 ? 0 : 1).replace('.', ',')} km` : `${m} m`; }
  function duracao(min) { const h = Math.floor(min / 60), m = min % 60; return h ? `${h}h${String(m).padStart(2, '0')}` : `${m} min`; }
  function mapa(p) { return `https://www.google.com/maps/search/?api=1&query=${p.lat},${p.lon}`; }
  // janela sempre dentro de 24 h e alinhada em 10 min (o cache do servidor reaproveita); acima de 24 h, corta o
  // início quando o que importa é o fim (visita em aberto: a posição atual), senão corta o fim
  function janela(ini, fim, manterFim) {
    ini = arred(ini, 10 * MIN, false);
    fim = arred(fim, 10 * MIN, true);
    if (fim - ini > DIA_MAX) { if (manterFim) ini = fim - DIA_MAX; else fim = ini + DIA_MAX; }
    return [ini, fim];
  }

  async function buscar(st, op) {
    const [ini, fim] = st.janela;
    const q = new URLSearchParams({ placa: op.placa, inicio: iso(ini), fim: iso(fim) });
    if (op.cliente) q.set('cliente', op.cliente);
    const seq = (st.seq || 0) + 1;  // só a busca mais recente vale (cliques rápidos em período / "Ir para")
    st.seq = seq;
    st.carregando = true;
    st.erro = null;
    try {
      const r = await fetch(`/api/posicoes?${q}`, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      if (r.status === 401) { location.href = '/login'; return; }
      let j = null;
      try { j = await r.json(); } catch (e) { /* resposta sem JSON (proxy, erro do servidor) */ }
      if (seq !== st.seq) return;
      if (!r.ok || !j) throw new Error((j && j.erro) || `Erro ${r.status}`);
      st.dados = j;
      st.carregadoEm = Date.now();
      const tempos = j.posicoes.map((p) => ms(p.t));
      // cursor: no horário pedido; senão, no mesmo horário de antes; ou na última posição (acompanha o "agora")
      const alvo = st.focoPendente !== undefined ? st.focoPendente : null;
      st.focoPendente = undefined;
      st.focoT = alvo;  // horário pedido: a leitura avisa se a posição mais próxima estiver longe dele
      const ref = alvo !== null ? alvo : (st.noFim || st.cursorT === undefined ? null : st.cursorT);
      st.cursor = !tempos.length ? null : ref === null ? tempos.length - 1 : maisPerto(tempos, ref);
      if (st.cursor !== null) { st.cursorT = tempos[st.cursor]; st.noFim = st.cursor === tempos.length - 1; }
    } catch (e) {
      if (seq === st.seq) st.erro = e.message;
    } finally {
      if (seq === st.seq) st.carregando = false;
    }
  }
  function maisPerto(tempos, t) {
    let lo = 0, hi = tempos.length - 1;
    while (lo < hi) { const m = (lo + hi) >> 1; if (tempos[m] < t) lo = m + 1; else hi = m; }
    return lo > 0 && Math.abs(tempos[lo - 1] - t) <= Math.abs(tempos[lo] - t) ? lo - 1 : lo;
  }

  // ---------- gráfico ----------
  function escalas(st) {
    const d = st.dados;
    // o eixo termina em "agora" quando a janela passa do horário atual: nada de horário no futuro sem dado
    const ini = ms(d.inicio), agora = ms(d.agora);
    const fim = agora > ini + 10 * MIN ? Math.min(ms(d.fim), agora) : ms(d.fim);
    const pw = PW;  // fixa a largura deste desenho (o cursor usa x() depois, em eventos)
    const x = (t) => M.e + ((t - ini) / (fim - ini)) * pw;
    let ymax, ticks, rotulo;
    if (d.modo === 'distancia') {
      const raio = Math.max(d.raio_ref, 50);
      ymax = Math.max(raio * 2.5, 400);
      ticks = [0, raio, ymax];
      rotulo = (v) => (v === ymax ? `${metros(Math.round(ymax))}+` : metros(Math.round(v)));
    } else {
      ymax = Math.max(80, ...d.posicoes.map((p) => p.vel || 0));
      ticks = [0, 40, 80].filter((v) => v <= ymax);
      rotulo = (v) => `${v} km/h`;
    }
    const y = (v) => M.t + PH - (Math.min(v, ymax) / ymax) * PH;
    return { x, y, ymax, ticks, rotulo, ini, fim, w: W, pw };
  }

  function grafico(st, op, aoMover, largura) {
    dimensionar(largura);
    const d = st.dados;
    const e = escalas(st);
    const tempos = d.posicoes.map((p) => ms(p.t));
    // distância: "plot" = raio da faixa + distância até a borda da cerca mais próxima (abaixo da faixa = dentro)
    const valor = (p) => (d.modo === 'distancia' ? p.plot : (p.lat === null ? null : p.vel || 0));
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'tr-svg', role: 'slider', tabindex: '0', 'data-foco': 'grafico',
      'aria-label': `Trajeto de ${d.placa}: ${d.modo === 'distancia' ? 'distância ao cliente' : 'velocidade'} ao longo do tempo. Use as setas para andar posição a posição.`,
      'aria-valuemin': '0', 'aria-valuemax': String(Math.max(0, tempos.length - 1)) });

    // faixa da cerca / raio do cadastro
    if (d.modo === 'distancia') {
      const raio = Math.max(d.raio_ref, 50);
      svg.append(s('rect', { x: M.e, y: e.y(raio), width: PW, height: e.y(0) - e.y(raio), class: 'tr-faixa' }),
        s('line', { x1: M.e, x2: M.e + PW, y1: e.y(raio), y2: e.y(raio), class: 'tr-faixa-borda' }),
        s('text', { x: M.e + 4, y: e.y(raio) - 4, class: 'tr-faixa-txt',
          text: d.alvos.length > 1 ? `cercas do cliente (até ${metros(raio)})` : `${d.alvos[0].tipo === 'cerca' ? 'cerca' : 'raio do cadastro'} (${metros(raio)})` }));
    }
    // eixos
    for (const v of e.ticks) {
      svg.append(s('line', { x1: M.e, x2: M.e + PW, y1: e.y(v), y2: e.y(v), class: v === 0 ? 'tr-eixo' : 'tr-grade' }),
        s('text', { x: M.e - 6, y: e.y(v) + 4, 'text-anchor': 'end', class: 'tr-eixo-txt', text: e.rotulo(v) }));
    }
    const span = e.fim - e.ini;
    const passo = span <= 3 * HORA ? 30 * MIN : span <= 8 * HORA ? HORA : span <= 16 * HORA ? 2 * HORA : 3 * HORA;
    for (let t = arred(e.ini, passo, true); t <= e.fim; t += passo) {
      svg.append(s('line', { x1: e.x(t), x2: e.x(t), y1: M.t + PH, y2: M.t + PH + 4, class: 'tr-eixo' }),
        s('text', { x: e.x(t), y: M.t + PH + 16, class: 'tr-eixo-txt',
          'text-anchor': e.x(t) > M.e + PW - 20 ? 'end' : e.x(t) < M.e + 20 ? 'start' : 'middle',
          text: hhmm(t) === '00:00' ? ddmm(t) : hhmm(t) }));
    }
    // registro da cerca (oficial): faixa no rodapé do gráfico, da entrada à saída
    for (const ev of d.cerca_eventos) {
      const a = Math.max(ms(ev.entrada), e.ini), b = Math.min(ev.saida ? ms(ev.saida) : e.fim, e.fim);
      if (b < a) continue;
      svg.append(s('rect', { x: e.x(a), y: M.t + PH + 22, width: Math.max(2, e.x(b) - e.x(a)), height: 6, rx: 3, class: 'tr-cerca' },
        s('title', { text: `Cerca ${ev.cerca}: entrada ${hora(ms(ev.entrada), e.ini)}, ${ev.saida ? `saída ${hora(ms(ev.saida), e.ini)}` : 'sem saída (aberta)'}` })));
    }
    // marcas da visita (chegada, saída, e-mails); rótulos de chegada e saída muito perto viram um só
    const linhasMarca = (op.marcas || []).filter((mk) => mk.tipo !== 'email' && ms(mk.t) >= e.ini && ms(mk.t) <= e.fim);
    const juntos = linhasMarca.length === 2 && Math.abs(e.x(ms(linhasMarca[0].t)) - e.x(ms(linhasMarca[1].t))) < 110;
    if (juntos) {
      const xm = (e.x(ms(linhasMarca[0].t)) + e.x(ms(linhasMarca[1].t))) / 2;
      svg.append(s('text', { x: Math.min(Math.max(xm, M.e + 90), M.e + PW - 90), y: M.t - 9, 'text-anchor': 'middle', class: 'tr-marca-txt',
        text: linhasMarca.map((mk) => `${mk.rotulo} ${hhmm(ms(mk.t))}`).join(' · ') }));
    }
    for (const mk of op.marcas || []) {
      const t = ms(mk.t);
      if (!(t >= e.ini && t <= e.fim)) continue;
      if (mk.tipo === 'email') {
        svg.append(s('line', { x1: e.x(t), x2: e.x(t), y1: M.t + PH - 6, y2: M.t + PH, class: 'tr-email' },
          s('title', { text: `${mk.rotulo} · ${hora(t, e.ini)}` })));
      } else {
        svg.append(s('line', { x1: e.x(t), x2: e.x(t), y1: M.t - 6, y2: M.t + PH, class: `tr-marca tr-${mk.tipo}` }));
        if (!juntos) svg.append(s('text', { x: e.x(t) + (mk.tipo === 'saida' ? -4 : 4), y: M.t - 9, 'text-anchor': mk.tipo === 'saida' ? 'end' : 'start',
            class: 'tr-marca-txt', text: `${mk.rotulo} ${hhmm(t)}` }));
      }
    }
    // trajeto: quebra a linha onde faltou sinal (mais de 10 min sem posição)
    let trecho = [];
    const trechos = [trecho];
    d.posicoes.forEach((p, i) => {
      const v = valor(p);
      if ((i && tempos[i] - tempos[i - 1] > 10 * MIN) || v === null) { trecho = []; trechos.push(trecho); }
      if (v !== null) trecho.push(`${e.x(tempos[i]).toFixed(1)},${e.y(v).toFixed(1)}`);
    });
    for (const tr of trechos) if (tr.length > 1) svg.append(s('polyline', { points: tr.join(' '), class: 'tr-linha' }));
    for (const b of d.resumo.buracos) {
      svg.append(s('rect', { x: e.x(ms(b.de)), y: M.t, width: Math.max(1, e.x(ms(b.ate)) - e.x(ms(b.de))), height: PH, class: 'tr-buraco' },
        s('title', { text: `Sem sinal do rastreador de ${hhmm(ms(b.de))} a ${hhmm(ms(b.ate))} (${duracao(b.min)})` })));
    }
    const pontos = s('g', { class: 'tr-pontos' });
    d.posicoes.forEach((p, i) => {
      if (valor(p) === null) return;
      const cls = d.modo === 'distancia' ? (p.dentro ? 'dentro' : 'fora') : 'neutro';
      pontos.append(s('circle', { cx: e.x(tempos[i]).toFixed(1), cy: e.y(valor(p)).toFixed(1), r: 2.6,
        class: `tr-ponto ${cls}${p.ign === false ? ' deslig' : ''}` }));
    });
    svg.append(pontos);
    // cursor
    const cursor = s('g', { class: 'tr-cursor' }, s('line', { y1: M.t, y2: M.t + PH }), s('circle', { r: 6 }));
    svg.append(cursor);
    function posicionar(i) {
      if (i === null || i === undefined || !d.posicoes[i]) { cursor.setAttribute('visibility', 'hidden'); return; }
      const p = d.posicoes[i];
      const cx = e.x(tempos[i]), cy = valor(p) === null ? M.t + PH : e.y(valor(p));
      cursor.removeAttribute('visibility');
      cursor.firstChild.setAttribute('x1', cx);
      cursor.firstChild.setAttribute('x2', cx);
      cursor.lastChild.setAttribute('cx', cx);
      cursor.lastChild.setAttribute('cy', cy);
      svg.setAttribute('aria-valuenow', String(i));
      svg.setAttribute('aria-valuetext', textoCurto(d, p));
    }
    function mover(i) {
      if (!tempos.length) return;
      st.focoT = null;
      st.cursor = Math.max(0, Math.min(tempos.length - 1, i));
      st.cursorT = tempos[st.cursor];
      st.noFim = st.cursor === tempos.length - 1;
      posicionar(st.cursor);
      aoMover();
    }
    function peloPonteiro(ev) {
      const r = svg.getBoundingClientRect();
      if (!r.width) return;
      const xv = ((ev.clientX - r.left) / r.width) * e.w;
      const t = e.ini + ((xv - M.e) / e.pw) * (e.fim - e.ini);
      mover(maisPerto(tempos, t));
    }
    svg.addEventListener('pointermove', peloPonteiro);
    svg.addEventListener('pointerdown', peloPonteiro);
    svg.addEventListener('keydown', (ev) => {
      const passos = { ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10 };
      if (ev.key in passos) mover((st.cursor ?? 0) + passos[ev.key]);
      else if (ev.key === 'Home') mover(0);
      else if (ev.key === 'End') mover(tempos.length - 1);
      else return;
      ev.preventDefault();
    });
    posicionar(st.cursor);
    svg.posicionar = posicionar;  // quem usa o gráfico fora da seção (página Posição) move o cursor por aqui
    return svg;
  }

  function textoCurto(d, p) {
    const partes = [hora(ms(p.t), ms(d.inicio))];
    if (d.modo === 'distancia' && p.dist !== null) {
      const a = d.alvos[p.alvo];
      partes.push(p.dentro && a.forma === 'poligono' ? 'dentro da cerca'
        : `${metros(p.dist)} da ${a.tipo === 'cerca' ? 'cerca' : 'referência'}, ${p.dentro ? 'dentro' : 'fora'}`);
    }
    partes.push(p.vel ? `andando a ${p.vel} km/h` : 'parado');
    if (p.ign !== null) partes.push(`ignição ${p.ign ? 'ligada' : 'desligada'}`);
    return partes.join(', ');
  }

  // ---------- leitura da posição no cursor ----------
  function leitura(d, p, rotulo) {
    const t = ms(p.t);
    const linha1 = [el('strong', { class: 'tr-hora', text: hora(t, ms(d.inicio)) })];
    if (d.modo === 'distancia' && p.dist !== null) {
      const alvo = d.alvos[p.alvo];
      const onde = alvo.tipo === 'cerca' ? `da cerca ${alvo.nome}` : 'do ponto do cadastro';
      linha1.push(alvo.forma === 'poligono' ? (p.dentro ? ` · na cerca ${alvo.nome} ` : ` · ${metros(p.dist)} da borda ${onde} `)
        : ` · ${metros(p.dist)} do centro ${onde} `,
        el('span', { class: `tr-selo ${p.dentro ? 'dentro' : 'fora'}`, text: p.dentro ? 'dentro' : 'fora' }));
    }
    const mov = [p.vel ? `andando a ${p.vel} km/h` : 'parado'];
    if (p.ign !== null) mov.push(`ignição ${p.ign ? 'ligada' : 'desligada'}`);
    return el('div', { class: 'tr-leitura' },
      rotulo ? el('div', { class: 'tr-leitura-rotulo', text: rotulo }) : null,
      el('div', {}, linha1),
      el('div', { class: 'tr-sec', text: mov.join(' · ') }),
      el('div', { class: 'tr-sec' }, p.ref ? `${p.ref}${p.lat !== null ? ' · ' : ''}` : '',
        p.lat !== null ? el('a', { href: mapa(p), target: '_blank', rel: 'noopener noreferrer', text: 'abrir no Google Maps ↗' })
          : (p.ref ? null : 'sem coordenada nesta posição')));
  }

  function resumo(d) {
    // período que atravessa a meia-noite: todo horário leva a data
    const ini = ddmm(ms(d.inicio)) === ddmm(ms(d.fim) - 1) ? ms(d.inicio) : undefined;
    const itens = [];
    if (d.modo === 'distancia') {
      itens.push(d.resumo.primeira_dentro
        ? `Pelo GPS: dentro de ${hora(ms(d.resumo.primeira_dentro), ini)} a ${hora(ms(d.resumo.ultima_dentro), ini)}`
        : 'Pelo GPS: nenhuma posição dentro do cliente neste período');
      if (d.cerca_eventos.length) {
        itens.push(`Cerca: ${d.cerca_eventos.map((c) => `entrada ${hora(ms(c.entrada), ini)}, ${c.saida ? `saída ${hora(ms(c.saida), ini)}` : 'ainda aberta'}`).join(' · ')}`);
      } else if (d.alvos.some((a) => a.tipo === 'cerca')) {
        itens.push('Cerca: sem registro neste período');
      } else {
        itens.push('Cliente sem cerca: distância até o ponto do cadastro');
      }
    } else {
      itens.push('Sem cliente de referência: o gráfico mostra a velocidade');
    }
    itens.push(`${d.resumo.n} posições`);
    if (d.resumo.buracos.length) itens.push(`${d.resumo.buracos.length} intervalo(s) sem sinal`);
    return el('p', { class: 'tr-resumo' }, itens.join(' · '));
  }

  // ---------- seção ----------
  function secao(op) {
    let st = estados.get(op.chave);
    if (!st) {
      const [ini, fim] = op.janelas[op.janelaInicial || Object.keys(op.janelas)[0]];
      st = { janela: janela(ini, fim, op.manterFim), ativa: op.janelaInicial || Object.keys(op.janelas)[0], dados: null, cursor: null };
      if (op.foco !== undefined) st.focoPendente = op.foco;
      estados.set(op.chave, st);
      if (estados.size > 30) estados.delete(estados.keys().next().value);
    } else if (st.ativa && op.janelas[st.ativa]) {
      // visita em aberto: a janela "Visita" anda junto com o relógio
      const nova = janela(...op.janelas[st.ativa], op.manterFim);
      if (nova[0] !== st.janela[0] || nova[1] !== st.janela[1]) { st.janela = nova; st.mudou = true; }
    }
    const raiz = el('div', { class: 'trajeto', 'aria-busy': 'false' });

    function controles() {
      const chips = Object.entries(op.janelas).map(([nome, [ini, fim]]) => el('button', {
        type: 'button', class: 'tr-chip', 'aria-pressed': String(st.ativa === nome), 'data-foco': `chip-${nome}`,
        onclick: () => { st.ativa = nome; st.janela = janela(ini, fim, op.manterFim); carregar(); },
      }, nome));
      const ir = el('input', { type: 'datetime-local', class: 'tr-ir', step: '60', 'aria-label': 'Ir para horário', 'data-foco': 'ir',
        value: st.dados && st.cursor !== null ? st.dados.posicoes[st.cursor].t.slice(0, 16) : iso(st.janela[0]) });
      const irPara = () => {
        const t = ms(ir.value);
        if (Number.isNaN(t)) return;
        const tempos = st.dados ? st.dados.posicoes.map((p) => ms(p.t)) : [];
        if (t >= st.janela[0] && t <= st.janela[1] && tempos.length) {
          st.cursor = maisPerto(tempos, t);
          st.cursorT = tempos[st.cursor];
          st.noFim = st.cursor === tempos.length - 1;
          st.focoT = t;
          desenhar();
        } else {  // fora da janela: centraliza 2 h em volta do horário
          st.ativa = null;
          st.janela = janela(t - HORA, t + HORA);
          st.focoPendente = t;
          carregar();
        }
      };
      ir.addEventListener('change', irPara);
      return el('div', { class: 'tr-controles' }, el('div', { class: 'tr-chips', role: 'group', 'aria-label': 'Período' }, chips),
        el('label', { class: 'tr-ir-rotulo' }, 'Ir para', ir));
    }

    function desenhar() {
      // o redesenho troca os nós: guarda o controle que estava com o foco do teclado e devolve depois
      const ativo = document.activeElement;
      const foco = ativo && raiz.contains(ativo) ? ativo.getAttribute('data-foco') : null;
      raiz.setAttribute('aria-busy', String(!!st.carregando));
      const filhos = [controles()];
      const [ini, fim] = st.janela;
      const periodo = el('p', { class: 'tr-periodo', text: `${hora(ini)} → ${hora(fim, ini)}${st.carregando ? ' · carregando…' : ''}` });
      filhos.push(periodo);
      if (st.erro) {
        filhos.push(el('p', { class: 'tr-erro', role: 'alert', text: `Não consegui buscar as posições: ${st.erro}` }));
      } else if (st.dados) {
        const d = st.dados;
        filhos.push(resumo(d));
        if (d.cortado) filhos.push(el('p', { class: 'tr-aviso', text: 'Período com posições demais: mostrando só as primeiras. Escolha um período menor.' }));
        if (d.posicoes.length) {
          const leituraBox = el('div', { class: 'tr-leitura-box', 'aria-live': 'off' });
          const atualizarLeitura = () => {
            const p = d.posicoes[st.cursor];
            const dif = st.focoT !== null && st.focoT !== undefined ? Math.round((ms(p.t) - st.focoT) / MIN) : 0;
            const rot = Math.abs(dif) > 3 ? `Posição mais próxima de ${hhmm(st.focoT)}: ${duracao(Math.abs(dif))} ${dif < 0 ? 'antes' : 'depois'}` : null;
            leituraBox.replaceChildren(leitura(d, p, rot));
            if (op.aoAtualizar) op.aoAtualizar(d, st.cursor);
          };
          filhos.push(grafico(st, op, atualizarLeitura, raiz.clientWidth), leituraBox,
            el('p', { class: 'tr-dica', text: 'Passe o mouse ou toque no gráfico para ver cada posição; com o gráfico em foco, use ← → (PgUp/PgDn pula 10).' }));
          if (st.cursor !== null) atualizarLeitura();
        } else {
          const viz = [d.antes && ['Última posição antes', d.antes], d.depois && ['Primeira posição depois', d.depois]].filter(Boolean);
          filhos.push(el('p', { class: 'tr-vazio', text: `Nenhuma posição do rastreador de ${hora(ini)} a ${hora(fim, ini)}.` }),
            ...viz.map(([rot, p]) => el('div', { class: 'tr-vizinha' }, leitura(d, p, rot),
              el('button', { type: 'button', class: 'botao', onclick: () => {
                const t = ms(p.t);
                st.ativa = null; st.janela = janela(t - HORA, t + HORA); st.focoPendente = t; carregar();
              } }, 'Ver esse horário'))));
          if (!viz.length) filhos.push(el('p', { class: 'tr-sec', text: 'Também não há posição nos 3 dias em volta.' }));
        }
      } else {
        filhos.push(el('p', { class: 'tr-sec', text: 'Carregando posições…' }));
      }
      raiz.replaceChildren(...filhos);
      if (op.aoAtualizar && (!st.dados || !st.dados.posicoes.length || st.cursor === null)) op.aoAtualizar(st.erro ? null : st.dados, null);
      if (foco) {
        const n = raiz.querySelector(`[data-foco="${CSS.escape(foco)}"]`);
        if (n) n.focus({ preventScroll: true });
      }
    }

    async function carregar() {
      st.mudou = false;
      desenhar();
      await buscar(st, op);
      if (st.mudou && !st.carregando) { st.desenhar(); return st.carregar(); }  // a janela andou durante a busca
      // o painel pode ter sido remontado durante a busca: redesenha a seção que está na tela agora
      if (st.desenhar) st.desenhar();
    }

    st.desenhar = () => { if (raiz.isConnected) desenhar(); };
    // desenha de novo quando a seção entra na tela ou muda de largura (o gráfico acompanha a largura)
    let largura = 0;
    new ResizeObserver(() => {
      if (!raiz.isConnected || !raiz.clientWidth || Math.abs(raiz.clientWidth - largura) < 8) return;
      largura = raiz.clientWidth;
      if (st.dados && !st.carregando) desenhar();
    }).observe(raiz);
    st.carregar = carregar;
    const velho = st.mudou || (st.dados && st.janela[1] >= ms(st.dados.agora) && Date.now() - (st.carregadoEm || 0) > RECARREGAR_MS);
    if (st.carregando || (st.dados && !velho)) desenhar(); else carregar();
    return raiz;
  }

  // esquece o estado de uma chave (nova consulta avulsa com os mesmos dados começa do zero)
  function esquecer(chave) { estados.delete(chave); }

  window.Trajeto = { secao, esquecer, janela, ms, iso, HORA, MIN, metros, hora, hhmm, ddmm, duracao, maisPerto, grafico, mapa };
}());
