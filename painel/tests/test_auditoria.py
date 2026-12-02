from datetime import datetime, timedelta

import auditoria
from conftest import AGORA, email, pergunta, visita

DIA = datetime(2026, 10, 5)


def montar(visitas, emails=(), log=None, instalado=True, perguntas=()):
    return auditoria.montar_dia(AGORA, DIA, DIA + timedelta(days=1), list(visitas), list(emails), instalado,
                                log if log is not None else [{'ID': 1, 'INICIO': AGORA - timedelta(minutes=2),
                                                              'FIM': AGORA - timedelta(minutes=1), 'GRUPOS': 3,
                                                              'EMAILS': 1, 'ERROS': 0, 'ERRO': None}],
                                list(perguntas))


def test_liga_emails_pela_placa_operacao_tipo_e_destino():
    v = visita(1)
    es = [email(10, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 9, 2)),
          email(11, 'ALERTA_RAIO_V2_1H', 'Alerta 1 Hora (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 10, 2)),
          email(12, 'ALERTA_RAIO_V2_1H', 'Alerta 1 Hora (Carga) - Veículo ABC-1D23', datetime(2026, 10, 5, 10, 2)),
          email(13, 'ALERTA_RAIO_V2_1H', 'Alerta 1 Hora (Descarga) - Veículo XYZ-0000', datetime(2026, 10, 5, 10, 2))]
    ligados = auditoria.ligar_emails([v], es)
    assert {t: e['id'] for t, e in ligados[1].items()} == {'chegada': 10, '1h': 11}


def test_nao_liga_alerta_pendente_nem_email_de_outra_visita():
    antiga = visita(1, ALERTA_1H='P', DATA_INCLUSAO=datetime(2026, 10, 4, 8, 0), DATA_CHEGADA=datetime(2026, 10, 4, 8, 0))
    nova = visita(2, DATA_INCLUSAO=datetime(2026, 10, 5, 9, 2))
    es = [email(20, 'ALERTA_RAIO_V2_1H', 'Alerta 1 Hora (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 10, 2))]
    ligados = auditoria.ligar_emails([antiga, nova], es)
    assert ligados[1] == {} and ligados[2]['1h']['id'] == 20


def test_separado_por_pagador_usa_o_destinatario():
    a = visita(1, COD_PAGADOR=30001, EMAIL_DESTINO='x@v;pagador30001@m.m')
    b = visita(2, COD_PAGADOR=30002, EMAIL_DESTINO='x@v;pagador30002@m.m')
    es = [email(30, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 9, 2),
                para='x@v;pagador30002@m.m'),
          email(31, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 9, 2),
                para='x@v;pagador30001@m.m')]
    ligados = auditoria.ligar_emails([a, b], es)
    assert ligados[1]['chegada']['id'] == 31 and ligados[2]['chegada']['id'] == 30


def test_situacao_e_cobranca():
    saiu = visita(1, ALERTA_SAIDA='E', DATA_SAIDA=datetime(2026, 10, 5, 13, 30), MINUTOS_CONTADOS=270, CERCA_ABERTA=0)
    curta = visita(2, ALERTA_SAIDA='N', DATA_SAIDA=datetime(2026, 10, 5, 11, 0), MINUTOS_CONTADOS=120, CERCA_ABERTA=0)
    r = montar([saiu, curta, visita(3), visita(4, CERCA_ABERTA=0), visita(5, ALERTA_SAIDA='X')])
    sit = {v['id']: v['situacao'] for v in r['visitas']}
    assert sit == {1: 'saida_email', 2: 'saida_curta', 3: 'no_cliente', 4: 'aberta', 5: 'substituida'}
    cobr = {v['id']: v['minutos_cobrados'] for v in r['visitas']}
    assert cobr[1] == 90 and cobr[2] == 0
    assert r['resumo']['saidas_cobradas'] == 1 and r['resumo']['minutos_cobrados'] == 90
    assert [v['id'] for v in r['visitas']][:2] == [3, 4]  # em aberto primeiro


