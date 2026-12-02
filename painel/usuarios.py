"""Usuários do dashboard, guardados em usuarios.json na pasta do app (fora do git).

    python usuarios.py criar ana "Ana Souza"     (pede a senha duas vezes)
    python usuarios.py senha ana
    python usuarios.py desativar ana
    python usuarios.py ativar ana
    python usuarios.py remover ana
    python usuarios.py listar

    python usuarios.py json      (para o painel do servidor: um pedido JSON na entrada, resposta JSON na saída)

Contrato do modo json (o mesmo dos outros sistemas internos; o painel chama com o python do .venv, na pasta do app):
    entrada: {"acao": "listar" | "criar" | "alterar" | "senha" | "ativar" | "desativar" | "remover",
              "login": "ana", "nome": "Ana Souza", "senha": "..."}
    saída:   {"ok": true, "usuarios": [{"login", "nome", "ativo", "criado_em"}]}  ou  {"ok": false, "erro": "..."}
A senha vai pela entrada (nunca na linha de comando, que aparece na lista de processos) e nunca volta.

O app relê o arquivo quando ele muda: criar, trocar senha, desativar ou remover vale na hora, sem reiniciar.
Enquanto o usuarios.json não existe, valem as chaves antigas AUDITORIA_SENHA_<USUARIO> do .env; a primeira
alteração grava o arquivo já com elas, e a partir daí o .env deixa de valer para login.
"""
import getpass
import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
LOGIN_VALIDO = re.compile(r'^[a-z0-9._-]{2,30}$')
PREFIXO_SENHA = 'AUDITORIA_SENHA_'   # formato antigo (.env); uma SENHA_* do config-comum.env não vira login
SENHA_MIN = 10
ACOES = ('listar', 'criar', 'alterar', 'senha', 'ativar', 'desativar', 'remover')

_cache = {'chave': None, 'usuarios': {}}
_cache_lock = threading.Lock()


class Recusado(Exception):
    pass


def arquivo():
    return Path(os.environ.get('AUDITORIA_USUARIOS') or BASE_DIR / 'usuarios.json')


def _do_env():
    """Usuários no formato antigo (AUDITORIA_SENHA_<USUARIO> no ambiente), todos ativos."""
    lista = {}
    for chave, valor in os.environ.items():
        login = chave[len(PREFIXO_SENHA):].lower()
        if chave.startswith(PREFIXO_SENHA) and valor and LOGIN_VALIDO.match(login):
            lista[login] = {'login': login, 'nome': login.capitalize(), 'ativo': True, 'criado_em': None,
                            'senha_hash': valor}
    return lista


def todos():
    """{login: {login, nome, ativo, criado_em, senha_hash}}. Relido só quando o arquivo muda."""
    caminho = arquivo()
    try:
        st = caminho.stat()
    except FileNotFoundError:
        return _do_env()
    chave = (str(caminho), st.st_mtime_ns, st.st_size)
    with _cache_lock:
        if _cache['chave'] != chave:
            dados = json.loads(caminho.read_text(encoding='utf-8'))
            _cache['usuarios'] = {u['login']: u for u in dados.get('usuarios', []) if LOGIN_VALIDO.match(u.get('login', ''))}
            _cache['chave'] = chave
        return {k: dict(v) for k, v in _cache['usuarios'].items()}


def _gravar(lista):
    caminho = arquivo()
    temp = caminho.with_name(f'{caminho.name}.{os.getpid()}.tmp')
    dados = {'usuarios': sorted(lista.values(), key=lambda u: u['login'])}
    temp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding='utf-8')
    # Quem lê ao mesmo tempo vê o arquivo antigo ou o novo, nunca pela metade. No Windows a troca falha se o
    # app estiver lendo o arquivo naquele instante: tenta de novo por um instante.
    for tentativa in range(20):
        try:
            os.replace(temp, caminho)
            return
        except PermissionError:
            if tentativa == 19:
                temp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def publicos():
    return [{k: u.get(k) for k in ('login', 'nome', 'ativo', 'criado_em')}
            for u in sorted(todos().values(), key=lambda u: u['login'])]


def normalizar_login(texto):
    login = (texto or '').strip().lower()
    if not LOGIN_VALIDO.match(login):
        raise Recusado('Login inválido: de 2 a 30 letras minúsculas, números, ponto, hífen ou sublinhado (sem espaço).')
    return login


def _hash(senha):
    if len(senha or '') < SENHA_MIN:
        raise Recusado(f'A senha precisa de pelo menos {SENHA_MIN} caracteres.')
    return generate_password_hash(senha)


def executar(acao, login=None, nome=None, senha=None):
    """Uma operação sobre os usuários; levanta Recusado com a mensagem para a tela."""
    if acao not in ACOES:
        raise Recusado(f'Ação desconhecida: {acao}')
    if acao == 'listar':
        return
    login = normalizar_login(login)
    lista = todos()
    atual = lista.get(login)
    nome = (nome or '').strip()[:60]
    if acao == 'criar':
        if atual:
            raise Recusado(f'O usuário {login} já existe.')
        lista[login] = {'login': login, 'nome': nome or login.capitalize(), 'ativo': True,
                        'criado_em': datetime.now().isoformat(timespec='seconds'), 'senha_hash': _hash(senha)}
    elif not atual:
        raise Recusado(f'O usuário {login} não existe.')
    elif acao == 'alterar':
        atual['nome'] = nome or atual['nome']
    elif acao == 'senha':
        atual['senha_hash'] = _hash(senha)  # muda a marca da sessão: quem estava logado sai
    elif acao == 'ativar':
        atual['ativo'] = True
    else:  # desativar / remover
        if atual['ativo'] and not any(u['ativo'] for k, u in lista.items() if k != login):
            raise Recusado('É o único usuário ativo: sem ele ninguém entra e o app não sobe. Crie outro antes.')
        if acao == 'desativar':
            atual['ativo'] = False
        else:
            del lista[login]
    _gravar(lista)


def modo_json():
    # UTF-8 nos dois sentidos, independente do código de página do Windows de quem chama.
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        pedido = json.loads(sys.stdin.read() or '{}')
        executar(pedido.get('acao'), pedido.get('login'), pedido.get('nome'), pedido.get('senha'))
        print(json.dumps({'ok': True, 'usuarios': publicos()}, ensure_ascii=False))
    except (Recusado, ValueError, OSError) as erro:
        print(json.dumps({'ok': False, 'erro': str(erro)}, ensure_ascii=False))
        sys.exit(2)


def pedir_senha():
    senha = getpass.getpass('Senha: ')
    if getpass.getpass('Repita a senha: ') != senha:
        sys.exit('As senhas não conferem.')
    return senha


def main(args):
    if args[:1] == ['json']:
        return modo_json()
    if not args or args[0] not in ACOES or args[0] == 'alterar':
        sys.exit(__doc__)
    acao = args[0]
    if acao == 'listar':
        for u in publicos():
            print(f"{u['login']:<30} {u['nome'] or '':<30} {'ativo' if u['ativo'] else 'desativado'}")
        return
    if len(args) < 2:
        sys.exit(__doc__)
    try:
        executar(acao, args[1], args[2] if len(args) > 2 else None,
                 pedir_senha() if acao in ('criar', 'senha') else None)
    except Recusado as erro:
        sys.exit(str(erro))
    print(f'Pronto ({arquivo()}).')


if __name__ == '__main__':
    import configuracao
    configuracao.carregar(BASE_DIR)  # AUDITORIA_SENHA_* do .env (formato antigo) e AUDITORIA_USUARIOS
    main(sys.argv[1:])
