'use strict';
// Página "Paradas do veículo": placa + período (até 31 dias) → onde e por quanto tempo ficou parado.
// Os dados vêm prontos de /api/paradas (local de cada parada, visitas da V2, tempo por dia); aqui só filtra e desenha.
// Endereço da consulta: ?placa=&de=AAAA-MM-DD&ate=AAAA-MM-DD&min=15 (Copiar link abre a mesma tela).
(function () {
  const $ = (id) => document.getElementById(id);
  const DIA_MS = 86400000;
  const SEMANA = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];
  const PLACA = /^[A-Z0-9]{6,8}$/;
  const MAX_DIAS = 31;
  const LOCAIS_VISIVEIS = 8;
  const CAT_NOME = { cliente: 'Cliente', cadastro: 'Endereço cadastrado', base: 'Base', fora: 'Fora de cliente' };
  const TIPO_NOME = { cerca: 'Cerca do cliente', cliente: 'Endereço cadastrado', base: 'Base', referencia: 'Referência do rastreador',
    endereco: 'Endereço pelo rastreador', coordenada: 'Sem referência' };

  const CSRF = document.querySelector('main').dataset.csrf;
  const st = { dados: null, placa: '', de: '', ate: '', dias: 7, minimo: 15, cat: '', local: null, busca: '', todosLocais: false };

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
  const codPlaca = (t) => (t || '').replace(/[\s-]/g, '').toUpperCase();
  const placaBonita = (c) => (c.length === 7 && /^[A-Z]{3}/.test(c) ? `${c.slice(0, 3)}-${c.slice(3)}` : c);
  const ms = (t) => new Date(t).getTime();
  const p2 = (n) => String(n).padStart(2, '0');
  const diaIso = (d) => `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
  const deIso = (s) => { const [a, m, d] = s.split('-').map(Number); return new Date(a, m - 1, d); };
  const ddmm = (t) => { const d = new Date(t); return `${p2(d.getDate())}/${p2(d.getMonth() + 1)}`; };
  const hhmm = (t) => { const d = new Date(t); return `${p2(d.getHours())}:${p2(d.getMinutes())}`; };
  const localIso = (t) => { const d = new Date(t); return `${diaIso(d)}T${hhmm(d)}`; };
  function dur(min) {
    min = Math.max(0, Math.round(min));
    const d = Math.floor(min / 1440), h = Math.floor((min % 1440) / 60), m = min % 60;
    if (d) return `${d}d ${h}h${p2(m)}`;
    return h ? `${h}h${p2(m)}` : `${m} min`;
  }
  const soma = (lista) => lista.reduce((s, p) => s + p.min, 0);
  const rotuloDia = (s) => { const d = deIso(s); return `${SEMANA[d.getDay()]} ${p2(d.getDate())}/${p2(d.getMonth() + 1)}`; };
  // nome sem a forma jurídica (LTDA, S/A...), para caber
  const nomeCurto = (n) => (n || '').replace(/\s+(LTDA\.?|S\/A|S\.A\.?|SA|EIRELI|ME|EPP)\.?$/i, '').trim();
  const cidadeUf = (c, uf) => [c, uf].filter(Boolean).join('/');
  const catFiltro = (p) => (st.cat === 'fora' ? (p.categoria === 'fora' || p.categoria === 'cadastro') : p.categoria === st.cat);

  // ---------- período ----------
  function hojeIso() { return diaIso(new Date()); }
  function aplicarPreset(dias) {
    st.dias = dias;
    document.querySelectorAll('#pr-periodos button').forEach((b) => b.setAttribute('aria-pressed', String(Number(b.dataset.dias) === dias)));
    $('pr-datas').hidden = dias !== 0;
    if (dias) {
      const ate = new Date();
      const de = new Date(ate.getFullYear(), ate.getMonth(), ate.getDate() - (dias - 1));
      $('pr-de').value = diaIso(de);
      $('pr-ate').value = diaIso(ate);
    }
  }
  function presetDe(de, ate) {
    if (ate !== hojeIso()) return 0;
    const n = Math.round((deIso(ate) - deIso(de)) / DIA_MS) + 1;
    return [1, 7, 15, 31].includes(n) ? n : 0;
  }

  // ---------- placas recentes (as mesmas da tela Posição, só neste navegador) ----------
  function placasRecentes() {
    try { return JSON.parse(localStorage.getItem('posicao.placas') || '[]').filter((p) => PLACA.test(p)).slice(0, 8); } catch (e) { return []; }
  }
  function lembrarPlaca(cod) {
    try { localStorage.setItem('posicao.placas', JSON.stringify([cod, ...placasRecentes().filter((p) => p !== cod)].slice(0, 8))); } catch (e) { /* sem armazenamento */ }
    preencherPlacas();
  }
  function preencherPlacas() { $('pr-placas').replaceChildren(...placasRecentes().map((p) => el('option', { value: placaBonita(p) }))); }

  // ---------- consulta ----------
  function erroForm(texto) { $('pr-erro').textContent = texto || ''; $('pr-erro').hidden = !texto; }

  async function buscar() {
    erroForm('');
    $('erro').hidden = true;
    const cod = codPlaca($('pr-placa').value);
    if (!PLACA.test(cod)) { erroForm('Digite uma placa válida (ex.: ABC-1D23).'); $('pr-placa').focus(); return; }
    const de = $('pr-de').value, ate = $('pr-ate').value;
    if (!de || !ate) { erroForm('Escolha as duas datas.'); return; }
    if (ate < de) { erroForm('A data final precisa ser igual ou depois da inicial.'); return; }
    if ((deIso(ate) - deIso(de)) / DIA_MS + 1 > MAX_DIAS) { erroForm(`Escolha no máximo ${MAX_DIAS} dias.`); return; }
    $('pr-placa').value = placaBonita(cod);
    Object.assign(st, { placa: cod, de, ate, local: null, cat: '', todosLocais: false });
    guardarEndereco();
    const botao = document.querySelector('#pr-form button[type="submit"]');
    botao.disabled = true;
    botao.textContent = 'Buscando…';
    try {
      const r = await fetch(`/api/paradas?${new URLSearchParams({ placa: cod, de, ate })}`,
        { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      const j = await r.json().catch(() => ({ erro: `Erro ${r.status}.` }));
      if (!r.ok) throw new Error(j.erro || `Erro ${r.status}.`);
      st.dados = j;
      lembrarPlaca(cod);
      desenhar();
    } catch (e) {
      erroForm(e.message || 'Não consegui buscar as paradas.');
    } finally {
      botao.disabled = false;
      botao.textContent = 'Ver paradas';
    }
  }

  function guardarEndereco() {
    const q = new URLSearchParams({ placa: placaBonita(st.placa), de: st.de, ate: st.ate });
    if (st.minimo !== 15) q.set('min', String(st.minimo));
    history.replaceState(null, '', `${location.pathname}?${q}`);
  }

  // ---------- filtros ----------
  function textoDaParada(p) {
    const l = p.local;
    return [l.nome, l.cliente && l.cliente.nome, l.cliente && l.cliente.cod, l.cidade, l.uf, p.ref, p.perto && p.perto.nome,
      ...p.v2.flatMap((v) => [v.cliente, v.codcli, v.manifesto, v.documentos, v.operacao])].filter(Boolean).join(' ').toUpperCase();
  }
  // base = mínimo + busca (os números do topo); visiveis = base + categoria + local (lista, ranking)
  function filtradas() {
    const termos = st.busca.toUpperCase().split(/\s+/).filter(Boolean);
    const base = st.dados.paradas.filter((p) => p.min >= st.minimo && termos.every((t) => textoDaParada(p).includes(t)));
    const porCat = st.cat ? base.filter(catFiltro) : base;
    const visiveis = st.local ? porCat.filter((p) => p.local.chave === st.local) : porCat;
    return { base, porCat, visiveis };
  }

  // ---------- desenho ----------
  function desenhar() {
    const d = st.dados;
    $('pr-dica').hidden = true;
    $('pr-resultado').hidden = false;
    $('pr-excel').disabled = false;
    $('pr-link').disabled = false;
    const f = filtradas();
    cabecalho(d, f.base);
    indicadores(d, f.base);
    filtroAtivo();
    dias(d, f);
    locais(f.porCat);
    lista(f.visiveis);
  }

  function fimVisivel(d) { return Math.min(ms(d.fim), ms(d.agora)); }

  function cabecalho(d, base) {
    const total = soma(base);
    const placa = el('b', { class: 'placa', text: d.placa });
    const periodo = st.de === st.ate ? `em ${ddmm(d.inicio)}` : `de ${ddmm(d.inicio)} a ${ddmm(ms(d.fim) - 1)}`;
    const frase = base.length
      ? [placa, ` ficou parado ${dur(total)} ${periodo}, em ${base.length} ${base.length === 1 ? 'parada' : 'paradas'} de ${dur(st.minimo)} ou mais.`]
      : [placa, ` não teve parada de ${dur(st.minimo)} ou mais ${periodo}.`];
    const sub = [];
    const aberta = d.paradas.find((p) => p.aberta);
    if (aberta) {
      sub.push(el('span', { class: 'pr-agora', text: `Parado agora em ${aberta.local.nome}, desde ${ddmm(aberta.de) === ddmm(d.agora) ? hhmm(aberta.de) : `${ddmm(aberta.de)} ${hhmm(aberta.de)}`} (${dur((ms(d.agora) - ms(aberta.de)) / 60000)})` }));
    } else if (d.ultima) {
      sub.push(el('span', { text: `Última posição: ${ddmm(d.ultima.t)} ${hhmm(d.ultima.t)}${d.ultima.ref ? ` · ${d.ultima.ref}` : ''}${d.ultima.vel ? ` · andando a ${d.ultima.vel} km/h` : ''}` }));
    } else {
      sub.push(el('span', { class: 'pr-aviso', text: 'O rastreador não mandou nenhuma posição neste período.' }));
    }
    sub.push(el('span', { text: `${d.n_posicoes.toLocaleString('pt-BR')} posições do rastreador` }));
    if (d.cortado) sub.push(el('span', { class: 'pr-aviso', text: 'Período cortado: posições demais. Escolha um período menor.' }));
    $('pr-cabecalho').replaceChildren(el('p', { class: 'pr-frase' }, ...frase), el('p', { class: 'pr-cab-sub' }, ...sub));
  }

  function indicadores(d, base) {
    const periodoMin = Math.max(1, (fimVisivel(d) - ms(d.inicio)) / 60000);
    const de = (cat) => base.filter((p) => (cat === 'fora' ? p.categoria === 'fora' || p.categoria === 'cadastro' : p.categoria === cat));
    const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
    const total = soma(base);
    $('pr-total').textContent = dur(total);
    $('pr-total-sub').textContent = `${plural(base.length, 'parada', 'paradas')} · ${Math.round((total / periodoMin) * 100)}% do período`;
    const cli = de('cliente');
    const nCli = new Set(cli.map((p) => (p.local.cliente && p.local.cliente.cod) || (p.v2[0] && p.v2[0].codcli) || p.local.chave)).size;
    $('pr-cliente').textContent = dur(soma(cli));
    $('pr-cliente-sub').textContent = cli.length ? `${plural(cli.length, 'parada', 'paradas')} · ${plural(nCli, 'cliente', 'clientes')}` : 'nenhuma parada';
    const bas = de('base');
    $('pr-base').textContent = dur(soma(bas));
    $('pr-base-sub').textContent = bas.length ? plural(bas.length, 'parada', 'paradas') : 'nenhuma parada';
    const fora = de('fora');
    const cad = fora.filter((p) => p.categoria === 'cadastro').length;
    $('pr-fora').textContent = dur(soma(fora));
    $('pr-fora-sub').textContent = fora.length ? `${plural(fora.length, 'parada', 'paradas')}${cad ? ` · ${cad} em endereço cadastrado` : ''}` : 'nenhuma parada';
    document.querySelectorAll('.indicadores .indicador').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.cat === st.cat && !!st.cat)));
  }

  function filtroAtivo() {
    const box = $('pr-filtro-ativo');
    const partes = [];
    if (st.cat) partes.push(CAT_NOME[st.cat]);
    if (st.local) {
      const p = st.dados.paradas.find((x) => x.local.chave === st.local);
      partes.push(p ? p.local.nome : 'local');
    }
    box.hidden = !partes.length;
    if (!partes.length) return;
    box.replaceChildren(el('span', { text: `Só: ${partes.join(' · ')}` }),
      el('button', { type: 'button', 'aria-label': 'Tirar o filtro', title: 'Tirar o filtro', text: '×', onclick: () => { st.cat = ''; st.local = null; desenhar(); } }));
  }

  // ---------- dia a dia ----------
  function dias(d, f) {
    const box = $('pr-dias');
    const visiveis = new Set(f.visiveis);
    const fim = fimVisivel(d);
    const linhas = [...d.dias].reverse().map((dia) => {
      const ini = deIso(dia.dia).getTime(), fimDia = ini + DIA_MS;
      const pct = (t) => `${(((Math.min(fimDia, Math.max(ini, t)) - ini) / DIA_MS) * 100).toFixed(3)}%`;
      const larg = (a, b) => `${(((Math.min(fimDia, b) - Math.max(ini, a)) / DIA_MS) * 100).toFixed(3)}%`;
      const trilha = el('div', { class: 'pr-trilha' });
      for (const s of d.sem_sinal) {
        if (ms(s.ate) <= ini || ms(s.de) >= fimDia) continue;
        trilha.append(el('i', { class: 'pr-semsinal', style: null }));
        trilha.lastChild.style.left = pct(ms(s.de));
        trilha.lastChild.style.width = larg(ms(s.de), ms(s.ate));
      }
      let parado = 0;
      for (const p of f.base) {
        const a = ms(p.de), b = Math.max(ms(p.ate), a + 60000);
        if (b <= ini || a >= fimDia) continue;
        const apagado = !visiveis.has(p);
        if (!apagado) parado += (Math.min(fimDia, b) - Math.max(ini, a)) / 60000;
        const bloco = el('button', { type: 'button', class: `pr-bloco${apagado ? ' apagado' : ''}`, 'data-cat': p.categoria,
          title: `${hhmm(p.de)}–${hhmm(p.ate)} · ${dur(p.min)} · ${p.local.nome}`, 'aria-label': `Parada das ${hhmm(p.de)}, ${dur(p.min)}, ${p.local.nome}`,
          onclick: () => irPara(p) });
        bloco.style.left = pct(a);
        bloco.style.width = larg(a, b);
        trilha.append(bloco);
      }
      if (fim < fimDia) {  // depois de agora: ainda não aconteceu
        const resto = el('i', { class: 'pr-fora-periodo' });
        resto.style.left = pct(fim);
        resto.style.right = '0';
        trilha.append(resto);
      }
      const fds = [0, 6].includes(deIso(dia.dia).getDay());
      return el('div', { class: 'pr-dia', title: `${rotuloDia(dia.dia)}: rodou ${dur(dia.andando)}, parado ${dur(dia.parado)} no total (inclui paradas curtas)${dia.sem_sinal ? `, sem sinal ${dur(dia.sem_sinal)}` : ''}` },
        el('span', { class: `pr-dia-rot${fds ? ' fds' : ''}` }, el('span', { class: 'pr-sem', text: `${SEMANA[deIso(dia.dia).getDay()]} ` }), dia.dia.slice(8, 10) + '/' + dia.dia.slice(5, 7)), trilha,
        el('span', { class: 'pr-dia-tot' }, el('strong', { text: parado ? dur(parado) : '—' }), el('span', { text: ' parado' })));
    });
    const horas = el('div', {}, ...['0h', '6h', '12h', '18h', '24h'].map((h, i) => { const s = el('span', { text: h }); s.style.left = `${i * 25}%`; return s; }));
    box.replaceChildren(el('div', { class: 'pr-horas', 'aria-hidden': 'true' }, el('span'), horas, el('span')), ...linhas);
  }

  // ---------- onde ficou mais tempo ----------
  function subLocal(l) {
    const partes = [];
    if (l.tipo === 'cerca' && l.cliente && nomeCurto(l.cliente.nome).toUpperCase() !== nomeCurto(l.nome).toUpperCase()) partes.push(nomeCurto(l.cliente.nome));
    if (l.tipo !== 'cerca' && l.tipo !== 'base') partes.push(TIPO_NOME[l.tipo]);
    if (l.cidade || l.uf) partes.push(cidadeUf(l.cidade, l.uf));
    return partes.join(' · ');
  }
  function locais(lista) {
    const grupos = new Map();
    for (const p of lista) {
      const g = grupos.get(p.local.chave) || { local: p.local, total: 0, n: 0, cats: {}, ultima: p.de };
      g.total += p.min;
      g.n += 1;
      g.cats[p.categoria] = (g.cats[p.categoria] || 0) + p.min;
      if (p.de > g.ultima) g.ultima = p.de;
      grupos.set(p.local.chave, g);
    }
    const ordem = [...grupos.values()].sort((a, b) => b.total - a.total);
    const maior = ordem.length ? ordem[0].total : 1;
    const mostrar = st.todosLocais ? ordem : ordem.slice(0, LOCAIS_VISIVEIS);
    const itens = mostrar.map((g) => {
      const cat = Object.entries(g.cats).sort((a, b) => b[1] - a[1])[0][0];
      const barra = el('i', { 'data-cat': cat });
      barra.style.width = `${Math.max(2, (g.total / maior) * 100)}%`;
      return el('li', {}, el('button', { type: 'button', class: 'pr-local', 'aria-pressed': String(st.local === g.local.chave),
        onclick: () => { st.local = st.local === g.local.chave ? null : g.local.chave; desenhar(); } },
      el('span', { class: 'pr-local-nome' }, el('i', { class: 'pr-ponto', 'data-cat': cat }), el('span', { text: g.local.nome })),
      el('span', { class: 'pr-local-num' }, el('strong', { text: dur(g.total) }), ` · ${g.n}×`),
      el('span', { class: 'pr-local-sub', text: [subLocal(g.local), `última ${ddmm(g.ultima)}`].filter(Boolean).join(' · ') }),
      el('span', { class: 'pr-local-barra' }, barra)));
    });
    const box = $('pr-locais');
    box.replaceChildren(...(itens.length ? itens : [el('li', { class: 'vazio', text: 'Nenhuma parada com esses filtros.' })]));
    if (ordem.length > LOCAIS_VISIVEIS) {
      box.append(el('li', {}, el('button', { type: 'button', class: 'botao discreto pequeno pr-mais',
        text: st.todosLocais ? 'Mostrar menos' : `Ver todos (${ordem.length})`, onclick: () => { st.todosLocais = !st.todosLocais; locais(lista); } })));
    }
  }

  // ---------- lista ----------
  function linkMapa(p) {
    const q = new URLSearchParams({ placa: st.dados.placa, inicio: localIso(p.de) });
    if (!p.aberta) q.set('fim', localIso(Math.max(ms(p.ate), ms(p.de) + 60000)));
    const cli = (p.local.cliente && p.local.cliente.cod) || (p.v2[0] && p.v2[0].codcli);
    if (cli) q.set('cliente', String(cli));
    if (p.v2[0]) q.set('visita', String(p.v2[0].id));
    return `/posicao?${q}`;
  }
  function textoV2(v) {
    const op = v.operacao ? v.operacao[0].toUpperCase() + v.operacao.slice(1) : 'Visita';
    return [op, nomeCurto(v.cliente), v.documentos || (v.manifesto && !/^SEM MANIFESTO/i.test(v.manifesto) ? `manifesto ${v.manifesto}` : null)].filter(Boolean).join(' · ');
  }
  function item(p, maior) {
    const l = p.local;
    const mesmoDia = ddmm(p.de) === ddmm(p.ate);
    const hora = mesmoDia ? `${hhmm(p.de)} – ${hhmm(p.ate)}` : `${hhmm(p.de)} – ${ddmm(p.ate)} ${hhmm(p.ate)}`;
    const notas = [];
    if (p.aberta) notas.push('parado agora');
    if (p.comecou_antes) notas.push('já estava parado no início do período');
    if (!mesmoDia) notas.push('pernoite');
    const barra = el('i');
    barra.style.width = `${Math.max(3, (p.min / maior) * 100)}%`;
    const etiquetas = [
      ...p.v2.map((v) => el('span', { class: 'etiqueta', 'data-tom': 'acento', title: `Visita da V2 nº ${v.id}: ${v.cliente}${v.documentos ? ` · ${v.documentos}` : ''}`, text: `V2: ${textoV2(v)}` })),
      !p.ign_desligada ? el('span', { class: 'etiqueta', 'data-tom': 'aviso', title: 'Nenhuma posição da parada com a ignição desligada', text: 'motor ligado' }) : null,
      p.sem_sinal_min ? el('span', { class: 'etiqueta', title: 'O rastreador ficou sem mandar posição no meio da parada', text: `sem sinal ${dur(p.sem_sinal_min)}` }) : null,
    ].filter(Boolean);
    const sub = subLocal(l);
    const pista = !l.cliente && p.perto ? `Cliente cadastrado mais perto: ${nomeCurto(p.perto.nome)} (${p.perto.dist < 1000 ? `${p.perto.dist} m` : `${(p.perto.dist / 1000).toFixed(1).replace('.', ',')} km`})` : null;
    const node = el('article', { class: 'pr-item', 'data-cat': p.categoria, id: `pr-${ms(p.de)}` },
      el('div', { class: 'pr-hora' }, hora, notas.length ? el('small', { text: notas.join(' · ') }) : null),
      el('div', { class: 'pr-dur' }, el('strong', { text: dur(p.min) }), el('span', { class: 'pr-dur-barra' }, barra)),
      el('div', { class: 'pr-onde' },
        el('span', { class: 'pr-onde-nome' }, el('i', { class: 'pr-ponto', 'data-cat': p.categoria, title: CAT_NOME[p.categoria] }), el('span', { text: l.nome })),
        sub ? el('span', { class: 'pr-onde-sub', text: sub }) : null,
        pista ? el('span', { class: 'pr-onde-sub', text: pista }) : null,
        p.ref && l.tipo !== 'endereco' ? el('span', { class: 'pr-onde-ref', title: 'Referência do rastreador', text: p.ref }) : null,
        etiquetas.length ? el('div', { class: 'pr-etiquetas' }, ...etiquetas) : null),
      el('div', { class: 'pr-item-acoes' }, el('a', { class: 'botao pequeno', href: linkMapa(p), text: 'Ver no mapa' })));
    return node;
  }
  function lista(visiveis) {
    const box = $('pr-lista');
    $('pr-lista-nota').textContent = visiveis.length ? `${visiveis.length} ${visiveis.length === 1 ? 'parada' : 'paradas'} · ${dur(soma(visiveis))}` : '';
    if (!visiveis.length) {
      box.replaceChildren(el('p', { class: 'vazio', text: st.dados.paradas.length ? 'Nenhuma parada com esses filtros.' : 'Nenhuma parada de 5 min ou mais neste período.' }));
      return;
    }
    const maior = Math.max(...visiveis.map((p) => p.min));
    const porDia = new Map();
    for (const p of visiveis) {
      const k = p.de.slice(0, 10);
      if (!porDia.has(k)) porDia.set(k, []);
      porDia.get(k).push(p);
    }
    const blocos = [...porDia.keys()].sort().reverse().map((k) => {
      const ps = porDia.get(k);
      return [el('div', { class: 'pr-grupo-cab' }, el('strong', { text: rotuloDia(k) }),
        el('span', { text: `${ps.length} ${ps.length === 1 ? 'parada começou' : 'paradas começaram'} no dia · ${dur(soma(ps))} parado, contando cada parada inteira` })),
      ...ps.map((p) => item(p, maior))];
    });
    box.replaceChildren(...blocos.flat());
  }

  function irPara(p) {
    const n = document.getElementById(`pr-${ms(p.de)}`);
    if (!n) return;
    n.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'center' });
    n.classList.remove('destaque');
    void n.offsetWidth;  // reinicia a animação
    n.classList.add('destaque');
  }

  // ---------- planilha Excel (gerada no servidor com as paradas que estão na tela) ----------
  function textoFiltro() {
    const partes = [];
    if (st.cat) partes.push(CAT_NOME[st.cat]);
    if (st.local) {
      const p = st.dados.paradas.find((x) => x.local.chave === st.local);
      if (p) partes.push(p.local.nome);
    }
    if (st.busca) partes.push(`busca "${st.busca}"`);
    return partes.join(' · ');
  }
  async function baixarExcel() {
    if (!st.dados) return;
    const { visiveis } = filtradas();
    if (!visiveis.length) { window.Casca && Casca.aviso('Nenhuma parada com esses filtros para a planilha.', { tom: 'aviso' }); return; }
    const ini = ms(st.dados.inicio);
    const botao = $('pr-excel');
    botao.disabled = true;
    botao.textContent = 'Gerando…';
    try {
      const r = await fetch('/api/paradas/planilha', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': CSRF },
        body: JSON.stringify({ placa: st.dados.placa, de: st.de, ate: st.ate, minimo: st.minimo, filtro: textoFiltro(),
          inicios: visiveis.map((p) => Math.floor((ms(p.de) - ini) / 60000)) }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.erro || `Erro ${r.status}.`);
      }
      const blob = await r.blob();
      const a = el('a', { href: URL.createObjectURL(blob), download: `paradas_${st.dados.placa}_${st.de}_a_${st.ate}.xlsx` });
      document.body.append(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    } catch (e) {
      window.Casca && Casca.aviso(e.message || 'Não consegui gerar a planilha.', { tom: 'aviso', ms: 8000 });
    } finally {
      botao.disabled = false;
      botao.textContent = 'Exportar Excel';
    }
  }

  async function copiarLink() {
    try {
      await navigator.clipboard.writeText(location.href);
      window.Casca && Casca.aviso('Link copiado: abre esta mesma consulta.');
    } catch (e) {
      window.Casca && Casca.aviso('Não consegui copiar. Copie o endereço da barra do navegador.', { tom: 'aviso' });
    }
  }

  // ---------- eventos ----------
  $('pr-form').addEventListener('submit', (e) => { e.preventDefault(); buscar(); });
  document.querySelectorAll('#pr-periodos button').forEach((b) => b.addEventListener('click', () => {
    aplicarPreset(Number(b.dataset.dias));
    if (Number(b.dataset.dias) === 0) $('pr-de').focus();
    else if (PLACA.test(codPlaca($('pr-placa').value))) buscar();
  }));
  document.querySelectorAll('#pr-minimos button').forEach((b) => b.addEventListener('click', () => {
    st.minimo = Number(b.dataset.min);
    document.querySelectorAll('#pr-minimos button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
    if (st.dados) { guardarEndereco(); desenhar(); }
  }));
  document.querySelectorAll('.indicadores .indicador').forEach((b) => b.addEventListener('click', () => {
    st.cat = st.cat === b.dataset.cat ? '' : b.dataset.cat;
    st.local = null;
    desenhar();
  }));
  let espera = null;
  $('pr-busca').addEventListener('input', () => {
    clearTimeout(espera);
    espera = setTimeout(() => { st.busca = $('pr-busca').value.trim(); if (st.dados) desenhar(); }, 150);
  });
  $('pr-excel').addEventListener('click', baixarExcel);
  $('pr-link').addEventListener('click', copiarLink);

  // ---------- início: placa e período do endereço, se houver ----------
  preencherPlacas();
  const q = new URLSearchParams(location.search);
  const min = Number(q.get('min'));
  if ([5, 15, 30, 60, 180].includes(min)) {
    st.minimo = min;
    document.querySelectorAll('#pr-minimos button').forEach((x) => x.setAttribute('aria-pressed', String(Number(x.dataset.min) === min)));
  }
  const de = q.get('de'), ate = q.get('ate');
  if (de && ate && /^\d{4}-\d{2}-\d{2}$/.test(de) && /^\d{4}-\d{2}-\d{2}$/.test(ate)) {
    aplicarPreset(presetDe(de, ate));
    $('pr-de').value = de;
    $('pr-ate').value = ate;
  } else {
    aplicarPreset(7);
  }
  if (q.get('placa')) {
    $('pr-placa').value = q.get('placa');
    buscar();
  } else {
    $('pr-placa').focus();
  }
}());
