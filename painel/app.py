"""Auditoria dos alertas de raio V2 (Flask + Waitress), para a rede local.

O banco do ERP é só lido (banco.py). A aba Cobranças (cobrancas.py) guarda as cobranças de estadia num arquivo local
(dados/cobrancas.db) e envia a planilha validada por e-mail (envio.py).

Uso:
  python app.py                               sobe o app (porta PORT, padrão 8000, em 0.0.0.0)
  python app.py definir-senha <usuario>       cria o usuário ou troca a senha (e grava SECRET_KEY no .env)
  python app.py remover-usuario <usuario>     remove o usuário

Usuários em usuarios.json (ver usuarios.py, que o painel do servidor também usa); mudanças valem na hora.
"""
import hashlib
import io
import logging
import os
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from flask import (Flask, Response, abort, jsonify, redirect, render_template, request, send_file, session,
                   url_for)
from werkzeug.security import check_password_hash

import configuracao
import sessoes_ativas
import usuarios as cadastro

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / '.env'
ARQUIVOS_ENV = configuracao.carregar(BASE_DIR)

import auditoria  # noqa: E402
import tendencias  # noqa: E402
import banco  # noqa: E402
import cobrancas  # noqa: E402
import envio  # noqa: E402
import paradas  # noqa: E402
import posicoes  # noqa: E402

PORTA_PADRAO = 8000
DIAS_HISTORICO = 7              # o controle da V2 é limpo com 7 dias
CACHE_SEGUNDOS = 30
MAX_FALHAS, BLOQUEIO = 5, timedelta(minutes=15)
ESPERA_CACHE = 30               # s esperando outra leitura do mesmo dia antes de desistir (banco lento)

log = logging.getLogger('auditoria')
app = Flask(__name__)
app.json.sort_keys = False  # ordem dos dicionários (ex.: toco, truck, carreta) chega igual na tela
app.config.update(
    SECRET_KEY=os.environ.get('SECRET_KEY'),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Strict',
    SESSION_COOKIE_NAME='auditoria_raio',
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=16 * 1024,
)
# Quem está usando agora, para a aba "Usuários ativos" do painel do servidor (só na memória).
SESSOES = sessoes_ativas.Sessoes()
sessoes_ativas.instalar(app, SESSOES)

_falhas = {}
_falhas_lock = threading.Lock()
_cache = {}
_cache_locks = {}               # um lock por dia: um dia lento não segura os outros
_cache_locks_lock = threading.Lock()


def usuarios():
    """{login: cadastro} só dos ativos (usuarios.json, relido quando muda)."""
    return {k: u for k, u in cadastro.todos().items() if u.get('ativo')}


def _marca_senha(u):
    # Vai na sessão: trocar a senha pelo painel derruba quem estava logado com a antiga.
    return hashlib.sha256(u['senha_hash'].encode()).hexdigest()[:16]


# --- segurança ---
# só a pasta do Leaflet 1.9.4: liberar o cdnjs inteiro deixaria carregar outras bibliotecas de lá (gadgets que
# driblam a CSP) se um dia houver uma injeção na página
CDN_MAPA = 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/'  # Leaflet (página Posição)
TILES_MAPA = 'https://tile.openstreetmap.org'  # tiles do mapa de ruas (página Posição)


@app.after_request
def cabecalhos(resp):
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    if request.path.startswith('/email/'):
        # prévia do e-mail (e as mensagens de erro dela): só dentro do iframe da própria página, isolada pelo
        # sandbox da CSP (sem scripts, sem formulários, origem opaca, sem rede) e fora do cache do navegador
        resp.headers['Content-Security-Policy'] = ("sandbox; default-src 'none'; style-src 'unsafe-inline'; "
                                                   "img-src data:; frame-ancestors 'self'")
        resp.headers['X-Frame-Options'] = 'SAMEORIGIN'
        resp.headers['Cache-Control'] = 'no-store'
        return resp
    resp.headers['X-Frame-Options'] = 'DENY'
    script, estilo, imagem = "'self'", "'self'", "'self' data:"
    if request.path == '/posicao':
        # mapa de ruas da página Posição: Leaflet do cdnjs (versão fixa, com SRI) e as imagens dos tiles do
        # OpenStreetMap. Só a região do mapa vai ao servidor de tiles; placa e horário não saem do app.
        script, estilo = f"'self' {CDN_MAPA}", f"'self' {CDN_MAPA}"
        imagem = f"'self' data: {TILES_MAPA}"
    resp.headers['Content-Security-Policy'] = (f"default-src 'self'; script-src {script}; style-src {estilo}; "
                                               f"img-src {imagem}; frame-src 'self'; frame-ancestors 'none'; "
                                               "form-action 'self'; base-uri 'none'")
    if request.path.startswith('/api/'):
        resp.headers['Cache-Control'] = 'no-store'
    return resp