def test_sem_visita_e_origem_da_saida():
    # P23: 'F' = o veículo não esteve no cliente; fecha sem tempo nem cobrança e sai de "no cliente agora"
    fantasma = visita(1, ALERTA_SAIDA='F', MINUTOS_CONTADOS=3000, CERCA_ABERTA=0,
                      DATA_CHEGADA=datetime(2026, 10, 5, 7, 0))
    gps = visita(2, ALERTA_SAIDA='N', DATA_SAIDA=datetime(2026, 10, 5, 10, 0), MINUTOS_CONTADOS=60, CERCA_ABERTA=0,
                 ORIGEM_SAIDA='GPS')
    r = montar([fantasma, gps])
    v = {x['id']: x for x in r['visitas']}
    assert v[1]['situacao'] == 'sem_visita' and v[1]['minutos_total'] is None and v[1]['minutos_contados'] == 0
    assert v[1]['problemas'] == [] and r['resumo']['em_aberto'] == 0
    assert v[2]['origem_saida'] == 'GPS' and v[1]['origem_saida'] is None


def test_saude_job_parado_erro_e_interrompida():
    log = [{'ID': 3, 'INICIO': AGORA - timedelta(minutes=20), 'FIM': None, 'GRUPOS': None, 'EMAILS': None, 'ERROS': 0, 'ERRO': None},
           {'ID': 2, 'INICIO': AGORA - timedelta(minutes=25), 'FIM': AGORA - timedelta(minutes=24), 'GRUPOS': 2,
            'EMAILS': 0, 'ERROS': 1, 'ERRO': '1H: 515 linha 210 - Cannot insert NULL'}]
    s = auditoria.saude(AGORA, True, log)
    assert s['nivel'] == 'perigo' and s['texto'].startswith('O job não roda')
    assert s['interrompidas_24h'] == 1 and s['com_erro_24h'] == 1
    r = montar([], log=log)
    textos = ' | '.join(a['texto'] for a in r['atencao'])
    assert 'O job não roda' in textos and 'interrompida' in textos and 'com erro' in textos


def test_execucao_em_andamento_nao_e_interrompida():
    log = [{'ID': 1, 'INICIO': AGORA - timedelta(minutes=1), 'FIM': None, 'GRUPOS': None, 'EMAILS': None, 'ERROS': 0, 'ERRO': None}]
    s = auditoria.saude(AGORA, True, log)
    assert s['nivel'] == 'ok' and s['interrompidas_24h'] == 0


def test_sem_tabela_de_log():
    s = auditoria.saude(AGORA, False, [])
    assert s == {'instalado': False, 'nivel': 'neutro', 'texto': 'Sem log do job (aguardando P22)'}


