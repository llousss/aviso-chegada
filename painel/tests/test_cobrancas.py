import io
import json
from contextlib import closing
from datetime import datetime

import pytest
from openpyxl import load_workbook

import banco
import cobrancas
import contagem
import envio

CHEGADA = datetime(2026, 11, 20, 8, 0)
SAIDA = datetime(2026, 11, 20, 14, 30)


def saida_v2(id_=1, **kw):
    v = {'ID': id_, 'MANIFESTO': '1-3-120000', 'COD_VEICULO': 'ABC-1D23', 'TIPO_OPERACAO': 'DESCARGA', 'COD_PAGADOR': None,
         'NOME_PAGADOR': None, 'COD_CLIENTE': 555, 'NOME_CLIENTE': 'CLIENTE DESTINO LTDA', 'DATA_CHEGADA': CHEGADA,
         'DATA_SAIDA': SAIDA, 'DOCUMENTOS': 'CT-e: 100003, 100004', 'NOTAS_FISCAIS': '111, 222', 'NUM_OT': '8000001',
         'MINUTOS_CONTADOS': 390, 'ORIGEM_SAIDA': 'DOC', 'INICIO_CONTAGEM': CHEGADA}
    v.update(kw)
    return v


def cte(numero, codpag=900, frepes=1000.0, **kw):
    d = {'NUM_CTE': numero, 'COD_FILIAL': 1, 'SERIE_CTE': '3', 'PLACA': 'ABC1D23', 'COD_REMETENTE': 10, 'LOCAL_COLETA': None, 'MUNICIPIO_COLETA': 1,
         'DATA_CADASTRO': datetime(2026, 11, 19, 15, 0), 'COD_DESTINATARIO': 555, 'FRETE_PESO': frepes, 'FRETE_TOTAL': 2000.0, 'COD_PAGADOR': codpag,
         'PAG_NOME': 'ALFA SA', 'REM_NOME': 'ALFA UNIDADE 1', 'CIDADE_COLETA': 'CIDADE A', 'UF_COLETA': 'SP',
         'LOCAL_COLETA_NOME': None, 'DES_NOME': 'CLIENTE DESTINO LTDA', 'DES_CIDADE': 'CIDADE B', 'DES_UF': 'SP'}
    d.update(kw)
    return d


class ErpFalso:
    def __init__(self, saidas=(), docs=None):
        self.saidas = list(saidas)
        self.docs = docs if docs is not None else {
            ('CTE', 100003): (cte(100003), [{'NOTA_FISCAL': '111', 'NUM_OT': '8000001', 'DESCRICAO_PRODUTO': 'PRODUTO X', 'PALLET': 0}]),
            ('CTE', 100004): (cte(100004, frepes=500.0), [{'NOTA_FISCAL': '222', 'NUM_OT': '8000001', 'DESCRICAO_PRODUTO': 'PRODUTO X', 'PALLET': 0}]),
        }
        self.pedidos = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def saidas_cobradas(self, desde):
        self.pedidos.append(desde)
        return self.saidas

    def documento_estadia(self, tipo, numero):
        return self.docs.get((tipo, numero), (None, []))


@pytest.fixture(autouse=True)
def dados(tmp_path, monkeypatch):
    monkeypatch.setenv('COBRANCA_DADOS', str(tmp_path / 'dados'))
    for chave in ('COBRANCA_DESDE', 'COBRANCA_ENVIO_REAL', 'COBRANCA_EMAIL_TESTE', 'COBRANCA_EMAIL_COPIA', 'SMTP_HOST',
                  'SMTP_USUARIO', 'SMTP_SENHA', 'SMTP_REMETENTE', 'SMTP_PORTA', 'SMTP_SEGURANCA'):
        monkeypatch.delenv(chave, raising=False)
    return tmp_path


def _pagador(codpag, dados, usuario='ana'):
    """Cliente com um código só (como o cadastro antigo por pagador)."""
    cad = cobrancas.pagadores().get(codpag)
    base = {'modo': 'unica', **dados, 'codigos': [{'codpag': codpag}]}
    base['nome'] = base.get('nome') or f'Pagador {codpag}'
    return cobrancas.salvar_cliente(cad['cliente_id'] if cad else None, base, usuario)


def _uma(saida=None, taxa=95.0, layout='PADRAO', docs=None):
    erp = ErpFalso([saida or saida_v2()], docs)
    assert cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0)) == 1
    if taxa:
        _pagador(900, {'nome': 'ALFA SA', 'taxa_hora': str(taxa), 'layout': layout,
                                       'emails': 'faturamento@cliente.exemplo'}, 'ana')
    return cobrancas.listar('todas')['cobrancas'][0]['id']


# --- banco ---
def test_consultas_novas_sao_select_com_nolock():
    for sql in (banco._SQL_SAIDAS_COBRADAS, banco._SQL_ESTADIA_CTE, banco._SQL_ESTADIA_OST, banco._SQL_ESTADIA_NFC,
                banco._SQL_ESTADIA_IOS):
        assert sql in banco.CONSULTAS
        assert 'WITH (NOLOCK)' in sql and '?' in sql
    assert "ALERTA_SAIDA = 'E'" in banco._SQL_SAIDAS_COBRADAS


# --- documentos e captura ---
def test_numeros_documentos():
    assert cobrancas.numeros_documentos('CT-e: 100001, 100002 - OST: 20001') == [
        ('CTE', 100001), ('CTE', 100002), ('OST', 20001)]
    assert cobrancas.numeros_documentos(None) == []


def test_captura_uma_vez_e_junta_os_documentos():
    erp = ErpFalso([saida_v2()])
    assert cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0)) == 1
    assert cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 10)) == 0
    c = cobrancas._obter(cobrancas.listar('todas')['cobrancas'][0]['id'])
    assert c['status'] == 'pendente' and c['codpag'] == 900 and c['pagador'] == 'ALFA SA'
    e = json.loads(c['erp'])
    assert e['doc_type'] == 'CTE' and e['base']['NUM_CTE'] == '100003, 100004'
    assert e['base']['FRETE_PESO'] == 1500.0 and e['item']['NOTA_FISCAL'] == '111, 222' and e['item']['NUM_OT'] == '8000001'


def test_captura_respeita_cobranca_desde(monkeypatch):
    monkeypatch.setenv('COBRANCA_DESDE', '2026-11-20')
    erp = ErpFalso([])
    cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0))
    assert erp.pedidos[-1] == datetime(2026, 11, 20)


def test_sem_documento_fica_pendente():
    id_ = _uma(saida_v2(DOCUMENTOS=None))
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['linhas'] is None and any('CT-e nem OST' in p for p in calc['pendencias'])


