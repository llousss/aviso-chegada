from datetime import datetime, timedelta

import pytest

import app as app_mod
import posicoes
from conftest import AGORA, posicao

CERCA = {'ID': 9001, 'NOME': 'CLIENTE X - CIDADE A', 'RAIO': 300, 'LATITUDE': -23.0, 'LONGITUDE': -46.0}
CLIENTE = {'COD_PARCEIRO': 30005, 'RAZAO_SOCIAL': 'CLIENTE X', 'LAT': -23.001, 'LON': -46.0, 'RAIO_METROS': 184}
# 0,001° de latitude ≈ 111 m
DENTRO = -23.0015
FORA = -23.005


def test_placa_normalizada():
    assert posicoes.codvei('abc-1d23') == 'ABC1D23'
    assert posicoes.codvei(' ABC 1D23 ') == 'ABC1D23'
    assert posicoes.codvei("ABC1D23'; DROP") is None
    assert posicoes.codvei('') is None
    assert posicoes.placa_exibicao('ABC1D23') == 'ABC-1D23'
    assert posicoes.placa_exibicao('ABJ8D2') == 'ABJ8D2'


def test_distancia():
    assert round(posicoes.distancia_m(-23.0, -46.0, -23.001, -46.0)) == 111


def test_montar_distancia_dentro_fora_e_buraco():
    t0 = datetime(2026, 10, 5, 8, 0)
    linhas = [posicao(t0, lat=FORA), posicao(t0 + timedelta(minutes=2), lat=DENTRO),
              posicao(t0 + timedelta(minutes=30), lat=DENTRO, ign=0), posicao(t0 + timedelta(minutes=32), lat=FORA)]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, CLIENTE, [CERCA],
                        [{'CERCA_ID': 9001, 'DATA_ENTRADA': t0 + timedelta(minutes=3), 'DATA_SAIDA': None}])
    assert r['placa'] == 'ABC-1D23' and r['modo'] == 'distancia'
    assert [p['dentro'] for p in r['posicoes']] == [False, True, True, False]
    assert r['posicoes'][1]['dist'] == 167 and r['posicoes'][2]['ign'] is False
    assert r['alvos'] == [{'nome': 'CLIENTE X - CIDADE A', 'tipo': 'cerca', 'raio': 300, 'forma': 'circulo',
                           'lat': -23.0, 'lon': -46.0, 'poligono': None}]
    assert r['resumo']['primeira_dentro'] == '2026-10-05T08:02:00' and r['resumo']['ultima_dentro'] == '2026-10-05T08:30:00'
    assert r['resumo']['buracos'] == [{'de': '2026-10-05T08:02:00', 'ate': '2026-10-05T08:30:00', 'min': 28}]
    assert r['cerca_eventos'] == [{'cerca': 'CLIENTE X - CIDADE A', 'entrada': '2026-10-05T08:03:00', 'saida': None}]


def test_sem_cerca_usa_cadastro_e_sem_cliente_usa_velocidade():
    t0 = datetime(2026, 10, 5, 8, 0)
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, [posicao(t0)], {}, CLIENTE, [], [])
    assert r['alvos'][0]['tipo'] == 'cadastro' and r['posicoes'][0]['dentro'] is True
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, [posicao(t0)], {}, None, [], [])
    assert r['modo'] == 'velocidade' and r['posicoes'][0]['dist'] is None and r['cliente'] is None


def test_janela_cortada():
    t0 = datetime(2026, 10, 5, 0, 0)
    linhas = [posicao(t0 + timedelta(seconds=30 * i)) for i in range(posicoes.LIMITE_POSICOES + 1)]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=24), AGORA, linhas, {}, None, [], [])
    assert r['cortado'] is True and len(r['posicoes']) == posicoes.LIMITE_POSICOES


# --- API ---

def test_api_posicoes_valida_parametros(logado, falso):
    base = '/api/posicoes?placa=ABC-1D23&inicio=2026-10-05T08:00&fim=2026-10-05T10:00'
    assert logado.get(base).status_code == 200
    assert logado.get(base.replace('ABC-1D23', 'x')).status_code == 400
    assert logado.get(base.replace('10:00', '07:00')).status_code == 400                   # fim antes do início
    assert logado.get(base.replace('fim=2026-10-05T10:00', 'fim=2026-10-06T08:01')).status_code == 400  # > 24 h
    assert logado.get(base.replace('inicio=2026-10-05T08:00', 'inicio=2026-10-05T08')).status_code == 400
    assert logado.get(base + '&cliente=12a').status_code == 400
    assert logado.get(base.replace('2026-10-05T08:00', '2026-06-01T08:00')
                      .replace('2026-10-05T10:00', '2026-06-01T10:00')).status_code == 400  # > 90 dias
    assert logado.get(base.replace('2026-10-05T08:00', '2026-10-05T15:00')
                      .replace('2026-10-05T10:00', '2026-10-05T16:00')).status_code == 400  # começa no futuro


