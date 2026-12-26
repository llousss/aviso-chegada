import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

# Antes de importar o app: nada do .env local (nem do config-comum.env) entra nos testes.
os.environ['CONFIG_COMUM_ENV'] = str(RAIZ / 'tests' / 'nao-existe.env')
os.environ['SECRET_KEY'] = 'teste'
os.environ['DB_SERVER'] = 'teste'
from werkzeug.security import generate_password_hash  # noqa: E402

os.environ['AUDITORIA_SENHA_ANA'] = generate_password_hash('senha-de-teste-1')
# Sem usuarios.json: vale o formato antigo (a ANA acima). Nunca o usuarios.json real da pasta.
os.environ['AUDITORIA_USUARIOS'] = str(RAIZ / 'tests' / 'nao-existe-usuarios.json')

import app as app_mod  # noqa: E402

# O app carrega o .env da pasta: os usuários reais (formato antigo) não entram nos testes.
for _chave in [k for k in os.environ if k.startswith('AUDITORIA_SENHA_') and k != 'AUDITORIA_SENHA_ANA']:
    del os.environ[_chave]
import banco  # noqa: E402

AGORA = datetime(2026, 10, 5, 14, 0)


def visita(id_, **kw):
    v = {
        'ID': id_, 'MANIFESTO': '1-3-900100', 'COD_VEICULO': 'ABC-1D23', 'TIPO_OPERACAO': 'DESCARGA', 'COD_PAGADOR': None,
        'NOME_PAGADOR': None, 'COD_CLIENTE': 30006, 'NOME_CLIENTE': 'CLIENTE X', 'DATA_CHEGADA': datetime(2026, 10, 5, 9, 0),
        'DATA_SAIDA': None, 'ALERTA_CHEGADA': 'E', 'ALERTA_1H': 'E', 'ALERTA_2H': 'P', 'ALERTA_3H': 'P',
        'ALERTA_SAIDA': 'P', 'DOCUMENTOS': 'CT-e: 100010', 'NOTAS_FISCAIS': '1234', 'NUM_OT': '6100',
        'EMAIL_DESTINO': 'a@transportadora.exemplo;grupo-a@m.m', 'ANOTACAO': None, 'DATA_INCLUSAO': datetime(2026, 10, 5, 9, 2),
        'MINUTOS_CONTADOS': 90, 'INICIO_CONTAGEM': datetime(2026, 10, 5, 9, 0), 'CERCA_ABERTA': 1,
    }
    v.update(kw)
    return v


def email(id_, origem, assunto, datinc, para='a@transportadora.exemplo;grupo-a@m.m', status='E'):
    return {'ID': id_, 'EMAIL': para, 'ASSUNTO': assunto, 'ORIGEM': origem, 'STATUS': status, 'DATA_INCLUSAO': datinc}


class BancoFalso:
    """Substitui banco.Conexao: devolve o que o teste colocar em `dados`."""
    dados = {}
    chamadas = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def agora(self):
        return self.dados.get('agora', AGORA), self.dados.get('log_instalado', True)

    def visitas(self, inicio, fim, incluir_abertas):
        self.chamadas.append(('visitas', inicio, fim, incluir_abertas))
        return self.dados.get('visitas', [])

    def emails(self, desde):
        return self.dados.get('emails', [])

    def email_conteudo(self, id_email):
        return self.dados.get('conteudo', {}).get(id_email)

    def log_execucoes(self):
        return self.dados.get('log', [])

    def perguntas(self, desde):
        self.chamadas.append(('perguntas', desde))
        return self.dados.get('perguntas', [])

    def posicoes(self, codvei, inicio, fim):
        self.chamadas.append(('posicoes', codvei, inicio, fim))
        return self.dados.get('posicoes', [])

    def posicoes_vizinhas(self, codvei, inicio, fim, limite_antes, limite_depois):
        return self.dados.get('vizinhas', {'antes': None, 'depois': None})

    def geo_cliente(self, codcli):
        return self.dados.get('cliente'), self.dados.get('cercas', [])

    def cerca_eventos(self, codvei, codcli, inicio, fim):
        return self.dados.get('cerca_eventos', [])

    def cerca_pontos(self, codcli):
        return self.dados.get('cerca_pontos', [])

    def posicoes_periodo(self, codvei, inicio, fim):
        self.chamadas.append(('posicoes_periodo', codvei, inicio, fim))
        return self.dados.get('posicoes', [])

    def visitas_placa(self, placa, inicio, fim):
        self.chamadas.append(('visitas_placa', placa, inicio, fim))
        return self.dados.get('visitas_placa', [])

    def geo_todos(self):
        self.chamadas.append(('geo_todos',))
        return self.dados.get('geo', ([], [], []))


def pergunta(id_, hora, id_visita=None, **kw):
    p = {
        'ID': id_, 'ID_VISITA': id_visita or id_, 'HORA': hora, 'STATUS': 'E', 'NOME_MOTORISTA': 'JOAO DA SILVA',
        'DATA_ENVIO': datetime(2026, 10, 5, 9 + hora, 1), 'MINUTOS_PRAZO': 15 if hora == 3 else 30, 'RESPOSTA': None,
        'ORIGEM_RESPOSTA': None, 'DATA_RESPOSTA': None, 'DATA_INCLUSAO': datetime(2026, 10, 5, 9 + hora, 0), 'SUBSTITUIDA': 0,
    }
    p.update(kw)
    return p


def posicao(hora, lat=-23.0, lon=-46.0, ign=1, vel=0, ref='EM CLIENTE X - SP'):
    return {'DATA_HORA': hora, 'LAT': lat, 'LON': lon, 'IGNICAO': ign, 'VELOCIDADE': vel, 'REFERENCIA': ref}


@pytest.fixture
def falso(monkeypatch):
    BancoFalso.dados = {}
    BancoFalso.chamadas = []
    monkeypatch.setattr(banco, 'Conexao', BancoFalso)
    app_mod._cache.clear()
    app_mod._cache_pos.clear()
    app_mod._cache_geo.update(ate=0.0, loc=None)
    app_mod._falhas.clear()
    return BancoFalso


@pytest.fixture
def cliente():
    app_mod.app.config['TESTING'] = True
    return app_mod.app.test_client()


@pytest.fixture
def logado(cliente):
    with cliente.session_transaction() as s:
        s['usuario'] = 'ana'
        s['marca'] = app_mod._marca_senha(app_mod.usuarios()['ana'])
        s['csrf'] = 'tok'
    return cliente