# --- cálculo (regra do Estadia) ---
def test_descarga_calcula_como_o_estadia():
    id_ = _uma()
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['pendencias'] == []
    # 08:00-14:30 = 6,5 h, carência 3 h → 3,5 h × 95,00; carga automática (emissão − 1 h, 14h-15h) não cobra
    assert calc['totais']['descarga'] == round(3.5 * 95.0, 2)
    assert calc['totais']['carga'] == 0
    assert calc['totais']['total_icms'] == round(round(3.5 * 95.0, 2) / 0.88, 2)
    assert calc['linhas'][0]['Registro_Carga'] == '19/11/2026 14:00'


def test_sem_taxa_fica_pendente():
    id_ = _uma(taxa=None)
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert any('sem cadastro' in p for p in calc['pendencias'])


def test_carga_so_preenche_o_carregamento():
    id_ = _uma(saida_v2(TIPO_OPERACAO='CARGA'))
    calc = cobrancas.calcular(cobrancas._obter(id_))
    l = calc['linhas'][0]
    assert l['Registro_Carga'] == '20/11/2026 08:00' and l['Dt_Registro_Descarga'] == ''
    assert calc['totais']['carga'] == round(3.5 * 95.0, 2) and calc['totais']['descarga'] == 0


def test_pernoite_pelo_frete_peso_da_visita():
    id_ = _uma(saida_v2(DATA_CHEGADA=datetime(2026, 11, 20, 18, 0), DATA_SAIDA=datetime(2026, 11, 21, 9, 0)))
    calc = cobrancas.calcular(cobrancas._obter(id_))
    # 18h-22h: 1 h excedente; 22h-06h: pernoite = 1500 × 40% × 0,88; 06h-09h: 3 h (carência já usada)
    assert calc['totais']['pernoites'] == 1
    assert calc['totais']['descarga'] == round(95.0 + 1500 * 0.4 * 0.88 + 3 * 95.0, 2)
    assert calc['totais']['horas_descarga'] == 4.0


def test_ost_pede_aliquota():
    docs = {('OST', 20001): ({**cte(None), 'CODIGO': 20001, 'SERIE_OS': 'A1'}, [])}
    id_ = _uma(saida_v2(DOCUMENTOS='OST: 20001'), docs=docs)
    cob = cobrancas._obter(id_)
    assert any('alíquota' in p for p in cobrancas.calcular(cob)['pendencias'])
    cobrancas.salvar_ajustes(id_, {'aliquota': '2'}, 'ana')
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['pendencias'] == [] and calc['totais']['total_icms'] == round(calc['totais']['total'] / 0.98, 2)


def test_ajuste_de_horario_e_taxa():
    id_ = _uma()
    cobrancas.salvar_ajustes(id_, {'saida': '2026-11-20T12:00', 'chegada': '2026-11-20T08:00', 'taxa_hora': '120,00'}, 'ana')
    aj = json.loads(cobrancas._obter(id_)['ajustes'])
    assert aj == {'saida': '2026-11-20 12:00:00', 'taxa_hora': 120.0}  # chegada igual à da V2 não vira ajuste
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['totais']['descarga'] == 120.0 and calc['taxa_origem'] == 'ajustada nesta cobrança'
    cobrancas.salvar_ajustes(id_, {'saida': '2026-11-20T07:00'}, 'ana')  # saída antes da chegada
    assert any('depois do início' in p for p in cobrancas.calcular(cobrancas._obter(id_))['pendencias'])
    with pytest.raises(cobrancas.Recusado):
        cobrancas.validar(id_, 'ana')


# --- validação e planilha ---
def test_validar_congela_a_planilha_no_modelo_do_estadia(dados):
    id_ = _uma()
    cobrancas.validar(id_, 'ana')
    c = cobrancas._obter(id_)
    assert c['status'] == 'validada' and c['total'] == round(round(3.5 * 95.0, 2) / 0.88, 2)
    assert c['planilha'] == 'Estadias CLIENTE DESTINO LTDA - CTE - 8000001.xlsx'
    nome, conteudo, rascunho = cobrancas.arquivo_planilha(id_)
    assert not rascunho and (dados / 'dados' / 'planilhas' / f'{id_}.xlsx').exists()
    ws = load_workbook(io.BytesIO(conteudo)).active
    assert ws['B3'].value == '111, 222' and ws['E3'].value == 'ABC1D23'
    assert ws['R3'].value == '20/11/2026' and ws['S3'].value == '08:00' and ws['U3'].value == '14:30'
    assert ws['AB3'].value == '111, 222 / 100003, 100004'
    with pytest.raises(cobrancas.Recusado):
        cobrancas.salvar_ajustes(id_, {'taxa_hora': '1'}, 'ana')
    cobrancas.desfazer_validacao(id_, 'ana')
    assert cobrancas._obter(id_)['status'] == 'pendente'
    assert not (dados / 'dados' / 'planilhas' / f'{id_}.xlsx').exists()


def test_layout_detalhado():
    id_ = _uma(taxa=130.0, layout='DETALHADO')
    nome, conteudo, rascunho = cobrancas.arquivo_planilha(id_)
    assert rascunho and nome.startswith('Estadias DETALHADO - CLIENTE DESTINO LTDA NF 111, 222')
    ws = load_workbook(io.BytesIO(conteudo)).active
    assert ws['A4'].value == 'TRANSPORTADORA EXEMPLO LTDA' and ws['L4'].value == 130.0
    assert ws['M4'].value is None  # layout detalhado: sem carregamento informado, a carga fica vazia


def test_validar_com_pendencia_e_recusado():
    id_ = _uma(taxa=None)
    with pytest.raises(cobrancas.Recusado):
        cobrancas.validar(id_, 'ana')


def test_descartar_pede_motivo_e_restaura():
    id_ = _uma()
    with pytest.raises(cobrancas.Recusado):
        cobrancas.descartar(id_, ' ', 'ana')
    cobrancas.descartar(id_, 'Já cobrada pelo Estadia', 'ana')
    assert cobrancas._obter(id_)['status'] == 'descartada'
    cobrancas.restaurar(id_, 'ana')
    assert cobrancas._obter(id_)['status'] == 'pendente'
    acoes = [h['acao'] for h in cobrancas.detalhe(id_)['historico']]
    assert acoes == ['restaurada', 'descartada', 'capturada']


def test_pagador_valida_email_e_taxa():
    with pytest.raises(cobrancas.Recusado):
        _pagador(1, {'taxa_hora': '80', 'emails': 'nao-e-email'}, 'ana')
    with pytest.raises(cobrancas.Recusado):
        _pagador(1, {'taxa_hora': ''}, 'ana')
    _pagador(1, {'taxa_hora': '95,00', 'emails': 'a@x.com; b@y.exemplo, a@x.com'}, 'ana')
    assert cobrancas.pagadores()[1]['emails'] == 'a@x.com; b@y.exemplo'


