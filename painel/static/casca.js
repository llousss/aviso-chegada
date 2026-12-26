'use strict';
// Casca comum (menu lateral, estados do rodapé do menu e avisos rápidos). Sem HTML vindo do servidor:
// todo texto entra por textContent (a CSP não deixa script nem estilo inline).
window.Casca = (function () {
  const $ = (id) => document.getElementById(id);
  const SVG = 'http://www.w3.org/2000/svg';
  const ICONES = {
    radar: ['M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0', 'M12 12l5-5', 'M12 7a5 5 0 1 0 5 5'],
    moeda: ['M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0', 'M14.8 9.4c-.4-.9-1.5-1.6-2.8-1.6-1.6 0-2.8.8-2.8 2.1 0 2.9 5.6 1.5 5.6 4.4 0 1.3-1.2 2.1-2.8 2.1-1.4 0-2.5-.6-2.9-1.6', 'M12 5.8v2', 'M12 16.4v1.8'],
    predio: ['M4 21V5l8-2v18', 'M12 8l8 2.5V21', 'M3 21h18', 'M7.5 8h1', 'M7.5 12h1', 'M7.5 16h1', 'M15.5 13h1', 'M15.5 17h1'],
    grafico: ['M4 20V4', 'M4 20h16', 'M8 16v-4', 'M12 16V8', 'M16 16v-6', 'M20 16v-9'],
    pino: ['M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11z', 'M9.6 10a2.4 2.4 0 1 0 4.8 0a2.4 2.4 0 1 0-4.8 0'],
    relogio: ['M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0', 'M12 7v5l3 2'],
  };
  const MENU_MS = 120000;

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

  // número no item do menu; tom 'perigo' quando há algo travado
  function contador(chave, n, tom, dica) {
    const s = $(`menu-n-${chave}`);
    if (!s) return;
    s.textContent = n ? String(n) : '';
    if (tom) s.dataset.tom = tom; else delete s.dataset.tom;
    if (dica) s.title = dica; else s.removeAttribute('title');
  }

  // linha de estado no rodapé do menu (job da V2, modo de envio)
  function estado(id, nivel, titulo, detalhe, dica) {
    preencher($(`${id}-cel`), nivel, titulo, null, dica);  // cópia curta no topo (celular, sem o menu lateral)
    preencher($(id), nivel, titulo, detalhe, dica);
  }
  function preencher(box, nivel, titulo, detalhe, dica) {
    if (!box) return;
    box.dataset.nivel = nivel || 'neutro';
    box.replaceChildren(document.createElement('b'));
    box.firstChild.textContent = titulo;
    if (detalhe) {
      const sm = document.createElement('small');
      sm.textContent = detalhe;
      box.append(sm);
    }
    box.title = dica || '';
    box.hidden = false;
  }

  function envio(e) {
    if (!e) return;
    if (e.faltando && e.faltando.length) {
      estado('menu-envio', 'aviso', 'Envio não configurado', 'cobranças só validam', `Falta no .env do servidor: ${e.faltando.join(', ')}`);
    } else if (e.real) {
      estado('menu-envio', 'ok', 'Envio real', 'cobrança vai para o cliente');
    } else {
      estado('menu-envio', 'aviso', 'Modo validação', 'envio só para o e-mail de teste', `E-mail de teste: ${(e.teste || []).join(', ')}`);
    }
  }

  async function carregarMenu() {
    try {
      const r = await fetch('/api/menu', { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (!r.ok) return;
      const d = await r.json();
      contador('cobrancas', d.pendentes + d.validadas, d.bloqueadas ? 'perigo' : null,
        `${d.pendentes} aguardando validação${d.bloqueadas ? ` (${d.bloqueadas} travadas)` : ''} · ${d.validadas} validadas a enviar`);
      contador('clientes', d.empresas_sem_cadastro, d.empresas_sem_cadastro ? 'perigo' : null,
        d.empresas_sem_cadastro ? `${d.empresas_sem_cadastro} empresa(s) sem cadastro travando cobranças` : null);
      envio(d.envio);
      document.dispatchEvent(new CustomEvent('casca:menu', { detail: d }));
    } catch (e) { /* menu é só apoio: sem rede, fica como está */ }
  }

  // aviso rápido no canto (some sozinho); acao = {texto, fazer}
  function aviso(texto, opcoes) {
    const o = opcoes || {};
    const box = $('avisos-rapidos');
    if (!box) return;
    const item = document.createElement('div');
    item.className = 'aviso-rapido';
    if (o.tom) item.dataset.tom = o.tom;
    const t = document.createElement('span');
    t.textContent = texto;
    item.append(t);
    let timer = null;
    const fechar = () => { clearTimeout(timer); item.remove(); };
    if (o.acao) {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = o.acao.texto;
      b.addEventListener('click', () => { fechar(); o.acao.fazer(); });
      item.append(b);
    }
    box.append(item);
    timer = setTimeout(fechar, o.ms || (o.acao ? 8000 : 4500));
  }

  function digitando() {
    const a = document.activeElement;
    return !!a && (/^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName) || a.isContentEditable);
  }

  document.querySelectorAll('.menu [data-ico]').forEach((n) => { n.prepend(icone(n.dataset.ico)); n.dataset.icoFeito = '1'; });
  carregarMenu();
  setInterval(() => { if (!document.hidden) carregarMenu(); }, MENU_MS);

  return { icone, contador, estado, aviso, atualizarMenu: carregarMenu, digitando };
}());
