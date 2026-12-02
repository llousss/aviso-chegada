'use strict';
// Gráficos em SVG criados pelo DOM (a CSP não deixa SVG nem estilo inline no HTML). Cores só por classe (app.css),
// então seguem o tema claro/escuro.
window.Graficos = (function () {
  const SVG = 'http://www.w3.org/2000/svg';
  function s(tag, attrs, ...filhos) {
    const n = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined) n.setAttribute(k, v);
    for (const f of filhos) if (f !== null && f !== undefined) n.append(f instanceof Node ? f : document.createTextNode(String(f)));
    return n;
  }
  // "2026-10-05T14:03:00" (hora do banco, sem fuso) -> minutos desde a meia-noite do dia base
  function minutos(iso, base) {
    const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso || '');
    if (!m) return null;
    const dia = Date.UTC(+m[1], +m[2] - 1, +m[3]);
    const [a, me, d] = base.split('-').map(Number);
    return (dia - Date.UTC(a, me - 1, d)) / 60000 + Number(m[4]) * 60 + Number(m[5]);
  }
  const hhmm = (min) => `${String(Math.floor(min / 60) % 24).padStart(2, '0')}:${String(Math.round(min % 60)).padStart(2, '0')}`;
  function dur(min) {
    const h = Math.floor(min / 60), m = Math.round(min % 60);
    return h ? `${h}h${String(m).padStart(2, '0')}` : `${m} min`;
  }

  /* Linha do dia: uma barra por visita, da chegada à saída (ou agora), no eixo do dia.
     Trechos: cinza = no cliente mas ainda não conta; azul = contando até 3 h; roxo = acima de 3 h (cobrança);
     encerradas em verde (sem cobrança), âmbar (saiu a menos de 10 min de cobrar); tracejado = projeção até 3 h.
     opcoes: {visitas, dia, agora, hoje, limite (min), aviso (min), aoAbrir(v), rotulo(v) -> texto do leitor} */
  function linhaDoDia(opcoes) {
    const { visitas, dia, agora, hoje, limite, aoAbrir } = opcoes;
    const L = 158, R = 18, T = 26, LINHA = 24, ALT = 13, LARG = 1000;
    const agoraMin = hoje ? minutos(agora, dia) : null;
    const itens = visitas.map((v) => {
      const ini = minutos(v.chegada, dia);
      if (ini === null) return null;
      const aberta = !v.saida;
      const fim = aberta ? (agoraMin ?? ini) : minutos(v.saida, dia);
      const conta = v.inicio_contagem ? minutos(v.inicio_contagem, dia) : ini;
      const contados = v.minutos_contados || 0;
      const ponto3h = contados >= limite ? fim - (contados - limite) : null;
      const proj = aberta && v.cobra_as ? minutos(v.cobra_as, dia) : null;
      return { v, ini, fim, conta: Math.min(Math.max(conta, ini), fim), ponto3h, proj, aberta };
    }).filter(Boolean);
    let x0 = 5 * 60, x1 = 19 * 60;
    for (const it of itens) {
      x0 = Math.min(x0, Math.max(0, Math.floor(it.ini / 60) * 60));
      x1 = Math.max(x1, Math.min(24 * 60, Math.ceil(Math.max(it.fim, it.proj || 0) / 60) * 60));
    }
    const W = LARG - L - R;
    const x = (min) => L + ((Math.min(Math.max(min, x0), x1) - x0) / (x1 - x0)) * W;
    const abertas = itens.filter((i) => i.aberta);
    const fechadas = itens.filter((i) => !i.aberta);
    const grupos = [[hoje ? 'NO CLIENTE AGORA' : 'EM ABERTO', abertas], ['ENCERRADAS', fechadas]].filter(([, g]) => g.length);
    const altura = T + grupos.reduce((h, [, g]) => h + 22 + g.length * LINHA, 0) + 24;
    const svg = s('svg', { viewBox: `0 0 ${LARG} ${altura}`, class: 'gantt', role: 'group', 'aria-label': 'Linha do dia: uma barra por visita, da chegada à saída' });

    // grade de horas
    const passo = (x1 - x0) > 16 * 60 ? 180 : 120;
    for (let h = Math.ceil(x0 / passo) * passo; h <= x1; h += passo) {
      svg.append(s('line', { x1: x(h), x2: x(h), y1: T - 6, y2: altura - 20, class: 'g-grade' }),
        s('text', { x: x(h), y: 14, class: 'g-eixo', 'text-anchor': 'middle' }, `${String(h / 60).padStart(2, '0')}h`));
    }

    let y = T;
    for (const [titulo, lista] of grupos) {
      svg.append(s('text', { x: 6, y: y + 12, class: 'g-sep' }, `${titulo} · ${lista.length}`));
      y += 22;
      for (const it of lista) {
        const v = it.v;
        const g = s('g', { class: 'g-linha', tabindex: '0', role: 'button', 'aria-label': opcoes.rotulo ? opcoes.rotulo(v) : v.placa });
        const meio = y + LINHA / 2;
        g.append(s('rect', { x: 0, y, width: LARG, height: LINHA, class: 'g-fundo' }));
        g.append(s('text', { x: 6, y: meio + 4, class: 'g-placa' }, v.placa));
        const cli = (v.cliente || '').split(/\s+/).slice(0, 2).join(' ');
        g.append(s('text', { x: 78, y: meio + 4, class: 'g-cli' }, cli.length > 12 ? `${cli.slice(0, 11)}…` : cli));
        const by = meio - ALT / 2;
        const barra = (a, b, cls) => { if (b - a > 0.5) g.append(s('rect', { x: x(a), y: by, width: Math.max(1.5, x(b) - x(a)), height: ALT, rx: 2, class: cls })); };
        let fimTexto = it.fim;
        let texto = null, clsTexto = 'g-fim';
        if (it.aberta) {
          barra(it.ini, it.conta, 'g-nao');
          if (it.ponto3h !== null) {
            barra(it.conta, it.ponto3h, 'g-conta');
            barra(it.ponto3h, it.fim, 'g-cobra');
            texto = `+${dur((v.minutos_contados || 0) - limite)}`; clsTexto = 'g-fim-c';
          } else {
            barra(it.conta, it.fim, 'g-conta');
            if (it.proj !== null) {
              const p1 = Math.min(it.proj, x1);
              g.append(s('rect', { x: x(it.fim), y: by + 0.75, width: Math.max(0, x(p1) - x(it.fim)), height: ALT - 1.5, rx: 2, class: 'g-proj' }));
              if (it.proj <= x1) g.append(s('circle', { cx: x(it.proj), cy: meio, r: 3.5, class: 'g-marco' }));
              fimTexto = p1;
              texto = `3 h às ${hhmm(it.proj)}`; clsTexto = 'g-fim-a';
            }
          }
        } else {
          const sit = v.situacao;
          const cls = sit === 'motorista_sim' ? 'g-ok2' : sit === 'saida_email' ? 'g-conta g-apagada' : (v.minutos_contados >= opcoes.aviso ? 'g-quase' : 'g-ok');
          barra(it.ini, it.conta, 'g-nao');
          if (sit === 'saida_email' && it.ponto3h !== null) {
            barra(it.conta, it.ponto3h, cls);
            barra(it.ponto3h, it.fim, 'g-cobra');
            texto = `cobrada ${dur(v.minutos_cobrados || 0)}`; clsTexto = 'g-fim-c';
          } else {
            barra(it.conta, it.fim, cls);
            texto = sit === 'motorista_sim' ? `${dur(v.minutos_contados || 0)} · motorista`
              : v.minutos_contados >= opcoes.aviso ? `${dur(v.minutos_contados || 0)} · quase cobrou` : dur(v.minutos_contados || 0);
            clsTexto = v.minutos_contados >= opcoes.aviso && sit === 'saida_curta' ? 'g-fim-a' : 'g-fim';
          }
        }
        // começou antes do início do eixo (pernoite de outro dia)
        if (it.ini < x0) g.append(s('text', { x: L - 2, y: meio + 4, class: 'g-antes', 'text-anchor': 'end' }, '◂'));
        if (texto) {
          const tx = x(fimTexto) + 6;
          const cabe = tx + texto.length * 6.2 < LARG - 2;
          g.append(s('text', { x: cabe ? tx : x(it.ini) - 6, y: meio + 4, class: clsTexto, 'text-anchor': cabe ? 'start' : 'end' }, texto));
        }
        g.append(s('title', {}, opcoes.rotulo ? opcoes.rotulo(v) : v.placa));
        g.addEventListener('click', () => aoAbrir(v));
        g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); aoAbrir(v); } });
        svg.append(g);
        y += LINHA;
      }
    }
    if (agoraMin !== null && agoraMin >= x0 && agoraMin <= x1) {
      svg.append(s('line', { x1: x(agoraMin), x2: x(agoraMin), y1: T - 6, y2: altura - 18, class: 'g-agora' }),
        s('text', { x: x(agoraMin), y: altura - 4, class: 'g-agora-t', 'text-anchor': 'middle' }, `agora ${hhmm(agoraMin)}`));
    }
    return svg;
  }

  // barra empilhada simples: [{n, cls, rotulo}] -> div com spans proporcionais
  function empilhada(partes, total) {
    const box = document.createElement('div');
    box.className = 'empilhada';
    box.setAttribute('role', 'img');
    box.setAttribute('aria-label', partes.filter((p) => p.n).map((p) => `${p.n} ${p.rotulo}`).join(', '));
    for (const p of partes) {
      if (!p.n) continue;
      const sp = document.createElement('span');
      sp.className = p.cls;
      sp.style.flexGrow = String(p.n / total);
      sp.title = `${p.n} ${p.rotulo}`;
      box.append(sp);
    }
    return box;
  }

  /* Planta (vista de cima) da cerca do cliente com o trajeto, sem mapa de fundo (a CSP não deixa carregar mapa de
     fora). Projeção plana em metros em volta do cliente: basta para alguns quilômetros.
     opcoes: {alvos: [{forma, lat, lon, raio, poligono: [[lat, lon]...], nome}], posicoes: [{lat, lon, dentro, t}],
     cursor: índice ou null, zoom: 'cliente' (cerca + 400 m) | 'tudo' (todas as posições)} */
  function planta(opcoes) {
    const LARG = 640, ALT = 400, PAD = 28;
    const alvos = opcoes.alvos || [];
    const pos = (opcoes.posicoes || []).map((p, i) => ({ ...p, i })).filter((p) => p.lat !== null && p.lat !== undefined);
    const ref = alvos[0] || pos[0];
    const svg = s('svg', { viewBox: `0 0 ${LARG} ${ALT}`, class: 'planta', role: 'img' });
    if (!ref) { svg.append(s('text', { x: LARG / 2, y: ALT / 2, class: 'pl-vazio', 'text-anchor': 'middle' }, 'Sem coordenadas para desenhar')); return svg; }
    const R = 6371008.8, lat0 = ref.lat, lon0 = ref.lon, cos0 = Math.cos((lat0 * Math.PI) / 180);
    const xy = (lat, lon) => [((lon - lon0) * Math.PI / 180) * R * cos0, ((lat - lat0) * Math.PI / 180) * R];
    // caixa: cerca(s) com folga, ou tudo
    const caixa = [Infinity, Infinity, -Infinity, -Infinity];
    const incluir = ([x, y]) => { caixa[0] = Math.min(caixa[0], x); caixa[1] = Math.min(caixa[1], y); caixa[2] = Math.max(caixa[2], x); caixa[3] = Math.max(caixa[3], y); };
    const formas = alvos.map((a) => (a.poligono ? { a, pts: a.poligono.map(([la, lo]) => xy(la, lo)) } : { a, c: xy(a.lat, a.lon), r: a.raio || 0 }));
    if (opcoes.zoom === 'tudo' || !alvos.length) {
      pos.forEach((p) => incluir(xy(p.lat, p.lon)));
      formas.forEach((f) => (f.pts ? f.pts.forEach(incluir) : (incluir([f.c[0] - f.r, f.c[1] - f.r]), incluir([f.c[0] + f.r, f.c[1] + f.r]))));
    } else {
      formas.forEach((f) => (f.pts ? f.pts.forEach(incluir) : (incluir([f.c[0] - f.r, f.c[1] - f.r]), incluir([f.c[0] + f.r, f.c[1] + f.r]))));
      const folga = 400;
      caixa[0] -= folga; caixa[1] -= folga; caixa[2] += folga; caixa[3] += folga;
    }
    if (!Number.isFinite(caixa[0])) { caixa[0] = -200; caixa[1] = -200; caixa[2] = 200; caixa[3] = 200; }
    const lw = Math.max(80, caixa[2] - caixa[0]), lh = Math.max(80, caixa[3] - caixa[1]);
    const esc = Math.min((LARG - 2 * PAD) / lw, (ALT - 2 * PAD) / lh);
    const cx = (caixa[0] + caixa[2]) / 2, cy = (caixa[1] + caixa[3]) / 2;
    const px = ([x, y]) => [LARG / 2 + (x - cx) * esc, ALT / 2 - (y - cy) * esc];
    const clipId = `pl-clip-${Math.random().toString(36).slice(2, 8)}`;
    svg.append(s('defs', {}, s('clipPath', { id: clipId }, s('rect', { x: 0, y: 0, width: LARG, height: ALT }))));
    const g = s('g', { 'clip-path': `url(#${clipId})` });
    svg.append(s('rect', { x: 0, y: 0, width: LARG, height: ALT, class: 'pl-fundo' }), g);
    // grade de 100 m / 500 m
    const passoGrade = lw > 3000 ? 1000 : lw > 1200 ? 500 : 100;
    for (let x = Math.ceil(caixa[0] / passoGrade) * passoGrade; x <= caixa[2]; x += passoGrade) { const [a] = px([x, 0]); g.append(s('line', { x1: a, x2: a, y1: 0, y2: ALT, class: 'pl-grade' })); }
    for (let y = Math.ceil(caixa[1] / passoGrade) * passoGrade; y <= caixa[3]; y += passoGrade) { const [, b] = px([0, y]); g.append(s('line', { x1: 0, x2: LARG, y1: b, y2: b, class: 'pl-grade' })); }
    // cercas
    for (const f of formas) {
      if (f.pts) g.append(s('polygon', { points: f.pts.map((p) => px(p).map((v) => v.toFixed(1)).join(',')).join(' '), class: 'pl-cerca' }));
      else g.append(s('circle', { cx: px(f.c)[0], cy: px(f.c)[1], r: Math.max(2, f.r * esc), class: `pl-cerca${f.a.tipo === 'cadastro' ? ' pl-cadastro' : ''}` }));
    }
    // trajeto
    if (pos.length > 1) g.append(s('polyline', { points: pos.map((p) => px(xy(p.lat, p.lon)).map((v) => v.toFixed(1)).join(',')).join(' '), class: 'pl-linha' }));
    for (const p of pos) {
      const [a, b] = px(xy(p.lat, p.lon));
      g.append(s('circle', { cx: a, cy: b, r: 2.6, class: `pl-ponto ${p.dentro === true ? 'dentro' : p.dentro === false ? 'fora' : 'neutro'}` }));
    }
    if (pos.length) {
      const [a1, b1] = px(xy(pos[0].lat, pos[0].lon));
      g.append(s('text', { x: a1 + 6, y: b1 - 6, class: 'pl-rotulo' }, 'início'));
    }
    const atual = opcoes.cursor !== null && opcoes.cursor !== undefined ? pos.find((p) => p.i === opcoes.cursor) : null;
    if (atual) {
      const [a, b] = px(xy(atual.lat, atual.lon));
      g.append(s('circle', { cx: a, cy: b, r: 9, class: 'pl-cursor-halo' }), s('circle', { cx: a, cy: b, r: 5, class: 'pl-cursor' }));
    }
    // nomes das cercas
    for (const f of formas) {
      const [a, b] = f.pts ? px([f.pts.reduce((m, p) => m + p[0], 0) / f.pts.length, Math.max(...f.pts.map((p) => p[1]))]) : px([f.c[0], f.c[1] + f.r]);
      svg.append(s('text', { x: a, y: Math.max(14, b - 6), class: 'pl-nome', 'text-anchor': 'middle' }, f.a.nome || ''));
    }
    // escala e norte
    const larguraM = (LARG - 2 * PAD) / esc;
    const escala = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000].find((m) => m >= larguraM / 6) || 10000;
    const ew = escala * esc;
    svg.append(s('line', { x1: PAD, x2: PAD + ew, y1: ALT - 14, y2: ALT - 14, class: 'pl-escala' }),
      s('text', { x: PAD + ew / 2, y: ALT - 20, class: 'pl-rotulo', 'text-anchor': 'middle' }, escala >= 1000 ? `${escala / 1000} km` : `${escala} m`),
      s('text', { x: LARG - 18, y: 22, class: 'pl-norte', 'text-anchor': 'middle' }, 'N'),
      s('path', { d: `M ${LARG - 18} 28 l -5 12 l 5 -3 l 5 3 z`, class: 'pl-seta' }));
    svg.setAttribute('aria-label', `Planta da cerca com ${pos.length} posições do rastreador${atual ? `; posição marcada às ${String(atual.t).slice(11, 16)}` : ''}`);
    return svg;
  }

  // barras verticais por categoria, com pilha opcional: itens [{rotulo, partes: [{n, cls, nome}]}]
  function barras(itens, opcoes) {
    const o = opcoes || {};
    const LARG = 640, ALT = o.altura || 220, E = 34, D = 8, T = 16, B = 34;
    const max = Math.max(1, ...itens.map((it) => it.partes.reduce((sm, p) => sm + p.n, 0)));
    const passo = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500].find((v) => max / v <= 5) || Math.ceil(max / 5);
    const topo = Math.ceil(max / passo) * passo;
    const svg = s('svg', { viewBox: `0 0 ${LARG} ${ALT}`, class: 'barras', role: 'img', 'aria-label': o.rotulo || '' });
    const y = (v) => ALT - B - (v / topo) * (ALT - B - T);
    for (let v = 0; v <= topo; v += passo) {
      svg.append(s('line', { x1: E, x2: LARG - D, y1: y(v), y2: y(v), class: v === 0 ? 'br-eixo' : 'br-grade' }),
        s('text', { x: E - 6, y: y(v) + 4, class: 'br-eixo-t', 'text-anchor': 'end' }, o.formato ? o.formato(v) : String(v)));
    }
    const larg = (LARG - E - D) / itens.length;
    itens.forEach((it, i) => {
      const x = E + i * larg + larg * 0.18, w = larg * 0.64;
      let acum = 0;
      const total = it.partes.reduce((sm, p) => sm + p.n, 0);
      const g = s('g', {}, s('title', {}, `${it.rotulo}: ${it.partes.map((p) => `${o.formato ? o.formato(p.n) : p.n} ${p.nome}`).join(', ')}`));
      for (const p of it.partes) {
        if (!p.n) continue;
        g.append(s('rect', { x, y: y(acum + p.n), width: w, height: Math.max(0.5, y(acum) - y(acum + p.n)), class: p.cls }));
        acum += p.n;
      }
      if (total) g.append(s('text', { x: x + w / 2, y: y(total) - 4, class: 'br-valor', 'text-anchor': 'middle' }, o.formato ? o.formato(total) : String(total)));
      g.append(s('text', { x: x + w / 2, y: ALT - B + 16, class: 'br-rotulo', 'text-anchor': 'middle' }, it.rotulo));
      if (it.sub) g.append(s('text', { x: x + w / 2, y: ALT - B + 29, class: 'br-sub', 'text-anchor': 'middle' }, it.sub));
      svg.append(g);
    });
    return svg;
  }

  return { linhaDoDia, empilhada, minutos, planta, barras };
}());