def _csrf():
    if 'csrf' not in session:
        session['csrf'] = secrets.token_urlsafe(32)
    return session['csrf']


app.jinja_env.globals['csrf_token'] = _csrf


@app.before_request
def proteger():
    if request.endpoint in ('login', 'static', sessoes_ativas.ENDPOINT):
        return None
    u = usuarios().get(session.get('usuario') or '')
    if not u or session.get('marca') != _marca_senha(u):
        session.clear()
        if request.path.startswith('/api/') or request.path.startswith('/email/'):
            return jsonify(erro='Sessão expirada. Entre de novo.'), 401
        return redirect(url_for('login'))
    if request.method == 'POST':
        enviado = request.headers.get('X-CSRF-Token') or request.form.get('csrf')
        if not enviado or not secrets.compare_digest(enviado, session.get('csrf', '')):
            return jsonify(erro='Token CSRF inválido. Recarregue a página.'), 403
    SESSOES.marcar(session['usuario'], u.get('nome'))
    return None


def _ip():
    return request.remote_addr or '?'


@app.route('/login', methods=['GET', 'POST'])
def login():
    erro = None
    if request.method == 'POST':
        enviado = request.form.get('csrf', '')
        # Sem sessão, session.get('csrf', '') é '' e compare_digest('', '') daria True.
        if not enviado or not secrets.compare_digest(enviado, session.get('csrf', '')):
            erro = 'Página expirada. Tente de novo.'
        else:
            ip = _ip()
            # A tentativa conta antes de conferir a senha, dentro do lock: requisições em paralelo não
            # conseguem ler o mesmo contador e passar do limite.
            # As falhas valem por BLOQUEIO a partir da primeira (erros espalhados em semanas não bloqueiam).
            with _falhas_lock:
                agora = datetime.now()
                falhas, ate, primeira = _falhas.get(ip, (0, None, agora))
                bloqueado = ate is not None and agora < ate
                if not bloqueado:
                    if ate is not None or agora - primeira > BLOQUEIO:
                        falhas, primeira = 0, agora
                    falhas += 1
                    _falhas[ip] = ((0, agora + BLOQUEIO, agora) if falhas >= MAX_FALHAS
                                   else (falhas, None, primeira))
            usuario = request.form.get('usuario', '').strip().lower()
            u = usuarios().get(usuario)
            if bloqueado:
                erro = f'Muitas tentativas. Tente de novo às {ate:%H:%M}.'
            elif u and check_password_hash(u['senha_hash'], request.form.get('senha', '')):
                with _falhas_lock:
                    _falhas.pop(ip, None)
                session.clear()
                session.permanent = True
                session['usuario'] = usuario
                session['marca'] = _marca_senha(u)
                _csrf()
                log.info('Login de %s (%s)', usuario, ip)
                return redirect(url_for('index'))
            else:
                log.warning('Login recusado de %s (%d)', ip, falhas)
                time.sleep(1)
                erro = 'Usuário ou senha incorretos.'
    return render_template('login.html', erro=erro)


@app.post('/logout')
def logout():
    SESSOES.sair(session.get('usuario'))
    session.clear()
    return redirect(url_for('login'))


# --- páginas ---
@app.get('/')
def index():
    return render_template('index.html', usuario=session['usuario'], dias=DIAS_HISTORICO, pagina='hoje')


@app.get('/posicao')
def pagina_posicao():
    return render_template('posicao.html', usuario=session['usuario'], pagina='posicao')


@app.get('/paradas')
def pagina_paradas():
    return render_template('paradas.html', usuario=session['usuario'], pagina='paradas')


