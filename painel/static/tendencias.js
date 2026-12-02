'use strict';
// Tendências: últimos dias (o que a V2 guarda) e cobranças por mês. Só leitura; os números vêm de /api/tendencias.
(function () {
  const $ = (id) => document.getElementById(id);
  const SEMANA = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];
  const MESES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];

  function el(tag, attrs, ...filhos) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') n.className = v;
      else if (k === 'text') n.textContent = v;
      else n.setAttribute(k, v === true ? '' : v);
    }
    for (const f of filhos.flat()) {
      if (f === null || f === undefined || f === false) continue;
      n.append(f instanceof Node ? f : document.createTextNode(String(f)));
    }
    return n;
  }
  function duracao(min) {
    const h = Math.floor(min / 60), m = Math.round(min % 60);
    return h ? `${h}h${String(m).padStart(2, '0')}` : `${m} min`;
  }
  const brl = (v) => Number(v).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL', maximumFractionDigits: 0 });
  const rotuloDia = (d) => { const [a, m, dd] = d.split('-').map(Number); return `${SEMANA[new Date(a, m - 1, dd).getDay()]} ${dd}`; };
  const sub = (id, partes) => $(id).replaceChildren(...partes.filter(Boolean).map(([t, c]) => el('span', { class: c || null, text: t })));

  function render(t) {
    const r = t.resumo;
    $('t-visitas').textContent = String(r.visitas);
    sub('t-visitas-sub', [[`${String(r.media_dia).replace('.', ',')} por dia em média`]]);
    $('t-acima').textContent = `${r.pct_acima_3h}%`;
    sub('t-acima-sub', [[`${r.acima_3h} de ${r.visitas} visitas`], r.motorista ? [`${r.motorista} motorista chamado`] : null]);
    $('t-media').textContent = duracao(r.media_contada);
    sub('t-media-sub', [['por visita, do início da contagem à saída']]);
    $('t-cobradas').textContent = r.minutos_cobrados ? duracao(r.minutos_cobrados) : '0';
    sub('t-cobradas-sub', [[`${t.por_dia.reduce((s, d) => s + d.cobradas, 0)} saídas cobradas`]]);
    const [a, b] = [t.dias[0], t.dias[t.dias.length - 1]];
    $('subtitulo').textContent = `${a.slice(8, 10)}/${a.slice(5, 7)} a ${b.slice(8, 10)}/${b.slice(5, 7)} · o que a V2 guarda (7 dias e hoje)`;

    // visitas por dia, empilhadas pelo desfecho
    $('g-dias').replaceChildren(Graficos.barras(t.por_dia.map((d, i) => ({
      rotulo: rotuloDia(d.dia), sub: i === t.por_dia.length - 1 ? 'hoje' : null,
      partes: [{ n: d.ate_3h, cls: 'g-ok', nome: 'até 3 h' }, { n: d.acima_3h, cls: 'g-cobra', nome: 'passaram de 3 h' },
        { n: d.motorista, cls: 'g-ok2', nome: 'motorista chamado' }],
    })), { rotulo: 'Visitas por dia, separadas por até 3 h, acima de 3 h e motorista chamado' }));

    // ranking de clientes: barra proporcional às horas contadas, com a parte acima de 3 h em destaque
    const max = Math.max(1, ...t.clientes.map((c) => c.minutos));
    $('g-clientes').replaceChildren(...(t.clientes.length ? t.clientes.map((c) => {
      const barra = el('span', { class: 'rk-barra' }, el('span', { class: 'rk-total' }));
      barra.firstChild.style.width = `${(c.minutos / max) * 100}%`;
      return el('li', { title: `${c.nome}: ${c.visitas} visitas, ${duracao(c.minutos)} contadas, média ${duracao(c.media)}, ${c.acima_3h} acima de 3 h` },
        el('span', { class: 'rk-nome', text: c.nome }),
        el('span', { class: 'rk-num' }, el('strong', { text: duracao(c.minutos) }), ` · ${c.visitas} visita${c.visitas === 1 ? '' : 's'} · média ${duracao(c.media)}`),
        barra,
        el('span', { class: `rk-acima${c.acima_3h ? '' : ' zero'}`, text: c.acima_3h ? `${c.acima_3h} acima de 3 h` : 'nenhuma acima de 3 h' }));
    }) : [el('li', { class: 'vazio', text: 'Sem visitas no período.' })]));

    // mapa de calor: dias × horas
    const maxC = Math.max(1, ...t.calor.flatMap((d) => d.horas));
    const nivel = (n) => (n === 0 ? 0 : Math.min(4, Math.ceil((n / maxC) * 4)));
    const tabela = el('table', { class: 'calor' },
      el('thead', {}, el('tr', {}, el('th', { scope: 'col', class: 'so-leitor', text: 'Dia' }),
        Array.from({ length: 24 }, (_, h) => el('th', { scope: 'col', text: h % 3 === 0 ? `${String(h).padStart(2, '0')}h` : '' })))),
      el('tbody', {}, t.calor.map((d) => el('tr', {}, el('th', { scope: 'row', text: rotuloDia(d.dia) }),
        d.horas.map((n, h) => el('td', { 'data-n': String(nivel(n)), title: `${rotuloDia(d.dia)}, ${String(h).padStart(2, '0')}h: ${n} chegada${n === 1 ? '' : 's'}` }, n ? String(n) : ''))))));
    $('g-calor').replaceChildren(tabela);

    // cobranças por mês (R$)
    const meses = t.cobrancas_mes;
    const semValor = meses.every((m) => !m.enviado && !m.validado);
    if (meses.length && semValor) {
      const aguardando = meses.reduce((s, m) => s + m.aguardando, 0);
      $('g-mes').replaceChildren(el('p', { class: 'vazio' }, el('strong', { text: 'Nenhuma cobrança validada ainda' }),
        aguardando ? `${aguardando} aguardando validação na tela de Cobranças.` : ''));
      return;
    }
    $('g-mes').replaceChildren(meses.length ? Graficos.barras(meses.map((m) => ({
      rotulo: `${MESES[Number(m.mes.slice(5, 7)) - 1]}/${m.mes.slice(2, 4)}`,
      sub: m.aguardando ? `${m.aguardando} aguardando` : `${m.n} cobrança${m.n === 1 ? '' : 's'}`,
      partes: [{ n: m.enviado, cls: 'g-cobra', nome: 'enviado' }, { n: m.validado, cls: 'g-conta', nome: 'validado, a enviar' }],
    })), { formato: (v) => brl(v), altura: 200, rotulo: 'Valor das cobranças por mês' })
      : el('p', { class: 'vazio', text: 'Ainda não há cobranças no histórico local.' }));
  }

  async function carregar() {
    try {
      const r = await fetch('/api/tendencias', { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (r.status === 401) { window.location.href = '/login'; return; }
      const j = await r.json();
      if (!r.ok) throw new Error(j.erro || `Erro ${r.status}`);
      $('erro').hidden = true;
      render(j);
    } catch (e) {
      $('erro').textContent = `Não consegui carregar: ${e.message}`;
      $('erro').hidden = false;
    }
  }
  carregar();
}());