# --- envio ---
class SmtpFalso:
    enviados = []

    def __init__(self, host, porta, timeout=None, context=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        pass

    def login(self, usuario, senha):
        pass

    def send_message(self, msg):
        SmtpFalso.enviados.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    SmtpFalso.enviados = []
    monkeypatch.setattr(envio.smtplib, 'SMTP', SmtpFalso)
    monkeypatch.setenv('SMTP_HOST', 'smtp.teste')
    monkeypatch.setenv('SMTP_REMETENTE', 'faturamento@transportadora.exemplo')
    return SmtpFalso


def test_modo_validacao_manda_so_para_o_teste(smtp, monkeypatch):
    monkeypatch.setenv('COBRANCA_EMAIL_TESTE', 'teste@transportadora.exemplo')
    id_ = _uma()
    cobrancas.validar(id_, 'ana')
    para, real = envio.enviar(id_, 'ana')
    assert para == ['teste@transportadora.exemplo'] and real is False
    msg = smtp.enviados[0]
    assert msg['To'] == 'teste@transportadora.exemplo' and msg['Subject'].startswith('[VALIDAÇÃO]')
    assert 'faturamento@cliente.exemplo' in msg.get_body(('plain',)).get_content()
    anexo = next(msg.iter_attachments())
    assert anexo.get_filename().endswith('.xlsx')
    assert cobrancas._obter(id_)['status'] == 'validada'  # teste não conta como enviada


def test_envio_sem_configuracao_e_recusado(smtp):
    id_ = _uma()
    cobrancas.validar(id_, 'ana')
    with pytest.raises(envio.ErroEnvio):
        envio.enviar(id_, 'ana')  # modo validação sem COBRANCA_EMAIL_TESTE
    assert smtp.enviados == []


def test_envio_real_marca_enviada(smtp, monkeypatch):
    monkeypatch.setenv('COBRANCA_ENVIO_REAL', 'sim')
    monkeypatch.setenv('COBRANCA_EMAIL_COPIA', 'interno@transportadora.exemplo')
    id_ = _uma()
    with pytest.raises(cobrancas.Recusado):
        envio.enviar(id_, 'ana')  # ainda não validada
    cobrancas.validar(id_, 'ana')
    para, real = envio.enviar(id_, 'ana')
    assert real and para == ['faturamento@cliente.exemplo', 'interno@transportadora.exemplo']
    c = cobrancas._obter(id_)
    assert c['status'] == 'enviada' and c['enviada_por'] == 'ana'


# --- rotas ---
def test_rotas(logado, monkeypatch):
    erp = ErpFalso([saida_v2()])
    monkeypatch.setattr(banco, 'Conexao', lambda: erp)
    assert logado.get('/cobrancas').status_code == 200
    assert logado.post('/api/cobrancas/capturar', json={}).status_code == 403  # sem CSRF
    r = logado.post('/api/cobrancas/capturar', json={}, headers={'X-CSRF-Token': 'tok'})
    assert r.get_json() == {'novas': 1}
    lista = logado.get('/api/cobrancas?status=pendente').get_json()
    id_ = lista['cobrancas'][0]['id']
    assert lista['contagem']['pendente'] == 1 and lista['envio']['real'] is False
    assert logado.get(f'/cobrancas/{id_}/planilha').status_code == 409  # sem taxa
    r = logado.post('/api/clientes', json={'nome': 'ALFA', 'codigos': [{'codpag': 900}], 'modo': 'unica',
                                           'taxa_hora': '95,00', 'layout': 'PADRAO', 'emails': []},
                    headers={'X-CSRF-Token': 'tok'})
    assert r.status_code == 200
    det = logado.get(f'/api/cobrancas/{id_}').get_json()
    assert det['calculo']['pendencias'] == [] and det['calculo']['linhas']
    r = logado.get(f'/cobrancas/{id_}/planilha')
    assert r.status_code == 200 and 'RASCUNHO' in r.headers['Content-Disposition']
    r = logado.post(f'/api/cobrancas/{id_}/validar', json={}, headers={'X-CSRF-Token': 'tok'})
    assert r.status_code == 200
    r = logado.post(f'/api/cobrancas/{id_}/validar', json={}, headers={'X-CSRF-Token': 'tok'})
    assert r.status_code == 409
    assert logado.post(f'/api/cobrancas/{id_}/apagar', json={}, headers={'X-CSRF-Token': 'tok'}).status_code == 404
    cli = logado.get('/api/clientes').get_json()['clientes'][0]
    assert cli['nome'] == 'ALFA' and cli['codigos'][0]['codpag'] == 900


def test_rotas_pedem_login(cliente):
    assert cliente.get('/api/cobrancas').status_code == 401
    assert cliente.get('/cobrancas').status_code == 302


def test_aviso_de_pernoite_curto_no_inicio():
    # antes das 05:00 a V2 conta desde a chegada: pela regra do Estadia, 04:30-06:00 é um pernoite inteiro
    chegada = datetime(2026, 11, 19, 4, 30)
    id_ = _uma(saida_v2(TIPO_OPERACAO='CARGA', DATA_CHEGADA=chegada, DATA_SAIDA=datetime(2026, 11, 19, 12, 46),
                        INICIO_CONTAGEM=chegada))
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['totais']['pernoites'] == 1 and any('04:30' in a for a in calc['avisos'])
    cobrancas.salvar_ajustes(id_, {'ignorar_pernoite_carga': True}, 'ana')
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['totais']['pernoites'] == 0 and not any('04:30' in a for a in calc['avisos'])
    assert calc['totais']['carga'] == round((8 + 16 / 60 - 3) * 95.0, 2)


def test_busca_e_milhar_e_varios_pagadores():
    docs = {('CTE', 100003): (cte(100003), []), ('CTE', 100004): (cte(100004, codpag=30002, PAG_NOME='EPSILON'), [])}
    id_ = _uma(docs=docs, taxa=None)
    c = cobrancas._obter(id_)
    assert c['codpag'] == 900
    assert any('pagadores diferentes' in a for a in cobrancas.calcular(c)['avisos'])
    assert [x['id'] for x in cobrancas.listar('todas', 'abc-1d')['cobrancas']] == [id_]
    assert cobrancas.listar('todas', '50%')['cobrancas'] == []
    _pagador(900, {'taxa_hora': '1.500,00'}, 'ana')
    assert cobrancas.pagadores()[900]['taxa_hora'] == 1500.0


def test_envio_em_andamento_recusa_o_segundo(monkeypatch):
    envio._enviando.add(7)
    try:
        with pytest.raises(cobrancas.Recusado):
            envio.enviar(7, 'ana')
    finally:
        envio._enviando.discard(7)


# --- início da contagem: regra da V2 (P25), fim de semana e pausa de domingo (24/11) ---
SAB = datetime(2026, 11, 21, 10, 0)    # sábado
SEG_8 = datetime(2026, 11, 23, 8, 0)


def test_inicio_regra_da_v2_e_fim_de_semana():
    qua = datetime(2026, 11, 18, 5, 45)
    assert contagem.inicio(qua, datetime(2026, 11, 18, 8, 0), [])[0] == datetime(2026, 11, 18, 8, 0)
    # sábado com a entrega programada para segunda: só de segunda 08:00
    ini, motivo, aviso = contagem.inicio(SAB, SAB, [datetime(2026, 11, 23, 18, 0)])
    assert ini == SEG_8 and 'fim de semana' in motivo and aviso is None
    # sábado com a entrega programada para o sábado (ou domingo): regra da V2 (desde a chegada)
    assert contagem.inicio(SAB, SAB, [datetime(2026, 11, 21, 7, 0)])[0] == SAB
    assert contagem.inicio(SAB, SAB, [datetime(2026, 11, 22, 7, 0)])[0] == SAB
    # sem programação: segunda 08:00, com aviso
    ini, _, aviso = contagem.inicio(SAB, SAB, [None])
    assert ini == SEG_8 and 'Sem entrega programada' in aviso
    # domingo: a V2 já manda para segunda 08:00
    dom = datetime(2026, 11, 22, 15, 0)
    assert contagem.inicio(dom, SEG_8, [datetime(2026, 11, 22, 7, 0)])[0] == SEG_8
    # exceção marcada na cobrança
    assert contagem.inicio(SAB, SAB, [None], desde_chegada=True)[0] == SAB


def test_pausas_de_domingo():
    assert contagem.pausas(SAB, datetime(2026, 11, 23, 12, 0)) == [(datetime(2026, 11, 22), SEG_8)]
    assert contagem.pausas(datetime(2026, 11, 18, 8, 0), datetime(2026, 11, 18, 12, 0)) == []
    assert contagem.pausas(datetime(2026, 11, 23, 9, 0), datetime(2026, 11, 23, 12, 0)) == []


def _docs_programados(entrega, coleta=None):
    return {('CTE', 100003): (cte(100003, ENTREGA_PROG=entrega, COLETA_PROG=coleta, PROGRAMACAO='1-700001'),
                              [{'NOTA_FISCAL': '111', 'NUM_OT': '8000001', 'DESCRICAO_PRODUTO': 'PRODUTO X', 'PALLET': 0}])}


def test_chegada_entre_5_e_8_conta_das_8():
    chegada = datetime(2026, 11, 19, 5, 45)
    id_ = _uma(saida_v2(DOCUMENTOS='CT-e: 100003', DATA_CHEGADA=chegada, DATA_SAIDA=datetime(2026, 11, 19, 12, 46),
                        INICIO_CONTAGEM=datetime(2026, 11, 19, 8, 0)), docs=_docs_programados(None))
    calc = cobrancas.calcular(cobrancas._obter(id_))
    # 08:00-12:46 = 4h46 → 1,767 h; sem o pernoite das 05:45
    assert calc['totais']['pernoites'] == 0
    assert calc['totais']['descarga'] == round((4 + 46 / 60 - 3) * 95.0, 2)
    assert calc['linhas'][0]['H_Registro_Descarga'] == '08:00'  # o Registro é o início da contagem
    assert calc['contagem']['descarga']['chegada'] == '2026-11-19 05:45:00'
    cobrancas.salvar_ajustes(id_, {'desde_chegada': True}, 'ana')
    assert cobrancas.calcular(cobrancas._obter(id_))['totais']['pernoites'] == 1


def test_fim_de_semana_sem_entrega_programada_e_pausa():
    saida = datetime(2026, 11, 23, 12, 0)
    # entrega programada para segunda: conta de segunda 08:00 a 12:00 = 4 h → 1 h
    id_ = _uma(saida_v2(DOCUMENTOS='CT-e: 100003', DATA_CHEGADA=SAB, DATA_SAIDA=saida, INICIO_CONTAGEM=SAB),
               docs=_docs_programados(datetime(2026, 11, 23, 18, 0)))
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['contagem']['descarga']['inicio'] == '2026-11-23 08:00:00'
    assert calc['totais']['descarga'] == round(1 * 95.0, 2) and calc['totais']['pernoites'] == 0


def test_fim_de_semana_com_entrega_programada_conta_e_pausa_o_domingo():
    saida = datetime(2026, 11, 23, 12, 0)
    id_ = _uma(saida_v2(DOCUMENTOS='CT-e: 100003', DATA_CHEGADA=SAB, DATA_SAIDA=saida, INICIO_CONTAGEM=SAB),
               docs=_docs_programados(datetime(2026, 11, 21, 9, 0)))
    calc = cobrancas.calcular(cobrancas._obter(id_))
    # sáb 10-22 (12 h − 3 = 9 h) + pernoite sáb 22-24 + domingo não conta + seg 08-12 (4 h)
    assert calc['contagem']['descarga']['inicio'] == '2026-11-21 10:00:00'
    assert calc['contagem']['descarga']['pausas'] == [['2026-11-22 00:00:00', '2026-11-23 08:00:00']]
    assert calc['totais']['pernoites'] == 1 and calc['totais']['horas_descarga'] == 13.0
    assert calc['totais']['descarga'] == round(13 * 95.0 + 1000 * 0.4 * 0.88, 2)  # um CT-e, frete peso 1000
    assert any('domingo' in a for a in calc['avisos'])


def test_ajuste_de_chegada_pergunta_o_inicio_a_v2():
    perguntas = []

    class Fn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def inicio_contagem(self, chegada, saida, programada=None):
            perguntas.append((chegada, saida))
            return chegada.replace(hour=8, minute=0)

    id_ = _uma()
    cobrancas.salvar_ajustes(id_, {'chegada': '2026-11-20T06:30'}, 'ana', Fn)
    assert perguntas == [(datetime(2026, 11, 20, 6, 30), SAIDA)]
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['contagem']['descarga']['inicio'] == '2026-11-20 08:00:00'
    assert calc['totais']['descarga'] == round(3.5 * 95.0, 2)


def test_captura_completa_inicio_das_antigas():
    erp = ErpFalso([saida_v2(INICIO_CONTAGEM=None)])
    cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0))
    id_ = cobrancas.listar('todas')['cobrancas'][0]['id']
    assert cobrancas._obter(id_)['inicio_contagem'] is None
    erp.saidas = [saida_v2()]
    cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 10))
    assert cobrancas._obter(id_)['inicio_contagem'] == CHEGADA.strftime('%Y-%m-%d %H:%M:%S')


