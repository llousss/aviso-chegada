'use strict';
(function () {
  const $ = (id) => document.getElementById(id);
  const DIAS = Number(document.querySelector('.conteudo').dataset.dias || 7);
  const ATUALIZAR_MS = 60000;
  const TIPOS = [['chegada', 'Chegada'], ['1h', '1 h'], ['2h', '2 h'], ['3h', '3 h'], ['saida', 'Saída']];
  // estado da visita: texto curto da linha, ícone e texto completo (painel lateral e leitor de tela)
  const ESTADOS = {
    no_cliente: { curto: 'No cliente', icone: 'pino', longo: 'No cliente (cerca aberta)' },
    aberta: { curto: 'Aguardando saída', icone: 'ampulheta', longo: 'Em aberto, aguardando a saída' },
    saida_email: { curto: 'Saiu · cobrada', icone: 'moeda', longo: 'Saiu · cobrada (e-mail de saída enviado)' },
    saida_curta: { curto: 'Saiu antes de 3 h', icone: 'check', longo: 'Saiu antes de 3 h · sem e-mail de saída' },
    substituida: { curto: 'Substituída', icone: 'dividir', longo: 'Substituída (separada por pagador ou registro duplicado)' },
    sem_visita: { curto: 'Não esteve no cliente', icone: 'info', longo: 'Encerrada sem e-mail: nenhuma posição do rastreador no cliente nem entrada na cerca desde a chegada' },
    motorista_sim: { curto: 'Motorista chamado', icone: 'mensagem', longo: 'Sem cobrança: o motorista respondeu no WhatsApp que já foi chamado para a carga/descarga' },
  };
  const ESTADO = { E: 'enviado', P: 'pendente', N: 'sem e-mail (menos de 3 h)', X: 'substituído', F: 'sem e-mail (não esteve no cliente)',
    W: 'aguardando a resposta do motorista no WhatsApp', R: 'não enviado: o motorista respondeu que já foi chamado',
    S: 'não enviado: o motorista não respondeu (P31)', I: 'não enviado ao cliente: a pergunta não chegou ao motorista (aviso interno)' };
  // pergunta ao motorista de cada hora (P26): "já foi chamado para a carga/descarga?"
  const PERGUNTA = {
    sim: 'SIM: já foi chamado', nao: 'NÃO: ainda não foi chamado', aguardando: 'aguardando a resposta',
    sem_resposta: 'sem resposta no prazo (conta como NÃO)', a_enviar: 'aguardando o envio pelo WhatsApp',
    falhou: 'não enviada (falhou no WhatsApp)', nao_enviada: 'não enviada a tempo', substituida: 'não enviada: substituída pela pergunta da hora seguinte',
  };
  const ORIGEM_RESPOSTA = { BOTAO: 'pelo botão', TEXTO: 'por mensagem de texto', PAINEL: 'registrada pelo painel' };
  const FILA = { E: 'enviado', P: 'na fila', X: 'erro no envio' };
  const ENCERRADA = ['saida_email', 'saida_curta', 'substituida', 'sem_visita', 'motorista_sim'];
  const ORIGEM_SAIDA = { DOC: 'pelo CT-e/OST', VIEW: 'pelo painel (view)', GPS: 'pelo rastreador (GPS)', DUPLICADA: 'pelo outro registro da mesma visita',
    SEM_SINAL: 'pelo rastreador: última posição no cliente antes de uma falha de sinal (P32)' };
  const NIVEIS = { perigo: 0, aviso: 1, info: 2 };
  const SEMANA = ['domingo', 'segunda', 'terça', 'quarta', 'quinta', 'sexta', 'sábado'];
  // barra do tempo contado: 0–3 h ocupam 72% da largura, o resto é o excedente cobrado
  const PARTE_ATE_3H = 72;
  const POSICAO = { chegada: 0, '1h': PARTE_ATE_3H / 3, '2h': (PARTE_ATE_3H * 2) / 3, '3h': PARTE_ATE_3H, saida: 100 };
  const GLIFO = { chegada: 'pino', '1h': '1', '2h': '2', '3h': '3', saida: 'sair' };

  // ícones (traço, 24×24) criados pelo DOM: a CSP não deixa SVG nem estilo inline no HTML
  const ICONES = {
    pino: ['M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11z', 'M9.6 10a2.4 2.4 0 1 0 4.8 0a2.4 2.4 0 1 0-4.8 0'],
    ampulheta: ['M7 3h10', 'M7 21h10', 'M8 3v3.5c0 1.6 4 3.5 4 5.5s-4 3.9-4 5.5V21', 'M16 3v3.5c0 1.6-4 3.5-4 5.5s4 3.9 4 5.5V21'],
    moeda: ['M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0', 'M14.8 9.4c-.4-.9-1.5-1.6-2.8-1.6-1.6 0-2.8.8-2.8 2.1 0 2.9 5.6 1.5 5.6 4.4 0 1.3-1.2 2.1-2.8 2.1-1.4 0-2.5-.6-2.9-1.6', 'M12 5.8v2', 'M12 16.4v1.8'],
    check: ['M5 12.5l4.5 4.5L19 7.5'],
    dividir: ['M12 3v7', 'M12 10c0 3-6 4-6 8v3', 'M12 10c0 3 6 4 6 8v3'],
    coleta: ['M12 15V4', 'M7.5 8.5L12 4l4.5 4.5', 'M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4'],
    descarga: ['M12 4v11', 'M7.5 10.5L12 15l4.5-4.5', 'M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4'],
    sair: ['M10 4H5v16h5', 'M9 12h11', 'M16 8l4 4-4 4'],
    relogio: ['M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0', 'M12 7v5l3 2'],
    exclamacao: ['M12 5v9', 'M12 19h.01'],
    alerta: ['M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z', 'M12 9v4', 'M12 17h.01'],
    info: ['M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0', 'M12 11v5', 'M12 8h.01'],
    caminhao: ['M2 5h12v11H2z', 'M14 9h4l3 3.5V16h-7', 'M4.5 18.5a2 2 0 1 0 4 0a2 2 0 1 0-4 0', 'M15 18.5a2 2 0 1 0 4 0a2 2 0 1 0-4 0'],
    email: ['M3 5h18v14H3z', 'M3 6l9 7 9-7'],
    mensagem: ['M4 4h16v12H9l-5 4z', 'M8.5 10l2 2 4-4'],
  };
  const SVG = 'http://www.w3.org/2000/svg';
  function icone(nome) {
    const s = document.createElementNS(SVG, 'svg');
    s.setAttribute('viewBox', '0 0 24 24');
    s.setAttribute('class', 'ico');
    s.setAttribute('aria-hidden', 'true');
    s.setAttribute('focusable', 'false');
    for (const d of ICONES[nome] || []) {
      const p = document.createElementNS(SVG, 'path');
      p.setAttribute('d', d);
      s.append(p);
    }
    return s;
  }

  // visita encerrada: alerta que ficou 'P' não vai mais sair (o veículo saiu antes de atingir o tempo)
  function estadoTexto(v, t) {
    const estado = v.alertas[t] || 'P';
    const hora = ['1h', '2h', '3h'].includes(t);
    if (estado === 'P' && ENCERRADA.includes(v.situacao)) return 'não atingido (saiu antes)';
    // 1h/2h/3h 'N' (P26): liberado pela resposta NÃO ou pelo prazo, mas o veículo já tinha saído do raio
    if (hora && estado === 'N') return 'sem e-mail (o veículo já tinha saído quando a hora foi liberada)';
    // 1h/2h 'X' (P26): a visita foi vista já com mais horas; vale a pergunta da hora atual
    if (hora && t !== '3h' && estado === 'X' && v.situacao !== 'substituida') return 'pulado (a visita já estava na hora seguinte; vale a pergunta dela)';
    if (t === 'saida' && estado === 'R') return 'sem e-mail de saída: o motorista foi chamado (sem cobrança)';
    if (t === 'chegada' && estado === 'E') return 'enviado (só para a equipe interna)';
    return ESTADO[estado] || estado;
  }
  function perguntaDe(v, t) { return (v.perguntas || {})[String(parseInt(t, 10))] || null; }
  // texto completo da pergunta de uma hora: envio, prazo e resposta
  function perguntaTexto(p) {
    const partes = [];
    if (p.enviada) partes.push(`enviada ${quando(p.enviada)}`);
    if (p.situacao === 'sim' || p.situacao === 'nao') {
      const origem = ORIGEM_RESPOSTA[p.origem_resposta];
      partes.push(`${PERGUNTA[p.situacao]} (${quando(p.respondida)}${origem ? `, ${origem}` : ''})`);
    } else if (p.situacao === 'aguardando') {
      partes.push(`aguardando a resposta até ${quando(p.prazo)} (${p.minutos_prazo} min)`);
    } else if (p.situacao === 'sem_resposta') {
      partes.push(`sem resposta em ${p.minutos_prazo} min (conta como NÃO)`);
    } else {
      partes.push(PERGUNTA[p.situacao] || p.situacao);
    }
    return partes.join(' · ');
  }

  let dados = null;
  let filtro = 'todas';
  let aberta = null;      // id da visita no painel lateral
  let abertaJson = null;  // como estava a visita quando o painel foi montado (re-render só se mudou)
  let emailAberto = null; // id do e-mail na prévia (volta depois de uma atualização)
  let seguirHoje = true;  // tela em "hoje": pede o dia ao servidor (vira sozinha à meia-noite)
  let temporizador = null;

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
  // "2026-10-05T14:03:00" (hora do banco, sem fuso) -> partes, sem passar pelo fuso do navegador
  function partes(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso || '');
    return m ? { a: m[1], me: m[2], d: m[3], h: m[4], mi: m[5] } : null;
  }
  function quando(iso) {
    const p = partes(iso);
    if (!p) return '–';
    const mesmoDia = dados && `${p.a}-${p.me}-${p.d}` === dados.dia;
    return mesmoDia ? `${p.h}:${p.mi}` : `${p.d}/${p.me} ${p.h}:${p.mi}`;
  }
  function duracao(min) {
    if (min === null || min === undefined) return '–';
    const h = Math.floor(min / 60), m = Math.round(min % 60);
    return h ? `${h}h${String(m).padStart(2, '0')}` : `${m} min`;
  }
  function isoDia(d) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }
  function somarDias(dia, n) {
    const [a, m, d] = dia.split('-').map(Number);
    return isoDia(new Date(a, m - 1, d + n));
  }
  function emAberto(v) { return !ENCERRADA.includes(v.situacao); }
  function limites() { return dados.limites; }
  function problemas(v) {
    return (v.problemas || []).slice().sort((a, b) => NIVEIS[a.nivel] - NIVEIS[b.nivel]);
  }
  function plural(n, um, varios) { return `${n} ${n === 1 ? um : varios}`; }
  function hoje() { return dados.dia === dados.agora.slice(0, 10); }
  function estadoDe(v) { return ESTADOS[v.situacao] || { curto: v.situacao, icone: 'info', longo: v.situacao }; }
  function operacao(v) { return v.operacao === 'CARGA' ? 'Coleta' : 'Descarga'; }
  function iconeOperacao(v) { return icone(v.operacao === 'CARGA' ? 'coleta' : 'descarga'); }

  // ---------- carga ----------
  async function carregar(forcar) {
    const dia = seguirHoje ? '' : $('dia').value;  // vazio = hoje pela hora do banco
    const url = `/api/dia?data=${encodeURIComponent(dia)}${forcar ? '&atualizar=1' : ''}`;
    $('atualizar').disabled = true;
    try {
      const r = await fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      if (r.status === 401) { location.href = '/login'; return; }
      const j = await r.json();
      if (!r.ok) throw new Error(j.erro || `Erro ${r.status}`);
      dados = j;
      const hojeBanco = j.agora.slice(0, 10);
      $('dia').max = hojeBanco;
      $('dia').min = somarDias(hojeBanco, -DIAS);
      $('dia').value = j.dia;
      $('erro').hidden = true;
      render();
    } catch (e) {
      $('erro').textContent = `Não consegui atualizar: ${e.message}`;
      $('erro').hidden = false;
    } finally {
      $('atualizar').disabled = false;
      agendar();
    }
  }
  function agendar() {
    clearTimeout(temporizador);
    if (seguirHoje) {
      temporizador = setTimeout(() => { if (!document.hidden) carregar(false); else agendar(); }, ATUALIZAR_MS);
    }
  }

  // ---------- render ----------
  // linha pequena embaixo de um número: [[texto, classe], ...], pulando os vazios
  function sub(id, itens) {
    $(id).replaceChildren(...itens.filter(Boolean).map(([txt, cls]) => el('span', { class: cls || null, text: txt })));
  }
  const JANELA_PERTO = 60;  // "começam a cobrar em até 1 h"
  function minutosAte(iso) {
    const a = partes(dados.agora), b = partes(iso);
    if (!a || !b) return null;
    return (Date.UTC(+b.a, +b.me - 1, +b.d, +b.h, +b.mi) - Date.UTC(+a.a, +a.me - 1, +a.d, +a.h, +a.mi)) / 60000;
  }
  function excesso(v) { return Math.max(0, (v.minutos_contados || 0) - limites().cobranca); }
  function acima(v) { return emAberto(v) && (v.minutos_contados || 0) >= limites().cobranca; }
  function perto(v) {
    if (!emAberto(v) || acima(v) || !v.cobra_as) return false;
    const m = minutosAte(v.cobra_as);
    return m !== null && m <= JANELA_PERTO;
  }
  function esperandoMotorista(v) { return emAberto(v) ? ['3h', '2h', '1h'].find((t) => v.alertas[t] === 'W') || null : null; }

  function render() {
    const r = dados.resumo;
    const ehHoje = hoje();
    const abertas = dados.visitas.filter(emAberto);
    const pd = partes(dados.dia + 'T00:00');
    const dataTxt = `${SEMANA[new Date(+pd.a, +pd.me - 1, +pd.d).getDay()]}, ${pd.d}/${pd.me}`;
    $('titulo-dia').textContent = ehHoje ? 'Hoje' : `Dia ${pd.d}/${pd.me}`;
    document.title = `${ehHoje ? 'Hoje' : `Dia ${pd.d}/${pd.me}`} · Auditoria de alertas`;
    $('subtitulo-dia').textContent = `${dataTxt} · atualizado ${quando(dados.agora)}${ehHoje ? ' · atualiza sozinho a cada minuto' : ''}`;
    Casca.contador('hoje', ehHoje ? r.em_aberto : null, null, ehHoje ? `${r.em_aberto} no cliente agora` : null);

    // indicadores: hoje = o que está acontecendo; dia anterior = como terminou
    $('k-abertas-rotulo').textContent = ehHoje ? 'No cliente agora' : 'Em aberto';
    $('k-abertas-n').textContent = String(r.em_aberto);
    const cobrando = abertas.filter(acima).length;
    sub('k-abertas-sub', [cobrando > 0 && [`${cobrando} já cobrando`, 'acima'],
      [plural(abertas.filter((v) => v.operacao === 'CARGA').length, 'coleta', 'coletas')],
      [plural(abertas.filter((v) => v.operacao !== 'CARGA').length, 'descarga', 'descargas')]]);
    const k2 = $('k-perto'), k3 = $('k-acima');
    if (ehHoje) {
      const lista = abertas.filter(perto).sort((a, b) => (a.cobra_as < b.cobra_as ? -1 : 1));
      k2.dataset.filtro = 'perto';
      $('k-perto-rotulo').textContent = 'Começam a cobrar em até 1 h';
      $('k-perto-n').textContent = String(lista.length);
      if (lista.length) k2.dataset.tom = 'aviso'; else delete k2.dataset.tom;
      sub('k-perto-sub', lista.length ? lista.slice(0, 2).map((v) => [`${v.placa} ${quando(v.cobra_as)}`]).concat(lista.length > 2 ? [[`+${lista.length - 2}`]] : [])
        : [[abertas.length ? 'nenhuma na próxima hora' : 'nenhum veículo no cliente']]);
      k3.dataset.filtro = 'acima';
      k3.dataset.tom = 'cobra';
      $('k-acima-rotulo').textContent = 'Acima de 3 h agora';
      const exc = abertas.filter(acima).reduce((s, v) => s + excesso(v), 0);
      $('k-acima-n').textContent = exc ? duracao(exc) : '0';
      sub('k-acima-sub', [[cobrando ? `em ${plural(cobrando, 'veículo', 'veículos')} · vira cobrança na saída` : 'nenhum veículo acima de 3 h']]);
    } else {
      k2.dataset.filtro = 'cobradas';
      k2.dataset.tom = 'cobra';
      $('k-perto-rotulo').textContent = 'Saídas cobradas';
      $('k-perto-n').textContent = String(r.saidas_cobradas);
      sub('k-perto-sub', [[r.minutos_cobrados > 0 ? `${duracao(r.minutos_cobrados)} cobradas` : 'nenhuma no dia']]);
      k3.dataset.filtro = 'curtas';
      delete k3.dataset.tom;
      $('k-acima-rotulo').textContent = 'Saíram antes de 3 h';
      const curtas = dados.visitas.filter((v) => v.situacao === 'saida_curta');
      $('k-acima-n').textContent = String(curtas.length);
      const quase = curtas.filter((v) => (v.minutos_contados || 0) >= limites().aviso).length;
      sub('k-acima-sub', [quase > 0 ? [`${quase} perto de 3 h`, 'perto'] : ['sem cobrança']]);
    }
    $('k-visitas-rotulo').textContent = ehHoje ? 'Visitas hoje' : 'Visitas no dia';
    $('k-visitas-n').textContent = String(r.visitas);
    sub('k-visitas-sub', [r.coletas > 0 && [plural(r.coletas, 'coleta', 'coletas')],
      r.descargas > 0 && [plural(r.descargas, 'descarga', 'descargas')],
      [plural(r.emails, 'e-mail', 'e-mails')],
      r.emails_erro > 0 && [`${r.emails_erro} com erro`, 'erro-txt'],
      r.emails_fila > 0 && [`${r.emails_fila} na fila`, 'perto']]);
    marcarFiltros();
    renderSaude();
    renderAgir();
    renderLinhas();
    if (aberta !== null) {
      const v = dados.visitas.find((x) => x.id === aberta);
      if (v) abrir(v, true); else fechar();
    }
  }

  function renderSaude() {
    const s = dados.saude;
    let texto = s.texto;
    let detalhe = null;
    if (s.instalado && s.ultima_inicio && s.nivel === 'ok') { texto = 'Job em dia'; detalhe = `última execução ${quando(s.ultima_inicio)}`; }
    const dica = s.instalado
      ? `Execuções nas últimas 24 h: ${s.execucoes_24h} · com erro: ${s.com_erro_24h} · interrompidas: ${s.interrompidas_24h}`
        + (s.duracao_media_s !== null ? ` · duração média: ${s.duracao_media_s} s` : '')
      : 'A tabela LOG_EXECUCAO_AVISO_V2 ainda não existe no banco (chamado P22).';
    Casca.estado('menu-job', s.nivel, texto, detalhe, dica);
    $('atualizar').title = `Atualizado com a hora do banco: ${quando(dados.agora)}`;
  }

  // ----- precisa agir: avisos do job/fila, problemas das visitas abertas e cobranças travadas -----
  let menuInfo = null;  // contadores do menu (casca.js), para as cobranças travadas
  function renderAgir() {
    if (!dados) return;
    const itens = [];
    const comAviso = new Set();
    for (const a of dados.atencao) {
      const v = a.visita ? dados.visitas.find((x) => x.id === a.visita) : null;
      if (v) comAviso.add(v.id);
      itens.push({ nivel: a.nivel, titulo: a.texto, detalhe: a.detalhe, visita: v });
    }
    for (const v of dados.visitas) {
      if (comAviso.has(v.id)) continue;
      const probs = problemas(v);
      const espera = esperandoMotorista(v);
      const motorista = espera ? probs.find((p) => p.texto.includes('motorista')) : null;
      const grave = probs.find((p) => p.nivel !== 'info' && (emAberto(v) || p.nivel === 'perigo'));
      if (motorista) itens.push({ nivel: 'aviso', visita: v, titulo: `${v.placa} · ${v.cliente || 'cliente?'}`, detalhe: motorista.texto });
      else if (grave) itens.push({ nivel: grave.nivel, visita: v, titulo: `${v.placa} · ${v.cliente || 'cliente?'}`, detalhe: grave.texto });
    }
    if (menuInfo && menuInfo.bloqueadas) {
      itens.push({ nivel: 'perigo', link: '/cobrancas', acao: 'Ver cobranças',
        titulo: `${plural(menuInfo.bloqueadas, 'cobrança travada', 'cobranças travadas')} na validação`,
        detalhe: menuInfo.empresas_sem_cadastro ? `${plural(menuInfo.empresas_sem_cadastro, 'cliente sem', 'clientes sem')} taxa cadastrada` : 'pendências a resolver' });
    }
    itens.sort((a, b) => NIVEIS[a.nivel] - NIVEIS[b.nivel]);
    $('agir-n').textContent = itens.length ? String(itens.length) : '';
    $('agir-n').dataset.tom = itens.some((i) => i.nivel === 'perigo') ? 'perigo' : itens.length ? 'aviso' : '';
    $('agir-vazio').hidden = itens.length > 0;
    $('agir-lista').replaceChildren(...itens.map((i) => el('li', { 'data-nivel': i.nivel },
      el('span', { class: 'agir-ico' }, icone(i.nivel === 'info' ? 'info' : 'alerta')),
      el('span', { class: 'agir-txt' }, el('b', { text: i.titulo }), i.detalhe ? el('span', { text: i.detalhe }) : null),
      i.visita ? el('button', { type: 'button', class: 'botao pequeno', onclick: () => abrir(i.visita) }, 'Abrir visita')
        : i.link ? el('a', { class: 'botao pequeno primario', href: i.link, text: i.acao }) : el('span'))));
  }

  function texto_busca(v) {
    return [v.placa, v.cliente, v.pagador, v.manifesto, v.documentos, v.nfs, v.ots, v.codcli, v.codpag]
      .filter(Boolean).join(' ').toLowerCase();
  }

  const FILTRO_EXTRA = { perto: 'Só as que começam a cobrar em até 1 h', acima: 'Só as que estão acima de 3 h' };
  function visiveis() {
    const termo = $('busca').value.trim().toLowerCase();
    const op = $('operacao').value;
    return dados.visitas.filter((v) => {
      if (op && v.operacao !== op) return false;
      if (filtro === 'abertas' && !emAberto(v)) return false;
      if (filtro === 'cobradas' && v.situacao !== 'saida_email') return false;
      if (filtro === 'curtas' && v.situacao !== 'saida_curta') return false;
      if (filtro === 'perto' && !perto(v)) return false;
      if (filtro === 'acima' && !acima(v)) return false;
      return !termo || texto_busca(v).includes(termo);
    });
  }
  function marcarFiltros() {
    document.querySelectorAll('.filtros .segmentado button').forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.filtro === filtro)));
    document.querySelectorAll('.indicador').forEach((k) => k.setAttribute('aria-pressed', String(k.dataset.filtro === filtro && filtro !== 'todas')));
    $('filtro-extra').hidden = !FILTRO_EXTRA[filtro];
    if (FILTRO_EXTRA[filtro]) $('filtro-extra-txt').textContent = FILTRO_EXTRA[filtro];
  }
  function escolherFiltro(f, alternar) {
    filtro = alternar && filtro === f ? 'todas' : f;  // clicar de novo no indicador desfaz o filtro
    marcarFiltros();
    if (dados) renderLinhas();
  }

  // ----- barra do tempo contado (detalhe da visita), com um marco por e-mail -----
  function marcoEstado(v, t) {
    const estado = v.alertas[t] || 'P';
    const email = v.emails[t];
    if (email && email.status === 'X') return 'erro';
    if (email && email.status === 'P') return 'fila';
    if (['E', 'N', 'X', 'W', 'R', 'S', 'I'].includes(estado)) return estado;
    return ENCERRADA.includes(v.situacao) ? 'nao' : 'P';
  }
  function marcoTexto(v, t, nome) {
    const email = v.emails[t];
    const p = perguntaDe(v, t);
    let dica = `${nome}: ${estadoTexto(v, t)}`;
    if (email) dica += ` · fila ${quando(email.datinc)} (${FILA[email.status] || email.status})`;
    if (p) dica += ` · pergunta ao motorista: ${perguntaTexto(p)}`;
    return dica;
  }
  function marco(v, t, nome) {
    const e = marcoEstado(v, t);
    const glifo = e === 'fila' ? 'relogio' : e === 'erro' ? 'exclamacao' : GLIFO[t];
    const p = perguntaDe(v, t);
    // bolinha no canto: a pergunta daquela hora e a resposta do motorista
    return el('span', { class: `marco m-${t}`, 'data-e': e, title: marcoTexto(v, t, nome) },
      ICONES[glifo] ? icone(glifo) : glifo, p ? el('span', { class: 'resp', 'data-r': p.situacao }) : null);
  }
  function barra(v) {
    const lim = limites().cobranca;
    const contado = v.minutos_contados || 0;
    const base = el('span', { class: 'contado' });
    base.style.width = `${(Math.min(contado, lim) / lim) * PARTE_ATE_3H}%`;
    const exc = el('span', { class: 'excesso' });
    exc.style.width = `${(Math.min(Math.max(0, contado - lim), lim) / lim) * (100 - PARTE_ATE_3H)}%`;
    return el('div', { class: 'barra' }, el('span', { class: 'trilho' }), base, exc,
      TIPOS.map(([t, nome]) => marco(v, t, nome)));
  }
  // legenda da barra: quanto falta para cobrar, quanto passou ou como a visita terminou
  function cobranca(v) {
    const { aviso, cobranca: lim } = limites();
    const contado = v.minutos_contados || 0;
    if (v.situacao === 'substituida') return { icone: 'dividir', texto: v.origem_saida === 'DUPLICADA' ? 'registro duplicado' : 'separada por pagador' };
    if (v.situacao === 'sem_visita') return { icone: 'info', texto: 'sem posição no cliente' };
    if (v.situacao === 'saida_email') return { tom: 'cobra', icone: 'moeda', texto: `${duracao(v.minutos_cobrados)} cobradas` };
    if (v.situacao === 'saida_curta') return { tom: 'ok', icone: 'check', texto: 'sem cobrança' };
    if (v.situacao === 'motorista_sim') return { tom: 'ok', icone: 'mensagem', texto: 'sem cobrança (motorista)' };
    const esperando = esperandoMotorista(v);
    if (esperando) return { tom: 'perto', icone: 'mensagem', texto: `aguardando o motorista (${esperando.replace('h', ' h')})` };
    if (contado >= lim) return { tom: 'cobra', icone: 'moeda', texto: `+${duracao(contado - lim)} acima de 3 h` };
    if (contado >= aviso) return { tom: 'perto', icone: 'relogio', texto: `cobra em ${duracao(lim - contado)}` };
    return { texto: `faltam ${duracao(lim - contado)} para 3 h` };
  }
  function legendaCobranca(c) {
    return el('div', { class: 'v-cobra', 'data-tom': c.tom || null }, c.icone ? icone(c.icone) : null, el('span', { text: c.texto }));
  }

  function tempoSecundario(v) {
    if (v.situacao === 'sem_visita') return `chegada registrada ${quando(v.chegada)} · o veículo não esteve no cliente`;
    if (!v.saida) return `há ${duracao(v.minutos_total)} · desde ${quando(v.chegada)}`;
    return `${quando(v.chegada)} → ${quando(v.saida)} · ${duracao(v.minutos_total)}`;
  }
  function tempoDica(v) {
    return [`Chegada ${quando(v.chegada)}`,
      v.contagem_explicacao || (v.inicio_contagem ? `contagem a partir de ${quando(v.inicio_contagem)}` : null),
      v.saida ? `saída ${quando(v.saida)}` : null, `${duracao(v.minutos_total)} no total`,
      v.cobra_as ? `completa 3 h às ${quando(v.cobra_as)} se continuar no cliente` : null].filter(Boolean).join(' · ');
  }

  // ----- linha da visita: faixa | veículo | cliente | tempo (barra 0–8 h + bolinhas) | situação -----
  const ESCALA_MIN = 480;  // a barra da lista vai de 0 a 8 h; o traço forte é 3 h
  function forma(v, t) {
    const e = marcoEstado(v, t);
    if (e === 'E' || e === 'R') return 'ok';
    if (e === 'fila' || e === 'W') return 'espera';
    if (e === 'erro') return 'erro';
    if (e === 'I') return 'alerta';
    if (e === 'P') return 'vazio';
    return 'nao';
  }
  function tbarra(v) {
    const lim = limites().cobranca;
    const contado = Math.min(v.minutos_contados || 0, ESCALA_MIN);
    const c = el('span', { class: 'tb-c' });
    c.style.width = `${(Math.min(contado, lim) / ESCALA_MIN) * 100}%`;
    const x = el('span', { class: 'tb-x' });
    x.style.left = `${(lim / ESCALA_MIN) * 100}%`;
    x.style.width = `${(Math.max(0, contado - lim) / ESCALA_MIN) * 100}%`;
    const tracos = [60, 120].map((m) => { const s = el('span', { class: 'tb-t' }); s.style.left = `${(m / ESCALA_MIN) * 100}%`; return s; });
    const t3 = el('span', { class: 'tb-3' });
    t3.style.left = `${(lim / ESCALA_MIN) * 100}%`;
    return el('span', { class: `tbar${(v.minutos_contados || 0) > ESCALA_MIN ? ' passou' : ''}` }, c, x, tracos, t3);
  }
  function bolinhas(v) {
    return el('span', { class: 'mks' }, TIPOS.map(([t, nome]) => el('span', { class: 'mk-item', title: marcoTexto(v, t, nome) },
      el('span', { class: 'mk', 'data-f': forma(v, t) }), nome)));
  }
  // faixa e pílula da situação: cor + texto (a cor nunca vai sozinha)
  function situacaoLinha(v) {
    const { aviso, cobranca: lim } = limites();
    const contado = v.minutos_contados || 0;
    const est = estadoDe(v);
    if (emAberto(v)) {
      const espera = esperandoMotorista(v);
      const p = espera ? perguntaDe(v, espera) : null;
      const depois = v.situacao === 'aberta' ? 'aguardando saída' : 'no cliente';
      if (espera) return { s: 'perto', tom: 'aviso', pill: 'Motorista: sem resposta', sub: p && p.prazo ? `prazo ${quando(p.prazo)}` : `pergunta de ${espera.replace('h', ' h')}` };
      if (contado >= lim) return { s: 'cobra', tom: 'cobra', pill: `Cobrando +${duracao(contado - lim)}`, sub: depois };
      if (contado >= aviso) return { s: 'perto', tom: 'aviso', pill: `Cobra em ${duracao(lim - contado)}`, sub: depois };
      return { s: 'conta', tom: 'acento', pill: 'Contando', sub: `faltam ${duracao(lim - contado)} · ${depois}` };
    }
    if (v.situacao === 'saida_email') return { s: 'cobra', tom: 'cobra', pill: `Cobrada ${duracao(v.minutos_cobrados)}`, sub: 'e-mail de saída enviado' };
    if (v.situacao === 'saida_curta') {
      return contado >= aviso ? { s: 'perto', tom: 'aviso', pill: 'Sem cobrança', sub: `saiu ${duracao(lim - contado)} antes de cobrar` }
        : { s: 'ok', tom: 'ok', pill: 'Sem cobrança', sub: 'saiu antes de 3 h' };
    }
    if (v.situacao === 'motorista_sim') return { s: 'ok', tom: 'ok', pill: 'Motorista chamado', sub: 'sem cobrança' };
    return { s: 'neutro', tom: null, pill: est.curto, sub: v.situacao === 'substituida' ? cobranca(v).texto : null };
  }

  function linha(v, compacta) {
    const est = estadoDe(v);
    const probs = problemas(v);
    const sit = situacaoLinha(v);
    const extras = [v.nfs ? 'NF' : null, v.ots ? 'OT' : null].filter(Boolean);
    const docsCurtos = [v.manifesto ? `Manif. ${v.manifesto}` : null, v.documentos, extras.length ? `+ ${extras.join(', ')}` : null]
      .filter(Boolean).join(' · ');
    const docsTodos = [v.manifesto ? `Manif. ${v.manifesto}` : null, v.documentos, v.nfs ? `NF ${v.nfs}` : null, v.ots ? `OT ${v.ots}` : null].filter(Boolean).join(' · ');
    const aberta_ = emAberto(v);
    const ladoTempo = aberta_ ? (v.cobra_as ? `cobra às ${quando(v.cobra_as)}` : `há ${duracao(v.minutos_total)}`) : tempoSecundario(v);
    // leitor de tela: a linha inteira numa frase (o desenho da barra fica escondido dele)
    const rotulo = [`${v.placa}, ${operacao(v).toLowerCase()}, ${est.longo}`, v.cliente || 'cliente não identificado',
      v.pagador ? `pagador ${v.pagador}` : null, v.sem_manifesto ? 'sem manifesto' : null,
      `${duracao(v.minutos_contados)} contadas, ${tempoSecundario(v)}`, v.contagem_explicacao,
      v.cobra_as ? `completa 3 h às ${quando(v.cobra_as)}` : null,
      `${sit.pill}${sit.sub ? `, ${sit.sub}` : ''}`,
      `E-mails: ${TIPOS.map(([t, nome]) => marcoTexto(v, t, nome)).join('; ')}`,
      probs.length ? `Atenção: ${probs.map((p) => p.texto).join('; ')}` : null].filter(Boolean).join('. ');
    return el('li', {}, el('div', {
      class: `visita${compacta ? ' compacta' : ''}`, role: 'button', tabindex: '0', 'data-id': v.id, 'data-estado': v.situacao,
      'data-s': sit.s, 'aria-label': rotulo, 'aria-current': v.id === aberta ? 'true' : 'false',
      onclick: () => abrir(v), onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); abrir(v); } },
    },
    el('div', { class: 'v-veiculo' },
      el('span', { class: 'placa', text: v.placa }),
      el('span', { class: 'op' }, iconeOperacao(v), operacao(v), aberta_ && !compacta ? ` · desde ${quando(v.chegada)}` : null)),
    el('div', { class: 'v-cliente' },
      el('div', { class: 'cliente', title: v.cliente || '', text: v.cliente || 'Cliente não identificado' }),
      (v.pagador || v.sem_manifesto || docsCurtos) ? el('div', { class: 'v-docs' },
        v.pagador ? el('span', { class: 'etiqueta', 'data-tom': 'acento', title: `Pagador ${v.codpag} - ${v.pagador}`, text: `Pagador: ${v.pagador}` }) : null,
        v.sem_manifesto ? el('span', { class: 'etiqueta', title: 'Coleta sem manifesto (chave provisória)', text: 'sem manifesto' }) : null,
        docsCurtos ? el('span', { class: 'docs', title: docsTodos, text: docsCurtos }) : null) : null,
      probs.length ? el('div', { class: 'v-problema', 'data-nivel': probs[0].nivel, title: probs.map((p) => p.texto).join('\n') },
        icone(probs[0].nivel === 'info' ? 'info' : 'alerta'),
        el('span', { text: probs[0].texto + (probs.length > 1 ? ` (+${probs.length - 1})` : '') })) : null,
      // P33: chegou num dia anterior ao da entrega/coleta programada: a V2 só conta das 08h do dia programado
      v.contagem_explicacao ? el('div', { class: 'v-nota', title: v.contagem_explicacao },
        icone('relogio'), el('span', { text: v.contagem_explicacao })) : null),
    el('div', { class: 'v-tempo', title: tempoDica(v), 'aria-hidden': 'true' },
      el('div', { class: 'vt-l' }, el('span', {}, el('strong', { text: duracao(v.minutos_contados) }), ' contadas'),
        el('span', { class: 'vt-lado', text: ladoTempo })),
      compacta ? null : tbarra(v),
      compacta ? null : bolinhas(v)),
    el('div', { class: 'v-situacao' },
      el('span', { class: 'pill', 'data-tom': sit.tom, text: sit.pill }),
      sit.sub ? el('span', { class: 'vs-sub', text: sit.sub }) : null)));
  }

  // em aberto: quem cobra primeiro (acima de 3 h, maior excedente primeiro; depois a hora em que completa 3 h)
  function ordemUrgencia(a, b) {
    const ea = excesso(a), eb = excesso(b);
    if (ea || eb) return eb - ea;
    return (a.cobra_as || '9') < (b.cobra_as || '9') ? -1 : (a.cobra_as || '9') > (b.cobra_as || '9') ? 1 : 0;
  }

  let verEncerradas = false;
  let ganttModo = 'principais';
  function renderLinhas() {
    const vs = visiveis();
    const { aviso, cobranca: lim } = limites();
    const abertas = vs.filter(emAberto).sort(ordemUrgencia);
    const encerradas = vs.filter((v) => !emAberto(v));
    const conta = (lista, f) => lista.filter(f).length;
    const ehHoje = hoje();

    $('g-abertas').hidden = abertas.length === 0;
    $('g-abertas-titulo').textContent = ehHoje ? 'No cliente agora' : 'Em aberto';
    $('g-abertas-n').textContent = String(abertas.length);
    $('g-abertas-resumo').replaceChildren(...[
      [conta(abertas, (v) => v.minutos_contados >= lim), 'acima de 3 h', 'acima'],
      [conta(abertas, (v) => v.minutos_contados >= aviso && v.minutos_contados < lim), 'perto de 3 h', 'perto'],
    ].filter(([n]) => n > 0).map(([n, txt, cls]) => el('span', { class: cls, text: `${n} ${txt}` })));
    $('l-abertas').replaceChildren(...abertas.map((v) => linha(v, false)));

    $('g-encerradas').hidden = encerradas.length === 0;
    $('g-encerradas-titulo').textContent = ehHoje ? 'Encerradas hoje' : 'Encerradas no dia';
    $('g-encerradas-n').textContent = String(encerradas.length);
    const n = (sit) => conta(encerradas, (v) => v.situacao === sit);
    const quase = conta(encerradas, (v) => v.situacao === 'saida_curta' && v.minutos_contados >= aviso);
    const partesDesfecho = [
      { n: n('saida_email'), cls: 'd-cobra', rotulo: 'cobradas' },
      { n: n('saida_curta') - quase, cls: 'd-ok', rotulo: 'saíram antes de 3 h' },
      { n: quase, cls: 'd-quase', rotulo: 'saíram perto de 3 h' },
      { n: n('motorista_sim'), cls: 'd-ok2', rotulo: 'motorista chamado, sem cobrança' },
      { n: n('substituida') + n('sem_visita'), cls: 'd-neutro', rotulo: 'substituídas ou sem visita' },
    ];
    $('desfecho').replaceChildren(
      Graficos.empilhada(partesDesfecho, encerradas.length || 1),
      el('div', { class: 'desfecho-leg' }, partesDesfecho.map((p) => el('span', { class: p.n ? null : 'zero' },
        el('i', { class: p.cls }), `${p.n} ${p.rotulo}`))));
    // lista das encerradas: aberta pela pessoa, ou sozinha quando o filtro/busca já é sobre elas
    const automatico = !!$('busca').value.trim() || ['cobradas', 'curtas'].includes(filtro) || !ehHoje;
    const mostrar = verEncerradas || automatico;
    $('l-encerradas').hidden = !mostrar;
    $('ver-encerradas').hidden = automatico;
    $('ver-encerradas').textContent = verEncerradas ? 'Esconder lista' : `Ver lista (${encerradas.length})`;
    $('ver-encerradas').setAttribute('aria-expanded', String(mostrar));
    $('l-encerradas').replaceChildren(...(mostrar ? encerradas.map((v) => linha(v, true)) : []));

    if ($('gantt-caixa').open) renderGantt(vs);  // gráfico por horário: só quando a pessoa abre (revisão do dia)
    $('vazio').hidden = vs.length > 0;
    $('vazio').textContent = dados.visitas.length ? 'Nenhuma visita neste filtro.' : 'Nenhuma visita registrada neste dia.';
  }

  function renderGantt(vs) {
    const principais = ganttModo === 'principais';
    const lista = vs.filter((v) => !['substituida', 'sem_visita'].includes(v.situacao))
      .filter((v) => !principais || emAberto(v) || (v.minutos_total || 0) >= 60)
      .sort((a, b) => (a.chegada < b.chegada ? -1 : 1));
    const caixa = $('gantt');
    if (!lista.length) {
      caixa.replaceChildren(el('p', { class: 'vazio', text: principais ? 'Nenhuma visita aberta nem encerrada com 1 h ou mais neste filtro.' : 'Nenhuma visita neste filtro.' }));
      return;
    }
    caixa.replaceChildren(Graficos.linhaDoDia({
      visitas: lista, dia: dados.dia, agora: dados.agora, hoje: hoje(), limite: limites().cobranca, aviso: limites().aviso,
      aoAbrir: (v) => abrir(v),
      rotulo: (v) => `${v.placa}, ${v.cliente || ''}: ${duracao(v.minutos_contados)} contadas, ${tempoSecundario(v)}${v.cobra_as ? `, completa 3 h às ${quando(v.cobra_as)}` : ''}`,
    }));
  }

  // ---------- painel lateral ----------
  function titulo(texto, ajuda) {
    return el('h3', {}, el('span', { class: 'h3-texto', text: texto }), ' ', Ajuda.botao(ajuda));
  }

  function itemTempo(marcador, titulo, quandoTxt, extra) {
    return el('li', {}, marcador || el('span', { class: 'ponto', 'aria-hidden': 'true' }),
      el('div', { class: 't-titulo', text: titulo }),
      quandoTxt ? el('div', { class: 't-quando', text: quandoTxt }) : null,
      extra || null);
  }

  function botaoEmail(email) {
    return el('button', {
      type: 'button', class: 'botao',
      onclick: () => mostrarEmail(email, true),
    }, 'Ver e-mail');
  }

  function mostrarEmail(email, rolar) {
    emailAberto = email.id;
    $('d-corpo').querySelectorAll('.previa').forEach((f) => f.remove());
    const bloco = $('d-previa');
    bloco.hidden = false;
    bloco.querySelector('.h3-texto').textContent = `E-mail nº ${email.id}`;
    // isolado pelo servidor: a resposta vem com CSP sandbox (sem scripts, sem formulários, origem opaca, sem rede)
    bloco.append(el('iframe', { class: 'previa', src: `/email/${email.id}`, title: 'Prévia do e-mail', referrerpolicy: 'no-referrer' }));
    if (rolar) bloco.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  // trajeto do veículo durante a visita (posições do rastreador): janela "Visita" = chegada até a saída (ou agora),
  // com folga de 10 a 30 min; "± 2 h" para ver como chegou e para onde foi
  function secaoTrajeto(v) {
    if (!v.chegada) return null;
    const { HORA, MIN, ms } = Trajeto;
    const cheg = ms(v.chegada);
    const fimVisita = v.saida ? ms(v.saida) : ms(dados.agora);
    const marcas = [{ t: v.chegada, tipo: 'chegada', rotulo: 'chegada' }];
    if (v.saida) marcas.push({ t: v.saida, tipo: 'saida', rotulo: 'saída' });
    for (const [t, nome] of TIPOS) {
      const e = v.emails[t];
      if (e) marcas.push({ t: e.datinc, tipo: 'email', rotulo: `e-mail ${t === 'chegada' || t === 'saida' ? `de ${nome.toLowerCase()}` : `de ${nome}`}` });
      const p = perguntaDe(v, t);
      if (p && p.respondida && (p.situacao === 'sim' || p.situacao === 'nao')) {
        marcas.push({ t: p.respondida, tipo: 'email', rotulo: `motorista: ${p.situacao === 'sim' ? 'SIM' : 'NÃO'} (${nome})` });
      }
    }
    // folga proporcional: numa visita de 10 min, 30 min para cada lado esconderiam o trecho no cliente
    const folga = Math.max(10 * MIN, Math.min(30 * MIN, (fimVisita - cheg) / 2));
    // página Posição no modo visita: chegada −30 min até a saída +30 min (ou até agora), GPS × cerca × V2
    const pagina = `/posicao?${new URLSearchParams({ placa: v.placa.replace(/-/g, ''), inicio: v.chegada.slice(0, 16),
      ...(v.saida ? { fim: v.saida.slice(0, 16) } : {}), ...(v.codcli ? { cliente: String(v.codcli) } : {}), visita: String(v.id) })}`;
    return el('section', { class: 'bloco' }, titulo('Trajeto no cliente', 'trajeto'),
      el('a', { class: 'd-link-posicao', href: pagina, text: 'Conferir a visita no GPS (página Posição) ›' }), Trajeto.secao({
      chave: `v${v.id}`, placa: v.placa, cliente: v.codcli, marcas,
      manterFim: !v.saida,  // em aberto há mais de 24 h: mostra as últimas 24 h (com a posição atual)
      foco: v.saida ? ms(v.saida) : undefined,  // encerrada: cursor na saída; em aberto: na última posição
      janelas: { Visita: [cheg - folga, fimVisita + folga], '± 2 h': [cheg - 2 * HORA, fimVisita + 2 * HORA] },
    }));
  }

  function linhaDa(id) {
    return [...document.querySelectorAll('.visita')].find((n) => Number(n.dataset.id) === id);
  }
  function marcarLinhaAtual() {
    document.querySelectorAll('.visita').forEach((n) => n.setAttribute('aria-current', String(Number(n.dataset.id) === aberta)));
  }

  function abrir(v, manterRolagem) {
    const json = JSON.stringify(v);
    if (manterRolagem && v.id === aberta && json === abertaJson) return;  // nada mudou: não mexe na prévia
    // atualização automática com alguém digitando no painel (ex.: "Ir para"): deixa para a próxima
    const ativo = document.activeElement;
    if (manterRolagem && ativo && $('d-corpo').contains(ativo) && /^(INPUT|SELECT|TEXTAREA)$/.test(ativo.tagName)) return;
    const focoTrajeto = manterRolagem && ativo && ativo.closest && ativo.closest('#d-corpo .trajeto') ? ativo.getAttribute('data-foco') : null;
    if (v.id !== aberta) emailAberto = null;
    aberta = v.id;
    abertaJson = json;
    const est = estadoDe(v);
    $('detalhe').dataset.estado = v.situacao;
    if (v.tempo_fase) $('detalhe').dataset.fase = v.tempo_fase; else delete $('detalhe').dataset.fase;
    $('d-ico').replaceChildren(icone(est.icone));
    $('d-titulo').replaceChildren(el('span', { class: 'placa', text: v.placa }),
      el('span', { class: 'op' }, iconeOperacao(v), operacao(v)), el('span', { class: 'selo', text: est.curto }));
    $('d-sub').textContent = v.cliente || 'Cliente não identificado';
    const corpo = $('d-corpo');
    const rolagem = corpo.scrollTop;

    const eventos = [];
    eventos.push(itemTempo(null, 'Chegada no cliente', quando(v.chegada)));
    if (v.inicio_contagem) {
      eventos.push(itemTempo(null, 'Início da contagem', v.contagem_explicacao
        ? `${quando(v.inicio_contagem)} (${v.contagem_explicacao})`
        : `${quando(v.inicio_contagem)} (chegada entre 05h e 08h conta a partir das 08h; de domingo 00h a segunda 08h não conta)`));
    }
    for (const [t, nome] of TIPOS) {
      const estado = v.alertas[t] || 'P';
      const email = v.emails[t];
      const p = perguntaDe(v, t);
      if (p) {
        eventos.push(itemTempo(el('span', { class: 'marco', 'data-p': p.situacao }, icone('mensagem')),
          `Pergunta de ${nome} ao motorista${p.motorista ? ` (${p.motorista})` : ''}`, perguntaTexto(p)));
      }
      const tituloEv = t === 'chegada' ? 'E-mail de chegada (interno)' : t === 'saida' ? 'E-mail de saída' : `Alerta de ${nome}`;
      let txt = estadoTexto(v, t);
      if (email) txt = `entrou na fila às ${quando(email.datinc)} · ${FILA[email.status] || email.status}`;
      else if (estado === 'E') txt = 'enviado (e-mail não encontrado na fila: ela é limpa após ~15 dias)';
      if (t === 'saida' && estado === 'P' && v.cerca_aberta) txt = 'aguardando: a cerca do cliente continua aberta';
      if (t === 'saida' && estado === 'E' && v.minutos_cobrados) txt += ` · ${duracao(v.minutos_cobrados)} cobradas`;
      eventos.push(itemTempo(marco(v, t, nome), tituloEv, txt, email ? botaoEmail(email) : null));
      // P31: aviso interno de pergunta que não chegou ao motorista (no lugar do e-mail da hora ao cliente)
      const falha = v.emails[`falha_${t}`];
      if (falha) {
        eventos.push(itemTempo(null, `Aviso interno: pergunta de ${nome} não enviada`,
          `entrou na fila às ${quando(falha.datinc)} · ${FILA[falha.status] || falha.status} · sem e-mail ao cliente`, botaoEmail(falha)));
      }
      // aviso interno da resposta SIM, logo depois do alerta da hora em que o motorista respondeu
      if (v.emails.chamado && p && p.situacao === 'sim') {
        const c = v.emails.chamado;
        eventos.push(itemTempo(null, 'Aviso interno: motorista chamado',
          `entrou na fila às ${quando(c.datinc)} · ${FILA[c.status] || c.status} · sem e-mail ao cliente`, botaoEmail(c)));
      }
    }
    if (v.saida) {
      const origem = ORIGEM_SAIDA[v.origem_saida];
      eventos.splice(eventos.length - 1, 0, itemTempo(null, 'Saída do cliente', origem ? `${quando(v.saida)} · ${origem}` : quando(v.saida)));
    }

    const motorista = Object.values(v.perguntas || {}).map((p) => p.motorista).filter(Boolean).pop();
    const dados_doc = [
      ['Situação', est.longo],
      ['Motorista', motorista ? `${motorista} (da pergunta no WhatsApp)` : null],
      ['Manifesto', v.sem_manifesto ? 'Sem manifesto (chave provisória da coleta)' : v.manifesto],
      ['Documentos', v.documentos],
      // P33: a programada mais cedo dos documentos, gravada pela SP (descarga: entrega; carga: coleta)
      [v.programada && v.programada.tipo === 'coleta' ? 'Coleta programada' : 'Entrega programada',
        v.programada ? quando(v.programada.data) + (v.pela_programada ? ' · chegou antes: conta das 08h desse dia' : '') : null],
      ['NF', v.nfs],
      ['OT', v.ots],
      ['Pagador', v.pagador ? `${v.codpag} - ${v.pagador}` : 'Um pagador só (lista do grupo de operação)'],
      ['Cliente', v.codcli ? `${v.codcli} - ${v.cliente || ''}` : v.cliente],
      ['Controle', `ID ${v.id} · registrado ${quando(v.registrado)}`],
    ].filter(([, x]) => x);

    const probs = problemas(v);
    const rotulos = el('div', { class: 'marcos-rotulos', 'aria-hidden': 'true' }, TIPOS.map(([t, nome]) => {
      const s = el('span', { text: nome });
      s.style.left = `${POSICAO[t]}%`;
      return s;
    }));

    corpo.replaceChildren(...[
      probs.length ? el('section', { class: 'bloco' }, titulo('Precisa de atenção', 'atencao'),
        el('ul', { class: 'd-problemas' }, probs.map((p) => el('li', { 'data-nivel': p.nivel },
          icone(p.nivel === 'info' ? 'info' : 'alerta'), el('span', { text: p.texto }))))) : null,
      el('section', { class: 'bloco' },
        titulo('Tempo no cliente', 'tempos'),
        el('div', { class: 'tempos' },
          el('div', {}, el('span', { text: 'Total' }), el('strong', { text: duracao(v.minutos_total) })),
          el('div', {}, el('span', { text: 'Contado' }), el('strong', { text: duracao(v.minutos_contados) })),
          el('div', { class: 't-cobrado' }, el('span', { text: 'Cobrado' }), el('strong', { text: v.minutos_cobrados ? duracao(v.minutos_cobrados) : '–' }))),
        el('div', { class: 'd-barra', 'aria-hidden': 'true' }, barra(v), rotulos, legendaCobranca(cobranca(v)))),
      el('section', { class: 'bloco' }, titulo('Linha do tempo', 'linhaTempo'), el('ol', { class: 'linha-tempo' }, eventos)),
      secaoTrajeto(v),
      el('section', { class: 'bloco' }, titulo('Carga e documentos', 'documentos'),
        el('dl', { class: 'dados' }, dados_doc.flatMap(([k, x]) => [el('dt', { text: k }), el('dd', { text: String(x) })]))),
      el('section', { class: 'bloco' }, titulo('Destinatários', 'destinatarios'),
        v.destinatarios.length
          ? el('ul', { class: 'destinatarios' }, v.destinatarios.map((d) => el('li', { text: d })))
          : el('p', { class: 'pequeno', text: 'Ainda não definidos.' })),
      v.anotacao ? el('section', { class: 'bloco' }, titulo('Anotação no e-mail', 'anotacao'), el('p', { class: 'anotacao', text: v.anotacao })) : null,
      el('section', { class: 'bloco', id: 'd-previa', hidden: true }, titulo('E-mail', 'previa')),
    ].filter(Boolean));
    const emailDaVisita = Object.values(v.emails).find((e) => e.id === emailAberto);
    if (emailDaVisita) mostrarEmail(emailDaVisita, false); else emailAberto = null;
    if (manterRolagem) corpo.scrollTop = rolagem; else corpo.scrollTop = 0;
    if (focoTrajeto) {
      const n = corpo.querySelector(`.trajeto [data-foco="${CSS.escape(focoTrajeto)}"]`);
      if (n) n.focus({ preventScroll: true });
    }
    $('detalhe').hidden = false;
    $('veu').hidden = false;
    marcarLinhaAtual();
    if (!manterRolagem) $('d-fechar').focus();
  }

  function fechar() {
    Ajuda.fechar();
    const voltar = aberta;
    aberta = null;
    abertaJson = null;
    emailAberto = null;
    $('detalhe').hidden = true;
    $('veu').hidden = true;
    marcarLinhaAtual();
    const n = voltar !== null && linhaDa(voltar);  // teclado: o foco volta para a linha que abriu o painel
    if (n) n.focus({ preventScroll: true });
  }

  // ---------- eventos ----------
  function mudarDia(dia) {
    const hojeDia = dados ? dados.agora.slice(0, 10) : isoDia(new Date());
    const min = somarDias(hojeDia, -DIAS);
    if (dia > hojeDia) dia = hojeDia;
    if (dia < min) dia = min;
    seguirHoje = dia === hojeDia;
    $('dia').value = dia;
    fechar();
    carregar(false);
  }

  // J/K: desce e sobe pelas linhas visíveis (a lista de encerradas só conta quando está aberta)
  function moverFoco(passo) {
    const linhas = [...document.querySelectorAll('.lista:not([hidden]) .visita')];
    if (!linhas.length) return;
    const i = linhas.indexOf(document.activeElement);
    const prox = linhas[i < 0 ? (passo > 0 ? 0 : linhas.length - 1) : Math.min(linhas.length - 1, Math.max(0, i + passo))];
    prox.focus();
    prox.scrollIntoView({ block: 'nearest' });
  }

  function iniciar() {
    document.querySelectorAll('[data-ico]:not([data-ico-feito])').forEach((n) => n.prepend(icone(n.dataset.ico)));
    $('dia').value = isoDia(new Date());  // só até a primeira resposta; depois vale a data do banco
    $('dia').addEventListener('change', () => { if ($('dia').value) mudarDia($('dia').value); });
    $('dia-anterior').addEventListener('click', () => mudarDia(somarDias($('dia').value, -1)));
    $('dia-seguinte').addEventListener('click', () => mudarDia(somarDias($('dia').value, 1)));
    $('hoje').addEventListener('click', () => { seguirHoje = true; fechar(); carregar(false); });
    $('atualizar').addEventListener('click', () => carregar(true));
    $('busca').addEventListener('input', () => dados && renderLinhas());
    $('operacao').addEventListener('change', () => dados && renderLinhas());
    document.querySelectorAll('.filtros .segmentado button').forEach((b) => b.addEventListener('click', () => escolherFiltro(b.dataset.filtro)));
    document.querySelectorAll('.indicador').forEach((k) => k.addEventListener('click', () => escolherFiltro(k.dataset.filtro, true)));
    $('filtro-extra-limpar').addEventListener('click', () => escolherFiltro('todas'));
    $('ver-encerradas').addEventListener('click', () => { verEncerradas = !verEncerradas; if (dados) renderLinhas(); });
    document.querySelectorAll('[data-gantt]').forEach((b) => b.addEventListener('click', () => {
      ganttModo = b.dataset.gantt;
      document.querySelectorAll('[data-gantt]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      if (dados) renderGantt(visiveis());
    }));
    $('gantt-caixa').addEventListener('toggle', () => { if ($('gantt-caixa').open && dados) renderGantt(visiveis()); });
    $('como-ler').addEventListener('click', () => $('d-como-ler').showModal());
    document.querySelectorAll('#d-como-ler [data-fechar]').forEach((b) => b.addEventListener('click', () => $('d-como-ler').close()));
    $('d-como-ler').addEventListener('close', () => Ajuda.fechar());
    $('d-fechar').addEventListener('click', fechar);
    $('veu').addEventListener('click', () => { if (aberta !== null) fechar(); });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if (document.querySelector('dialog[open]')) return;
        if (aberta !== null) fechar();
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey || Casca.digitando() || document.querySelector('dialog[open]')) return;
      if (e.key === '/') { e.preventDefault(); $('busca').focus(); $('busca').select(); return; }
      if (!$('detalhe').hidden) return;
      const k = e.key.toLowerCase();
      const livre = document.activeElement === document.body || !!document.activeElement.closest('.dia-nav');
      if (k === 'j' || k === 'k') { e.preventDefault(); moverFoco(k === 'j' ? 1 : -1); }
      else if (e.key === 'ArrowLeft' && livre) { e.preventDefault(); mudarDia(somarDias($('dia').value, -1)); }
      else if (e.key === 'ArrowRight' && livre) { e.preventDefault(); mudarDia(somarDias($('dia').value, 1)); }
    });
    // endereço antigo do painel de posição (/#posicao) agora é a página Posição
    if (window.location.hash === '#posicao') window.location.replace('/posicao');
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && seguirHoje) carregar(false);
    });
    document.addEventListener('casca:menu', (e) => { menuInfo = e.detail; renderAgir(); });
    carregar(false);
  }

  iniciar();
}());
