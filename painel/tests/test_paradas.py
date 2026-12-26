"""Histórico de paradas: local de cada parada (cerca, base, cadastro, referência), visitas da V2 e a rota /api/paradas."""
from datetime import datetime, timedelta

import paradas
from conftest import AGORA, posicao

# cerca quadrada de ~220 m em volta de (-23.0, -46.0) e o cliente 100 dela
CERCA = {'ID': 1, 'NOME': 'CLIENTE X - CIDADE A', 'RAIO': 0, 'LATITUDE': None, 'LONGITUDE': None, 'COD_PARCEIRO': 100,
         'RAZAO_SOCIAL': 'CLIENTE X LTDA', 'CIDADE': 'CIDADE A', 'ESTADO': 'SP'}
PONTOS = [{'CERCA_ID': 1, 'ORDEM': i, 'LATITUDE': la, 'LONGITUDE': lo}
          for i, (la, lo) in enumerate([(-22.999, -46.001), (-22.999, -45.999), (-23.001, -45.999), (-23.001, -46.001)])]
BASE = {'ID': 8, 'NOME': 'BASE CIDADE A', 'RAIO': 200, 'LATITUDE': -23.1, 'LONGITUDE': -46.1, 'COD_PARCEIRO': 10001,
        'RAZAO_SOCIAL': 'TRANSPORTADORA EXEMPLO LTDA', 'CIDADE': 'CIDADE A', 'ESTADO': 'SP'}
CLIENTES = [
    {'COD_PARCEIRO': 200, 'RAZAO_SOCIAL': 'FORNECEDOR Y', 'LAT': -23.2, 'LON': -46.2, 'RAIO_METROS': 0, 'CIDADE': 'CIDADE B', 'ESTADO': 'SP'},
    {'COD_PARCEIRO': 300, 'RAZAO_SOCIAL': 'LONGE Z', 'LAT': -23.3, 'LON': -46.3, 'RAIO_METROS': 100, 'CIDADE': 'CIDADE C', 'ESTADO': 'SP'},
]


def geo():
    return paradas.Localizador([CERCA, BASE], PONTOS, CLIENTES)


def parado(ini, minutos, lat, lon, ref='REF - SP', ign=0):
    return [posicao(ini + timedelta(minutes=m), lat=lat, lon=lon, vel=0, ign=ign, ref=ref) for m in range(0, minutos + 1, 2)]


def andando(ini, minutos):
    return [posicao(ini + timedelta(minutes=m), lat=-23.5, lon=-46.5 + m / 1000, vel=60, ign=1) for m in range(0, minutos, 2)]


def test_referencia_do_rastreador():
    r = paradas.referencia('0.14KM A OSO DE FABRICA EXEMPLO - SP')
    assert (r['tipo'], r['km'], r['dir'], r['ponto'], r['uf']) == ('ponto', 0.14, 'OSO', 'FABRICA EXEMPLO', 'SP')
    r = paradas.referencia('SP - CIDADE B - R UM')
    assert (r['tipo'], r['uf'], r['cidade'], r['rua']) == ('rua', 'SP', 'CIDADE B', 'R UM')
    assert paradas.referencia('  ')is None
    assert paradas.referencia('ALGO DIFERENTE')['tipo'] == 'outro'


def test_localizador_cerca_base_cadastro_e_pista():
    g = geo()
    o = g.onde(-23.0, -46.0)
    assert (o['tipo'], o['nome'], o['cliente']['cod']) == ('cerca', 'CLIENTE X - CIDADE A', 100)
    assert g.onde(-23.0, -46.00125)['tipo'] == 'cerca'      # ~25 m fora da borda: tolerância do GPS
    assert g.onde(-23.0, -46.003)['tipo'] is None            # ~200 m fora
    assert g.onde(-23.1, -46.1)['tipo'] == 'base'
    o = g.onde(-23.2, -46.2015)                              # ~150 m do cadastro sem RAIO_METROS (padrão 300 m)
    assert (o['tipo'], o['cliente']['cod']) == ('cliente', 200)
    o = g.onde(-23.3, -46.305)                               # ~510 m: fora do raio de 100 m, só pista
    assert o['tipo'] is None and o['perto']['cod'] == 300 and 450 < o['perto']['dist'] < 560
    assert g.onde(-10.0, -40.0) == {'tipo': None, 'perto': None}