def test_aviso_quando_validada_difere_do_calculo():
    id_ = _uma()
    cobrancas.validar(id_, 'ana')
    assert not any('validada tem total' in a for a in cobrancas.calcular(cobrancas._obter(id_))['avisos'])
    _pagador(900, {'taxa_hora': '150'}, 'ana')
    assert any('validada tem total' in a for a in cobrancas.calcular(cobrancas._obter(id_))['avisos'])


def test_ajuste_reaproveita_o_inicio_sem_consultar_de_novo():
    chamadas = []

    class Fn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def inicio_contagem(self, chegada, saida, programada=None):
            chamadas.append(chegada)
            return chegada.replace(hour=8, minute=0)

    id_ = _uma()
    cobrancas.salvar_ajustes(id_, {'chegada': '2026-11-20T06:30'}, 'ana', Fn)
    cobrancas.salvar_ajustes(id_, {'chegada': '2026-11-20T06:30', 'taxa_hora': '90'}, 'ana', Fn)
    assert len(chamadas) == 1
    assert json.loads(cobrancas._obter(id_)['ajustes'])['inicio_contagem'] == '2026-11-20 08:00:00'


def test_completar_usa_os_documentos_corrigidos():
    erp = ErpFalso([saida_v2(INICIO_CONTAGEM=None)])
    cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0))
    id_ = cobrancas.listar('todas')['cobrancas'][0]['id']
    cobrancas.recarregar_erp(erp, id_, 'ana', 'CT-e: 100004')
    with cobrancas.closing(cobrancas._conectar()) as conn, conn:  # simula erp gravado antes de 24/11
        e = json.loads(cobrancas._obter(id_)['erp'])
        e.pop('tem_programacao')
        conn.execute('UPDATE cobranca SET erp = ? WHERE id = ?', (json.dumps(e), id_))
    erp.saidas = [saida_v2()]
    cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 10))
    e = json.loads(cobrancas._obter(id_)['erp'])
    assert e['tem_programacao'] and [d['numero'] for d in e['documentos']] == [100004]


