from datetime import datetime

import app as app_mod
from conftest import AGORA, visita


def _login(cliente, usuario='ana', senha='senha-de-teste-1'):
    cliente.get('/login')
    with cliente.session_transaction() as s:
        tok = s['csrf']
    return cliente.post('/login', data={'csrf': tok, 'usuario': usuario, 'senha': senha})


def test_paginas_e_api_exigem_login(cliente, falso):
    assert cliente.get('/').status_code == 302
    assert cliente.get('/api/dia').status_code == 401
    assert cliente.get('/email/1').status_code == 401


def test_login_certo_e_errado(cliente, falso, monkeypatch):
    monkeypatch.setattr(app_mod.time, 'sleep', lambda s: None)
    r = _login(cliente, senha='errada-errada')
    assert 'Usuário ou senha incorretos' in r.get_data(as_text=True)
    r = _login(cliente, usuario='ANA')
    assert r.status_code == 302 and r.headers['Location'].endswith('/')
    assert cliente.get('/').status_code == 200


def test_login_sem_csrf_e_recusado(cliente, falso):
    r = cliente.post('/login', data={'usuario': 'ana', 'senha': 'senha-de-teste-1'})
    assert 'Página expirada' in r.get_data(as_text=True)


def test_bloqueio_apos_5_falhas(cliente, falso, monkeypatch):
    monkeypatch.setattr(app_mod.time, 'sleep', lambda s: None)
    for _ in range(5):
        _login(cliente, senha='errada-errada')
    r = _login(cliente)
    assert 'Muitas tentativas' in r.get_data(as_text=True)


def test_usuario_removido_perde_a_sessao(logado, falso, monkeypatch):
    monkeypatch.delenv('AUDITORIA_SENHA_ANA')
    assert logado.get('/api/dia').status_code == 401


def test_logout_exige_csrf(logado, falso):
    assert logado.post('/logout').status_code == 403
    assert logado.post('/logout', data={'csrf': 'tok'}).status_code == 302


def test_api_dia_hoje_inclui_abertas_e_usa_cache(logado, falso):
    falso.dados = {'visitas': [visita(1)]}
    r = logado.get('/api/dia')
    j = r.get_json()
    assert r.status_code == 200 and j['dia'] == '2026-10-05' and j['visitas'][0]['placa'] == 'ABC-1D23'
    assert falso.chamadas[-1][3] is True
    logado.get('/api/dia')
    assert len(falso.chamadas) == 1          # cache
    logado.get('/api/dia?atualizar=1')
    assert len(falso.chamadas) == 2
    assert r.headers['Cache-Control'] == 'no-store'


def test_api_dia_anterior_nao_inclui_abertas(logado, falso):
    logado.get('/api/dia?data=2026-10-03')
    _, inicio, fim, abertas = falso.chamadas[-1]
    assert (inicio, fim, abertas) == (datetime(2026, 10, 3), datetime(2026, 10, 4), False)


def test_api_dia_fora_do_periodo(logado, falso):
    assert logado.get('/api/dia?data=2026-09-20').status_code == 400
    assert logado.get('/api/dia?data=2026-10-06').status_code == 400
    assert logado.get('/api/dia?data=05/10/2026').status_code == 400
    assert logado.get('/api/dia?data=2026-02-30').status_code == 400


def test_erro_de_banco_vira_503_sem_detalhe(logado, falso, monkeypatch):
    class Quebrado(falso):
        def __enter__(self):
            raise app_mod.banco.ErroBanco('Não consegui falar com o banco.')
    monkeypatch.setattr(app_mod.banco, 'Conexao', Quebrado)
    r = logado.get('/api/dia')
    assert r.status_code == 503 and r.get_json()['erro'] == 'Não consegui falar com o banco.'


def test_email_sai_isolado(logado, falso):
    falso.dados = {'conteudo': {7: {'ID': 7, 'ASSUNTO': 'x', 'CONTEUDO': '<b>oi</b><script>alert(1)</script>'}}}
    r = logado.get('/email/7')
    assert r.status_code == 200 and r.mimetype == 'text/html'
    csp = r.headers['Content-Security-Policy']
    assert csp.startswith('sandbox;') and "default-src 'none'" in csp and "frame-ancestors 'self'" in csp
    assert r.headers['X-Frame-Options'] == 'SAMEORIGIN' and r.headers['Cache-Control'] == 'no-store'
    assert logado.get('/email/8').status_code == 404