def test_montar_categorias_visitas_e_dias():
    d0 = datetime(2026, 10, 4)
    linhas = (parado(d0 + timedelta(hours=8), 60, -23.0, -46.0, ign=0)           # cerca do cliente
              + andando(d0 + timedelta(hours=9, minutes=2), 30)
              + parado(d0 + timedelta(hours=10), 20, -23.4, -46.4, ref='0.20KM A N DE POSTO EXEMPLO - SP', ign=1)
              + andando(d0 + timedelta(hours=10, minutes=22), 30)
              + parado(d0 + timedelta(hours=11), 30, -23.2, -46.2)                # cadastro de fornecedor
              + andando(d0 + timedelta(hours=11, minutes=32), 30)
              + parado(d0 + timedelta(hours=22), 16 * 60, -23.1, -46.1))          # pernoite na base, até agora
    visitas = [{'ID': 7, 'COD_CLIENTE': 100, 'NOME_CLIENTE': 'CLIENTE X LTDA', 'TIPO_OPERACAO': 'DESCARGA',
                'MANIFESTO': '1-3-1', 'DOCUMENTOS': 'CT-e: 1', 'DATA_CHEGADA': d0 + timedelta(hours=8, minutes=5),
                'DATA_SAIDA': d0 + timedelta(hours=8, minutes=58), 'ALERTA_SAIDA': 'E'}]
    d = paradas.montar('ABC1D23', d0, d0 + timedelta(days=2), AGORA, linhas, geo(), visitas)
    ps = d['paradas']
    assert d['placa'] == 'ABC-1D23' and len(ps) == 4
    cli, posto, cad, base = ps
    assert cli['categoria'] == 'cliente' and cli['v2'][0]['id'] == 7 and cli['comecou_antes'] is False
    assert posto['categoria'] == 'fora' and posto['local']['tipo'] == 'referencia' and posto['local']['nome'] == 'POSTO EXEMPLO'
    assert posto['ign_desligada'] is False and posto['v2'] == []
    assert cad['categoria'] == 'cadastro' and cad['local']['cliente']['cod'] == 200
    assert base['categoria'] == 'base' and base['pernoite'] and base['aberta']
    assert [x['dia'] for x in d['dias']] == ['2026-10-04', '2026-10-05']   # para em agora (05/10 14:00)
    assert d['dias'][0]['parado'] >= 60 + 20 + 30 + 120 and d['dias'][1]['sem_sinal'] == 0


def test_montar_parada_no_inicio_e_sem_posicao():
    d0 = datetime(2026, 10, 4)
    d = paradas.montar('ABC1D23', d0, d0 + timedelta(days=1), AGORA, parado(d0, 30, -23.0, -46.0), geo(), [])
    assert d['paradas'][0]['comecou_antes'] and not d['paradas'][0]['aberta']   # período encerrado
    vazio = paradas.montar('ABC1D23', d0, d0 + timedelta(days=1), AGORA, [], geo(), [])
    assert vazio['paradas'] == [] and vazio['ultima'] is None and vazio['sem_sinal'][0]['de'] == '2026-10-04T00:00:00'


def test_api_paradas_valida_e_registra(logado, falso, caplog):
    assert logado.get('/api/paradas?placa=xx&de=2026-10-01&ate=2026-10-05').status_code == 400
    assert logado.get('/api/paradas?placa=ABC1D23&de=2026-10-05&ate=2026-10-01').status_code == 400
    r = logado.get('/api/paradas?placa=ABC1D23&de=2026-08-01&ate=2026-10-05')
    assert r.status_code == 400 and '31 dias' in r.get_json()['erro']
    falso.dados = {'posicoes': parado(datetime(2026, 10, 5, 8), 40, -23.0, -46.0), 'geo': ([CERCA], PONTOS, CLIENTES)}
    caplog.set_level('INFO', logger='auditoria')
    j = logado.get('/api/paradas?placa=abc-1d23&de=2026-10-05&ate=2026-10-05').get_json()
    assert j['paradas'][0]['local']['nome'] == 'CLIENTE X - CIDADE A'
    assert ('posicoes_periodo', 'ABC1D23', datetime(2026, 10, 5), AGORA) in falso.chamadas   # nunca passa de agora
    assert ('visitas_placa', 'ABC-1D23', datetime(2026, 10, 5), AGORA) in falso.chamadas
    assert 'Paradas: ana consultou ABC1D23' in caplog.text
    logado.get('/api/paradas?placa=ABC1D23&de=2026-10-04&ate=2026-10-05')
    assert falso.chamadas.count(('geo_todos',)) == 1                                        # cercas/clientes em cache


def test_api_paradas_fora_do_historico(logado, falso):
    assert logado.get('/api/paradas?placa=ABC1D23&de=2026-10-06&ate=2026-10-06').status_code == 400   # amanhã
    assert logado.get('/api/paradas?placa=ABC1D23&de=2026-06-01&ate=2026-06-02').status_code == 400   # > 90 dias


def test_pagina_paradas(logado, falso):
    html = logado.get('/paradas').get_data(as_text=True)
    assert 'paradas.js' in html and 'aria-current="page"' in html