# --- clientes com vários códigos e taxa por tipo de veículo (24/11) ---
def _docs_veiculo(codfro, frota, placa2=None):
    return {('CTE', 100003): (cte(100003, codpag=30003, PAG_NOME='BETA SA', PLACA='GHI3J45', PLACA_REBOQUE=placa2,
                                  COD_FROTA=codfro, FROTA=frota),
                              [{'NOTA_FISCAL': '111', 'NUM_OT': '1', 'DESCRICAO_PRODUTO': 'X', 'PALLET': 0}])}


def _beta():
    return cobrancas.salvar_cliente(None, {'nome': 'BETA', 'modo': 'veiculo', 'taxa_toco': '70', 'taxa_truck': '85',
                                           'taxa_carreta': '100', 'layout': 'PADRAO', 'emails': ['a@beta.exemplo'],
                                           'codigos': [{'codpag': 30003}, {'codpag': 30009}]}, 'ana')


def test_taxa_por_tipo_de_veiculo_pela_frota():
    _beta()
    casos = [(5, 'CAMINHAO TRUCK', None, 'truck', 85), (4, 'CAVALO MECANICO', 'JKL4M56', 'carreta', 100),
             (6, 'CAMINHAO TOCO', None, 'toco', 70), (5, 'CAMINHAO TRUCK', 'MNO5P67', 'truck', 85)]
    for i, (codfro, frota, placa2, tipo, taxa) in enumerate(casos):
        erp = ErpFalso([saida_v2(i, DOCUMENTOS='CT-e: 100003', COD_VEICULO=f'AAA-{i}')], _docs_veiculo(codfro, frota, placa2))
        cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0))
    vistos = 0
    for c in cobrancas.listar('todas')['cobrancas']:
        calc = cobrancas.calcular(cobrancas._obter(c['id']))
        i = int(c['placa'].split('-')[1])
        _, _, placa2, tipo, taxa = casos[i]
        assert calc['veiculo']['tipo'] == tipo and calc['taxa_hora'] == taxa, (i, calc['veiculo'])
        assert calc['linhas'][0]['Placa2'] == (placa2 or '')
        vistos += 1
    assert vistos == 4


def test_frota_sem_tipo_pede_escolha_e_ajuste_resolve():
    _beta()
    id_ = _uma(saida_v2(DOCUMENTOS='CT-e: 100003'), taxa=None, docs=_docs_veiculo(17, 'VUC'))
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert any('tipo não foi identificado' in p for p in calc['pendencias'])
    cobrancas.salvar_ajustes(id_, {'tipo_veiculo': 'toco'}, 'ana')
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['pendencias'] == [] and calc['taxa_hora'] == 70 and calc['veiculo']['origem'] == 'ajustado na cobrança'
    # ligar a frota pela tela também resolve
    cobrancas.salvar_ajustes(id_, {}, 'ana')
    cobrancas.salvar_frotas([{'codfro': 17, 'descri': 'VUC', 'tipo': 'truck'}], 'ana')
    assert cobrancas.calcular(cobrancas._obter(id_))['taxa_hora'] == 85


def test_cliente_codigo_em_um_so_cliente():
    _beta()
    with pytest.raises(cobrancas.Recusado):
        cobrancas.salvar_cliente(None, {'nome': 'Outro', 'taxa_hora': '10', 'codigos': [{'codpag': 30009}]}, 'ana')
    with pytest.raises(cobrancas.Recusado):
        cobrancas.salvar_cliente(None, {'nome': 'Sem código', 'taxa_hora': '10', 'codigos': []}, 'ana')
    with pytest.raises(cobrancas.Recusado):
        cobrancas.salvar_cliente(None, {'nome': 'X', 'modo': 'veiculo', 'codigos': [{'codpag': 1}]}, 'ana')
    cad = cobrancas.pagadores()
    assert cad[30003]['cliente_id'] == cad[30009]['cliente_id'] and cad[30009]['taxa_carreta'] == 100
    tela = cobrancas.clientes_tela()
    assert tela['clientes'][0]['emails'] == ['a@beta.exemplo'] and len(tela['clientes'][0]['codigos']) == 2


