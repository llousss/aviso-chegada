from datetime import datetime

import auditoria
import cobrancas
import tendencias
from conftest import visita


def _dia(agora, dia, visitas):
    ini = datetime.strptime(dia, '%Y-%m-%d')
    return auditoria.montar_dia(agora, ini, ini.replace(day=ini.day + 1), visitas, [], False, [])


def test_tendencias_contam_cada_visita_uma_vez_no_dia_da_chegada():
    agora = datetime(2026, 10, 6, 14, 0)
    longa = visita(1, DATA_CHEGADA=datetime(2026, 10, 5, 9, 0), DATA_SAIDA=datetime(2026, 10, 5, 13, 30),
                   ALERTA_SAIDA='E', MINUTOS_CONTADOS=270, CERCA_ABERTA=0, NOME_CLIENTE='ALFA')
    curta = visita(2, DATA_CHEGADA=datetime(2026, 10, 5, 10, 0), DATA_SAIDA=datetime(2026, 10, 5, 11, 0),
                   ALERTA_SAIDA='N', MINUTOS_CONTADOS=60, CERCA_ABERTA=0, COD_CLIENTE=555, NOME_CLIENTE='BETA')
    aberta = visita(3, DATA_CHEGADA=datetime(2026, 10, 6, 8, 0), MINUTOS_CONTADOS=200, NOME_CLIENTE='ALFA')
    dup = visita(4, DATA_CHEGADA=datetime(2026, 10, 5, 9, 0), ALERTA_SAIDA='X', CERCA_ABERTA=0)  # substituída
    dias = [_dia(agora, '2026-10-05', [longa, curta, dup]), _dia(agora, '2026-10-06', [aberta, longa])]
    t = tendencias.montar(dias)
    assert t['resumo']['visitas'] == 3 and t['resumo']['acima_3h'] == 2 and t['resumo']['pct_acima_3h'] == 67
    d5, d6 = t['por_dia']
    assert (d5['visitas'], d5['acima_3h'], d5['ate_3h'], d5['cobradas'], d5['minutos_cobrados']) == (2, 1, 1, 1, 90)
    assert (d6['visitas'], d6['abertas']) == (1, 1)
    assert t['clientes'][0]['nome'] == 'ALFA' and t['clientes'][0]['minutos'] == 470 and t['clientes'][0]['visitas'] == 2
    assert t['calor'][0]['horas'][9] == 1 and t['calor'][0]['horas'][10] == 1 and t['calor'][1]['horas'][8] == 1


def test_resumo_mensal_vazio(tmp_path, monkeypatch):
    monkeypatch.setenv('COBRANCA_DADOS', str(tmp_path / 'dados'))
    assert cobrancas.resumo_mensal() == []


def test_api_tendencias(logado, falso):
    r = logado.get('/api/tendencias')
    assert r.status_code == 200
    j = r.get_json()
    assert len(j['dias']) == 8 and 'cobrancas_mes' in j and len(j['calor']) == 8
    assert logado.get('/tendencias').status_code == 200 and logado.get('/posicao').status_code == 200