def _dia_pedido(texto, hoje):
    """Data pedida (YYYY-MM-DD) dentro dos últimos DIAS_HISTORICO dias; vazio = hoje."""
    if not texto:
        return hoje
    try:
        dia = datetime.strptime(texto, '%Y-%m-%d').date()
    except ValueError:
        abort(400, description='Data inválida.')
    if dia > hoje or dia < hoje - timedelta(days=DIAS_HISTORICO):
        abort(400, description=f'Escolha uma data dos últimos {DIAS_HISTORICO} dias.')
    return dia


def _ler_dia(texto_dia):
    with banco.Conexao() as c:
        agora, log_instalado = c.agora()
        dia = _dia_pedido(texto_dia, agora.date())
        inicio = datetime.combine(dia, datetime.min.time())
        fim = inicio + timedelta(days=1)
        visitas = c.visitas(inicio, fim, incluir_abertas=(dia == agora.date()))
        # e-mails desde a visita mais antiga da lista (para ligar) e das últimas 24 h (avisos da fila)
        desde = min([inicio, agora - auditoria.JANELA_FILA] + [v['DATA_INCLUSAO'] for v in visitas if v['DATA_INCLUSAO']])
        emails = c.emails(desde - timedelta(minutes=1))
        execucoes = c.log_execucoes() if log_instalado else []
        # perguntas ao motorista (P26): desde a chegada mais antiga das visitas que têm pergunta, com 12 h de folga
        # (registro duplicado da mesma visita usa as perguntas do registro anterior, de até 12 h antes)
        chegadas = [v['DATA_CHEGADA'] for v in visitas if v.get('ID_PERGUNTA') and v['DATA_CHEGADA']]
        perguntas = c.perguntas(min(chegadas) - timedelta(hours=12)) if chegadas else []
    return auditoria.montar_dia(agora, inicio, fim, visitas, emails, log_instalado, execucoes, perguntas)


def _lock_do_dia(chave):
    with _cache_locks_lock:
        return _cache_locks.setdefault(chave, threading.Lock())


class _DiaOcupado(Exception):
    """Outra leitura do mesmo dia está demorando (banco lento)."""


CACHE_DIA_PASSADO = 600  # s: dia anterior quase não muda (só saídas atrasadas); Tendências lê 8 dias de uma vez


def _obter_dia(texto, forcar=False):
    """JSON do dia (texto 'AAAA-MM-DD' ou '' = hoje), lido do banco ou do cache. Lock por dia: duas telas pedindo o
    mesmo dia fazem uma leitura só; com o banco lento, quem espera desiste em ESPERA_CACHE s em vez de prender as
    threads do Waitress."""
    lock = _lock_do_dia(texto)
    if not lock.acquire(timeout=ESPERA_CACHE):
        raise _DiaOcupado()
    try:
        guardado = _cache.get(texto)
        passado = bool(guardado) and bool(texto) and guardado[1]['dia'] != guardado[1]['agora'][:10]
        validade = CACHE_DIA_PASSADO if passado else CACHE_SEGUNDOS
        if guardado and not forcar and time.monotonic() - guardado[0] < validade:
            return guardado[1]
        dados = _ler_dia(texto)
        _cache[texto] = (time.monotonic(), dados)
        for chave in [k for k, (t, _) in list(_cache.items()) if time.monotonic() - t > 2 * CACHE_DIA_PASSADO]:
            _cache.pop(chave, None)
        return dados
    finally:
        lock.release()


@app.get('/api/dia')
def api_dia():
    texto = request.args.get('data', '').strip()
    if texto and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', texto):
        abort(400, description='Data inválida.')
    try:
        return jsonify(_obter_dia(texto, request.args.get('atualizar') == '1'))
    except _DiaOcupado:
        return jsonify(erro='O banco está demorando para responder. Tente de novo em instantes.'), 503
    except banco.ErroBanco as e:
        return jsonify(erro=str(e)), 503


@app.get('/tendencias')
def pagina_tendencias():
    return render_template('tendencias.html', usuario=session['usuario'], pagina='tendencias', dias=DIAS_HISTORICO)