def test_migra_o_cadastro_antigo_por_pagador(dados):
    import sqlite3
    arq = dados / 'dados' / 'cobrancas.db'
    arq.parent.mkdir(parents=True)
    conn = sqlite3.connect(arq)
    conn.execute("CREATE TABLE pagador (codpag INTEGER PRIMARY KEY, nome TEXT, taxa_hora REAL NOT NULL, layout TEXT "
                 "NOT NULL DEFAULT 'PADRAO', emails TEXT NOT NULL DEFAULT '', atualizado_por TEXT, atualizado_em TEXT)")
    conn.execute("INSERT INTO pagador VALUES (30006, 'ALFA', 95.0, 'PADRAO', 'f@r.com', 'ana', '2026-11-24 10:00:00')")
    conn.commit()
    conn.close()
    cad = cobrancas.pagadores()[30006]
    assert cad['nome'] == 'ALFA' and cad['taxa_hora'] == 95.0 and cad['modo'] == 'unica'
    assert cobrancas.frotas()[4]['tipo'] == 'carreta'


def test_rotas_clientes_e_frotas(logado, monkeypatch):
    class Erp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def buscar_clientes(self, texto):
            return [{'COD_PARCEIRO': 30004, 'RAZAO_SOCIAL': 'GAMA ', 'CIDADE': 'CIDADE B', 'ESTADO': 'SP', 'CTES_90D': 44}]

        def frotas(self):
            return [{'COD_FROTA': 5, 'DESCRICAO': 'CAMINHAO TRUCK'}, {'COD_FROTA': 17, 'DESCRICAO': 'VUC'}, {'COD_FROTA': 2, 'DESCRICAO': ''}]

    monkeypatch.setattr(banco, 'Conexao', Erp)
    assert logado.get('/cobrancas/clientes').status_code == 200
    r = logado.get('/api/erp/clientes?q=gama').get_json()
    assert r['clientes'] == [{'codpag': 30004, 'nome': 'GAMA', 'cidade': 'CIDADE B / SP', 'ctes_90d': 44}]
    assert logado.get('/api/erp/clientes?q=c').get_json() == {'clientes': []}
    f = logado.get('/api/frotas').get_json()['frotas']
    assert 'CAMINHAO TRUCK' in [x['descri'] for x in f] and all(x['codfro'] != 2 for x in f)
    h = {'X-CSRF-Token': 'tok'}
    r = logado.post('/api/clientes', json={'nome': 'GAMA', 'codigos': [{'codpag': 30004}], 'taxa_hora': '130,00',
                                           'layout': 'DETALHADO', 'emails': ['x@gama.exemplo']}, headers=h)
    id_ = r.get_json()['id']
    assert logado.post(f'/api/clientes/{id_}', json={'nome': ''}, headers=h).status_code == 409
    assert logado.post('/api/frotas', json={'frotas': [{'codfro': 17, 'tipo': 'toco'}]}, headers=h).status_code == 200
    assert logado.post(f'/api/clientes/{id_}/remover', json={}, headers=h).status_code == 200
    assert logado.get('/api/clientes').get_json()['clientes'] == []


def test_migracao_nao_volta_depois_de_excluir(dados):
    import sqlite3
    arq = dados / 'dados' / 'cobrancas.db'
    arq.parent.mkdir(parents=True)
    conn = sqlite3.connect(arq)
    conn.execute("CREATE TABLE pagador (codpag INTEGER PRIMARY KEY, nome TEXT, taxa_hora REAL NOT NULL, layout TEXT "
                 "NOT NULL DEFAULT 'PADRAO', emails TEXT NOT NULL DEFAULT '', atualizado_por TEXT, atualizado_em TEXT)")
    conn.execute("INSERT INTO pagador VALUES (30006, 'ALFA', 95.0, 'PADRAO', '', 'ana', '2026-11-24 10:00:00')")
    conn.commit()
    conn.close()
    cad = cobrancas.pagadores()[30006]
    cobrancas.remover_cliente(cad['cliente_id'], 'ana')
    assert cobrancas.pagadores() == {}


def test_validada_sem_taxa_hoje_vira_aviso():
    id_ = _uma()
    cobrancas.validar(id_, 'ana')
    cobrancas.remover_cliente(cobrancas.pagadores()[900]['cliente_id'], 'ana')
    calc = cobrancas.calcular(cobrancas._obter(id_))
    assert calc['pendencias'] == [] and any('Hoje não daria' in a for a in calc['avisos'])


# --- visão geral da fila (bloqueios, totais, lote, menu) ---
def test_chave_empresa_junta_filiais():
    assert cobrancas.chave_empresa('BETA S.A.') == cobrancas.chave_empresa('BETA SA') == 'BETA'
    assert cobrancas.chave_empresa('Químicos e Soluções Ltda.') == 'QUIMICOS E SOLUCOES'
    assert cobrancas.chave_empresa('SA') == 'SA'  # nome que é só sufixo não some
    assert cobrancas.chave_empresa(None) == ''


def test_bloqueios_agrupam_por_empresa_e_somem_com_o_cadastro():
    erp = ErpFalso([saida_v2(1), saida_v2(2, COD_VEICULO='XYZ-9K88', DOCUMENTOS='CT-e: 100004')])
    assert cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0)) == 2
    b = cobrancas.bloqueios()
    assert b['total'] == 2 and len(b['grupos']) == 1
    g = b['grupos'][0]
    assert g['tipo'] == 'sem_cadastro' and g['codigos'] == [900] and g['n'] == 2 and len(set(g['ids'])) == 2
    menu = cobrancas.contadores_menu()
    assert menu == {'pendentes': 2, 'validadas': 0, 'bloqueadas': 2, 'empresas_sem_cadastro': 1}
    _pagador(900, {'nome': 'ALFA SA', 'taxa_hora': '95.0', 'layout': 'PADRAO'})
    assert cobrancas.bloqueios() == {'total': 0, 'grupos': []}


def test_totais_por_status_e_lista_com_valor():
    id_ = _uma()
    lista = cobrancas.listar('pendente')
    item = lista['cobrancas'][0]
    assert item['cliente_cadastro'] == 'ALFA SA' and item['horas_excedentes'] == 3.5 and item['pendencia'] is None
    t = lista['totais']
    assert t['pendente'] == {'n': 1, 'valor': item['total_icms'], 'sem_valor': 0}
    cobrancas.validar(id_, 'ana')
    t = cobrancas.totais_por_status()
    assert t['pendente']['n'] == 0 and t['validada']['n'] == 1 and t['validada']['valor'] == cobrancas._obter(id_)['total']


def test_validar_lote_valida_as_prontas_e_explica_as_outras():
    id_ = _uma()
    r = cobrancas.validar_lote([id_, id_, 999], 'ana')
    assert r['validadas'] == [id_]
    assert [x['id'] for x in r['recusadas']] == [id_, 999]  # a segunda vez já está validada; 999 não existe


