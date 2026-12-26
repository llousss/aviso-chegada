"""Painel com dados fictícios, sem banco, sem e-mail e sem arquivo .env: só para ver as telas.

    python demo.py            http://127.0.0.1:8000 (outra porta: python demo.py 8010)

Entra com o usuário `demo` e a senha `demonstracao`. Atende só neste computador (127.0.0.1). As cobranças ficam numa
pasta temporária, apagada ao sair. Placas, clientes, documentos, valores e coordenadas são inventados. O relógio da
demonstração é o último dia útil às 14:30, para as telas saírem sempre parecidas.
"""
import logging
import os
import sys
import tempfile
from datetime import datetime, time, timedelta

from werkzeug.security import generate_password_hash

USUARIO, SENHA = 'demo', 'demonstracao'
_TMP = tempfile.TemporaryDirectory(prefix='aviso-chegada-demo-', ignore_cleanup_errors=True)

# Antes de importar o app: chave já definida no processo ganha do .env, então nada do .env local entra aqui.
for _chave in [k for k in os.environ if k.startswith(('AUDITORIA_', 'COBRANCA_', 'SMTP_', 'DB_'))]:
    del os.environ[_chave]
os.environ.update({
    'CONFIG_COMUM_ENV': os.path.join(_TMP.name, 'nao-existe.env'),
    'SECRET_KEY': os.urandom(32).hex(),
    'AUDITORIA_USUARIOS': os.path.join(_TMP.name, 'nao-existe.json'),
    'AUDITORIA_SENHA_DEMO': generate_password_hash(SENHA),
    'COBRANCA_DADOS': _TMP.name, 'COBRANCA_DESDE': '', 'COBRANCA_CAPTURA_MIN': '0',
    'COBRANCA_ENVIO_REAL': 'nao', 'COBRANCA_EMAIL_TESTE': 'teste@transportadora.exemplo', 'COBRANCA_EMAIL_COPIA': '',
    'COBRANCA_REMETENTE_NOME': 'Faturamento',
    # sem servidor de e-mail: o envio é recusado antes de abrir conexão
    'SMTP_HOST': '', 'SMTP_PORTA': '587', 'SMTP_USUARIO': '', 'SMTP_SENHA': '', 'SMTP_REMETENTE': '', 'SMTP_SEGURANCA': '',
    'DB_DRIVER': '', 'DB_SERVER': '', 'DB_DATABASE': '', 'DB_USERNAME': '', 'DB_USER': '', 'DB_PASSWORD': '',
    'DB_TRUSTED_CONNECTION': 'no',
})

import app as painel  # noqa: E402
import banco  # noqa: E402
import cobrancas  # noqa: E402
import contagem  # noqa: E402
import usuarios as cadastro  # noqa: E402

for _chave in [k for k in os.environ if k.startswith(cadastro.PREFIXO_SENHA) and k != 'AUDITORIA_SENHA_DEMO']:
    del os.environ[_chave]  # usuários do formato antigo no .env local não entram na demonstração


def _relogio():
    a = datetime.combine(datetime.now().date(), time(14, 30))
    if a > datetime.now():
        a -= timedelta(days=1)
    while a.weekday() >= contagem.SABADO:
        a -= timedelta(days=1)
    return a


AGORA = _relogio()
HOJE = datetime.combine(AGORA.date(), time())
EQUIPE = 'equipe-ti@transportadora.exemplo;operacao@transportadora.exemplo'

# código: (nome, cidade, UF, lat, lon, tem cerca)
LOCAIS = {
    10001: ('BASE CIDADE A', 'CIDADE A', 'SP', -20.00, -45.00, True),
    30001: ('INDUSTRIA ALFA LTDA', 'CIDADE B', 'SP', -20.20, -45.10, True),
    30002: ('DISTRIBUIDORA BETA SA', 'CIDADE C', 'MG', -20.35, -45.30, True),
    30003: ('COMERCIO GAMA LTDA', 'CIDADE D', 'SP', -20.10, -45.40, True),
    30004: ('FORNECEDOR DELTA ME', 'CIDADE E', 'SP', -20.45, -45.05, False),
}