def test_api_posicoes_exige_login(cliente, falso):
    assert cliente.get('/api/posicoes?placa=ABC1D23&inicio=2026-10-05T08:00&fim=2026-10-05T09:00').status_code == 401


def test_api_posicoes_consulta_registra_e_usa_cache(logado, falso, caplog):
    falso.dados = {'posicoes': [posicao(datetime(2026, 10, 5, 8, 30))], 'cliente': CLIENTE, 'cercas': [CERCA]}
    url = '/api/posicoes?placa=abc-1d23&inicio=2026-10-05T08:00&fim=2026-10-05T09:00&cliente=30005'
    with caplog.at_level('INFO', logger='auditoria'):
        r = logado.get(url)
        logado.get(url)
    j = r.get_json()
    assert r.status_code == 200 and j['placa'] == 'ABC-1D23' and j['posicoes'][0]['dentro'] is True
    assert [c for c in falso.chamadas if c[0] == 'posicoes'] == [
        ('posicoes', 'ABC1D23', datetime(2026, 10, 5, 8, 0), datetime(2026, 10, 5, 9, 0))]   # 2ª veio do cache
    registros = [m for m in caplog.messages if m.startswith('Posições:')]
    assert len(registros) == 2 and 'ana consultou ABC1D23' in registros[0]
    assert r.headers['Cache-Control'] == 'no-store'
    app_mod._cache_pos.clear()


def test_varias_cercas_plot_abaixo_da_faixa_e_dentro():
    t0 = datetime(2026, 10, 5, 8, 0)
    pequena = {'ID': 1, 'NOME': 'PORTARIA', 'RAIO': 100, 'LATITUDE': -23.0, 'LONGITUDE': -46.0}
    grande = {'ID': 2, 'NOME': 'PATIO', 'RAIO': 1000, 'LATITUDE': -23.1, 'LONGITUDE': -46.0}
    # 300 m da portaria (fora dela) e ~10,8 km do pátio (fora): fora, acima da faixa de 1.000 m
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, [posicao(t0, lat=-23.0027)], {}, None,
                        [pequena, grande], [])
    p = r['posicoes'][0]
    assert r['raio_ref'] == 1000 and p['dentro'] is False and p['alvo'] == 0
    assert p['dist'] == 300 and p['plot'] == 1000 + 300 - 100      # acima da faixa, mesmo a 300 m do centro
    # dentro da portaria: abaixo da faixa
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, [posicao(t0, lat=-23.0005)], {}, None,
                        [pequena, grande], [])
    assert r['posicoes'][0]['dentro'] is True and r['posicoes'][0]['plot'] <= 1000


def test_coordenada_nula_zero_e_decimal():
    from decimal import Decimal
    t0 = datetime(2026, 10, 5, 8, 0)
    cerca = dict(CERCA, LATITUDE=Decimal('-23.0'), LONGITUDE=Decimal('-46.0'))
    linhas = [posicao(t0, lat=None), posicao(t0 + timedelta(minutes=2), lat=0, lon=0),
              posicao(t0 + timedelta(minutes=4), lat=Decimal('-23.0015'), lon=Decimal('-46.0'))]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, None, [cerca], [])
    assert [p['lat'] for p in r['posicoes']] == [None, None, -23.0015]
    assert [p['dentro'] for p in r['posicoes']] == [None, None, True]
    assert r['posicoes'][0]['plot'] is None


def test_api_cliente_com_digito_unicode_e_janela_de_24h(logado, falso):
    base = '/api/posicoes?placa=ABC1D23&inicio=2026-10-04T13:00&fim=2026-10-05T13:00'
    assert logado.get(base).status_code == 200                        # exatamente 24 h passa
    assert logado.get(base + '&cliente=%C2%B2').status_code == 400     # '²'.isdigit() é True