@app.get('/api/tendencias')
def api_tendencias():
    """Últimos DIAS_HISTORICO dias + hoje, com a mesma leitura (e o mesmo cache) do /api/dia; sem consulta nova."""
    try:
        hoje = _obter_dia('')
        dia0 = datetime.strptime(hoje['dia'], '%Y-%m-%d').date()
        dias = [_obter_dia((dia0 - timedelta(days=n)).isoformat()) for n in range(DIAS_HISTORICO, 0, -1)] + [hoje]
    except _DiaOcupado:
        return jsonify(erro='O banco está demorando para responder. Tente de novo em instantes.'), 503
    except banco.ErroBanco as e:
        return jsonify(erro=str(e)), 503
    dados = tendencias.montar(dias)
    dados['cobrancas_mes'] = cobrancas.resumo_mensal()
    return jsonify(dados)


HISTORICO_POSICOES = timedelta(days=90)   # o rastreador guardava ~58 dias em 10/2026; acima disso nem consulta
_cache_pos = {}
_cache_pos_lock = threading.Lock()


def _hora(texto, campo):
    try:
        return datetime.strptime(texto or '', '%Y-%m-%dT%H:%M')
    except ValueError:
        abort(400, description=f'{campo} inválido (use data e hora).')


@app.get('/api/posicoes')
def api_posicoes():
    """Trajeto de qualquer veículo da frota numa janela de até 24 h (posição do motorista: dado pessoal, cada
    consulta fica registrada no log com o usuário)."""
    cod = posicoes.codvei(request.args.get('placa'))
    if not cod:
        abort(400, description='Placa inválida.')
    inicio = _hora(request.args.get('inicio'), 'Início')
    fim = _hora(request.args.get('fim'), 'Fim')
    if fim <= inicio:
        abort(400, description='O fim precisa ser depois do início.')
    if fim - inicio > posicoes.JANELA_MAXIMA:
        abort(400, description='Escolha um período de no máximo 24 h.')
    cliente_txt = request.args.get('cliente', '').strip()
    if cliente_txt and not re.fullmatch(r'[0-9]{1,9}', cliente_txt):
        abort(400, description='Cliente inválido.')
    codcli = int(cliente_txt) if cliente_txt else None

    # toda consulta fica no log, inclusive as que saem do cache (quem viu a posição de qual veículo e quando)
    log.info('Posições: %s consultou %s de %s a %s', session['usuario'], cod, inicio, fim)
    chave = (cod, inicio, fim, codcli)
    with _cache_pos_lock:
        guardado = _cache_pos.get(chave)
        if guardado and time.monotonic() < guardado[0]:
            return jsonify(guardado[1])
    try:
        with banco.Conexao() as c:
            agora, _ = c.agora()
            if inicio > agora or inicio < agora - HISTORICO_POSICOES:
                abort(400, description='Escolha um período dos últimos 90 dias, até agora.')
            linhas = c.posicoes(cod, inicio, fim)
            vizinhas = c.posicoes_vizinhas(cod, inicio, fim, inicio - timedelta(days=3), fim + timedelta(days=3))
            cliente, cercas, eventos, pontos = None, [], [], []
            if codcli:
                cliente, cercas = c.geo_cliente(codcli)
                pontos = c.cerca_pontos(codcli)
                eventos = c.cerca_eventos(cod, codcli, inicio, fim)
    except banco.ErroBanco as e:
        return jsonify(erro=str(e)), 503
    dados = posicoes.montar(cod, inicio, fim, agora, linhas, vizinhas, cliente, cercas, eventos, pontos)
    # janela já encerrada não muda mais; a que chega até agora recebe posição nova a cada ~2 min
    validade = 300 if fim < agora - timedelta(minutes=10) else 60
    with _cache_pos_lock:
        _cache_pos[chave] = (time.monotonic() + validade, dados)
        for k in [k for k, (ate, _) in list(_cache_pos.items()) if time.monotonic() > ate]:
            _cache_pos.pop(k, None)
        while len(_cache_pos) > 200:  # teto: um usuário não enche a memória com janelas diferentes
            _cache_pos.pop(next(iter(_cache_pos)))
    return jsonify(dados)


CACHE_GEO = 3600  # s: cercas e coordenadas de clientes quase não mudam
_cache_geo = {'ate': 0.0, 'loc': None}
_cache_geo_lock = threading.Lock()


def _localizador(c):
    """Cercas + clientes com coordenada, lidos do banco no máximo uma vez por hora."""
    with _cache_geo_lock:
        if _cache_geo['loc'] is not None and time.monotonic() <= _cache_geo['ate']:
            return _cache_geo['loc']
    # lido fora do lock: banco lento numa consulta não prende as outras (no pior caso, duas leituras iguais)
    loc = paradas.Localizador(*c.geo_todos())
    with _cache_geo_lock:
        _cache_geo.update(loc=loc, ate=time.monotonic() + CACHE_GEO)
    return loc


