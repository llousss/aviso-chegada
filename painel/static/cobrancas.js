'use strict';
// Cobranças: bloqueios agrupados por causa, etapas com R$, lista por cliente (com seleção para validar em lote) e
// o detalhe em formato de recibo (valor, régua de "por que este valor", seções que abrem sob demanda e a ação
// principal fixa embaixo). Sem framework e sem HTML vindo do servidor: todo texto entra por textContent.
(function () {
  const $ = (id) => document.getElementById(id);
  const CSRF = document.querySelector('main').dataset.csrf;
  const STATUS = { pendente: 'Aguardando validação', validada: 'Validada', enviada: 'Enviada', descartada: 'Descartada' };
  const TITULO_LISTA = { pendente: 'Aguardando validação', validada: 'Validadas, a enviar', enviada: 'Enviadas', descartada: 'Descartadas', todas: 'Todas' };
  const TOM = { pendente: 'acento', validada: 'cobra', enviada: 'ok', descartada: null };
  const ACAO = { capturada: 'Capturada da V2', ajuste: 'Ajuste', erp: 'ERP relido', validada: 'Validada',
    validacao_desfeita: 'Validação desfeita', descartada: 'Descartada', restaurada: 'Restaurada', enviada: 'Enviada ao cliente',
    envio_teste: 'Envio de teste' };
  const ORIGEM_SAIDA = { DOC: 'pelo CT-e/OST', VIEW: 'pelo painel (view)', GPS: 'pelo rastreador', DUPLICADA: 'pelo outro registro',
    SEM_SINAL: 'pelo rastreador (antes da falha de sinal)' };
  const CARENCIA_MIN = 180;   // carência do Estadia (3 h): só para desenhar a régua; o valor vem do cálculo
  const DIAS_ANTIGA = 5;      // cobrança parada há mais que isso fica em destaque

  let filtro = 'pendente';
  let selecionada = null;
  let ultimaLista = [];
  let ordemVisivel = [];      // ids na ordem em que aparecem (J/K e "validar e ir para a próxima")
  let filtroBloqueio = null;  // {nome, ids:Set} quando a pessoa clica em "Ver" num bloqueio
  const marcadas = new Set(); // ids marcados para validar em lote
  let detalheAtual = null;
  let ultimosBloqueios = null; // grupos da última lista (códigos da mesma empresa juntos)
  let buscaTimer = null;

  // --- utilitários ---
  function el(tag, attrs, ...filhos) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
      else if (v === true) n.setAttribute(k, '');
      else n.setAttribute(k, v);
    }
    for (const f of filhos.flat()) {
      if (f === null || f === undefined || f === false) continue;
      n.append(f instanceof Node ? f : document.createTextNode(String(f)));
    }
    return n;
  }
  const brl = (v) => (v === null || v === undefined ? '—' : Number(v).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' }));
  const num = (v, casas = 2) => (v === null || v === undefined || v === '' ? '' : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: casas, maximumFractionDigits: casas }));
  const ms = (t) => (t ? new Date(t.replace(' ', 'T')).getTime() : NaN);
  function data(t) { // 'AAAA-MM-DD HH:MM:SS' → 'DD/MM/AAAA HH:MM'
    return t ? `${t.slice(8, 10)}/${t.slice(5, 7)}/${t.slice(0, 4)} ${t.slice(11, 16)}` : '—';
  }
  const curta = (t) => (t ? `${t.slice(8, 10)}/${t.slice(5, 7)} ${t.slice(11, 16)}` : '—');
  const paraInput = (t) => (t ? `${t.slice(0, 10)}T${t.slice(11, 16)}` : '');
  function horas(min) {
    if (min === null || min === undefined) return '—';
    const h = Math.floor(min / 60), m = Math.round(min % 60);
    return `${h}h${String(m).padStart(2, '0')}`;
  }
  const horasDec = (h) => (h ? horas(h * 60) : '0h00');
  const operacao = (op) => (op === 'CARGA' ? 'Carga' : 'Descarga');
  const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
  const SEMANA = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];
  const diaSemana = (t) => (t ? `${SEMANA[new Date(t.replace(' ', 'T')).getDay()]} ` : '');
  // dias de calendário desde a data (23/11 visto em 24/11 = "há 1 dia", qualquer que seja a hora)
  function idade(t) {
    if (!t) return null;
    const hoje = new Date();
    const d = Math.round((Date.UTC(hoje.getFullYear(), hoje.getMonth(), hoje.getDate())
      - Date.UTC(Number(t.slice(0, 4)), Number(t.slice(5, 7)) - 1, Number(t.slice(8, 10)))) / 86400000);
    if (Number.isNaN(d)) return null;
    return { dias: d, texto: d <= 0 ? 'hoje' : d === 1 ? 'há 1 dia' : `há ${d} dias` };
  }

  function mostrarErro(msg) {
    const p = $('erro');
    p.textContent = msg || '';
    p.hidden = !msg;
    if (msg) window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function api(url, corpo) {
    const opcoes = { credentials: 'same-origin', headers: { Accept: 'application/json' } };
    if (corpo !== undefined) {
      opcoes.method = 'POST';
      opcoes.headers['Content-Type'] = 'application/json';
      opcoes.headers['X-CSRF-Token'] = CSRF;
      opcoes.body = JSON.stringify(corpo);
    }
    const r = await fetch(url, opcoes);
    if (r.status === 401) { window.location.href = '/login'; throw new Error('Sessão expirada.'); }
    let dados = {};
    try { dados = await r.json(); } catch (e) { /* resposta sem JSON */ }
    if (!r.ok) throw new Error(dados.erro || `Erro ${r.status}`);
    return dados;
  }

  // ======================= topo da fila: bloqueios e etapas =======================
  function desenharBloqueios(b) {
    const caixa = $('bloqueios');
    if (!b || !b.total || !['pendente', 'todas'].includes(filtro)) { caixa.hidden = true; return; }
    const grupos = b.grupos;
    const semCadastro = grupos.filter((g) => g.tipo === 'sem_cadastro');
    $('bloq-titulo').textContent = `${plural(b.total, 'cobrança não pode', 'cobranças não podem')} ser validada${b.total === 1 ? '' : 's'}`;
    $('bloq-sub').textContent = semCadastro.length === grupos.length
      ? (grupos.length === 1 ? 'Motivo: o cliente não tem taxa cadastrada.' : `Todas pelo mesmo motivo: ${plural(grupos.length, 'cliente sem', 'clientes sem')} taxa cadastrada.`)
      : 'Resolva o motivo de cada grupo para liberar.';
    $('bloq-lista').replaceChildren(...grupos.map((g, i) => {
      const medidor = el('span', { class: 'medidor', 'aria-hidden': 'true' }, el('span'));
      medidor.firstChild.style.width = `${Math.max(4, (g.n / b.total) * 100)}%`;
      let acao;
      if (g.tipo === 'sem_cadastro') {
        const rotulo = g.codigos.length > 1 ? `Cadastrar com os ${g.codigos.length} códigos` : 'Cadastrar cliente';
        acao = el('a', { class: `botao pequeno${i === 0 ? ' primario' : ''}`, href: `/cobrancas/clientes#novo=${g.codigos.join(',')}`, text: rotulo });
      } else {
        acao = el('button', { type: 'button', class: 'botao pequeno', text: `Ver ${g.n === 1 ? 'a cobrança' : `as ${g.n}`}`,
          onclick: () => filtrarBloqueio(g) });
      }
      return el('li', { 'data-tipo': g.tipo },
        el('div', { class: 'bloq-nome' },
          el('strong', { text: g.tipo === 'sem_cadastro' ? g.nome : 'Pendência' }),
          g.tipo === 'sem_cadastro'
            ? el('span', { class: 'bloq-cod', text: g.codigos.map((c) => `cód. ${c}`).join(' · ') })
            : el('span', { class: 'bloq-motivo', text: g.nome })),
        medidor,
        el('span', { class: 'bloq-n', text: plural(g.n, 'cobrança', 'cobranças') }),
        acao);
    }));
    caixa.hidden = false;
  }

  function filtrarBloqueio(g) {
    filtroBloqueio = { nome: g.nome, ids: new Set(g.ids) };
    if (filtro !== 'pendente') { escolherEtapa('pendente'); return; }
    desenharLista();
    $('lista').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function desenharEtapas(contagem, totais) {
    const total = Object.values(contagem).reduce((s, n) => s + n, 0);
    for (const b of document.querySelectorAll('#etapas .etapa')) {
      const s = b.dataset.status;
      const n = s === 'todas' ? total : contagem[s];
      b.querySelector('.e-n').textContent = String(n ?? 0);
      const t = totais[s];
      let valor = '';
      if (s === 'pendente' && t) {
        valor = t.n === 0 ? 'nada na fila' : t.sem_valor === t.n ? 'valor após o cadastro'
          : `${brl(t.valor)}${t.sem_valor ? ` + ${t.sem_valor} sem valor` : ''}`;
      } else if (s === 'validada' && t) {
        valor = t.n ? brl(t.valor) : 'R$ 0,00';
      } else if (s === 'enviada' && totais.enviada_mes) {
        valor = `${brl(totais.enviada_mes.valor)} no mês`;
      }
      b.querySelector('.e-valor').textContent = valor;
      b.setAttribute('aria-pressed', String(s === filtro));
    }
  }

  function avisoEnvio(envio) {
    const p = $('aviso-envio');
    if (filtro !== 'validada' || !envio) { p.hidden = true; return; }
    if (envio.faltando && envio.faltando.length) {
      p.dataset.tom = 'aviso';
      p.textContent = 'O envio por e-mail ainda não está configurado no servidor: as validadas ficam aqui até o TI configurar. A planilha já pode ser baixada.';
    } else if (!envio.real) {
      p.dataset.tom = 'acento';
      p.textContent = `Modo validação: "Enviar" manda só para ${envio.teste.join(', ')}, com os destinatários reais citados no e-mail. Nada vai para o cliente.`;
    } else { p.hidden = true; return; }
    p.hidden = false;
  }

  // ======================= lista =======================
  async function carregarLista() {
    const busca = $('busca').value.trim();
    $('lista').setAttribute('aria-busy', 'true');
    try {
      const d = await api(`/api/cobrancas?status=${encodeURIComponent(filtro)}&busca=${encodeURIComponent(busca)}`);
      mostrarErro('');
      ultimaLista = d.cobrancas;
      desenharEtapas(d.contagem, d.totais);
      ultimosBloqueios = d.bloqueios;
      desenharBloqueios(d.bloqueios);
      avisoEnvio(d.envio);
      // marcadas que saíram da lista (validadas em outra tela, por exemplo) deixam de contar
      const presentes = new Set(ultimaLista.map((c) => c.id));
      for (const id of [...marcadas]) if (!presentes.has(id)) marcadas.delete(id);
      desenharLista();
    } catch (e) {
      mostrarErro(e.message);
    } finally {
      $('lista').removeAttribute('aria-busy');
    }
  }

  const pronta = (c) => c.status === 'pendente' && !c.pendencias;
  const nomeGrupo = (c) => c.cliente_cadastro || c.pagador || c.cliente || 'Pagador não identificado';

  function visiveis() {
    return filtroBloqueio ? ultimaLista.filter((c) => filtroBloqueio.ids.has(c.id)) : ultimaLista;
  }

  function itemLista(c) {
    const id = idade(c.saida);
    const antiga = id && id.dias >= DIAS_ANTIGA && ['pendente', 'validada'].includes(c.status);
    let valor;
    if (c.total_icms !== null && c.total_icms !== undefined && !c.pendencias) {
      valor = el('span', { class: 'ci-valor' }, el('strong', { text: brl(c.total_icms) }),
        el('small', { text: [c.horas_excedentes ? `${horasDec(c.horas_excedentes)} exc.` : null,
          c.pernoites ? plural(c.pernoites, 'pernoite', 'pernoites') : null].filter(Boolean).join(' · ') || 'sem excedente' }));
    } else {
      const semCad = c.pendencia && c.pendencia.startsWith('Pagador sem cadastro');
      valor = el('span', { class: 'ci-valor' }, el('span', { class: 'etiqueta', 'data-tom': 'perigo', title: c.pendencia || '', text: semCad ? 'sem cadastro' : 'pendência' }));
    }
    const marcas = [];
    if (filtro === 'todas') marcas.push(el('span', { class: 'pill', 'data-tom': TOM[c.status], text: c.status_texto }));
    if (c.avisos && !c.pendencias) marcas.push(el('span', { class: 'etiqueta', 'data-tom': 'aviso', text: plural(c.avisos, 'aviso', 'avisos') }));
    if (c.layout === 'DETALHADO') marcas.push(el('span', { class: 'etiqueta', text: 'layout Detalhado' }));
    const caixa = pronta(c) ? el('input', {
      type: 'checkbox', class: 'ci-marca', checked: marcadas.has(c.id), 'aria-label': `Marcar ${c.placa} para validar em lote`,
      onchange: (ev) => { if (ev.target.checked) marcadas.add(c.id); else marcadas.delete(c.id); desenharLote(); },
    }) : el('span', { class: 'ci-marca-vazia', 'aria-hidden': 'true' });
    return el('li', { class: 'cob-item', 'data-id': c.id, 'aria-current': c.id === selecionada ? 'true' : null },
      caixa,
      el('button', { type: 'button', class: 'ci-abrir', onclick: () => abrir(c.id) },
        el('span', { class: 'ci-l1' }, el('span', { class: 'placa', text: c.placa }),
          el('span', { class: 'ci-onde', text: ` · ${operacao(c.operacao)} em ${c.cliente || '?'}` })),
        el('span', { class: 'ci-l2' },
          el('span', { text: `saída ${curta(c.saida)}` }),
          id ? el('span', { class: antiga ? 'ci-antiga' : null, text: id.texto }) : null,
          marcas.length ? el('span', { class: 'ci-marcas' }, marcas) : null),
        valor));
  }

  function desenharLista() {
    const lista = visiveis();
    $('lista-titulo').textContent = TITULO_LISTA[filtro];
    $('lista-n').textContent = String(lista.length);
    $('filtro-bloq').hidden = !filtroBloqueio;
    if (filtroBloqueio) $('filtro-bloq-txt').textContent = `Só as travadas por: ${filtroBloqueio.nome}`;
    // agrupa por cliente (o cadastro, ou o nome do pagador), maior grupo primeiro
    const grupos = new Map();
    for (const c of lista) {
      const k = nomeGrupo(c);
      if (!grupos.has(k)) grupos.set(k, []);
      grupos.get(k).push(c);
    }
    const ordenados = [...grupos.entries()].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
    ordemVisivel = ordenados.flatMap(([, cs]) => cs.map((c) => c.id));
    $('lista').replaceChildren(...ordenados.map(([nome, cs]) => {
      const soma = cs.reduce((s, c) => s + (c.pendencias || c.total_icms == null ? 0 : c.total_icms), 0);
      const semValor = cs.filter((c) => c.pendencias || c.total_icms == null).length;
      return el('section', { class: 'cob-grupo-cli' },
        el('h3', {}, el('span', { class: 'cg-nome', text: nome }), el('span', { class: 'cg-n', text: String(cs.length) }),
          el('span', { class: 'cg-soma', text: semValor === cs.length ? 'sem valor' : brl(soma) })),
        el('ul', {}, cs.map(itemLista)));
    }));
    const vazio = lista.length === 0;
    $('vazio').hidden = !vazio;
    if (vazio) {
      $('vazio').replaceChildren(el('strong', { text: filtro === 'pendente' ? 'Nada aguardando validação' : 'Nenhuma cobrança aqui' }),
        $('busca').value.trim() ? 'Nenhuma cobrança bate com a busca.' : filtro === 'pendente' ? 'As saídas cobradas novas da V2 entram sozinhas a cada 10 min.' : '');
    }
    const prontas = lista.filter(pronta);
    $('sel-todas-rotulo').hidden = prontas.length < 2;
    $('sel-todas').checked = prontas.length > 0 && prontas.every((c) => marcadas.has(c.id));
    desenharLote();
  }

  function desenharLote() {
    const itens = ultimaLista.filter((c) => marcadas.has(c.id));
    $('lote').hidden = itens.length === 0;
    if (!itens.length) return;
    const soma = itens.reduce((s, c) => s + (c.total_icms || 0), 0);
    $('lote-txt').replaceChildren(el('strong', { text: plural(itens.length, 'marcada', 'marcadas') }), ` · ${brl(soma)}`);
    $('lote-validar').textContent = `Validar ${itens.length}`;
  }

  async function validarLote() {
    const ids = [...marcadas];
    if (!ids.length) return;
    $('lote-validar').disabled = true;
    try {
      const r = await api('/api/cobrancas/validar-lote', { ids });
      marcadas.clear();
      if (r.validadas.length) {
        Casca.aviso(`${plural(r.validadas.length, 'cobrança validada', 'cobranças validadas')}.`, {
          acao: { texto: 'Desfazer', fazer: () => desfazerVarias(r.validadas) } });
      }
      if (r.recusadas.length) Casca.aviso(`${plural(r.recusadas.length, 'não foi validada', 'não foram validadas')}: ${r.recusadas[0].erro}`, { tom: 'perigo', ms: 8000 });
      await carregarLista();
      Casca.atualizarMenu();
      if (selecionada && r.validadas.includes(selecionada)) await abrir(selecionada);
    } catch (e) {
      mostrarErro(e.message);
    } finally {
      $('lote-validar').disabled = false;
    }
  }

  async function desfazerVarias(ids) {
    for (const id of ids) {
      try { await api(`/api/cobrancas/${id}/desfazer`, {}); } catch (e) { mostrarErro(e.message); break; }
    }
    Casca.aviso('Validação desfeita.');
    await carregarLista();
    Casca.atualizarMenu();
    if (selecionada) await abrir(selecionada);
  }

  function marcarAtual() {
    for (const li of document.querySelectorAll('.cob-item')) {
      if (Number(li.dataset.id) === selecionada) li.setAttribute('aria-current', 'true'); else li.removeAttribute('aria-current');
    }
  }

  // ======================= detalhe =======================
  async function abrir(id, opcoes) {
    selecionada = id;
    marcarAtual();
    const caixa = $('detalhe');
    caixa.setAttribute('aria-busy', 'true');
    try {
      const d = await api(`/api/cobrancas/${id}`);
      detalheAtual = d;
      desenharDetalhe(d, opcoes || {});
    } catch (e) {
      caixa.replaceChildren(el('p', { class: 'erro-geral', text: e.message }));
    } finally {
      caixa.removeAttribute('aria-busy');
    }
    const li = document.querySelector(`.cob-item[data-id="${id}"]`);
    if (li) li.scrollIntoView({ block: 'nearest' });
    if (window.matchMedia('(max-width: 900px)').matches && !(opcoes && opcoes.semRolar)) caixa.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function info(rotulo, valor, extra) {
    return el('div', { class: 'cob-info' }, el('dt', { text: rotulo }), el('dd', {}, valor === null || valor === undefined || valor === '' ? '—' : valor, extra || null));
  }

  function totalDe(d) {
    const c = d.cobranca;
    const t = d.calculo.totais;
    if (c.total !== null && c.total !== undefined && c.status !== 'pendente') return c.total;
    return t && !d.calculo.pendencias.length ? t.total_icms : null;
  }

  // ação no servidor e recarrega lista + detalhe; devolve true se deu certo
  async function acao(id, nome, corpo, depois) {
    try {
      const r = await api(`/api/cobrancas/${id}/${nome}`, corpo || {});
      mostrarErro('');
      if (depois) await depois(r);
      else { await carregarLista(); await abrir(id, { semRolar: true }); }
      Casca.atualizarMenu();
      return true;
    } catch (e) {
      mostrarErro(e.message);
      return false;
    }
  }

  function proximaDepois(id) {
    const i = ordemVisivel.indexOf(id);
    return ordemVisivel.slice(i + 1).find((x) => x !== id) || ordemVisivel.slice(0, Math.max(0, i)).reverse().find((x) => x !== id) || null;
  }

  async function validarEProxima(d) {
    const c = d.cobranca;
    const proxima = proximaDepois(c.id);
    const total = totalDe(d);
    await acao(c.id, 'validar', {}, async () => {
      Casca.aviso(`${c.placa} validada · ${brl(total)}`, { acao: { texto: 'Desfazer', fazer: () => acao(c.id, 'desfazer') } });
      await carregarLista();
      if (proxima && ultimaLista.some((x) => x.id === proxima)) await abrir(proxima, { semRolar: true });
      else { selecionada = null; detalheAtual = null; $('detalhe').replaceChildren(el('div', { class: 'vazio cob-dica' }, el('strong', { text: 'Fila em dia' }), 'Não há mais cobranças nesta etapa.')); }
    });
  }

  function pedirEnvio(d) {
    const para = d.destinatarios.para.join(', ');
    $('d-enviar-titulo').textContent = d.envio.real ? 'Enviar ao cliente' : 'Enviar (modo validação)';
    $('d-enviar-txt').textContent = d.envio.real
      ? `A planilha de ${d.cobranca.placa} (${brl(totalDe(d))}) vai para ${para}.`
      : `Modo validação: o e-mail vai só para ${para}, com os destinatários reais citados no corpo. Nada vai para o cliente.`;
    $('d-enviar-ok').textContent = d.envio.real ? 'Enviar ao cliente' : 'Enviar teste';
    $('d-enviar').dataset.id = String(d.cobranca.id);
    $('d-enviar').showModal();
  }

  // barra fixa embaixo do detalhe: a ação principal e, quando não dá, o motivo escrito no lugar
  function barraAcoes(d) {
    const c = d.cobranca;
    const calc = d.calculo;
    const esquerda = [];
    const direita = [];
    const baixar = (rotulo) => el('a', { class: 'botao', href: `/cobrancas/${c.id}/planilha`, text: rotulo });
    if (c.status === 'pendente') {
      esquerda.push(el('button', { type: 'button', class: 'botao discreto', text: 'Descartar…', onclick: () => pedirDescarte(c.id) }));
      if (calc.pendencias.length && c.codpag && calc.pendencias[0].startsWith('Pagador sem cadastro')) {
        direita.push(el('span', { class: 'acoes-motivo', text: 'Para validar: o cliente precisa de taxa cadastrada.' }));
        const grupo = ((ultimosBloqueios && ultimosBloqueios.grupos) || []).find((g) => g.tipo === 'sem_cadastro' && g.ids.includes(c.id));
        const codigos = grupo ? grupo.codigos : [c.codpag];
        direita.push(el('a', { class: 'botao primario', href: `/cobrancas/clientes#novo=${codigos.join(',')}`,
          text: codigos.length > 1 ? `Cadastrar com os ${codigos.length} códigos` : 'Cadastrar cliente' }));
      } else if (calc.pendencias.length) {
        direita.push(el('span', { class: 'acoes-motivo', text: `Para validar: ${calc.pendencias[0]}` }));
      } else {
        direita.push(baixar('Baixar rascunho'));
        direita.push(el('button', { type: 'button', class: 'botao cobra', 'aria-keyshortcuts': 'V', onclick: () => validarEProxima(d) },
          'Validar e ir para a próxima ', el('kbd', { text: 'V' })));
      }
    } else if (c.status === 'validada') {
      esquerda.push(el('button', { type: 'button', class: 'botao discreto', text: 'Desfazer validação', onclick: () => acao(c.id, 'desfazer') }));
      direita.push(baixar('Baixar planilha'));
      const falta = d.envio.faltando.length ? 'o envio ainda não está configurado no servidor'
        : d.envio.real && !d.destinatarios.reais.length ? 'o cliente não tem e-mail de cobrança (Clientes)' : null;
      if (falta) direita.push(el('span', { class: 'acoes-motivo', text: `Não dá para enviar: ${falta}.` }));
      else direita.push(el('button', { type: 'button', class: 'botao cobra', text: d.envio.real ? 'Enviar ao cliente' : 'Enviar (teste)', onclick: () => pedirEnvio(d) }));
    } else if (c.status === 'enviada') {
      direita.push(baixar('Baixar planilha enviada'));
    } else if (c.status === 'descartada') {
      direita.push(el('button', { type: 'button', class: 'botao', text: 'Restaurar para a fila', onclick: () => acao(c.id, 'restaurar') }));
    }
    return el('div', { class: 'cob-acoes-fixas' }, el('div', { class: 'ca-esq' }, esquerda), el('div', { class: 'ca-dir' }, direita));
  }

  function avisos(calc) {
    const itens = [
      ...calc.pendencias.map((t) => el('li', { 'data-nivel': 'perigo', text: t })),
      ...calc.avisos.map((t) => el('li', { 'data-nivel': 'aviso', text: t })),
    ];
    return itens.length ? el('ul', { class: 'cob-avisos' }, itens) : null;
  }

  // --- "por que este valor": régua chegada → início da contagem → carência de 3 h → cobrado → saída ---
  function regua(d) {
    const c = d.cobranca;
    const calc = d.calculo;
    const visita = c.operacao === 'CARGA' ? 'carga' : 'descarga';
    const per = (calc.periodos || {})[visita] || [];
    const ini = ms(per[0] || c.chegada);
    const fim = ms(per[1] || c.saida);
    if (Number.isNaN(ini) || Number.isNaN(fim) || fim <= ini) return null;
    const cont = calc.contagem && calc.contagem[visita];
    if (cont && cont.pausas && cont.pausas.length) return null;  // atravessou o domingo: a régua simples enganaria
    const inicio = Math.min(fim, Math.max(ini, cont && cont.inicio ? ms(cont.inicio) : ini));
    const carencia = Math.min(fim, inicio + CARENCIA_MIN * 60000);
    const total = fim - ini;
    const hh = (t) => new Date(t).toTimeString().slice(0, 5);
    const pedacos = [
      ['nao', inicio - ini, 'não conta'],
      ['carencia', carencia - inicio, 'carência 3 h'],
      ['cobrado', fim - carencia, `cobrado ${horas((fim - carencia) / 60000)}`],
    ].filter(([, dur]) => dur > 0);
    const barra = el('div', { class: 'regua-barra', role: 'img',
      'aria-label': `Chegada ${data(per[0] || c.chegada)}, contagem a partir das ${hh(inicio)}, carência até ${hh(carencia)}, saída ${data(per[1] || c.saida)}` },
    pedacos.map(([cls, dur, txt]) => {
      const s = el('span', { class: `rg-${cls}`, title: `${txt} (${horas(dur / 60000)})` }, el('span', { text: txt }));
      s.style.flexGrow = String(dur / total);
      return s;
    }));
    const marcas = [[0, `${hh(ini)} chegada`]];
    if (inicio > ini) marcas.push([(inicio - ini) / total, `${hh(inicio)} conta`]);
    if (carencia < fim) marcas.push([(carencia - ini) / total, hh(carencia)]);
    marcas.push([1, `${hh(fim)} saída`]);
    const rotulos = el('div', { class: 'regua-horas', 'aria-hidden': 'true' }, marcas.map(([p, txt], i) => {
      const s = el('span', { text: txt, class: i === 0 ? 'ini' : i === marcas.length - 1 ? 'fim' : null });
      s.style.left = `${p * 100}%`;
      return s;
    }));
    return el('div', { class: 'regua' }, barra, rotulos);
  }

  function conta(d) {
    const calc = d.calculo;
    const t = calc.totais;
    if (!t) return null;
    const linhas = [];
    const taxa = calc.taxa_hora ? `${brl(calc.taxa_hora)}/h${calc.taxa_origem ? ` · ${calc.taxa_origem}` : ''}` : 'sem taxa';
    linhas.push(['Taxa por hora', taxa]);
    if (t.carga) linhas.push([`Carga · ${horasDec(t.horas_carga)} excedentes`, brl(t.carga)]);
    if (t.descarga) linhas.push([`Descarga · ${horasDec(t.horas_descarga)} excedentes`, brl(t.descarga)]);
    if (t.pernoites) linhas.push([plural(t.pernoites, 'pernoite (22h–06h, pelo frete peso)', 'pernoites (22h–06h, pelo frete peso)'), 'incluído acima']);
    linhas.push(['Total sem ICMS', brl(t.total)]);
    return el('dl', { class: 'conta' }, linhas.map(([k, v]) => el('div', {}, el('dt', { text: k }), el('dd', { text: v }))),
      el('div', { class: 'conta-total' }, el('dt', { text: 'Total com ICMS' }), el('dd', { text: brl(t.total_icms) })));
  }

  function blocoValor(d) {
    const calc = d.calculo;
    if (!calc.totais) {
      return el('section', { class: 'cob-porque' }, el('h3', { text: 'Por que este valor' }),
        el('p', { class: 'sub', text: 'O cálculo aparece quando as pendências acima forem resolvidas.' }));
    }
    return el('section', { class: 'cob-porque' }, el('h3', { text: 'Por que este valor' }), regua(d), conta(d),
      el('p', { class: 'sub', text: 'A régua mostra o período da visita; o valor segue a regra do Estadia (carência de 3 h e pernoite).' }));
  }

  // datas programadas dos documentos (coleta ou entrega), sem repetir
  function programadas(d, campo) {
    if (!d.erp) return null;
    const v = [...new Set(d.erp.documentos.map((x) => x[campo]).filter(Boolean))];
    return v.length ? v.map((t) => `${diaSemana(t)}${data(t)}`).join(', ') : 'não encontrada no ERP';
  }

  // a visita na página Posição (modo visita): GPS, cerca e V2 lado a lado, da chegada −30 min à saída +30 min
  function linkGps(c) {
    if (!c.placa || !c.chegada) return null;
    const hm = (t) => String(t).replace(' ', 'T').slice(0, 16);
    const q = new URLSearchParams({ placa: c.placa.replace(/[\s-]/g, ''), inicio: hm(c.chegada) });
    if (c.saida) q.set('fim', hm(c.saida));
    if (c.codcli) q.set('cliente', String(c.codcli));
    return el('a', { class: 'cob-link-gps', href: `/posicao?${q}`, text: 'Conferir no GPS (página Posição) ›' });
  }

  function blocoVisita(d) {
    const c = d.cobranca;
    const calc = d.calculo;
    const visita = c.operacao === 'CARGA' ? 'carga' : 'descarga';
    const cont = calc.contagem && calc.contagem[visita];
    const vei = calc.veiculo || {};
    const placas = [vei.placa, vei.placa2].filter(Boolean).join(' + ');
    return el('div', { class: 'cob-cartoes' },
      el('section', { class: 'cob-cartao' }, el('h4', { text: 'Visita (V2)' }), el('dl', {},
        info('Chegada', diaSemana(c.chegada) + data(c.chegada)),
        info('Saída', diaSemana(c.saida) + data(c.saida), c.origem_saida ? el('span', { class: 'sub', text: ` ${ORIGEM_SAIDA[c.origem_saida] || c.origem_saida}` }) : null),
        cont ? info('Conta a partir de', diaSemana(cont.inicio) + data(cont.inicio), el('span', { class: 'sub', text: ` (${cont.motivo})` })) : null,
        cont && cont.pausas.length ? info('Não conta (domingo)', cont.pausas.map(([a, b]) => `${data(a)} a ${data(b)}`).join('; ')) : null,
        info('Tempo contado pela V2', horas(c.minutos_v2)),
        info('Manifesto', c.manifesto)),
      linkGps(c)),
      el('section', { class: 'cob-cartao' }, el('h4', { text: 'Documentos (ERP)' }), d.erp ? el('dl', {},
        info(d.erp.doc_type === 'CTE' ? 'CT-e' : 'OST', d.erp.documentos.map((x) => `${x.tipo === 'CTE' ? 'CT-e' : 'OST'} ${x.numero}`).join(', ')),
        info('NF', d.erp.item.NOTA_FISCAL),
        info('OT', d.erp.item.NUM_OT),
        info('Produto', d.erp.item.DESCRICAO_PRODUTO),
        info('Carregamento', d.erp.remetente),
        info('Destino', d.erp.destino),
        info(c.operacao === 'CARGA' ? 'Coleta programada' : 'Entrega programada', programadas(d, c.operacao === 'CARGA' ? 'coleta_prog' : 'entrega_prog')),
        info('Frete peso (pernoite = 40% × 0,88)', d.erp.frete_peso ? brl(d.erp.frete_peso) : null)) : el('p', { class: 'sub', text: 'Sem dados do ERP.' })),
      el('section', { class: 'cob-cartao' }, el('h4', { text: 'Cobrança' }), el('dl', {},
        info('Pagador', c.codpag ? `${c.pagador || ''} (${c.codpag})` : 'não identificado'),
        info('Veículo', placas ? `${vei.tipo_texto || 'tipo não identificado'} · ${placas}` : null,
          el('span', { class: 'sub', text: vei.origem ? ` (${vei.origem})` : '' })),
        info('Layout', d.layouts[calc.layout] || calc.layout))));
  }

  function campo(rotulo, input, ajuda) {
    const id = `f-${input.name}`;
    input.id = id;
    return el('div', { class: 'cob-campo' }, el('label', { for: id, text: rotulo }), input, ajuda ? el('span', { class: 'sub', text: ajuda }) : null);
  }

  function formAjustes(d) {
    const c = d.cobranca;
    const aj = d.ajustes || {};
    const calc = d.calculo;
    const per = calc.periodos;
    const editavel = c.status === 'pendente';
    const visita = c.operacao === 'CARGA' ? 'carga' : 'descarga';
    const outro = visita === 'carga' ? 'descarga' : 'carga';
    const dt = (name, valor) => el('input', { type: 'datetime-local', name, value: paraInput(valor), step: '60', disabled: !editavel });
    const form = el('form', { class: 'cob-form', novalidate: true });
    const layout = el('select', { name: 'layout', disabled: !editavel },
      el('option', { value: '', text: 'Do cadastro do cliente' }),
      Object.entries(d.layouts).map(([k, v]) => el('option', { value: k, text: v, selected: aj.layout === k })));
    const sugestoes = el('select', { name: 'sugestao', disabled: !editavel, 'aria-label': 'Taxas do Estadia' },
      el('option', { value: '', text: 'Taxas do Estadia…' }),
      d.taxas.map(([nome, valor, lay]) => el('option', { value: `${valor}|${lay}`, text: `${nome} (${brl(valor)})` })));
    const taxa = el('input', { name: 'taxa_hora', inputmode: 'decimal', value: aj.taxa_hora ? num(aj.taxa_hora) : '', placeholder: calc.taxa_hora ? num(calc.taxa_hora) : 'sem cadastro', disabled: !editavel });
    sugestoes.addEventListener('change', () => {
      if (!sugestoes.value) return;
      const [v, l] = sugestoes.value.split('|');
      taxa.value = num(v);
      layout.value = l;
      sugestoes.value = '';
    });
    form.append(
      el('fieldset', { class: 'cob-grupo' }, el('legend', { text: `Período da ${visita} (V2)` }),
        campo('Chegada', dt('chegada', aj.chegada || c.chegada)),
        campo('Saída', dt('saida', aj.saida || c.saida))),
      el('fieldset', { class: 'cob-grupo' }, el('legend', { text: `Período da ${outro} (opcional, à mão)` }),
        campo('Início', dt(`${outro}_ini`, per[outro][0])),
        campo('Fim', dt(`${outro}_fim`, per[outro][1]),
          outro === 'carga' ? 'Vazio = como no Estadia: emissão do CT-e − 1 h (layout detalhado: sem carregamento).' : 'Vazio = planilha só com a carga.')),
      el('fieldset', { class: 'cob-grupo' }, el('legend', { text: 'Valor' }),
        campo('Taxa por hora (R$)', taxa, 'Vazio = a do cadastro do cliente.'),
        el('div', { class: 'cob-campo' }, el('span', { class: 'rotulo-vazio', text: ' ' }), sugestoes),
        campo('Layout', layout),
        campo('Tipo do veículo', el('select', { name: 'tipo_veiculo', disabled: !editavel },
          el('option', { value: '', text: 'Pela frota do ERP' }),
          Object.entries(d.tipos_veiculo).map(([k, v]) => el('option', { value: k, text: v, selected: aj.tipo_veiculo === k }))),
          'Usado quando o cliente cobra por tipo de veículo.'),
        d.erp && d.erp.doc_type === 'OST' ? campo('Alíquota ICMS da OST (%)', el('input', { name: 'aliquota', inputmode: 'decimal', value: aj.aliquota ?? '', placeholder: 'Ex.: 2', disabled: !editavel })) : null),
      el('fieldset', { class: 'cob-grupo cob-checks' }, el('legend', { text: 'Início da contagem' }),
        el('label', {}, el('input', { type: 'checkbox', name: 'desde_chegada', checked: !!aj.desde_chegada, disabled: !editavel }),
          ' Exceção: contar desde a chegada real, sem as regras da V2 (05h–08h, chegada antes do dia programado, fim de semana sem programação e pausa de domingo)')),
      el('fieldset', { class: 'cob-grupo cob-checks' }, el('legend', { text: 'Pernoite' }),
        el('label', {}, el('input', { type: 'checkbox', name: 'ignorar_pernoite_carga', checked: !!aj.ignorar_pernoite_carga, disabled: !editavel }), ' Carga: tratar como diurna se começar antes das 06:00'),
        el('label', {}, el('input', { type: 'checkbox', name: 'ignorar_pernoite_descarga', checked: !!aj.ignorar_pernoite_descarga, disabled: !editavel }), ' Descarga: tratar como diurna se começar antes das 06:00')),
      campo('Observação interna', el('input', { name: 'observacao', maxlength: '500', value: aj.observacao || '', disabled: !editavel })),
    );
    if (editavel) {
      form.append(el('div', { class: 'cob-form-acoes' },
        el('button', { type: 'submit', class: 'botao primario', text: 'Salvar e recalcular' })));
      form.addEventListener('submit', (ev) => {
        ev.preventDefault();
        const dados = {};
        for (const i of form.elements) {
          if (!i.name || i.name === 'sugestao') continue;
          dados[i.name] = i.type === 'checkbox' ? i.checked : i.value;
        }
        const antes = totalDe(d);
        acao(c.id, 'ajustes', dados, async () => {
          await carregarLista();
          await abrir(c.id, { semRolar: true, abrirAjustes: true });
          const depois = detalheAtual ? totalDe(detalheAtual) : null;
          Casca.aviso(antes === depois ? 'Ajuste salvo. O valor não mudou.' : `Ajuste salvo · valor ${brl(antes)} → ${brl(depois)}`);
        });
      });
    }
    return form;
  }

  function formDocumentos(d) {
    const c = d.cobranca;
    if (c.status !== 'pendente') return null;
    const input = el('input', { name: 'documentos', value: c.documentos || '', placeholder: 'CT-e: 213646, 213647 - OST: 10742' });
    const form = el('form', { class: 'cob-docs' },
      campo('Documentos lidos no ERP', input, 'Corrija se a V2 registrou o documento errado ou nenhum, e recarregue.'),
      el('button', { type: 'submit', class: 'botao', text: 'Recarregar do ERP' }));
    form.addEventListener('submit', (ev) => {
      ev.preventDefault();
      acao(c.id, 'recarregar', { documentos: input.value });
    });
    return form;
  }

  // Prévia na ordem das colunas do modelo padrão do Estadia (ESTADIA-MODELO-SEM-CONTEUDO.xlsx)
  const COLUNAS = [
    ['Documentos', [['NF', 'NF'], ['OT', 'OT'], ['Placa', 'Placa']]],
    ['Carga', [['Produto', 'Produto'], ['Local de Carregamento', 'Local'], ['Cidade_Carga', 'Cidade'], ['UF_Carga', 'UF'],
      ['Registro_Carga', 'Registro'], ['Saida_Carga', 'Saída'], ['Duracao_Carga', 'Duração'], ['T_excedente_Carga', 'T exced.']]],
    ['Destino', [['Nome_Destino', 'Nome'], ['Cidade_Destino', 'Cidade'], ['UF_Destino', 'UF']]],
    ['Descarga', [['Dt_Registro_Descarga', 'Dt registro'], ['H_Registro_Descarga', 'H registro'], ['Dt_Saida_Descarga', 'Dt saída'],
      ['H_Saida_Descarga', 'H saída'], ['Duracao_Descarga', 'Duração'], ['T_excedente_Descarga', 'T exced.']]],
    ['Estadia', [['Estadia_Remetente_Carga', 'Carga', 'r'], ['Estadia_Cliente_Descarga', 'Descarga', 'r'], ['Total_Remetente_Cliente', 'Total', 'r'],
      ['Total_C_ICMS', 'Total c/ ICMS', 'r'], ['NF_DACTE', 'NF / DACTE']]],
  ];

  function previa(d) {
    const calc = d.calculo;
    if (!calc.linhas) return el('p', { class: 'sub', text: 'A prévia aparece quando não houver pendências.' });
    const grupos = el('tr', {}, COLUNAS.map(([g, cols]) => el('th', { colspan: String(cols.length), scope: 'colgroup', text: g })));
    const nomes = el('tr', {}, COLUNAS.flatMap(([, cols]) => cols.map(([, rot]) => el('th', { scope: 'col', text: rot }))));
    const corpo = calc.linhas.map((l) => el('tr', {}, COLUNAS.flatMap(([, cols]) => cols.map(([k, , tipo]) => {
      const v = l[k];
      const texto = tipo === 'r' ? num(v) : typeof v === 'number' ? num(v, 3) : (v ?? '');
      const longo = String(texto).length > 28;
      return el('td', { class: tipo === 'r' ? 'r' : (v === 'PERNOITE' ? 'pernoite' : null), text: texto, title: longo ? String(texto) : null });
    }))));
    const t = calc.totais;
    const total = el('tr', { class: 'total' },
      el('td', { colspan: String(COLUNAS.slice(0, 4).reduce((s, [, c]) => s + c.length, 0)), text: 'Total' }),
      el('td', { class: 'r', text: num(t.carga) }), el('td', { class: 'r', text: num(t.descarga) }),
      el('td', { class: 'r', text: num(t.total) }), el('td', { class: 'r', text: num(t.total_icms) }), el('td'));
    const nota = calc.layout === 'DETALHADO'
      ? 'O arquivo sai no layout detalhado (mesmos valores, outra disposição de colunas).'
      : 'Mesmas colunas do arquivo baixado.';
    return el('div', {},
      el('div', { class: 'cob-previa-caixa' }, el('table', { class: 'cob-previa' }, el('thead', {}, grupos, nomes), el('tbody', {}, corpo, total))),
      el('p', { class: 'sub', text: nota }));
  }

  function blocoEnvio(d) {
    const c = d.cobranca;
    const linhas = [];
    if (c.status === 'enviada') {
      linhas.push(info('Enviada', `${data(c.enviada_em)} por ${c.enviada_por}`), info('Para', c.enviada_para));
    } else {
      linhas.push(info('E-mails do cliente', d.destinatarios.reais.length ? d.destinatarios.reais.join(', ') : 'nenhum cadastrado (Clientes)'));
      if (!d.envio.real) linhas.push(info('No modo validação vai para', d.envio.teste.join(', ') || '—'));
    }
    if (c.validada_em) linhas.push(info('Validada', `${data(c.validada_em)} por ${c.validada_por}`));
    return el('dl', { class: 'cob-dl' }, linhas);
  }

  function historico(d) {
    return el('ol', { class: 'cob-historico' }, d.historico.map((h) => el('li', {},
      el('span', { class: 'h-quando', text: data(h.quando) }),
      el('span', { class: 'h-acao', text: `${ACAO[h.acao] || h.acao}${h.usuario ? ` · ${h.usuario}` : ''}` }),
      h.detalhe ? el('span', { class: 'h-detalhe', text: h.detalhe }) : null)));
  }

  // seção que abre sob demanda; resumo = o que dá para saber sem abrir
  function secao(titulo, resumo, aberta, ...conteudo) {
    return el('details', { class: 'cob-secao', open: aberta || null },
      el('summary', {}, el('span', { class: 'cs-titulo', text: titulo }), resumo ? el('span', { class: 'cs-resumo', text: resumo }) : null),
      el('div', { class: 'cs-corpo' }, conteudo));
  }

  function desenharDetalhe(d, opcoes) {
    const c = d.cobranca;
    const calc = d.calculo;
    const total = totalDe(d);
    const cab = el('header', { class: 'recibo-topo' },
      el('div', { class: 'rt-quem' },
        el('h2', {}, el('span', { class: 'placa', text: c.placa }), ` ${operacao(c.operacao)} em ${c.cliente || '?'}`),
        el('p', {}, el('span', { class: 'pill', 'data-tom': TOM[c.status], text: STATUS[c.status] }),
          el('span', { text: `${c.pagador || 'Pagador não identificado'}${c.codpag ? ` (${c.codpag})` : ''} · saída ${diaSemana(c.saida)}${data(c.saida)}` }))),
      el('div', { class: 'rt-valor' },
        el('strong', { text: total === null ? '—' : brl(total) }),
        el('small', { text: total === null ? 'sem valor enquanto houver pendência' : `com ICMS${calc.totais ? ` · ${brl(calc.totais.total)} sem ICMS` : ''}` })));
    const erp = d.erp;
    const resumoVisita = [`V2 contou ${horas(c.minutos_v2)}`, erp ? erp.documentos.map((x) => `${x.tipo === 'CTE' ? 'CT-e' : 'OST'} ${x.numero}`).join(', ') : 'sem ERP',
      erp && erp.item.NOTA_FISCAL ? `NF ${erp.item.NOTA_FISCAL}` : null].filter(Boolean).join(' · ');
    const precisaAjuste = c.status === 'pendente' && calc.pendencias.length > 0 && !calc.pendencias[0].startsWith('Pagador sem cadastro');
    $('detalhe').replaceChildren(
      cab,
      avisos(calc) || '',
      blocoValor(d),
      el('div', { class: 'cob-secoes' },
        secao('Visita e documentos', resumoVisita, false, blocoVisita(d)),
        secao('Prévia da planilha', calc.linhas ? (calc.layout === 'DETALHADO' ? 'layout Detalhado' : 'modelo Estadia') : 'aparece sem pendências', false, previa(d)),
        c.status === 'pendente'
          ? secao('Ajustar esta cobrança', 'taxa, layout, veículo, pernoite, período, documentos', precisaAjuste || !!opcoes.abrirAjustes, formAjustes(d), formDocumentos(d))
          : secao('Ajustes usados', 'só leitura depois de validar', false, formAjustes(d)),
        secao('Envio', c.status === 'enviada' ? `enviada ${data(c.enviada_em)}` : (d.destinatarios.reais.length ? plural(d.destinatarios.reais.length, 'e-mail', 'e-mails') : 'sem e-mail cadastrado'), c.status === 'validada', blocoEnvio(d)),
        secao('Histórico', plural(d.historico.length, 'registro', 'registros'), false, historico(d))),
      barraAcoes(d));
  }

  // ======================= diálogos =======================
  let descartarId = null;
  function pedirDescarte(id) {
    descartarId = id;
    $('motivo').value = '';
    $('d-descartar').showModal();
  }
  $('f-descartar').addEventListener('submit', (ev) => {
    const motivo = $('motivo').value.trim();
    if (!motivo) { ev.preventDefault(); $('motivo').focus(); return; }
    const proxima = proximaDepois(descartarId);
    const id = descartarId;
    acao(id, 'descartar', { motivo }, async () => {
      Casca.aviso('Cobrança descartada.', { acao: { texto: 'Restaurar', fazer: () => acao(id, 'restaurar') } });
      await carregarLista();
      if (proxima && ultimaLista.some((x) => x.id === proxima)) await abrir(proxima, { semRolar: true });
      else await abrir(id, { semRolar: true });
    });
  });
  $('f-enviar').addEventListener('submit', () => {
    const id = Number($('d-enviar').dataset.id);
    acao(id, 'enviar', {}, async (r) => {
      Casca.aviso(`Enviado para ${r.para.join(', ')}.`, { ms: 7000 });
      await carregarLista();
      await abrir(id, { semRolar: true });
    });
  });
  for (const b of document.querySelectorAll('[data-fechar]')) b.addEventListener('click', () => b.closest('dialog').close());

  // ======================= topo, etapas, lote e teclado =======================
  function escolherEtapa(status) {
    filtro = status;
    marcadas.clear();
    if (status !== 'pendente') filtroBloqueio = null;
    for (const x of document.querySelectorAll('#etapas .etapa')) x.setAttribute('aria-pressed', String(x.dataset.status === status));
    carregarLista();
  }

  $('capturar').addEventListener('click', async (ev) => {
    const b = ev.currentTarget;
    b.disabled = true;
    try {
      const r = await api('/api/cobrancas/capturar', {});
      mostrarErro('');
      Casca.aviso(r.novas ? `${plural(r.novas, 'saída nova capturada', 'saídas novas capturadas')} da V2.` : 'Nenhuma saída nova na V2.');
      await carregarLista();
      Casca.atualizarMenu();
    } catch (e) {
      mostrarErro(e.message);
    } finally {
      b.disabled = false;
    }
  });
  for (const b of document.querySelectorAll('#etapas .etapa')) b.addEventListener('click', () => escolherEtapa(b.dataset.status));
  $('busca').addEventListener('input', () => {
    clearTimeout(buscaTimer);
    buscaTimer = setTimeout(carregarLista, 250);
  });
  $('filtro-bloq-limpar').addEventListener('click', () => { filtroBloqueio = null; desenharLista(); });
  $('sel-todas').addEventListener('change', (ev) => {
    for (const c of visiveis().filter(pronta)) { if (ev.target.checked) marcadas.add(c.id); else marcadas.delete(c.id); }
    desenharLista();
  });
  $('lote-limpar').addEventListener('click', () => { marcadas.clear(); desenharLista(); });
  $('lote-validar').addEventListener('click', validarLote);

  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || Casca.digitando() || document.querySelector('dialog[open]')) return;
    if (e.key === '/') { e.preventDefault(); $('busca').focus(); return; }
    const k = e.key.toLowerCase();
    if (k === 'j' || k === 'k') {
      if (!ordemVisivel.length) return;
      const i = ordemVisivel.indexOf(selecionada);
      const prox = i < 0 ? 0 : Math.min(ordemVisivel.length - 1, Math.max(0, i + (k === 'j' ? 1 : -1)));
      e.preventDefault();
      abrir(ordemVisivel[prox], { semRolar: true });
    } else if (k === 'v' && detalheAtual && detalheAtual.cobranca.id === selecionada
      && detalheAtual.cobranca.status === 'pendente' && !detalheAtual.calculo.pendencias.length) {
      e.preventDefault();
      validarEProxima(detalheAtual);
    }
  });

  carregarLista();
  // ?abrir=<id>: vindo da página Posição (link da visita para o recibo)
  const abrirPedido = Number(new URLSearchParams(window.location.search).get('abrir'));
  if (abrirPedido > 0) abrir(abrirPedido);
})();
