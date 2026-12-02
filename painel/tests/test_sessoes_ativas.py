"""Rota /_painel/sessoes (sessoes_ativas.py): o painel do servidor vê quem está logado agora."""
import app as app_mod


def test_painel_ve_quem_esta_logado(logado, falso):
    app_mod.SESSOES._dados.clear()
    painel = app_mod.app.test_client()
    assert painel.get('/_painel/sessoes').get_json()['sessoes'] == []  # sem login: a rota é só local

    assert logado.get('/', headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0) Firefox/130.0'}).status_code == 200
    assert logado.get('/api/dia', headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0) Firefox/130.0'}).status_code == 200
    [s] = painel.get('/_painel/sessoes').get_json()['sessoes']
    assert (s['login'], s['ip'], s['pagina']) == ('ana', '127.0.0.1', '/')
    assert 'Firefox' in s['navegador']

    assert painel.get('/_painel/sessoes', environ_base={'REMOTE_ADDR': '203.0.113.5'}).status_code == 404
    assert painel.get('/_painel/sessoes', headers={'X-Forwarded-For': '203.0.113.5'}).status_code == 404

    assert logado.post('/logout', data={'csrf': 'tok'}).status_code == 302
    assert painel.get('/_painel/sessoes').get_json()['sessoes'] == []