def test_rotas_menu_e_lote(logado):
    id_ = _uma()
    menu = logado.get('/api/menu').get_json()
    assert menu['pendentes'] == 1 and menu['bloqueadas'] == 0 and menu['envio']['real'] is False
    h = {'X-CSRF-Token': 'tok'}
    assert logado.post('/api/cobrancas/validar-lote', json={'ids': []}, headers=h).status_code == 400
    assert logado.post('/api/cobrancas/validar-lote', json={'ids': ['1']}, headers=h).status_code == 400
    assert logado.post('/api/cobrancas/validar-lote', json={'ids': [id_]}).status_code == 403  # sem CSRF
    r = logado.post('/api/cobrancas/validar-lote', json={'ids': [id_]}, headers=h)
    assert r.get_json() == {'validadas': [id_], 'recusadas': []}
    for pagina in ('/cobrancas', '/cobrancas/clientes'):
        html = logado.get(pagina).get_data(as_text=True)
        assert 'class="menu-link"' in html and 'casca.js' in html and 'aria-current="page"' in html


def test_simular_cliente_sem_salvar(logado):
    erp = ErpFalso([saida_v2()])
    assert cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0)) == 1
    base = {'nome': 'ALFA', 'codigos': [{'codpag': 900}], 'modo': 'unica', 'layout': 'PADRAO'}
    r = cobrancas.simular_cliente(dict(base, taxa_hora='95,00'))
    assert r['n'] == 1 and r['prontas'] == 1 and r['valor'] == round(round(3.5 * 95.0, 2) / 0.88, 2)
    assert cobrancas.simular_cliente(dict(base, taxa_hora=''))['erro'] == 'Informe a taxa por hora.'
    assert cobrancas.pagadores() == {}  # nada foi salvo
    h = {'X-CSRF-Token': 'tok'}
    assert logado.post('/api/clientes/simular', json=dict(base, taxa_hora='95,00'), headers=h).get_json()['prontas'] == 1
    _pagador(900, {'nome': 'ALFA SA', 'taxa_hora': '95.0', 'layout': 'PADRAO'})
    cli = cobrancas.clientes_tela()['clientes'][0]
    assert cli['pendentes'] == 1 and cli['validadas'] == 0 and cli['valor_mes'] == 0


def test_cobranca_por_visita_da_v2():
    assert cobrancas.por_visita(1) is None
    id_ = _uma(saida_v2(id_=77))
    assert cobrancas.por_visita(77) == {'id': id_, 'status': 'pendente', 'status_texto': cobrancas.STATUS['pendente']}
    assert cobrancas.por_visita(78) is None


# --- P33 (25/11): chegou num dia anterior ao da entrega/coleta programada (o início vem pronto da V2) ---
TER_NOITE = datetime(2026, 11, 24, 19, 38)   # chega para dormir no cliente
QUA_8 = datetime(2026, 11, 25, 8, 0)
QUA_9 = datetime(2026, 11, 25, 9, 0)


def test_contagem_reconhece_o_adiamento_da_programada():
    ini, motivo, aviso = contagem.inicio(TER_NOITE, QUA_8, [QUA_9])
    assert ini == QUA_8 and motivo == 'chegou antes da entrega programada: conta das 08:00 de 25/11' and aviso is None
    # a programada que a V2 gravou vale mais que a do ERP (ex.: programação mudada depois)
    motivo = contagem.inicio(TER_NOITE, QUA_8, [datetime(2026, 11, 26, 9, 0)], nome_programacao='coleta',
                             programada=QUA_9)[1]
    assert motivo == 'chegou antes da coleta programada: conta das 08:00 de 25/11'
    # sem adiamento da V2 (antes do SQL da P33, ou programada no mesmo dia): regra de hoje
    assert contagem.inicio(TER_NOITE, TER_NOITE, [QUA_9]) == (TER_NOITE, 'desde a chegada', None)
    assert 'regra da V2' in contagem.inicio(datetime(2026, 11, 25, 5, 45), QUA_8, [QUA_9])[1]
    # a exceção da cobrança continua vencendo tudo
    assert contagem.inicio(TER_NOITE, QUA_8, [QUA_9], desde_chegada=True)[0] == TER_NOITE


def test_p33_e_fim_de_semana_nao_conflitam():
    seg_9, ter_8, ter_9 = datetime(2026, 11, 23, 9, 0), datetime(2026, 11, 24, 8, 0), datetime(2026, 11, 24, 9, 0)
    # sábado com a entrega na segunda: segunda 08:00 pelos dois caminhos, explicado pela programada
    ini, motivo, aviso = contagem.inicio(SAB, SEG_8, [seg_9])
    assert ini == SEG_8 and motivo.startswith('chegou antes da entrega programada') and aviso is None
    # antes da P33 (a V2 contava desde a chegada no sábado): a regra do fim de semana dá o mesmo ponto
    assert contagem.inicio(SAB, SAB, [seg_9])[0] == SEG_8
    # entrega na terça: vale a P33 (terça 08:00), depois de segunda 08:00
    ini, motivo, _ = contagem.inicio(SAB, ter_8, [ter_9])
    assert ini == ter_8 and 'conta das 08:00 de 24/11' in motivo


def test_cobranca_com_o_inicio_da_programada():
    saida = datetime(2026, 11, 25, 14, 0)
    id_ = _uma(saida_v2(DOCUMENTOS='CT-e: 100003', DATA_CHEGADA=TER_NOITE, DATA_SAIDA=saida, INICIO_CONTAGEM=QUA_8,
                        DATA_PROGRAMADA=QUA_9, PELA_PROGRAMADA=True), docs=_docs_programados(QUA_9))
    cob = cobrancas._obter(id_)
    assert cob['data_programada'] == '2026-11-25 09:00:00'
    calc = cobrancas.calcular(cob)
    c = calc['contagem']['descarga']
    assert c['inicio'] == '2026-11-25 08:00:00' and c['chegada'] == '2026-11-24 19:38:00'
    assert c['motivo'] == 'chegou antes da entrega programada: conta das 08:00 de 25/11'
    # 08:00-14:00 = 6 h − 3 h; sem o pernoite da noite em que dormiu no cliente
    assert calc['totais']['pernoites'] == 0 and calc['totais']['descarga'] == round(3 * 95.0, 2)
    cobrancas.salvar_ajustes(id_, {'desde_chegada': True}, 'ana')
    c = cobrancas.calcular(cobrancas._obter(id_))['contagem']['descarga']
    assert c['inicio'] == '2026-11-24 19:38:00' and 'exceção' in c['motivo']


