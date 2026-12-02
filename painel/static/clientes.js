'use strict';
// Clientes e taxas: um cliente junta vários códigos de pagador do ERP e cobra por taxa única ou por tipo de veículo.
// Todo texto entra por textContent (CSP sem script inline).
(function () {
  const $ = (id) => document.getElementById(id);
  const CSRF = document.querySelector('main').dataset.csrf;
  const EMAIL = /^[^@\s;,<>"]+@[^@\s;,<>"]+\.[^@\s;,<>"]+$/;
  let dados = null;            // resposta de /api/clientes
  let atual = null;            // cliente em edição (cópia) ou null
  let sujo = false;
  let buscaTimer = null;
  let ultimaBusca = null;      // {texto, clientes} da busca no ERP do cliente em edição
  // contatos tipo 8 do cadastro de contatos (alertas da V2), por código: {codpag: [{nome, email}]}. Só informação, não obrigatório.
  const contatos = {};          // códigos já consultados (lista vazia = sem contato)
  const consultando = new Set(); // códigos com consulta em andamento (o editor redesenha a cada tecla)
  let contatosErro = '';
  const AJUDA_CONTATO = 'Opcional. Contatos "ALERTA CARGA/DESCARGA (EMAIL)" (tipo 8) no cadastro do pagador no ERP. '
    + 'A V2 só usa quando o manifesto tem mais de um pagador; sem contato, o alerta vai para a lista padrão.';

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
  const num = (v) => (v === null || v === undefined || v === '' ? '' : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2, useGrouping: false }));
  const brl = (v) => Number(v).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });

  function erro(msg) {
    $('erro').textContent = msg || '';
    $('erro').hidden = !msg;
    if (msg) window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function api(url, corpo) {
    const op = { credentials: 'same-origin', headers: { Accept: 'application/json' } };
    if (corpo !== undefined) {
      op.method = 'POST';
      op.headers['Content-Type'] = 'application/json';
      op.headers['X-CSRF-Token'] = CSRF;
      op.body = JSON.stringify(corpo);
    }
    const r = await fetch(url, op);
    if (r.status === 401) { window.location.href = '/login'; throw new Error('Sessão expirada.'); }
    let j = {};
    try { j = await r.json(); } catch (e) { /* sem JSON */ }
    if (!r.ok) throw new Error(j.erro || `Erro ${r.status}`);
    return j;
  }

  function resumoTaxa(c) {
    if (c.modo === 'veiculo') {
      return Object.entries(dados.tipos).filter(([k]) => c[`taxa_${k}`]).map(([k, v]) => `${v} ${num(c[`taxa_${k}`])}`).join(' · ');
    }
    return c.taxa_hora ? `${brl(c.taxa_hora)}/h` : 'sem taxa';
  }

  // mesma regra do servidor (cobrancas.chave_empresa): sem acento, pontuação e sufixo societário
  const SUFIXOS = new Set(['SA', 'S', 'A', 'LTDA', 'LTD', 'ME', 'EPP', 'EIRELI', 'CIA']);
  function chaveEmpresa(nome) {
    const palavras = (nome || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toUpperCase().match(/[A-Z0-9]+/g) || [];
    while (palavras.length > 1 && SUFIXOS.has(palavras[palavras.length - 1])) palavras.pop();
    return palavras.join(' ');
  }
  function empresasSemCadastro() {
    const grupos = new Map();
    for (const p of dados.sem_cadastro) {
      const k = chaveEmpresa(p.nome) || String(p.codpag);
      if (!grupos.has(k)) grupos.set(k, { nome: p.nome, codigos: [], pendentes: 0 });
      const g = grupos.get(k);
      g.codigos.push({ codpag: p.codpag, nome_erp: p.nome, cidade: '' });
      g.pendentes += p.pendentes || 0;
    }
    return [...grupos.values()].sort((a, b) => b.pendentes - a.pendentes || a.nome.localeCompare(b.nome));
  }

  // link vindo da tela de Cobranças ("Cadastrar cliente"): #novo=30006,30009 abre o cadastro com os códigos
  function abrirPeloEndereco() {
    const m = /^#novo=([\d,]+)$/.exec(window.location.hash);
    if (!m) return;
    history.replaceState(null, '', window.location.pathname);
    const codigos = m[1].split(',').filter(Boolean).map(Number);
    const ja = dados.clientes.find((c) => c.codigos.some((k) => codigos.includes(k.codpag)));
    if (ja) {
      // empresa já cadastrada com parte dos códigos: abre o cliente com os que faltam já incluídos
      editar(ja);
      const faltam = codigos.filter((cod) => !atual.codigos.some((k) => k.codpag === cod));
      if (faltam.length) {
        for (const cod of faltam) {
          const p = dados.sem_cadastro.find((x) => x.codpag === cod);
          atual.codigos.push({ codpag: cod, nome_erp: p ? p.nome : '', cidade: '' });
        }
        marcarSujo();
        redesenhar();
      }
      return;
    }
    const itens = codigos.map((cod) => {
      const p = dados.sem_cadastro.find((x) => x.codpag === cod);
      return { codpag: cod, nome_erp: p ? p.nome : '', cidade: '' };
    });
    novo(itens, itens.find((k) => k.nome_erp) ? itens.find((k) => k.nome_erp).nome_erp : '');
  }

  // --- lista ---
  async function carregar(manterId) {
    try {
      dados = await api('/api/clientes');
      erro('');
    } catch (e) { erro(e.message); return; }
    desenharLista();
    const c = manterId ? dados.clientes.find((x) => x.id === manterId) : null;
    if (c) editar(c, true);
    else if (!atual) visaoGeral();
    carregarContatos(dados.clientes.flatMap((x) => x.codigos.map((k) => k.codpag)));
  }

  // --- contatos tipo 8 (lidos do ERP à parte: a tela não espera o banco) ---
  async function carregarContatos(codigos) {
    const faltam = [...new Set(codigos)].filter((cod) => !(cod in contatos) && !consultando.has(cod));
    if (!faltam.length) return;
    faltam.forEach((cod) => consultando.add(cod));
    let r;
    try { r = await api(`/api/clientes/contatos-alerta?cods=${faltam.join(',')}`); } catch (e) {
      contatosErro = e.message; atualizarContatos(); return;
    } finally { faltam.forEach((cod) => consultando.delete(cod)); }
    contatosErro = '';
    for (const cod of faltam) contatos[cod] = r.contatos[String(cod)] || [];
    atualizarContatos();
  }

  function atualizarContatos() {
    if (atual && $('bloco-contatos')) $('bloco-contatos').replaceWith(blocoContatos());
    else if (!atual && dados && $('painel').querySelector('.cli-tabela')) visaoGeral();
  }

  // resumo para a tabela: "2 contatos" ou "—" (sem destaque: não é pendência)
  function resumoContatos(codigos) {
    if (codigos.some((k) => !(k.codpag in contatos))) return el('span', { class: 'sub', text: contatosErro ? '?' : '…', title: contatosErro || 'Consultando o ERP' });
    const n = codigos.reduce((s, k) => s + contatos[k.codpag].length, 0);
    return n ? `${n} contato${n === 1 ? '' : 's'}` : el('span', { class: 'sub', text: '—', title: 'Sem contato tipo 8 (opcional)' });
  }

  function blocoContatos() {
    const cods = atual.codigos;
    let corpo;
    if (!cods.length) corpo = el('p', { class: 'sub', text: 'Inclua os códigos do pagador para ver os contatos.' });
    else if (cods.some((k) => !(k.codpag in contatos))) {
      corpo = el('p', { class: contatosErro ? 'sub erro-txt' : 'sub', text: contatosErro ? `Não deu para consultar o ERP: ${contatosErro}` : 'Consultando o ERP…' });
      if (!contatosErro) carregarContatos(cods.map((k) => k.codpag));
    } else {
      corpo = el('ul', { class: 'cli-contatos' }, cods.map((k) => el('li', {},
        el('span', { class: 'cli-cod', text: k.codpag }),
        contatos[k.codpag].length
          ? el('span', { class: 'cli-contatos-lista' }, contatos[k.codpag].map((c) => el('span', { class: 'cli-chip fixo', title: c.nome || null, text: c.email })))
          : el('span', { class: 'sub', text: 'nenhum' }))));
    }
    return el('fieldset', { class: 'cob-grupo', id: 'bloco-contatos' },
      el('legend', { text: 'Contatos do alerta no ERP (tipo 8)' }), corpo,
      el('span', { class: 'sub', text: `${AJUDA_CONTATO} Para mudar, edite o cadastro de contatos do cliente no ERP.` }));
  }

  function desenharLista() {
    const f = $('filtro').value.trim().toUpperCase();
    const bate = (texto) => !f || String(texto).toUpperCase().includes(f);
    // códigos sem cadastro da mesma empresa (filiais) aparecem juntos: um clique cadastra todos
    const sem = empresasSemCadastro().filter((g) => bate(`${g.nome} ${g.codigos.map((k) => k.codpag).join(' ')}`));
    $('sec-sem').hidden = !sem.length;
    $('lista-sem').replaceChildren(...sem.map((g) => el('li', {}, el('button', {
      type: 'button', class: 'cli-item alerta', onclick: () => confirmarSaida(() => novo(g.codigos, g.nome)),
    }, el('span', { class: 'cli-item-nome', text: g.nome || `Pagador ${g.codigos[0].codpag}` }),
    el('span', { class: 'cli-item-sub', text: g.codigos.length === 1 ? `código ${g.codigos[0].codpag}` : `códigos ${g.codigos.map((k) => k.codpag).join(', ')}` }),
    el('span', { class: 'etiqueta pendencia', text: g.pendentes ? `${g.pendentes} aguardando` : 'sem taxa' })))));
    const lista = dados.clientes.filter((c) => bate(`${c.nome} ${c.codigos.map((k) => k.codpag).join(' ')}`));
    $('vazio').hidden = lista.length > 0;
    $('lista').replaceChildren(...lista.map((c) => el('li', {}, el('button', {
      type: 'button', class: 'cli-item', 'aria-current': atual && atual.id === c.id ? 'true' : null,
      onclick: () => confirmarSaida(() => editar(c)),
    }, el('span', { class: 'cli-item-nome', text: c.nome }),
    el('span', { class: 'cli-item-sub', text: `${resumoTaxa(c)} · ${c.codigos.length === 1 ? '1 código' : `${c.codigos.length} códigos`}` }),
    c.pendentes ? el('span', { class: 'etiqueta', text: `${c.pendentes} aguardando` }) : null))));
  }

  function confirmarSaida(seguir) {
    if (sujo && !window.confirm('Há alterações não salvas. Descartar?')) return;
    seguir();
  }

  // --- editor ---
  function novo(codigos, nome) {
    editar({ id: null, nome: nome || '', modo: 'unica', taxa_hora: null, taxa_toco: null, taxa_truck: null, taxa_carreta: null,
      layout: 'PADRAO', emails: [], codigos: codigos || [] });
    if (!codigos || !codigos.length) $('busca-erp').focus();
  }

  function editar(c, mensagem) {
    if (!atual || atual.id !== c.id || c.id === null) ultimaBusca = null;
    atual = JSON.parse(JSON.stringify(c));
    sujo = false;
    desenharLista();
    desenharEditor(mensagem ? 'Salvo. As cobranças aguardando validação já usam o cadastro novo.' : null);
    // no celular o formulário fica embaixo da lista
    if (!mensagem && window.matchMedia('(max-width: 860px)').matches) $('painel').scrollIntoView({ behavior: 'smooth' });
  }

  function marcarSujo() {
    sujo = true;
    $('estado').textContent = 'Alterações não salvas';
    $('estado').dataset.tom = 'aviso';
    agendarSimulacao();
  }

  // --- simulação: quanto as cobranças aguardando deste cliente somam com o cadastro do formulário (sem salvar) ---
  let simTimer = null;
  let simSeq = 0;
  function agendarSimulacao() {
    clearTimeout(simTimer);
    simTimer = setTimeout(simular, 400);
  }
  async function simular() {
    const box = $('simulacao');
    if (!box || !atual) return;
    if (!atual.codigos.length) { box.hidden = true; return; }
    const seq = ++simSeq;
    let r;
    try { r = await api('/api/clientes/simular', { ...atual, codigos: atual.codigos }); } catch (e) { return; }
    if (seq !== simSeq || !$('simulacao')) return;  // chegou uma resposta mais nova, ou o editor fechou
    const b = $('simulacao');
    b.hidden = false;
    if (r.erro) {
      b.dataset.tom = 'neutro';
      b.replaceChildren(el('span', { class: 'sim-rotulo', text: 'Simulação' }), el('span', { text: `Complete o cadastro para ver o valor: ${r.erro}` }));
    } else if (!r.n) {
      b.dataset.tom = 'neutro';
      b.replaceChildren(el('span', { class: 'sim-rotulo', text: 'Simulação' }), el('span', { text: 'Nenhuma cobrança aguardando validação para estes códigos.' }));
    } else {
      b.dataset.tom = r.travadas ? 'aviso' : 'ok';
      // resumo do efeito: valor das que ficam prontas e o que continua travado (sem cadastrar nada ainda)
      const prontas = r.prontas === r.n
        ? (r.n === 1 ? 'A cobrança aguardando deste cliente fica pronta' : `As ${r.n} cobranças aguardando deste cliente ficam prontas`)
        : `${r.prontas} das ${r.n} cobranças aguardando deste cliente ficam prontas`;
      const linhas = [el('span', { class: 'sim-rotulo', text: 'Simulação com esta taxa' }), el('strong', { text: brl(r.valor) }),
        el('span', { text: `${prontas} para validar${sujo ? ' quando você salvar' : ''}.` })];
      if (r.travadas) {
        linhas.push(el('span', { class: 'sub', text: `${r.travadas} continua${r.travadas === 1 ? '' : 'm'} travada${r.travadas === 1 ? '' : 's'}: ${r.motivo || 'outra pendência'}` }));
      }
      b.replaceChildren(...linhas);
    }
  }

  // --- visão geral: todos os clientes numa tabela (o painel abre nela) ---
  function visaoGeral() {
    atual = null;
    const mes = new Date().toLocaleDateString('pt-BR', { month: 'long' });
    const sem = empresasSemCadastro();
    const linhas = dados.clientes.map((c) => el('tr', { tabindex: '0', onclick: () => editar(c),
      onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); editar(c); } } },
    el('td', {}, el('strong', { text: c.nome }), el('span', { class: 'cli-cods' }, c.codigos.map((k) => el('span', { class: 'cli-cod-chip', text: k.codpag })))),
    el('td', { text: resumoTaxa(c) }),
    el('td', { text: dados.layouts[c.layout] || c.layout }),
    el('td', {}, c.emails.length ? `${c.emails.length} e-mail${c.emails.length === 1 ? '' : 's'}` : el('span', { class: 'pill', 'data-tom': 'aviso', text: 'nenhum' })),
    el('td', {}, resumoContatos(c.codigos)),
    el('td', { class: 'r num', text: c.pendentes ? String(c.pendentes) : '–' }),
    el('td', { class: 'r num', text: c.validadas ? String(c.validadas) : '–' }),
    el('td', { class: 'r num cli-valor', text: c.valor_mes ? brl(c.valor_mes) : '–' })));
    $('painel').replaceChildren(
      el('div', { class: 'cli-cab' }, el('h2', { text: 'Clientes cadastrados' }), el('span', { class: 'contador', text: String(dados.clientes.length) }),
        sem.length ? el('span', { class: 'pill', 'data-tom': 'perigo', text: `${sem.length} empresa${sem.length === 1 ? '' : 's'} sem cadastro` }) : el('span', { class: 'pill', 'data-tom': 'ok', text: 'nenhuma cobrança travada por cadastro' })),
      dados.clientes.length ? el('div', { class: 'cli-tabela-caixa' }, el('table', { class: 'cli-tabela' },
        el('thead', {}, el('tr', {}, el('th', { text: 'Cliente' }), el('th', { text: 'Taxa' }), el('th', { text: 'Layout' }), el('th', { text: 'E-mails' }),
          el('th', { text: 'Alerta (ERP)', title: AJUDA_CONTATO }),
          el('th', { class: 'r', text: 'Aguardando' }), el('th', { class: 'r', text: 'Validadas' }), el('th', { class: 'r', text: `Enviado em ${mes}` }))),
        el('tbody', {}, linhas)))
        : el('div', { class: 'vazio' }, el('strong', { text: 'Nenhum cliente cadastrado' }), 'Comece pelos da lista "Falta cadastrar", que estão travando cobranças.'),
      el('p', { class: 'sub', text: 'Clique num cliente para editar. "Aguardando" e "Validadas" são as cobranças na fila; "Enviado" soma o valor com ICMS das planilhas enviadas no mês. "Alerta (ERP)": contatos tipo 8 do ERP para os alertas da V2 — opcional, só usados quando o manifesto tem mais de um pagador.' }));
    desenharLista();
  }

  function campo(rotulo, controle, ajuda, id) {
    if (id) controle.id = id;
    return el('div', { class: 'cob-campo' }, el('label', { for: controle.id || null, text: rotulo }), controle,
      ajuda ? el('span', { class: 'sub', text: ajuda }) : null);
  }

  function blocoCodigos() {
    const chips = el('ul', { class: 'cli-codigos' }, atual.codigos.map((k, i) => el('li', {},
      el('span', { class: 'cli-cod', text: k.codpag }),
      el('span', { text: [k.nome_erp, k.cidade].filter(Boolean).join(' · ') || 'sem nome' }),
      el('button', { type: 'button', class: 'cli-x', 'aria-label': `Tirar o código ${k.codpag}`, text: '×',
        onclick: () => { atual.codigos.splice(i, 1); marcarSujo(); redesenhar(); } }))));
    const busca = el('input', { type: 'search', id: 'busca-erp', placeholder: 'Buscar no ERP: nome (ex.: beta) ou código', autocomplete: 'off' });
    const resultados = el('ul', { class: 'cli-resultados', id: 'resultados' });
    busca.addEventListener('input', () => {
      clearTimeout(buscaTimer);
      buscaTimer = setTimeout(() => buscarErp(busca.value, resultados), 300);
    });
    if (ultimaBusca) {  // o editor é redesenhado ao incluir um código: a busca continua na tela
      busca.value = ultimaBusca.texto;
      mostrarResultados(ultimaBusca.clientes, resultados);
    }
    return el('fieldset', { class: 'cob-grupo' }, el('legend', { text: 'Códigos do pagador no ERP' }),
      atual.codigos.length ? chips : el('p', { class: 'sub', text: 'Nenhum código ainda: busque o cliente no ERP abaixo.' }),
      busca, resultados,
      el('span', { class: 'sub', text: 'O mesmo cliente pode ter vários códigos (filiais). A cobrança usa o pagador do CT-e/OST.' }));
  }

  async function buscarErp(texto, ul) {
    ul.replaceChildren();
    ultimaBusca = null;
    if (texto.trim().length < 2) return;
    ul.append(el('li', { class: 'sub', text: 'Buscando no ERP…' }));
    let r;
    try { r = await api(`/api/erp/clientes?q=${encodeURIComponent(texto.trim())}`); } catch (e) {
      ul.replaceChildren(el('li', { class: 'erro-txt', text: e.message })); return;
    }
    ultimaBusca = { texto, clientes: r.clientes };
    mostrarResultados(r.clientes, ul);
  }

  function mostrarResultados(lista, ul) {
    const donos = {};
    for (const c of dados.clientes) for (const k of c.codigos) donos[k.codpag] = c;
    ul.replaceChildren(...(lista.length ? lista.map((x) => {
      const ja = atual.codigos.some((k) => k.codpag === x.codpag);
      const outro = donos[x.codpag] && donos[x.codpag].id !== atual.id ? donos[x.codpag] : null;
      return el('li', {},
        el('span', { class: 'cli-cod', text: x.codpag }),
        el('span', { class: 'cli-res-nome' }, x.nome, el('span', { class: 'sub', text: ` ${x.cidade}` })),
        el('span', { class: x.ctes_90d ? 'cli-uso ativo' : 'cli-uso', text: x.ctes_90d ? `${x.ctes_90d} CT-es em 90 dias` : 'sem CT-e em 90 dias' }),
        outro ? el('span', { class: 'sub', text: `em ${outro.nome}` }) : el('button', {
          type: 'button', class: 'botao', disabled: ja, text: ja ? 'Incluído' : 'Incluir',
          onclick: () => {
            atual.codigos.push({ codpag: x.codpag, nome_erp: x.nome, cidade: x.cidade });
            if (!atual.nome) atual.nome = x.nome;
            marcarSujo(); redesenhar();
          },
        }));
    }) : [el('li', { class: 'sub', text: 'Nada encontrado.' })]));
  }

  function blocoTaxa() {
    const modo = el('div', { class: 'segmentado', role: 'group', 'aria-label': 'Como cobra' },
      Object.entries(dados.modos).map(([k, v]) => el('button', {
        type: 'button', 'aria-pressed': atual.modo === k ? 'true' : 'false', text: v,
        onclick: () => { atual.modo = k; marcarSujo(); redesenhar(); },
      })));
    let corpo;
    if (atual.modo === 'veiculo') {
      corpo = el('div', { class: 'cli-taxas-tipo' }, Object.entries(dados.tipos).map(([k, v]) => {
        const i = el('input', { inputmode: 'decimal', value: num(atual[`taxa_${k}`]), placeholder: 'R$/h' });
        i.addEventListener('input', () => { atual[`taxa_${k}`] = i.value; marcarSujo(); });
        return campo(v, i, null, `taxa-${k}`);
      }));
    } else {
      const i = el('input', { inputmode: 'decimal', value: num(atual.taxa_hora), placeholder: 'R$/h', id: 'taxa-unica' });
      i.addEventListener('input', () => { atual.taxa_hora = i.value; marcarSujo(); });
      corpo = el('div', {}, campo('Taxa por hora (R$)', i),
        el('div', { class: 'cli-sugestoes' }, el('span', { class: 'sub', text: 'Taxas do Estadia:' }),
          dados.taxas.map(([nome, valor, lay]) => el('button', {
            type: 'button', class: 'cli-chip', text: `${nome} ${num(valor)}`,
            onclick: () => { atual.taxa_hora = valor; if (lay === 'DETALHADO') atual.layout = lay; marcarSujo(); redesenhar(); },
          }))));
    }
    return el('fieldset', { class: 'cob-grupo' }, el('legend', { text: 'Como cobra a hora de estadia' }), modo, corpo,
      atual.modo === 'veiculo' ? el('span', { class: 'sub', text: 'O tipo vem da frota do veículo do CT-e (veja "Tipo de veículo por frota"). Sem tipo, a cobrança pede para escolher.' }) : null);
  }

  function blocoLayout() {
    const desc = { PADRAO: 'Modelo padrão do Estadia: carregamento e descarga na mesma linha.', DETALHADO: 'Modelo detalhado: carregamento só quando informado à mão.' };
    return el('fieldset', { class: 'cob-grupo' }, el('legend', { text: 'Layout da planilha' }),
      el('div', { class: 'cli-opcoes' }, Object.entries(dados.layouts).map(([k, v]) => el('label', { class: 'cli-opcao' },
        el('input', { type: 'radio', name: 'layout', value: k, checked: atual.layout === k,
          onchange: () => { atual.layout = k; marcarSujo(); } }),
        el('span', {}, el('strong', { text: v }), el('span', { class: 'sub', text: desc[k] || '' }))))));
  }

  function blocoEmails() {
    const entrada = el('input', { type: 'email', placeholder: 'digite e aperte Enter', 'aria-label': 'Novo e-mail', id: 'novo-email' });
    const aviso = el('span', { class: 'sub erro-txt', hidden: true });
    function incluir() {
      const partes = entrada.value.split(/[;,\s]+/).filter(Boolean);
      const ruins = partes.filter((e) => !EMAIL.test(e));
      if (ruins.length) { aviso.textContent = `E-mail inválido: ${ruins.join(', ')}`; aviso.hidden = false; return; }
      aviso.hidden = true;
      for (const e of partes) if (!atual.emails.includes(e)) atual.emails.push(e);
      entrada.value = '';
      if (partes.length) { marcarSujo(); redesenhar(); $('novo-email').focus(); }
    }
    entrada.addEventListener('keydown', (ev) => {
      if (['Enter', ',', ';'].includes(ev.key)) { ev.preventDefault(); incluir(); }
    });
    entrada.addEventListener('blur', () => { if (entrada.value.trim()) incluir(); });
    return el('fieldset', { class: 'cob-grupo' }, el('legend', { text: 'E-mails de cobrança' }),
      el('div', { class: 'cli-emails' }, atual.emails.map((e, i) => el('span', { class: 'cli-chip fixo' }, e,
        el('button', { type: 'button', class: 'cli-x', 'aria-label': `Tirar ${e}`, text: '×',
          onclick: () => { atual.emails.splice(i, 1); marcarSujo(); redesenhar(); } }))), entrada),
      aviso, el('span', { class: 'sub', text: 'No modo validação o envio vai só para o e-mail de teste; estes aparecem no corpo.' }));
  }

  function redesenhar() {
    const foco = document.activeElement && document.activeElement.id;
    desenharEditor();
    if (foco && $(foco)) $(foco).focus();
  }

  function desenharEditor(mensagem) {
    const nome = el('input', { id: 'nome', value: atual.nome, maxlength: '120', placeholder: 'Ex.: BETA' });
    nome.addEventListener('input', () => { atual.nome = nome.value; marcarSujo(); });
    const estado = el('span', { id: 'estado', class: 'cli-estado', 'data-tom': mensagem ? 'ok' : null, text: mensagem || '' });
    const salvar = el('button', { type: 'button', class: 'botao primario', text: atual.id ? 'Salvar' : 'Cadastrar cliente', onclick: salvarAtual });
    const excluir = atual.id ? el('button', { type: 'button', class: 'botao discreto', text: 'Excluir cliente', onclick: excluirAtual }) : null;
    $('painel').replaceChildren(
      el('div', { class: 'cli-cab' }, el('h2', { text: atual.id ? atual.nome : 'Novo cliente' }),
        atual.pendentes ? el('span', { class: 'etiqueta', text: `${atual.pendentes} cobranças aguardando` }) : null),
      campo('Nome do cliente', nome),
      blocoCodigos(), blocoTaxa(),
      el('div', { class: 'cli-simulacao', id: 'simulacao', 'aria-live': 'polite', hidden: true }),
      blocoLayout(), blocoEmails(), blocoContatos(),
      el('div', { class: 'cli-rodape' }, salvar, excluir,
        el('button', { type: 'button', class: 'botao discreto', text: 'Voltar à visão geral', onclick: () => confirmarSaida(() => { sujo = false; visaoGeral(); }) }),
        estado));
    agendarSimulacao();
  }

  async function salvarAtual() {
    const corpo = { ...atual, codigos: atual.codigos };
    try {
      const r = await api(atual.id ? `/api/clientes/${atual.id}` : '/api/clientes', corpo);
      sujo = false;
      await carregar(r.id);
      if (window.Casca) Casca.atualizarMenu();
    } catch (e) {
      $('estado').textContent = e.message;
      $('estado').dataset.tom = 'perigo';
    }
  }

  async function excluirAtual() {
    if (!window.confirm(`Excluir o cliente ${atual.nome}? As cobranças dele voltam a ficar sem taxa.`)) return;
    try {
      await api(`/api/clientes/${atual.id}/remover`, {});
      atual = null; sujo = false;
      Casca.aviso('Cliente excluído.');
      await carregar();
    } catch (e) { erro(e.message); }
  }

  // --- frotas ---
  async function abrirFrotas() {
    atual = null; sujo = false;
    desenharLista();
    $('painel').replaceChildren(el('p', { class: 'sub', text: 'Carregando as frotas do ERP…' }));
    let r;
    try { r = await api('/api/frotas'); } catch (e) { erro(e.message); return; }
    const selects = [];
    const linhas = r.frotas.map((f) => {
      const s = el('select', { 'aria-label': `Tipo da frota ${f.descri}` }, el('option', { value: '', text: '—' }),
        Object.entries(r.tipos).map(([k, v]) => el('option', { value: k, text: v, selected: f.tipo === k })));
      s.addEventListener('change', () => { sujo = true; $('estado-frotas').textContent = 'Alterações não salvas'; $('estado-frotas').dataset.tom = 'aviso'; });
      selects.push([f, s]);
      return el('tr', {}, el('td', { text: f.descri || '(sem nome)' }), el('td', { class: 'sub', text: f.codfro }), el('td', {}, s));
    });
    const estado = el('span', { id: 'estado-frotas', class: 'cli-estado' });
    $('painel').replaceChildren(
      el('div', { class: 'cli-cab' }, el('h2', { text: 'Tipo de veículo por frota' })),
      el('p', { class: 'sub', text: 'Para clientes que cobram por tipo de veículo (ex.: BETA). O tipo é a frota do veículo do CT-e no cadastro de veículos do ERP. Frota sem tipo ligado e com reboque conta como carreta; sem reboque, quem valida escolhe na cobrança.' }),
      el('div', { class: 'pag-tabela-caixa' }, el('table', { class: 'pag-tabela' },
        el('thead', {}, el('tr', {}, el('th', { text: 'Frota' }), el('th', { text: 'Código' }), el('th', { text: 'Tipo' }))),
        el('tbody', {}, linhas))),
      el('div', { class: 'cli-rodape' }, el('button', {
        type: 'button', class: 'botao primario', text: 'Salvar',
        onclick: async () => {
          try {
            await api('/api/frotas', { frotas: selects.map(([f, s]) => ({ codfro: f.codfro, descri: f.descri, tipo: s.value || null })) });
            sujo = false;
            estado.textContent = 'Salvo. As cobranças aguardando validação já usam os tipos novos.'; estado.dataset.tom = 'ok';
          } catch (e) { estado.textContent = e.message; estado.dataset.tom = 'perigo'; }
        },
      }), estado));
  }

  $('novo').addEventListener('click', () => confirmarSaida(() => novo()));
  $('filtro').addEventListener('input', desenharLista);
  $('abrir-frotas').addEventListener('click', () => confirmarSaida(abrirFrotas));
  window.addEventListener('beforeunload', (ev) => { if (sujo) { ev.preventDefault(); ev.returnValue = ''; } });
  window.addEventListener('hashchange', () => { if (dados) confirmarSaida(abrirPeloEndereco); });
  carregar().then(() => { if (dados) abrirPeloEndereco(); });
})();