def test_visita_aberta_nao_marca_parada_em_outro_lugar():
    d0 = datetime(2026, 10, 4)
    linhas = (parado(d0 + timedelta(hours=8), 60, -23.0, -46.0)
              + andando(d0 + timedelta(hours=9, minutes=2), 30)
              + parado(d0 + timedelta(hours=10), 40, -23.4, -46.4, ref='1.61KM A S DE POSTO EXEMPLO - SP'))
    aberta = {'ID': 9, 'COD_CLIENTE': 100, 'NOME_CLIENTE': 'CLIENTE X LTDA', 'TIPO_OPERACAO': 'CARGA', 'MANIFESTO': None,
              'DOCUMENTOS': None, 'DATA_CHEGADA': d0 + timedelta(hours=8, minutes=3), 'DATA_SAIDA': None, 'ALERTA_SAIDA': 'P'}
    cli, longe = paradas.montar('ABC1D23', d0, d0 + timedelta(days=1), AGORA, linhas, geo(), [aberta])['paradas']
    assert cli['v2'][0]['id'] == 9
    assert longe['v2'] == [] and longe['categoria'] == 'fora'
    assert longe['local']['nome'] == 'A 1,6 km de POSTO EXEMPLO' and longe['local']['chave'] == 'ref-longe:POSTO EXEMPLO'


def _planilha_dados():
    d0 = datetime(2026, 10, 4)
    linhas = (parado(d0 + timedelta(hours=8), 60, -23.0, -46.0)
              + andando(d0 + timedelta(hours=9, minutes=2), 30)
              + parado(d0 + timedelta(hours=10), 30, -23.4, -46.4, ref='=HYPERLINK("x") - SP')
              + andando(d0 + timedelta(hours=10, minutes=32), 30)
              + parado(d0 + timedelta(hours=22), 4 * 60, -23.1, -46.1))
    return paradas.montar('ABC1D23', d0, d0 + timedelta(days=2), AGORA, linhas, geo(), [])


def test_planilha_tres_abas_duracoes_e_sem_formula():
    import io
    from openpyxl import load_workbook
    d = _planilha_dados()
    wb = load_workbook(io.BytesIO(paradas.planilha(d, [0, 1, 2], 15, 'busca "x"', 'ana', AGORA)))
    assert wb.sheetnames == ['Paradas', 'Por local', 'Por dia']
    ws = wb['Paradas']
    assert ws['A1'].value == 'Paradas do veículo · ABC-1D23' and 'filtro: busca "x"' in ws['A2'].value
    assert ws['A5'].value == 'Data' and ws['G6'].value == 'Cliente' and ws['F6'].value == 60
    assert ws['E6'].number_format == '[h]:mm' and ws['E6'].value == timedelta(minutes=60)
    ref = ws['N7']
    assert ref.value == '=HYPERLINK("x") - SP' and ref.data_type == 's'          # texto, não fórmula
    assert ws['Y6'].hyperlink.target.startswith('https://www.google.com/maps?q=-23.000000,-46.000000')
    assert ws['A9'].value == 'Total' and ws['F9'].value == '=SUBTOTAL(9,F6:F8)' and ws['F9'].data_type == 'f'
    por_dia = wb['Por dia']
    assert por_dia['C6'].value == 3 and por_dia['C7'].value == 0                 # a da base começou em 04/10
    assert por_dia['F7'].value == timedelta(minutes=120)                         # 00:00–02:00 de 05/10 na base
    assert wb['Por local'].max_row == 8                                         # 3 locais


def test_api_planilha_so_as_paradas_pedidas(logado, falso):
    falso.dados = {'posicoes': _linhas_api(), 'geo': ([CERCA], PONTOS, CLIENTES)}
    pedido = {'placa': 'ABC-1D23', 'de': '2026-10-05', 'ate': '2026-10-05', 'minimo': 15, 'filtro': '', 'inicios': [480]}
    r = logado.post('/api/paradas/planilha', json=pedido, headers={'X-CSRF-Token': 'tok'})
    assert r.status_code == 200 and r.mimetype.endswith('spreadsheetml.sheet')
    assert 'paradas_ABC-1D23_2026-10-05_a_2026-10-05.xlsx' in r.headers['Content-Disposition']
    assert logado.post('/api/paradas/planilha', json=pedido).status_code == 403                       # sem CSRF
    r = logado.post('/api/paradas/planilha', json={**pedido, 'inicios': [481]}, headers={'X-CSRF-Token': 'tok'})
    assert r.status_code == 409                                                                      # mudou
    for ruim in ({'inicios': []}, {'inicios': ['480']}, {'inicios': [True]}, {'minimo': 7}, {'filtro': 3}):
        assert logado.post('/api/paradas/planilha', json={**pedido, **ruim}, headers={'X-CSRF-Token': 'tok'}).status_code == 400


def _linhas_api():
    return parado(datetime(2026, 10, 5, 8), 40, -23.0, -46.0)