def test_atencao_fila_parada_visita_longa_sem_nf_e_pagador_sem_contato():
    longa = visita(1, DATA_CHEGADA=AGORA - timedelta(hours=15), MANIFESTO='SEM MANIFESTO 30006 2026-10-04 23:00',
                   TIPO_OPERACAO='CARGA', CERCA_ABERTA=0)
    sem_nf = visita(2, NOTAS_FISCAIS=None)
    pag = visita(3, COD_PAGADOR=30002, NOME_PAGADOR='PAG Y',
                 ANOTACAO='<font>Pagador <b>sem contato tipo 8</b> na CLIENTE_CONTATOS</font>')
    es = [email(40, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', AGORA - timedelta(minutes=30), status='P'),
          email(41, 'ALERTA_RAIO_V2_1H', 'Alerta 1 Hora (Descarga) - Veículo ABC-1D23', AGORA - timedelta(minutes=5), status='P'),
          email(42, 'ALERTA_RAIO_V2_2H', 'Alerta 2 Horas (Descarga) - Veículo ABC-1D23', AGORA - timedelta(hours=2), status='X')]
    r = montar([longa, sem_nf, pag], es)
    textos = [a['texto'] for a in r['atencao']]
    assert any('1 e-mail(s) parado(s)' in t for t in textos)
    assert any('com erro no envio' in t for t in textos)
    assert any('em aberto há 15 h (coleta sem manifesto' in t for t in textos)
    assert any('descarga sem NF' in t for t in textos)
    assert any('Pagador 30002 - PAG Y sem contato tipo 8' in t for t in textos)
    assert [a['nivel'] for a in r['atencao']] == sorted((a['nivel'] for a in r['atencao']),
                                                         key={'perigo': 0, 'aviso': 1, 'info': 2}.get)
    v = next(x for x in r['visitas'] if x['id'] == 3)
    assert v['anotacao'] == 'Pagador sem contato tipo 8 na CLIENTE_CONTATOS'
    assert next(x for x in r['visitas'] if x['id'] == 1)['sem_manifesto'] is True


def test_saida_de_outra_visita_nao_e_ligada():
    # visita de ontem (fora da lista) saiu hoje 09:00; a de hoje do mesmo veículo saiu 11:00
    hoje = visita(1, DATA_INCLUSAO=datetime(2026, 10, 5, 6, 0), DATA_CHEGADA=datetime(2026, 10, 5, 6, 0),
                  DATA_SAIDA=datetime(2026, 10, 5, 11, 0), ALERTA_SAIDA='E')
    es = [email(50, 'ALERTA_RAIO_V2_SAIDA', 'Saída (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 9, 12)),
          email(51, 'ALERTA_RAIO_V2_SAIDA', 'Saída (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 11, 12))]
    assert auditoria.ligar_emails([hoje], es)[1]['saida']['id'] == 51


def test_destinatario_vira_filtro_quando_algum_bate():
    a = visita(1, COD_PAGADOR=1, EMAIL_DESTINO='x;pagador1@m.m', ALERTA_1H='P')
    b = visita(2, COD_PAGADOR=2, EMAIL_DESTINO='x;pagador2@m.m', DATA_INCLUSAO=datetime(2026, 10, 5, 8, 0))
    es = [email(60, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 9, 2),
                para='x;pagador2@m.m'),
          email(61, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 9, 3),
                para='x;pagador1@m.m')]
    ligados = auditoria.ligar_emails([a, b], es)
    assert ligados[1]['chegada']['id'] == 61 and ligados[2]['chegada']['id'] == 60


def test_avisos_da_fila_so_nas_ultimas_24h():
    velho = email(70, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', AGORA - timedelta(days=3), status='X')
    r = montar([], [velho])
    assert not any('erro no envio' in a['texto'] for a in r['atencao'])


def test_fase_do_tempo_e_contagens_do_resumo():
    contando = visita(1, MINUTOS_CONTADOS=149)
    perto = visita(2, MINUTOS_CONTADOS=150, COD_VEICULO='PER-0001')
    acima = visita(3, MINUTOS_CONTADOS=180, COD_VEICULO='ACI-0001', TIPO_OPERACAO='CARGA')
    # o mesmo manifesto separado por pagador conta uma vez só
    acima_pag2 = visita(4, MINUTOS_CONTADOS=180, COD_VEICULO='ACI-0001', TIPO_OPERACAO='CARGA', COD_PAGADOR=2)
    saiu = visita(5, ALERTA_SAIDA='E', DATA_SAIDA=datetime(2026, 10, 5, 13, 0), MINUTOS_CONTADOS=240, COD_VEICULO='SAI-0001')
    es = [email(80, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 9, 2), status='P'),
          email(81, 'ALERTA_RAIO_V2_1H', 'Alerta 1 Hora (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 5, 10, 2), status='X'),
          email(82, 'ALERTA_RAIO_V2_1H', 'Alerta 1 Hora (Descarga) - Veículo ABC-1D23', datetime(2026, 10, 4, 10, 2), status='X')]
    r = montar([contando, perto, acima, acima_pag2, saiu], es)
    fase = {v['id']: v['tempo_fase'] for v in r['visitas']}
    assert fase == {1: 'contando', 2: 'perto', 3: 'acima', 4: 'acima', 5: None}
    assert r['limites'] == {'aviso': 150, 'cobranca': 180}
    res = r['resumo']
    assert (res['perto_de_cobrar'], res['acima_3h'], res['em_aberto']) == (1, 1, 3)
    assert (res['coletas'], res['descargas']) == (1, 3)
    assert (res['emails'], res['emails_fila'], res['emails_erro']) == (2, 1, 1)  # o de ontem não conta


def test_problemas_na_propria_visita():
    longa = visita(1, DATA_CHEGADA=AGORA - timedelta(hours=15), NOTAS_FISCAIS=None)
    pag = visita(2, COD_VEICULO='PAG-0001', COD_PAGADOR=30002, NOME_PAGADOR='PAG Y', ANOTACAO='Pagador sem contato tipo 8')
    ok = visita(3, COD_VEICULO='OKK-0001')
    es = [email(90, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo ABC-1D23', AGORA - timedelta(minutes=30), status='P'),
          email(91, 'ALERTA_RAIO_V2_1H', 'Alerta 1 Hora (Descarga) - Veículo ABC-1D23', AGORA - timedelta(minutes=20), status='X'),
          email(92, 'ALERTA_RAIO_V2_CHEGADA', 'Chegada (Descarga) - Veículo OKK-0001', AGORA - timedelta(minutes=5), status='P')]
    r = montar([longa, pag, ok], es)
    probs = {v['id']: v['problemas'] for v in r['visitas']}
    assert [p['nivel'] for p in probs[1]] == ['perigo', 'aviso', 'aviso', 'aviso']  # mais grave primeiro
    textos = ' | '.join(p['texto'] for p in probs[1])
    assert 'Erro no envio do e-mail de 1 h' in textos
    assert 'Em aberto há 15 h: a cerca do cliente continua aberta' in textos
    assert 'Descarga sem NF no e-mail' in textos
    assert 'E-mail de chegada parado na fila desde 05/10 13:30' in textos
    assert probs[2] == [{'nivel': 'info', 'texto': 'Pagador 30002 sem contato tipo 8 na CLIENTE_CONTATOS'}]
    assert probs[3] == []  # na fila há 5 min ainda não é problema


def test_p24_motorista_sim_fecha_sem_cobranca():
    sim = visita(1, ALERTA_3H='R', ALERTA_SAIDA='R', DATA_SAIDA=datetime(2026, 10, 5, 13, 30), MINUTOS_CONTADOS=270,
                 CERCA_ABERTA=0)
    no_cliente = visita(2, ALERTA_3H='R', ALERTA_SAIDA='R', MINUTOS_CONTADOS=200, COD_VEICULO='SIM-0002')
    r = montar([sim, no_cliente])
    por_id = {x['id']: x for x in r['visitas']}
    assert por_id[1]['situacao'] == por_id[2]['situacao'] == 'motorista_sim'
    assert por_id[1]['minutos_cobrados'] == 0 and por_id[1]['tempo_fase'] is None
    assert r['resumo']['em_aberto'] == 0 and r['resumo']['saidas_cobradas'] == 0
    assert por_id[1]['alertas']['3h'] == 'R' and por_id[1]['alertas']['saida'] == 'R'


def test_p24_aguardando_motorista_aparece_como_aviso():
    esperando = visita(1, ALERTA_3H='W', MINUTOS_CONTADOS=185)
    r = montar([esperando])
    v = r['visitas'][0]
    assert v['situacao'] == 'no_cliente' and v['tempo_fase'] == 'acima'
    assert any('resposta do motorista' in p['texto'] for p in v['problemas'])
    assert v['alertas']['3h'] == 'W'


def test_p26_perguntas_de_cada_hora_ligadas_pela_visita():
    # visita separada por pagador: os dois grupos apontam para perguntas da mesma visita (ID_VISITA 10)
    g1 = visita(1, ID_PERGUNTA=10, ALERTA_1H='E', ALERTA_2H='E', ALERTA_3H='W', MINUTOS_CONTADOS=185, COD_PAGADOR=1)
    g2 = visita(2, ID_PERGUNTA=12, ALERTA_1H='E', ALERTA_2H='E', ALERTA_3H='W', MINUTOS_CONTADOS=185, COD_PAGADOR=2)
    outra = visita(3, ID_PERGUNTA=None, COD_VEICULO='OUT-0001')
    perguntas = [
        pergunta(10, 1, RESPOSTA='NAO', ORIGEM_RESPOSTA='BOTAO', DATA_RESPOSTA=datetime(2026, 10, 5, 10, 5)),
        pergunta(11, 2, id_visita=10),                                      # enviada 11:01, prazo 11:31: sem resposta
        pergunta(12, 3, id_visita=10, DATA_ENVIO=datetime(2026, 10, 5, 13, 50)),  # prazo 14:05: aguardando
        pergunta(20, 1, STATUS='C', SUBSTITUIDA=1),                         # outra visita
    ]
    r = montar([g1, g2, outra], perguntas=perguntas)
    por_id = {x['id']: x for x in r['visitas']}
    for id_ in (1, 2):
        ps = por_id[id_]['perguntas']
        assert sorted(ps) == ['1', '2', '3']
        assert ps['1']['situacao'] == 'nao' and ps['1']['origem_resposta'] == 'BOTAO'
        assert ps['2']['situacao'] == 'sem_resposta' and ps['2']['minutos_prazo'] == 30
        assert ps['3']['situacao'] == 'aguardando' and ps['3']['prazo'] == '2026-10-05T14:05:00'
        assert ps['3']['motorista'] == 'JOAO DA SILVA'
    assert por_id[3]['perguntas'] == {}
    textos = [p['texto'] for p in por_id[1]['problemas']]
    assert 'Aguardando a resposta do motorista à pergunta de 3 h no WhatsApp (prazo até 14:05)' in textos


def test_p26_situacao_da_pergunta():
    sit = auditoria.situacao_pergunta
    assert sit(pergunta(1, 1, RESPOSTA='SIM'), AGORA) == 'sim'
    assert sit(pergunta(1, 1, STATUS='P', DATA_ENVIO=None), AGORA) == 'a_enviar'
    assert sit(pergunta(1, 1, STATUS='F'), AGORA) == 'falhou'
    assert sit(pergunta(1, 1, STATUS='C'), AGORA) == 'nao_enviada'
    assert sit(pergunta(1, 1, STATUS='C', SUBSTITUIDA=1), AGORA) == 'substituida'
    # resposta registrada pelo painel numa pergunta que não saiu: vale a resposta
    assert sit(pergunta(1, 1, STATUS='C', RESPOSTA='NAO', ORIGEM_RESPOSTA='PAINEL'), AGORA) == 'nao'
    # prazo sem envio conta da criação
    assert auditoria._prazo(pergunta(1, 3, DATA_ENVIO=None)) == datetime(2026, 10, 5, 12, 15)


def test_p26_espera_em_1h_e_2h_e_pergunta_ainda_nao_enviada():
    v1 = visita(1, ID_PERGUNTA=30, ALERTA_1H='W', MINUTOS_CONTADOS=70)
    v2 = visita(2, ID_PERGUNTA=None, ALERTA_1H='X', ALERTA_2H='W', MINUTOS_CONTADOS=125, COD_VEICULO='DOI-0002')
    r = montar([v1, v2], perguntas=[pergunta(30, 1, STATUS='P', DATA_ENVIO=None)])
    por_id = {x['id']: x for x in r['visitas']}
    assert [p['texto'] for p in por_id[1]['problemas']] == ['Pergunta de 1 h ao motorista aguardando o envio pelo WhatsApp']
    assert [p['texto'] for p in por_id[2]['problemas']] == ['Aguardando a resposta do motorista à pergunta de 2 h no WhatsApp']
    assert por_id[2]['alertas']['1h'] == 'X' and por_id[2]['alertas']['2h'] == 'W'


def test_p26_aviso_interno_de_motorista_chamado():
    sim = visita(1, ID_PERGUNTA=40, ALERTA_2H='R', ALERTA_3H='R', ALERTA_SAIDA='R', MINUTOS_CONTADOS=130)
    pendente = visita(2, ALERTA_3H='P', MANIFESTO='OUTRO', DATA_INCLUSAO=datetime(2026, 10, 5, 9, 30))
    aviso = email(7, 'ALERTA_RAIO_V2_CHAMADO', 'Motorista chamado (Descarga) - Veículo ABC-1D23',
                  datetime(2026, 10, 5, 11, 10), para='interno@transportadora.exemplo')
    r = montar([sim, pendente], [aviso], perguntas=[pergunta(40, 2, RESPOSTA='SIM',
                                                             DATA_RESPOSTA=datetime(2026, 10, 5, 11, 9))])
    por_id = {x['id']: x for x in r['visitas']}
    assert por_id[1]['emails']['chamado']['id'] == 7 and 'chamado' not in por_id[2]['emails']
    assert por_id[1]['situacao'] == 'motorista_sim' and por_id[1]['perguntas']['2']['situacao'] == 'sim'


def test_p31_aviso_interno_de_pergunta_nao_enviada_e_sem_resposta():
    falhou = visita(1, ALERTA_1H='S', ALERTA_2H='I', MINUTOS_CONTADOS=130)
    aviso = email(8, 'ALERTA_RAIO_V2_FALHA', 'Pergunta não enviada - 2 h (Descarga) - Veículo ABC-1D23',
                  datetime(2026, 10, 5, 11, 2), para='interno@transportadora.exemplo')
    estranho = email(9, 'ALERTA_RAIO_V2_FALHA', 'Pergunta não enviada (Descarga) - Veículo ABC-1D23',
                     datetime(2026, 10, 5, 11, 3), para='interno@transportadora.exemplo')
    r = montar([falhou], [aviso, estranho])
    v = r['visitas'][0]
    assert v['emails'] == {'falha_2h': {'id': 8, 'datinc': '2026-10-05T11:02:00', 'status': 'E'}}
    assert v['alertas']['1h'] == 'S' and v['alertas']['2h'] == 'I'
    assert any('Pergunta de 2 h não chegou ao motorista' in p['texto'] for p in v['problemas'])
    assert not any('1 h' in p['texto'] for p in v['problemas'])


def test_previsao_cobranca_simples_e_pausas():
    seg = datetime(2026, 11, 23, 12, 22)  # segunda
    assert auditoria.previsao_cobranca(seg, 129) == datetime(2026, 11, 23, 13, 13)
    assert auditoria.previsao_cobranca(seg, 180) is None and auditoria.previsao_cobranca(seg, 400) is None
    # chegada às 06h: conta a partir das 08h
    cedo = datetime(2026, 11, 24, 6, 30)
    assert auditoria.previsao_cobranca(cedo, 0, datetime(2026, 11, 24, 8, 0)) == datetime(2026, 11, 24, 11, 0)
    # sábado 22h com 2 h contadas: 2 h até domingo 00h não basta? basta (1 h falta) -> 23h
    sab = datetime(2026, 11, 28, 22, 0)
    assert auditoria.previsao_cobranca(sab, 120) == datetime(2026, 11, 28, 23, 0)
    # sábado 23h30 com 2 h: 30 min até domingo, a outra meia hora só segunda 08h -> 08:30
    assert auditoria.previsao_cobranca(datetime(2026, 11, 28, 23, 30), 120) == datetime(2026, 11, 30, 8, 30)
    # no meio da pausa (domingo): começa segunda 08h
    assert auditoria.previsao_cobranca(datetime(2026, 11, 29, 15, 0), 170) == datetime(2026, 11, 30, 8, 10)


def test_visita_aberta_traz_cobra_as():
    dia = auditoria.montar_dia(AGORA, datetime(2026, 10, 5), datetime(2026, 10, 6), [visita(1)], [], False, [])
    v = dia['visitas'][0]
    assert v['minutos_contados'] == 90 and v['cobra_as'] == '2026-10-05T15:30:00'
    fechada = visita(2, DATA_SAIDA=datetime(2026, 10, 5, 11, 0), ALERTA_SAIDA='N', CERCA_ABERTA=0)
    dia = auditoria.montar_dia(AGORA, datetime(2026, 10, 5), datetime(2026, 10, 6), [fechada], [], False, [])
    assert dia['visitas'][0]['cobra_as'] is None


# --- P33: chegou num dia anterior ao da entrega/coleta programada ---
def test_explicacao_quando_a_v2_adia_pela_programada():
    pernoite = visita(1, DATA_CHEGADA=datetime(2026, 10, 4, 19, 38), INICIO_CONTAGEM=datetime(2026, 10, 5, 8, 0),
                      DATA_PROGRAMADA=datetime(2026, 10, 5, 9, 0), PELA_PROGRAMADA=True, MINUTOS_CONTADOS=360)
    coleta = visita(2, TIPO_OPERACAO='CARGA', DATA_CHEGADA=datetime(2026, 10, 4, 22, 0),
                    INICIO_CONTAGEM=datetime(2026, 10, 5, 8, 0), DATA_PROGRAMADA=datetime(2026, 10, 5, 7, 0),
                    PELA_PROGRAMADA=1, MINUTOS_CONTADOS=360)
    # programada no mesmo dia: a V2 não adia (regra de hoje), mas a data aparece no detalhe
    mesmo_dia = visita(3, DATA_PROGRAMADA=datetime(2026, 10, 5, 10, 0), PELA_PROGRAMADA=False)
    v = {x['id']: x for x in montar([pernoite, coleta, mesmo_dia, visita(4)])['visitas']}
    assert v[1]['pela_programada'] is True
    assert v[1]['contagem_explicacao'] == 'chegou antes da entrega programada (05/10 09:00): conta de 05/10 08:00'
    assert v[1]['programada'] == {'tipo': 'entrega', 'data': '2026-10-05T09:00:00'}
    assert v[1]['inicio_contagem'] == '2026-10-05T08:00:00'  # a linha do dia e a projeção partem daqui
    assert v[2]['contagem_explicacao'].startswith('chegou antes da coleta programada (05/10 07:00)')
    assert v[2]['programada']['tipo'] == 'coleta'
    assert v[3]['pela_programada'] is False and v[3]['contagem_explicacao'] is None
    assert v[3]['programada'] == {'tipo': 'entrega', 'data': '2026-10-05T10:00:00'}
    # banco sem a P33 (ou linha sem as colunas): nada muda na tela
    assert v[4]['programada'] is None and v[4]['pela_programada'] is False and v[4]['contagem_explicacao'] is None


def test_previsao_espera_as_8h_do_dia_programado():
    # aberta, chegou ontem à noite; agora (14:00) ainda é o dia anterior ao da entrega: cobra às 11:00 do dia seguinte
    v = visita(1, DATA_CHEGADA=datetime(2026, 10, 5, 12, 0), INICIO_CONTAGEM=datetime(2026, 10, 6, 8, 0),
               DATA_PROGRAMADA=datetime(2026, 10, 6, 9, 0), PELA_PROGRAMADA=1, MINUTOS_CONTADOS=0)
    x = montar([v])['visitas'][0]
    assert x['cobra_as'] == '2026-10-06T11:00:00' and x['minutos_contados'] == 0
    assert 'conta de 06/10 08:00' in x['contagem_explicacao']
