"""Usuários em usuarios.json (usuarios.py), pelo terminal e pelo modo json que o painel do servidor usa."""
import json
import subprocess
import sys

import pytest

import app as app_mod
import usuarios
from conftest import RAIZ
from test_app import _login


@pytest.fixture
def arquivo(tmp_path, monkeypatch):
    caminho = tmp_path / 'usuarios.json'
    monkeypatch.setenv('AUDITORIA_USUARIOS', str(caminho))
    monkeypatch.setattr(app_mod.time, 'sleep', lambda s: None)
    return caminho


def test_primeira_alteracao_traz_os_usuarios_do_env(arquivo):
    usuarios.executar('criar', 'Bia', 'Beatriz', 'senha-da-bia-1')
    dados = json.loads(arquivo.read_text(encoding='utf-8'))
    assert [u['login'] for u in dados['usuarios']] == ['ana', 'bia']
    assert all(u['senha_hash'].startswith(('scrypt:', 'pbkdf2:')) for u in dados['usuarios'])
    assert usuarios.publicos()[1] == {'login': 'bia', 'nome': 'Beatriz', 'ativo': True,
                                      'criado_em': dados['usuarios'][1]['criado_em']}


def test_validacoes(arquivo):
    for args, msg in ((('criar', 'com espaço', '', 'senha-boa-123'), 'Login inválido'),
                      (('criar', 'bia', '', 'curta'), 'pelo menos 10'),
                      (('criar', 'ana', '', 'senha-boa-123'), 'já existe'),
                      (('senha', 'zeca', '', 'senha-boa-123'), 'não existe'),
                      (('apagar_tudo', 'ana'), 'desconhecida')):
        with pytest.raises(usuarios.Recusado, match=msg):
            usuarios.executar(*args)
    assert not arquivo.exists()


def test_novo_usuario_entra_sem_reiniciar(cliente, falso, arquivo):
    usuarios.executar('criar', 'bia', 'Beatriz', 'senha-da-bia-1')
    assert _login(cliente, 'bia', 'senha-da-bia-1').status_code == 302
    assert cliente.get('/api/dia').status_code == 200


def test_desativar_e_trocar_senha_derrubam_a_sessao(cliente, falso, arquivo):
    usuarios.executar('criar', 'bia', 'Beatriz', 'senha-da-bia-1')
    _login(cliente, 'bia', 'senha-da-bia-1')
    usuarios.executar('senha', 'bia', senha='senha-nova-da-bia')
    assert cliente.get('/api/dia').status_code == 401
    assert 'incorretos' in _login(cliente, 'bia', 'senha-da-bia-1').get_data(as_text=True)
    assert _login(cliente, 'bia', 'senha-nova-da-bia').status_code == 302
    usuarios.executar('desativar', 'bia')
    assert cliente.get('/api/dia').status_code == 401
    assert 'incorretos' in _login(cliente, 'bia', 'senha-nova-da-bia').get_data(as_text=True)
    usuarios.executar('ativar', 'bia')
    assert _login(cliente, 'bia', 'senha-nova-da-bia').status_code == 302


def test_nao_deixa_ficar_sem_usuario_ativo(arquivo):
    for acao in ('desativar', 'remover'):
        with pytest.raises(usuarios.Recusado, match='único usuário ativo'):
            usuarios.executar(acao, 'ana')


def test_depois_do_arquivo_o_env_nao_vale_mais(cliente, falso, arquivo):
    usuarios.executar('criar', 'bia', 'Beatriz', 'senha-da-bia-1')
    usuarios.executar('remover', 'ana')
    assert 'ana' not in app_mod.usuarios()
    assert 'incorretos' in _login(cliente).get_data(as_text=True)


def _json(arquivo, pedido):
    r = subprocess.run([sys.executable, str(RAIZ / 'usuarios.py'), 'json'], cwd=str(RAIZ), input=json.dumps(pedido),
                       capture_output=True, text=True, encoding='utf-8', errors='replace',
                       env={**__import__('os').environ, 'AUDITORIA_USUARIOS': str(arquivo)})
    return r.returncode, json.loads(r.stdout.strip().splitlines()[-1])


def test_modo_json_do_painel(arquivo):
    codigo, r = _json(arquivo, {'acao': 'criar', 'login': 'BIA', 'nome': 'Beatriz', 'senha': 'senha-da-bia-1'})
    # o subprocesso também lê o .env da pasta (outros usuários antigos podem aparecer)
    assert codigo == 0 and r['ok'] and {'ana', 'bia'} <= {u['login'] for u in r['usuarios']}
    assert 'senha' not in json.dumps(r)
    codigo, r = _json(arquivo, {'acao': 'alterar', 'login': 'bia', 'nome': 'Beatriz Souza'})
    assert {u['login']: u['nome'] for u in r['usuarios']}['bia'] == 'Beatriz Souza'
    codigo, r = _json(arquivo, {'acao': 'senha', 'login': 'bia', 'senha': 'curta'})
    assert codigo == 2 and r == {'ok': False, 'erro': 'A senha precisa de pelo menos 10 caracteres.'}