def test_cabecalhos_de_seguranca(logado, falso):
    r = logado.get('/')
    assert r.headers['X-Frame-Options'] == 'DENY'
    assert "frame-ancestors 'none'" in r.headers['Content-Security-Policy']
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert AGORA  # fixture usada


def test_falhas_espalhadas_nao_bloqueiam(cliente, falso, monkeypatch):
    monkeypatch.setattr(app_mod.time, 'sleep', lambda s: None)
    for _ in range(4):
        _login(cliente, senha='errada-errada')
    falhas, ate, primeira = app_mod._falhas['127.0.0.1']
    app_mod._falhas['127.0.0.1'] = (falhas, ate, primeira - app_mod.BLOQUEIO - app_mod.timedelta(minutes=1))
    _login(cliente, senha='errada-errada')
    assert app_mod._falhas['127.0.0.1'][0] == 1
    assert _login(cliente).status_code == 302


def test_prefixo_generico_nao_vira_login(cliente, falso, monkeypatch):
    monkeypatch.setenv('SENHA_INTRUSO', 'scrypt:qualquer')
    assert 'intruso' not in app_mod.usuarios() and 'ana' in app_mod.usuarios()


def test_api_dia_pede_tambem_as_saidas_do_dia(logado, falso):
    logado.get('/api/dia?data=2026-10-03')
    _, inicio, fim, _ = falso.chamadas[-1]
    assert inicio == datetime(2026, 10, 3)


def test_erros_da_previa_tambem_saem_isolados(logado, falso):
    r = logado.get('/email/999')
    assert r.status_code == 404 and r.headers['X-Frame-Options'] == 'SAMEORIGIN'
    assert r.headers['Cache-Control'] == 'no-store' and r.headers['Content-Security-Policy'].startswith('sandbox;')


def test_erro_interno_vira_json_na_api(logado, falso, monkeypatch):
    monkeypatch.setitem(app_mod.app.config, 'PROPAGATE_EXCEPTIONS', False)
    monkeypatch.setattr(app_mod.auditoria, 'montar_dia', lambda *a: 1 / 0)
    r = logado.get('/api/dia?atualizar=1')
    assert r.status_code == 500 and 'Erro interno' in r.get_json()['erro']


def test_banco_lento_libera_a_thread(logado, falso, monkeypatch):
    monkeypatch.setattr(app_mod, 'ESPERA_CACHE', 0.01)
    lock = app_mod._lock_do_dia('')
    lock.acquire()
    try:
        r = logado.get('/api/dia')
    finally:
        lock.release()
    assert r.status_code == 503 and 'demorando' in r.get_json()['erro']


def test_api_dia_le_as_perguntas_desde_a_chegada(logado, falso):
    from conftest import pergunta
    falso.dados = {'visitas': [visita(1, ID_PERGUNTA=5, ALERTA_1H='W')], 'perguntas': [pergunta(5, 1)]}
    j = logado.get('/api/dia').get_json()
    assert ('perguntas', datetime(2026, 10, 4, 21, 0)) in falso.chamadas
    assert j['visitas'][0]['perguntas']['1']['situacao'] == 'sem_resposta'


def test_csp_libera_o_mapa_so_na_pagina_posicao(logado, falso):
    csp = logado.get('/posicao').headers['Content-Security-Policy']
    leaflet = 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/'
    assert f"script-src 'self' {leaflet};" in csp and f"style-src 'self' {leaflet};" in csp
    assert "img-src 'self' data: https://tile.openstreetmap.org;" in csp and "frame-ancestors 'none'" in csp
    for pagina in ('/', '/cobrancas', '/api/menu'):
        csp = logado.get(pagina).headers['Content-Security-Policy']
        assert 'cdnjs' not in csp and 'openstreetmap' not in csp and "script-src 'self';" in csp