def test_ordem_dos_parametros_das_consultas():
    import banco
    c = banco.Conexao.__new__(banco.Conexao)
    vistos = []
    c._ler = lambda sql, *p: vistos.append((sql, p)) or []
    ini, fim = datetime(2026, 10, 5, 8, 0), datetime(2026, 10, 5, 10, 0)
    lim_a, lim_d = ini - timedelta(days=3), fim + timedelta(days=3)
    c.posicoes_vizinhas('ABC1D23', ini, fim, lim_a, lim_d)
    sql, p = vistos[-1]
    # antes: COD_VEICULO, DATA_HORA < início, DATA_HORA >= limite; depois: COD_VEICULO, DATA_HORA > fim, DATA_HORA <= limite
    assert sql.index('V.DATA_HORA < ?') < sql.index('V.DATA_HORA >= ?') < sql.index('V.DATA_HORA > ?') < sql.index('V.DATA_HORA <= ?')
    assert p == ('ABC1D23', ini, lim_a, 'ABC1D23', fim, lim_d)
    c.cerca_eventos('ABC1D23', 30005, ini, fim)
    sql, p = vistos[-1]
    assert sql.index('H.VEICULO = ?') < sql.index('CR.COD_PARCEIRO = ?') < sql.index('H.DATA_ENTRADA <= ?') \
        < sql.index('H.DATA_SAIDA >= ?') < sql.index('DATEADD(DAY, -30, ?)')
    assert p == ('ABC1D23', 30005, fim, ini, ini)


def _quadrado(cerca_id, lat0, lon0, lado_graus):
    """Quatro cantos em ordem (como a CERCA_VERTICES)."""
    cantos = [(lat0, lon0), (lat0, lon0 + lado_graus), (lat0 + lado_graus, lon0 + lado_graus), (lat0 + lado_graus, lon0)]
    return [{'CERCA_ID': cerca_id, 'ORDEM': i, 'LATITUDE': la, 'LONGITUDE': lo} for i, (la, lo) in enumerate(cantos)]


def test_distancia_borda_poligono():
    quad = [(p['LATITUDE'], p['LONGITUDE']) for p in _quadrado(1, -23.0, -46.0, 0.002)]  # ~205 m de lado
    meio = (-22.999, -45.999)
    assert posicoes.distancia_borda(*meio, quad) == pytest.approx(-102, abs=3)   # dentro: negativo
    fora = (-22.999, -45.997)                                                       # 0,001° a leste da borda
    assert posicoes.distancia_borda(*fora, quad) == pytest.approx(102, abs=3)
    assert posicoes.poligonos(_quadrado(1, -23.0, -46.0, 0.002)[:2]) == {}         # menos de 3 pontos não vale
    assert posicoes.poligonos([{'CERCA_ID': 2, 'ORDEM': 0, 'LATITUDE': 0, 'LONGITUDE': 0}]) == {}


def test_montar_usa_poligono_da_cerca():
    t0 = datetime(2026, 10, 5, 8, 0)
    # círculo grande (300 m) mas polígono pequeno: o ponto a ~150 m do centro fica dentro do círculo e fora do polígono
    cerca = dict(CERCA, LATITUDE=-23.001, LONGITUDE=-45.999)
    pontos = _quadrado(CERCA['ID'], -23.0015, -45.9995, 0.001)
    linhas = [posicao(t0, lat=-23.001, lon=-45.999), posicao(t0 + timedelta(minutes=2), lat=-23.0024, lon=-45.999)]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, CLIENTE, [cerca], [], pontos)
    assert [p['dentro'] for p in r['posicoes']] == [True, False]
    assert r['posicoes'][0]['dist'] == 0 and 90 < r["posicoes"][1]["dist"] < 110  # até a borda (~100 m), não até o centro
    assert r['alvos'][0]['forma'] == 'poligono' and len(r['alvos'][0]['poligono']) == 4


def _linhas(*itens, t0=datetime(2026, 10, 5, 8, 0)):
    """[(minuto, lat)] -> linhas do rastreador a partir de t0."""
    return [posicao(t0 + timedelta(minutes=m), lat=lat) for m, lat in itens]


def test_passagens_juntam_oscilacao_na_borda_e_separam_saida_longa():
    t0 = datetime(2026, 10, 5, 8, 0)
    linhas = _linhas((0, FORA), (2, DENTRO), (4, FORA), (6, DENTRO), (30, DENTRO), (32, FORA), (50, FORA), (52, DENTRO))
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, CLIENTE, [CERCA], [])
    assert r['passagens'] == [
        {'entrada': '2026-10-05T08:02:00', 'saida': '2026-10-05T08:32:00', 'ultima_dentro': '2026-10-05T08:30:00',
         'min': 30, 'desde_inicio': False, 'i_entrada': 1, 'i_saida': 5},
        {'entrada': '2026-10-05T08:52:00', 'saida': None, 'ultima_dentro': '2026-10-05T08:52:00',
         'min': 0, 'desde_inicio': False, 'i_entrada': 7, 'i_saida': None}]