def _data(texto, campo):
    try:
        return datetime.strptime(texto or '', '%Y-%m-%d')
    except ValueError:
        abort(400, description=f'{campo} inválida.')


def _paradas_do_periodo(placa, texto_de, texto_ate, acao):
    """Dados de /api/paradas (validação, log por usuário e cache comuns à tela e à planilha). Pode levantar
    banco.ErroBanco."""
    cod = posicoes.codvei(placa)
    if not cod:
        abort(400, description='Placa inválida.')
    de = _data(texto_de, 'Data inicial')
    ate = _data(texto_ate, 'Data final')
    if ate < de:
        abort(400, description='A data final precisa ser igual ou depois da inicial.')
    inicio, fim = de, ate + timedelta(days=1)
    if fim - inicio > paradas.PERIODO_MAXIMO:
        abort(400, description='Escolha um período de no máximo 31 dias.')

    # posição do motorista é dado pessoal: toda consulta e toda planilha ficam no log com o usuário
    log.info('Paradas: %s %s %s de %s a %s', session['usuario'], acao, cod, de.date(), ate.date())
    chave = ('paradas', cod, inicio, fim)
    with _cache_pos_lock:
        guardado = _cache_pos.get(chave)
        if guardado and time.monotonic() < guardado[0]:
            return guardado[1]
    with banco.Conexao() as c:
        agora, _ = c.agora()
        if inicio > agora or inicio < agora - HISTORICO_POSICOES:
            abort(400, description='Escolha um período dos últimos 90 dias, até hoje.')
        fim_consulta = min(fim, agora)
        linhas = c.posicoes_periodo(cod, inicio, fim_consulta)
        visitas = c.visitas_placa(posicoes.placa_exibicao(cod), inicio, fim_consulta)
        geo = _localizador(c)
    dados = paradas.montar(cod, inicio, fim, agora, linhas, geo, visitas)
    validade = 300 if fim < agora - timedelta(minutes=10) else 60
    with _cache_pos_lock:
        _cache_pos[chave] = (time.monotonic() + validade, dados)
        while len(_cache_pos) > 200:
            _cache_pos.pop(next(iter(_cache_pos)))
    return dados


@app.get('/api/paradas')
def api_paradas():
    """Histórico de paradas de um veículo, de um dia a outro (até 31 dias): onde e quanto tempo ficou parado."""
    try:
        return jsonify(_paradas_do_periodo(request.args.get('placa'), request.args.get('de'), request.args.get('ate'),
                                           'consultou'))
    except banco.ErroBanco as e:
        return jsonify(erro=str(e)), 503