POSTO = (-20.28, -45.22)


def _hora(h, m=0, dias=0):
    return HOJE - timedelta(days=dias) + timedelta(hours=h, minutes=m)


def _inicio(chegada):
    """Versão curta da regra da FN_MINUTOS_CONTADOS_V2, só para a demonstração (o painel real pergunta ao banco)."""
    if chegada.weekday() == contagem.DOMINGO:
        return contagem.segunda_8h(chegada)
    return max(chegada, datetime.combine(chegada.date(), time(8))) if chegada.hour >= 5 else chegada


def _contados(chegada, fim):
    ini = _inicio(chegada)
    pausa = sum((min(b, fim) - max(a, ini) for a, b in contagem.pausas(ini, fim)), timedelta())
    return max(0, int((fim - ini - pausa).total_seconds() // 60))


def _visita(id_, placa, operacao, cod, chegada, saida=None, pagador=None, perguntas=False, **kw):
    minutos = _contados(chegada, saida or AGORA)
    v = {
        'ID': id_, 'MANIFESTO': f'1-1-{900100 + id_}', 'COD_VEICULO': placa, 'TIPO_OPERACAO': operacao,
        'COD_PAGADOR': pagador, 'NOME_PAGADOR': LOCAIS[pagador][0] if pagador else None, 'COD_CLIENTE': cod,
        'NOME_CLIENTE': LOCAIS[cod][0], 'DATA_CHEGADA': chegada, 'DATA_SAIDA': saida, 'ALERTA_CHEGADA': 'E',
        'ALERTA_1H': 'E' if minutos >= 60 else 'P', 'ALERTA_2H': 'E' if minutos >= 120 else 'P',
        'ALERTA_3H': 'E' if minutos >= 180 else 'P',
        'ALERTA_SAIDA': 'P' if not saida else ('E' if minutos >= 180 else 'N'),
        'ORIGEM_SAIDA': 'GPS' if saida else None, 'DOCUMENTOS': f'CT-e: {100000 + id_}', 'NOTAS_FISCAIS': str(5000 + id_),
        'NUM_OT': str(8000 + id_), 'EMAIL_DESTINO': f'{EQUIPE};grupo-a@m.m', 'ANOTACAO': None,
        'DATA_INCLUSAO': chegada + timedelta(minutes=2), 'MINUTOS_CONTADOS': minutos, 'INICIO_CONTAGEM': _inicio(chegada),
        'DATA_PROGRAMADA': datetime.combine(chegada.date(), time(9)), 'PELA_PROGRAMADA': False,
        'CERCA_ABERTA': 0 if saida else 1, 'ID_PERGUNTA': id_ * 10 + 1 if perguntas else None,
    }
    v.update(kw)
    return v


VISITAS = [
    _visita(1, 'ABC-1D23', 'DESCARGA', 30001, _hora(10, 40), pagador=30001, perguntas=True),
    _visita(2, 'DEF-2G45', 'CARGA', 30002, _hora(12, 5), perguntas=True),
    _visita(3, 'GHI-3J45', 'DESCARGA', 30003, _hora(13, 50)),
    _visita(4, 'JKL-4M56', 'DESCARGA', 30001, _hora(6, 20), _hora(12, 10), pagador=30001),
    _visita(5, 'MNO-5P67', 'CARGA', 30003, _hora(9, 15), _hora(10, 50)),
    _visita(6, 'QRS-6T78', 'DESCARGA', 30002, _hora(8, 30), perguntas=True, ALERTA_2H='R', ALERTA_3H='R', ALERTA_SAIDA='R'),
] + [
    _visita(10 + 3 * d + i, placa, op, cod, _hora(h, m, d), _hora(h, m + dur, d), pagador=cod)
    for d in range(1, 6) for i, (placa, op, cod, h, m, dur) in enumerate((
        ('ABC-1D23', 'DESCARGA', 30002, 7, 10, 250 + 20 * d), ('DEF-2G45', 'CARGA', 30001, 9, 0, 70 + 15 * d),
        ('JKL-4M56', 'DESCARGA', 30003, 13, 20, 170 + 25 * d)))
    if _hora(h, 0, d).weekday() < contagem.SABADO
]

_TIPOS = (('CHEGADA', 'ALERTA_CHEGADA', 0, 'Chegada no Cliente'), ('1H', 'ALERTA_1H', 60, 'Alerta 1 Hora'),
          ('2H', 'ALERTA_2H', 120, 'Alerta 2 Horas'), ('3H', 'ALERTA_3H', 180, 'Alerta 3 Horas'),
          ('SAIDA', 'ALERTA_SAIDA', None, 'Saída do Cliente'))


def _montar_emails():
    res = []
    for v in VISITAS:
        for origem, flag, minutos, titulo in _TIPOS:
            if v[flag] != 'E':
                continue
            quando = v['DATA_SAIDA'] + timedelta(minutes=12) if minutos is None else \
                (v['INICIO_CONTAGEM'] + timedelta(minutes=minutos + 3) if minutos else v['DATA_INCLUSAO'])
            res.append({'ID': len(res) + 1, 'EMAIL': v['EMAIL_DESTINO'], 'ORIGEM': f'ALERTA_RAIO_V2_{origem}', 'STATUS': 'E',
                        'ASSUNTO': f"{titulo} ({v['TIPO_OPERACAO'].capitalize()}) - Veículo {v['COD_VEICULO']}",
                        'DATA_INCLUSAO': quando})
    return res


def _montar_perguntas():
    res = []
    for v in VISITAS:
        if not v['ID_PERGUNTA']:
            continue
        for hora in range(1, 4):
            if v['MINUTOS_CONTADOS'] < 60 * hora or (v['ALERTA_SAIDA'] == 'R' and hora > 1):
                break
            quando = v['INICIO_CONTAGEM'] + timedelta(hours=hora, minutes=1)
            res.append({'ID': v['ID'] * 10 + hora, 'ID_VISITA': v['ID_PERGUNTA'], 'HORA': hora, 'STATUS': 'E',
                        'NOME_MOTORISTA': 'MOTORISTA EXEMPLO', 'DATA_ENVIO': quando, 'MINUTOS_PRAZO': 15,
                        'RESPOSTA': 'SIM' if v['ALERTA_SAIDA'] == 'R' else 'NAO', 'ORIGEM_RESPOSTA': 'BOTAO',
                        'DATA_RESPOSTA': quando + timedelta(minutes=2), 'DATA_INCLUSAO': quando, 'SUBSTITUIDA': 0})
    return res


EMAILS, PERGUNTAS = _montar_emails(), _montar_perguntas()


def _roteiro(dias):
    """Trajeto do ABC-1D23, igual às visitas dele: hoje no cliente Alfa; antes, cliente Beta, posto e fornecedor."""
    base, alfa, beta, delta = (LOCAIS[c][3:5] for c in (10001, 30001, 30002, 30004))
    if dias <= 0:
        return [(0, base), (6.5, base), (8.5, POSTO), (9.6, POSTO), (10.65, alfa), (24, alfa)]
    saida = 7 + (10 + 250 + 20 * min(dias, 5)) / 60
    return [(0, base), (6.2, base), (7.15, beta), (saida, beta), (saida + 0.6, POSTO), (saida + 1.4, POSTO),
            (saida + 2, delta), (saida + 2.8, delta), (saida + 4, base), (24, base)]


def _posicoes(inicio, fim):
    """Posições a cada 2 min, iguais para qualquer placa; no fim de semana o veículo fica na base."""
    base = LOCAIS[10001][3:5]
    res, t = [], inicio.replace(second=0, microsecond=0)
    while t <= min(fim, AGORA):
        h, r = t.hour + t.minute / 60, _roteiro((HOJE.date() - t.date()).days)
        (h1, a), (h2, b) = next(p for p in zip(r, r[1:]) if p[0][0] <= h < p[1][0])
        f = (h - h1) / (h2 - h1)
        parado = a == b or t.weekday() >= contagem.SABADO
        lat, lon = (base if t.weekday() >= contagem.SABADO else a) if parado else (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        res.append({'DATA_HORA': t, 'LAT': round(lat, 6), 'LON': round(lon, 6), 'IGNICAO': int(not parado or (lat, lon) == POSTO),
                    'VELOCIDADE': 0 if parado else 62,
                    'REFERENCIA': '0.10KM A N DE POSTO EXEMPLO - SP' if (lat, lon) == POSTO else 'SP - CIDADE A - RODOVIA EXEMPLO'})
        t += timedelta(minutes=2)
    return res


class BancoDemo:
    """No lugar de banco.Conexao: mesmos métodos, com as linhas inventadas acima."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def agora(self):
        return AGORA, True

    def visitas(self, inicio, fim, incluir_abertas):
        return [dict(v) for v in VISITAS if inicio <= v['DATA_CHEGADA'] < fim or (v['DATA_SAIDA'] and inicio <= v['DATA_SAIDA'] < fim)
                or (incluir_abertas and not v['DATA_SAIDA'])]

    def perguntas(self, desde):
        return [dict(p) for p in PERGUNTAS if p['DATA_INCLUSAO'] >= desde]

    def emails(self, desde):
        return [dict(e) for e in EMAILS if e['DATA_INCLUSAO'] >= desde]

    def email_conteudo(self, id_email):
        e = next((x for x in EMAILS if x['ID'] == id_email), None)
        return e and {'ID': e['ID'], 'ASSUNTO': e['ASSUNTO'],
                      'CONTEUDO': f"<html><body><h2>{e['ASSUNTO']}</h2><p>E-mail de demonstração, com dados fictícios.</p></body></html>"}

    def log_execucoes(self):
        return [{'ID': 300 - n, 'INICIO': AGORA - timedelta(minutes=2 + 5 * n), 'GRUPOS': 4, 'EMAILS': n % 3 == 0, 'ERROS': 0,
                 'FIM': AGORA - timedelta(minutes=2 + 5 * n) + timedelta(seconds=6), 'ERRO': None} for n in range(288)]

    def posicoes(self, codvei, inicio, fim):
        return _posicoes(inicio, fim)

    posicoes_periodo = posicoes

    def posicoes_vizinhas(self, codvei, inicio, fim, limite_antes, limite_depois):
        return {'antes': None, 'depois': None}

    def _cerca(self, cod):
        nome, cidade, uf, lat, lon, _ = LOCAIS[cod]
        return {'ID': cod, 'NOME': nome, 'RAIO': 200, 'LATITUDE': lat, 'LONGITUDE': lon, 'COD_PARCEIRO': cod,
                'RAZAO_SOCIAL': nome, 'CIDADE': cidade, 'ESTADO': uf}

    def _cliente(self, cod):
        nome, cidade, uf, lat, lon, _ = LOCAIS[cod]
        return {'COD_PARCEIRO': cod, 'RAZAO_SOCIAL': nome, 'LAT': lat, 'LON': lon, 'RAIO_METROS': 200, 'CIDADE': cidade,
                'ESTADO': uf, 'CTES_90D': cod % 100}

    def geo_cliente(self, codcli):
        if codcli not in LOCAIS:
            return None, []
        return self._cliente(codcli), [self._cerca(codcli)] if LOCAIS[codcli][5] else []

    def geo_todos(self):
        return [self._cerca(c) for c in LOCAIS if LOCAIS[c][5]], [], [self._cliente(c) for c in LOCAIS]

    def cerca_pontos(self, codcli):
        return []

    def cerca_eventos(self, codvei, codcli, inicio, fim):
        return []

    def visitas_placa(self, placa, inicio, fim):
        return [dict(v) for v in VISITAS if v['COD_VEICULO'] == placa and v['DATA_CHEGADA'] <= fim
                and (not v['DATA_SAIDA'] or v['DATA_SAIDA'] >= inicio)]

    def saidas_cobradas(self, desde):
        return [dict(v) for v in VISITAS if v['ALERTA_SAIDA'] == 'E' and v['DATA_SAIDA'] >= desde]

    def documento_estadia(self, tipo, numero):
        v = next((x for x in VISITAS if 100000 + x['ID'] == int(numero)), None)
        if not v or tipo != 'CTE':
            return None, []
        nome, cidade, uf, *_ = LOCAIS[v['COD_CLIENTE']]
        prog = v['DATA_PROGRAMADA']
        return ({'NUM_CTE': int(numero), 'COD_FILIAL': 1, 'SERIE_CTE': '1', 'PLACA': v['COD_VEICULO'].replace('-', ''),
                 'COD_REMETENTE': 10001, 'LOCAL_COLETA': None, 'MUNICIPIO_COLETA': 1, 'DATA_CADASTRO': v['DATA_CHEGADA'],
                 'COD_DESTINATARIO': v['COD_CLIENTE'], 'FRETE_PESO': 1000.0, 'FRETE_TOTAL': 1200.0,
                 'COD_PAGADOR': v['COD_PAGADOR'] or v['COD_CLIENTE'], 'PAG_NOME': nome, 'PLACA_REBOQUE': None, 'COD_FROTA': 1,
                 'FROTA': 'CARRETA', 'REM_NOME': 'BASE CIDADE A', 'CIDADE_COLETA': 'CIDADE A', 'UF_COLETA': 'SP',
                 'LOCAL_COLETA_NOME': None, 'DES_NOME': nome, 'DES_CIDADE': cidade, 'DES_UF': uf, 'COLETA_PROG': prog,
                 'ENTREGA_PROG': prog, 'PROGRAMACAO': f"1-{700000 + v['ID']}"},
                [{'NOTA_FISCAL': v['NOTAS_FISCAIS'], 'NUM_OT': v['NUM_OT'], 'DESCRICAO_PRODUTO': 'PRODUTO EXEMPLO', 'PALLET': None}])

    def frotas(self):
        return [{'COD_FROTA': 1, 'DESCRICAO': 'CARRETA'}, {'COD_FROTA': 2, 'DESCRICAO': 'TRUCK'}]

    def buscar_clientes(self, texto):
        return [self._cliente(c) for c in LOCAIS if texto.upper() in LOCAIS[c][0] or texto == str(c)]

    def contatos_alerta(self, codigos):
        return {30001: [{'nome': 'Contato Exemplo', 'email': 'contato1@cliente-a.exemplo'}]}

    def inicio_contagem(self, chegada, saida, programada=None):
        return _inicio(chegada)


def preparar():
    """Liga o banco falso e cria os clientes e as cobranças da demonstração."""
    banco.Conexao = BancoDemo
    for cod, taxa in ((30001, 50), (30002, 60)):  # o terceiro pagador fica sem taxa, para a tela mostrar a pendência
        cobrancas.salvar_cliente(None, {'nome': LOCAIS[cod][0], 'codigos': [{'codpag': cod}], 'modo': 'unica', 'taxa_hora': taxa,
                                        'emails': 'faturamento@cliente.exemplo'}, USUARIO)
    with BancoDemo() as c:
        cobrancas.capturar(c)
    return painel.app


def main():
    from waitress import serve
    porta = int(sys.argv[1]) if len(sys.argv) > 1 else painel.PORTA_PADRAO
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    app = preparar()
    print(f'Demonstração em http://127.0.0.1:{porta} (usuário {USUARIO}, senha {SENHA}). Ctrl+C para sair.')
    serve(app, host='127.0.0.1', port=porta, threads=8, ident=None)


if __name__ == '__main__':
    main()