def test_passagens_dentro_desde_o_inicio_e_sem_cliente():
    t0 = datetime(2026, 10, 5, 8, 0)
    linhas = _linhas((0, DENTRO), (40, DENTRO), (42, FORA))  # sem sinal no meio, dentro antes e depois: uma visita só
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, CLIENTE, [CERCA], [])
    assert [(p['entrada'][11:16], p['saida'][11:16], p['min'], p['desde_inicio']) for p in r['passagens']] == [
        ('08:00', '08:42', 42, True)]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, None, [], [])
    assert r['passagens'] == []
    # 1ª posição sem coordenada: a chegada ainda é "antes de" (não dá para saber quando entrou)
    linhas = [posicao(t0, lat=None, lon=None)] + _linhas((2, DENTRO), (4, FORA))
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, CLIENTE, [CERCA], [])
    assert r['passagens'][0]['desde_inicio'] is True and r['passagens'][0]['i_entrada'] == 1


def test_estados_da_linha_do_tempo_com_sem_sinal_nas_bordas():
    t0 = datetime(2026, 10, 5, 8, 0)
    linhas = [posicao(t0 + timedelta(minutes=12), lat=FORA, vel=40), posicao(t0 + timedelta(minutes=14), lat=FORA),
              posicao(t0 + timedelta(minutes=16), lat=DENTRO), posicao(t0 + timedelta(minutes=40), lat=DENTRO),
              posicao(t0 + timedelta(minutes=42), lat=None, lon=None)]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), datetime(2026, 10, 5, 8, 45), linhas, {}, CLIENTE,
                        [CERCA], [])
    assert [(e['de'][11:16], e['ate'][11:16], e['estado']) for e in r['estados']] == [
        ('08:00', '08:12', 'sem_sinal'), ('08:12', '08:14', 'andando'), ('08:14', '08:16', 'parado'),
        ('08:16', '08:40', 'sem_sinal'), ('08:40', '08:42', 'dentro'), ('08:42', '08:45', 'sem_sinal')]
    # sem posição nenhuma: o período todo sem sinal, até agora (nunca no futuro)
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), datetime(2026, 10, 5, 8, 30), [], {}, None, [], [])
    assert r['estados'] == [{'de': '2026-10-05T08:00:00', 'ate': '2026-10-05T08:30:00', 'estado': 'sem_sinal'}]


def test_paradas_juntam_sem_sinal_no_mesmo_lugar_e_ignoram_curtas():
    t0 = datetime(2026, 10, 5, 8, 0)
    linhas = [posicao(t0, lat=FORA, vel=0), posicao(t0 + timedelta(minutes=2), lat=FORA, vel=0),  # 2 min: curta
              posicao(t0 + timedelta(minutes=4), lat=FORA, vel=30),
              posicao(t0 + timedelta(minutes=6), lat=DENTRO, vel=0, ign=0),
              posicao(t0 + timedelta(minutes=40), lat=DENTRO, vel=0, ign=0),   # 34 min sem sinal, mesmo lugar
              posicao(t0 + timedelta(minutes=42), lat=DENTRO, vel=0, ref='OUTRA REF'),
              posicao(t0 + timedelta(minutes=44), lat=FORA, vel=50)]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, CLIENTE, [CERCA], [])
    assert r['paradas'] == [{'de': '2026-10-05T08:06:00', 'ate': '2026-10-05T08:42:00', 'min': 36, 'i_de': 3,
                             'i_ate': 5, 'lat': DENTRO, 'lon': -46.0, 'ref': 'EM CLIENTE X - SP', 'dentro': True,
                             'ign_desligada': True, 'sem_sinal_min': 34, 'aberta': False}]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas[3:6], {}, None, [], [])
    assert r['paradas'][0]['dentro'] is None and r['paradas'][0]['aberta'] is True


def test_parada_longe_depois_de_sem_sinal_e_outra():
    t0 = datetime(2026, 10, 5, 8, 0)
    linhas = [posicao(t0, lat=FORA, vel=0), posicao(t0 + timedelta(minutes=6), lat=FORA, vel=0),
              posicao(t0 + timedelta(minutes=30), lat=DENTRO, vel=0), posicao(t0 + timedelta(minutes=36), lat=DENTRO, vel=0)]
    r = posicoes.montar('ABC1D23', t0, t0 + timedelta(hours=1), AGORA, linhas, {}, CLIENTE, [CERCA], [])
    assert [(p['de'][11:16], p['ate'][11:16], p['dentro']) for p in r['paradas']] == [
        ('08:00', '08:06', False), ('08:30', '08:36', True)]