@app.post('/api/paradas/planilha')
def api_paradas_planilha():
    """Planilha Excel das paradas que estão na tela (com os filtros). A tela manda o início de cada parada em minutos
    desde o começo do período (cabe no limite do corpo mesmo com mil paradas); o servidor relê os dados (do cache) e
    monta o arquivo, então nada do que vai na planilha vem do navegador, fora o texto do filtro, só para o cabeçalho."""
    corpo = _corpo()
    itens, minimo, filtro = corpo.get('inicios'), corpo.get('minimo'), corpo.get('filtro') or ''
    if (not isinstance(itens, list) or not itens or len(itens) > 5000
            or not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 31 * 1440 for x in itens)):
        abort(400, description='Nenhuma parada para a planilha.')
    if minimo not in (5, 15, 30, 60, 180) or not isinstance(filtro, str):
        abort(400, description='Pedido inválido.')
    try:
        dados = _paradas_do_periodo(corpo.get('placa'), corpo.get('de'), corpo.get('ate'), 'baixou a planilha de')
    except banco.ErroBanco as e:
        return jsonify(erro=str(e)), 503
    inicio = datetime.fromisoformat(dados['inicio'])
    pedidos = set(itens)
    indices = [i for i, p in enumerate(dados['paradas'])
               if int((datetime.fromisoformat(p['de']) - inicio).total_seconds() // 60) in pedidos]
    if len(indices) != len(pedidos):
        return jsonify(erro='As paradas mudaram desde que a tela foi carregada. Clique em "Ver paradas" e baixe de novo.'), 409
    conteudo = paradas.planilha(dados, indices, minimo, re.sub(r'\s+', ' ', filtro)[:200].strip(), session['usuario'],
                                datetime.fromisoformat(dados['agora']))
    nome = f"paradas_{dados['placa']}_{corpo['de']}_a_{corpo['ate']}.xlsx"
    return send_file(io.BytesIO(conteudo), as_attachment=True, download_name=nome, max_age=0,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@app.get('/email/<int:id_email>')
def email(id_email):
    """HTML do e-mail como saiu na fila, para o iframe da prévia (cabeçalhos de isolamento em cabecalhos())."""
    try:
        with banco.Conexao() as c:
            r = c.email_conteudo(id_email)
    except banco.ErroBanco as e:
        return Response(str(e), status=503, mimetype='text/plain')
    if not r:
        abort(404)
    return Response(r['CONTEUDO'] or '', mimetype='text/html')


# --- cobrança de estadia (cobrancas.py: arquivo local; banco só leitura; envio.py: SMTP) ---
@app.get('/cobrancas')
def pagina_cobrancas():
    return render_template('cobrancas.html', usuario=session['usuario'], pagina='cobrancas')


def _corpo():
    dados = request.get_json(silent=True)
    if dados is None:
        dados = {}
    if not isinstance(dados, dict):
        abort(400, description='Pedido inválido.')
    return dados


def _executar(funcao):
    """Roda a ação e traduz as recusas para a tela (409 = não pode no estado atual)."""
    try:
        resultado = funcao()
    except cobrancas.Recusado as e:
        return jsonify(erro=str(e)), 409
    except LookupError:
        return jsonify(erro='Cobrança não encontrada.'), 404
    except envio.ErroEnvio as e:
        return jsonify(erro=str(e)), 502
    except banco.ErroBanco as e:
        return jsonify(erro=str(e)), 503
    return jsonify(resultado if resultado is not None else {'ok': True})


@app.get('/api/cobrancas')
def api_cobrancas():
    status = request.args.get('status', 'pendente')
    if status not in cobrancas.STATUS and status != 'todas':
        abort(400, description='Situação inválida.')
    busca = request.args.get('busca', '').strip()[:60]
    dados = cobrancas.listar(status, busca)
    desde = cobrancas.desde_configurado()
    dados.update(envio=envio.situacao(), desde=desde.strftime('%Y-%m-%d') if desde else None)
    return jsonify(dados)


@app.get('/api/menu')
def api_menu():
    """Contadores do menu lateral (só o arquivo local das cobranças; não consulta o banco do ERP)."""
    dados = cobrancas.contadores_menu()
    dados['envio'] = envio.situacao()
    return jsonify(dados)


@app.post('/api/cobrancas/validar-lote')
def api_cobrancas_validar_lote():
    ids = _corpo().get('ids')
    if not isinstance(ids, list) or not ids or len(ids) > 200 or not all(type(i) is int and i > 0 for i in ids):
        abort(400, description='Escolha de 1 a 200 cobranças.')
    return _executar(lambda: cobrancas.validar_lote(ids, session['usuario']))


@app.post('/api/cobrancas/capturar')
def api_cobrancas_capturar():
    def capturar():
        with banco.Conexao() as c:
            return {'novas': cobrancas.capturar(c)}
    return _executar(capturar)


@app.get('/api/cobrancas/por-visita/<int:id_v2>')
def api_cobranca_por_visita(id_v2):
    """Cobrança do registro da V2, para o link da página Posição (só o arquivo local; não consulta o ERP)."""
    return jsonify(cobranca=cobrancas.por_visita(id_v2))


@app.get('/api/cobrancas/<int:id_>')
def api_cobranca(id_):
    def ler():
        det = cobrancas.detalhe(id_)
        try:
            para, reais = envio.destinatarios(det['pagador_cadastro'])
        except cobrancas.Recusado:
            para, reais = [], []
        det.update(envio=envio.situacao(), destinatarios={'para': para, 'reais': reais},
                   layouts=cobrancas.LAYOUTS, taxas=cobrancas.TAXAS_SUGERIDAS)
        return det
    return _executar(ler)


@app.post('/api/cobrancas/<int:id_>/<acao>')
def api_cobranca_acao(id_, acao):
    usuario = session['usuario']
    dados = _corpo()

    def recarregar():
        with banco.Conexao() as c:
            cobrancas.recarregar_erp(c, id_, usuario, str(dados.get('documentos') or '')[:4000])

    def enviar():
        para, real = envio.enviar(id_, usuario)
        return {'para': para, 'real': real}

    acoes = {
        'ajustes': lambda: cobrancas.salvar_ajustes(id_, dados, usuario, banco.Conexao),
        'recarregar': recarregar,
        'validar': lambda: cobrancas.validar(id_, usuario),
        'desfazer': lambda: cobrancas.desfazer_validacao(id_, usuario),
        'descartar': lambda: cobrancas.descartar(id_, str(dados.get('motivo') or '')[:500], usuario),
        'restaurar': lambda: cobrancas.restaurar(id_, usuario),
        'enviar': enviar,
    }
    if acao not in acoes:
        abort(404)
    return _executar(acoes[acao])


@app.get('/cobrancas/<int:id_>/planilha')
def cobranca_planilha(id_):
    try:
        nome, conteudo, rascunho = cobrancas.arquivo_planilha(id_)
    except cobrancas.Recusado as e:
        return Response(str(e), status=409, mimetype='text/plain')
    except LookupError:
        abort(404)
    return send_file(io.BytesIO(conteudo), as_attachment=True, download_name=('RASCUNHO - ' if rascunho else '') + nome,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', max_age=0)


# --- clientes e taxas (página própria) ---
@app.get('/cobrancas/clientes')
def pagina_clientes():
    return render_template('clientes.html', usuario=session['usuario'], pagina='clientes')


@app.get('/api/clientes')
def api_clientes():
    dados = cobrancas.clientes_tela()
    dados.update(layouts=cobrancas.LAYOUTS, taxas=cobrancas.TAXAS_SUGERIDAS, tipos=cobrancas.TIPOS_VEICULO,
                 modos=cobrancas.MODOS)
    return jsonify(dados)


@app.post('/api/clientes')
def api_cliente_novo():
    dados = _corpo()
    return _executar(lambda: {'id': cobrancas.salvar_cliente(None, dados, session['usuario'])})


@app.post('/api/clientes/simular')
def api_cliente_simular():
    """Efeito do cadastro do formulário nas cobranças aguardando, sem salvar (só o arquivo local)."""
    return _executar(lambda: cobrancas.simular_cliente(_corpo()))


@app.post('/api/clientes/<int:id_>')
def api_cliente_salvar(id_):
    dados = _corpo()
    return _executar(lambda: {'id': cobrancas.salvar_cliente(id_, dados, session['usuario'])})


@app.post('/api/clientes/<int:id_>/remover')
def api_cliente_remover(id_):
    return _executar(lambda: cobrancas.remover_cliente(id_, session['usuario']))


@app.get('/api/erp/clientes')
def api_erp_clientes():
    """Busca no cadastro de clientes do ERP (nome ou código) para incluir códigos num cliente."""
    texto = request.args.get('q', '').strip()[:60]
    if len(texto) < 2:
        return jsonify(clientes=[])

    def buscar():
        with banco.Conexao() as c:
            linhas = c.buscar_clientes(texto)
        return {'clientes': [{'codpag': l['COD_PARCEIRO'], 'nome': (l['RAZAO_SOCIAL'] or '').strip(),
                              'cidade': ' / '.join(x.strip() for x in (l['CIDADE'], l['ESTADO']) if x),
                              'ctes_90d': l['CTES_90D']} for l in linhas]}
    return _executar(buscar)


@app.get('/api/clientes/contatos-alerta')
def api_contatos_alerta():
    """Contatos tipo 8 da CLIENTE_CONTATOS (alertas da V2) dos códigos pedidos. Só informação: o contato é opcional (a SP só usa
    quando o manifesto tem mais de um pagador; sem ele, o e-mail vai para a lista padrão)."""
    cods = [p for p in request.args.get('cods', '').split(',') if p.strip().isdigit() and len(p.strip()) <= 9][:500]
    if not cods:
        return jsonify(contatos={})

    def ler():
        with banco.Conexao() as c:
            mapa = c.contatos_alerta(cods)
        return {'contatos': {str(k): v for k, v in mapa.items()}}
    return _executar(ler)


@app.get('/api/frotas')
def api_frotas():
    def ler():
        with banco.Conexao() as c:
            lista = c.frotas()
        return {'frotas': cobrancas.frotas_tela(lista), 'tipos': cobrancas.TIPOS_VEICULO}
    return _executar(ler)


@app.post('/api/frotas')
def api_frotas_salvar():
    dados = _corpo()
    return _executar(lambda: cobrancas.salvar_frotas(dados.get('frotas'), session['usuario']))


@app.errorhandler(400)
@app.errorhandler(404)
def erro_http(e):
    if request.path.startswith('/api/'):
        return jsonify(erro=e.description if e.code == 400 else 'Não encontrado.'), e.code
    return Response(e.description if e.code == 400 else 'Não encontrado.', status=e.code, mimetype='text/plain')


@app.errorhandler(500)
def erro_interno(e):
    log.error('Erro não previsto em %s', request.path, exc_info=getattr(e, 'original_exception', None))
    if request.path.startswith('/api/'):
        return jsonify(erro='Erro interno do app (veja o log do serviço).'), 500
    return Response('Erro interno do app.', status=500, mimetype='text/plain')


# --- linha de comando ---
def definir_senha(usuario):
    """Cria o usuário ou troca a senha; na primeira vez grava também o SECRET_KEY no .env."""
    try:
        login = cadastro.normalizar_login(usuario)
        senha = cadastro.pedir_senha()
        cadastro.executar('senha' if login in cadastro.todos() else 'criar', login, senha=senha)
    except cadastro.Recusado as erro:
        sys.exit(str(erro))
    linhas = ENV_PATH.read_text(encoding='utf-8-sig').splitlines() if ENV_PATH.exists() else []
    if not any(re.match(r'^\s*SECRET_KEY\s*=\s*\S', l) for l in linhas):
        with open(ENV_PATH, 'w', encoding='utf-8', newline='\n') as f:
            f.write('\n'.join(linhas + [f'SECRET_KEY={secrets.token_hex(32)}']) + '\n')
        print(f'SECRET_KEY gravado em {ENV_PATH}. Reinicie o app.')
    print(f'Senha de {login} gravada em {cadastro.arquivo()}.')


def remover_usuario(usuario):
    try:
        cadastro.executar('remover', usuario)
    except cadastro.Recusado as erro:
        sys.exit(str(erro))
    print(f'Usuário {usuario.strip().lower()} removido.')


def main():
    if len(sys.argv) == 3 and sys.argv[1] in ('definir-senha', 'remover-usuario'):
        (definir_senha if sys.argv[1] == 'definir-senha' else remover_usuario)(sys.argv[2])
        return
    if len(sys.argv) > 1:
        sys.exit(__doc__)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    log.info('Configuração lida de: %s', ', '.join(ARQUIVOS_ENV) or 'nenhum arquivo (só variáveis do processo)')
    if not app.config['SECRET_KEY'] or not usuarios():
        sys.exit(f'Falta SECRET_KEY em {ENV_PATH} ou usuário ativo em {cadastro.arquivo()}. '
                 'Rode: python app.py definir-senha <usuario>')
    from waitress import serve
    porta = int(os.environ.get('PORT', PORTA_PADRAO))
    if cadastro.arquivo().exists() and any(k.startswith(cadastro.PREFIXO_SENHA) for k in os.environ):
        log.info('Usuários de %s; as AUDITORIA_SENHA_* do .env não valem mais (podem ser apagadas)', cadastro.arquivo())
    log.info('Auditoria em http://0.0.0.0:%d (usuários: %s)', porta, ', '.join(sorted(usuarios())))
    sit = envio.situacao()
    log.info('Cobranças em %s; envio %s%s', cobrancas.pasta_dados(),
             'REAL (para os pagadores)' if sit['real'] else 'em modo validação (só COBRANCA_EMAIL_TESTE)',
             f"; falta configurar: {', '.join(sit['faltando'])}" if sit['faltando'] else '')
    cobrancas.iniciar_captura_periodica(banco.Conexao, int(os.environ.get('COBRANCA_CAPTURA_MIN') or 10))
    serve(app, host='0.0.0.0', port=porta, threads=8, ident=None)


if __name__ == '__main__':
    main()