def test_coleta_programada_no_motivo_da_carga():
    saida = datetime(2026, 11, 25, 12, 0)
    id_ = _uma(saida_v2(TIPO_OPERACAO='CARGA', DOCUMENTOS='CT-e: 100003', DATA_CHEGADA=TER_NOITE, DATA_SAIDA=saida,
                        INICIO_CONTAGEM=QUA_8, DATA_PROGRAMADA=QUA_9, PELA_PROGRAMADA=True),
               docs=_docs_programados(None, coleta=QUA_9))
    c = cobrancas.calcular(cobrancas._obter(id_))['contagem']['carga']
    assert c['inicio'] == '2026-11-25 08:00:00'
    assert c['motivo'] == 'chegou antes da coleta programada: conta das 08:00 de 25/11'


class _FnProgramada:
    """Função da V2 falsa: guarda o que foi perguntado e adia para as 08:00 do dia programado."""
    perguntas = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def inicio_contagem(self, chegada, saida, programada=None):
        self.perguntas.append((chegada, saida, programada))
        if programada and programada.date() > chegada.date():
            return datetime.combine(programada.date(), datetime.min.time()).replace(hour=8)
        return chegada


def test_chegada_a_mao_pergunta_com_a_programada():
    _FnProgramada.perguntas = []
    saida = datetime(2026, 11, 25, 14, 0)
    # sem a programada da V2 (capturada antes do SQL da P33): vai a mais cedo dos documentos no ERP
    id_ = _uma(saida_v2(DOCUMENTOS='CT-e: 100003', DATA_CHEGADA=datetime(2026, 11, 25, 7, 0), DATA_SAIDA=saida,
                        INICIO_CONTAGEM=QUA_8), docs=_docs_programados(QUA_9))
    cobrancas.salvar_ajustes(id_, {'chegada': '2026-11-24T19:38'}, 'ana', _FnProgramada)
    assert _FnProgramada.perguntas == [(TER_NOITE, saida, QUA_9)]
    c = cobrancas.calcular(cobrancas._obter(id_))['contagem']['descarga']
    assert c['inicio'] == '2026-11-25 08:00:00' and c['motivo'].startswith('chegou antes da entrega programada')


def test_chegada_a_mao_usa_a_programada_gravada_pela_v2():
    _FnProgramada.perguntas = []
    saida = datetime(2026, 11, 26, 14, 0)
    qui_9 = datetime(2026, 11, 26, 9, 0)
    id_ = _uma(saida_v2(DOCUMENTOS='CT-e: 100003', DATA_CHEGADA=datetime(2026, 11, 25, 19, 0), DATA_SAIDA=saida,
                        INICIO_CONTAGEM=datetime(2026, 11, 26, 8, 0), DATA_PROGRAMADA=qui_9, PELA_PROGRAMADA=True),
               docs=_docs_programados(datetime(2026, 11, 27, 9, 0)))
    cobrancas.salvar_ajustes(id_, {'chegada': '2026-11-25T20:00'}, 'ana', _FnProgramada)
    assert _FnProgramada.perguntas[0][2] == qui_9


def test_captura_completa_a_programada_das_antigas():
    erp = ErpFalso([saida_v2()])
    cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 0))
    id_ = cobrancas.listar('todas')['cobrancas'][0]['id']
    assert cobrancas._obter(id_)['data_programada'] is None
    erp.saidas = [saida_v2(DATA_PROGRAMADA=datetime(2026, 11, 20, 9, 0))]
    cobrancas.capturar(erp, agora=datetime(2026, 11, 21, 9, 10))
    cob = cobrancas._obter(id_)
    assert cob['data_programada'] == '2026-11-20 09:00:00' and cob['inicio_contagem'] == '2026-11-20 08:00:00'


def test_fim_de_semana_usa_a_programada_da_v2_sem_programacao_no_erp():
    ter_8, ter_9 = datetime(2026, 11, 24, 8, 0), datetime(2026, 11, 24, 9, 0)
    # documentos do ERP sem programação, mas a V2 gravou terça: conta de terça, sem o aviso de "segunda 08:00"
    ini, motivo, aviso = contagem.inicio(SAB, ter_8, [], programada=ter_9)
    assert ini == ter_8 and 'conta das 08:00 de 24/11' in motivo and aviso is None


def test_chegada_a_mao_pergunta_de_novo_quando_a_programada_muda():
    _FnProgramada.perguntas = []
    saida = datetime(2026, 11, 26, 14, 0)
    id_ = _uma(saida_v2(DOCUMENTOS='CT-e: 100003', DATA_CHEGADA=datetime(2026, 11, 25, 7, 0), DATA_SAIDA=saida,
                        INICIO_CONTAGEM=QUA_8), docs=_docs_programados(QUA_9))
    cobrancas.salvar_ajustes(id_, {'chegada': '2026-11-24T19:38'}, 'ana', _FnProgramada)
    # salvar de novo sem mudar nada não pergunta ao banco
    cobrancas.salvar_ajustes(id_, {'chegada': '2026-11-24T19:38', 'taxa_hora': '90'}, 'ana', _FnProgramada)
    assert len(_FnProgramada.perguntas) == 1
    # a programação muda no ERP: pergunta de novo com a nova
    qui_9 = datetime(2026, 11, 26, 9, 0)
    with closing(cobrancas._conectar()) as conn, conn:
        erp = json.loads(conn.execute('SELECT erp FROM cobranca WHERE id = ?', (id_,)).fetchone()[0])
        for d in erp['documentos']:
            d['entrega_prog'] = qui_9.strftime(cobrancas.FMT)
        conn.execute('UPDATE cobranca SET erp = ? WHERE id = ?', (json.dumps(erp), id_))
    cobrancas.salvar_ajustes(id_, {'chegada': '2026-11-24T19:38'}, 'ana', _FnProgramada)
    assert len(_FnProgramada.perguntas) == 2 and _FnProgramada.perguntas[-1][2] == qui_9


def test_contatos_alerta_so_informacao(logado, monkeypatch):
    pedidos = []

    class Erp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def contatos_alerta(self, codigos):
            pedidos.append(list(codigos))
            return {30001: [{'nome': 'TESTE', 'email': 'a@b.com'}]}

    monkeypatch.setattr(banco, 'Conexao', Erp)
    r = logado.get('/api/clientes/contatos-alerta?cods=30001,30006,x,1234567890')
    assert r.status_code == 200
    assert r.get_json() == {'contatos': {'30001': [{'nome': 'TESTE', 'email': 'a@b.com'}]}}
    assert pedidos == [['30001', '30006']]  # código inválido ou longo demais fica de fora
    assert logado.get('/api/clientes/contatos-alerta?cods=').get_json() == {'contatos': {}}
    assert len(pedidos) == 1  # sem código não vai ao banco


def test_contatos_alerta_exige_login(cliente):
    assert cliente.get("/api/clientes/contatos-alerta?cods=1").status_code in (302, 401)
