"""Cobrança de estadia a partir das saídas cobradas da V2 (planilha no modelo do sistema Estadia).

Fluxo: a V2 marca a saída como cobrada ('E', mais de 3 h contadas) → o app copia a visita para o arquivo local
(dados/cobrancas.db, o controle da V2 só guarda 7 dias) com os dados do CT-e/OST lidos como no Estadia → alguém confere
na aba Cobranças, ajusta se precisar e valida → a planilha validada fica congelada em dados/planilhas → envio por e-mail
(envio.py; em modo validação só para o e-mail de teste).

Regra do valor: a do Estadia (estadia/calculator.py: carência de 3 h, pernoite 22h-06h = 40% do frete peso x 0,88,
taxa por hora do pagador), com a chegada e a saída registradas pela V2. As horas da planilha podem diferir do "tempo
cobrado" do e-mail de saída da V2, que segue a contagem da P25 (decisão de negócio).

Nada aqui grava no banco do ERP: só o SQLite local. A leitura do ERP é do banco.py (consultas fixas, só SELECT).
"""
import json
import logging
import os
import re
import sqlite3
import threading
import unicodedata
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import contagem
from estadia import calculator, export

log = logging.getLogger('auditoria.cobrancas')

BASE_DIR = Path(__file__).resolve().parent
STATUS = {'pendente': 'Aguardando validação', 'validada': 'Validada', 'enviada': 'Enviada', 'descartada': 'Descartada'}
LAYOUTS = {'PADRAO': 'Padrão (Estadia)', 'DETALHADO': 'Detalhado'}
TIPOS_VEICULO = {'toco': 'Toco', 'truck': 'Truck', 'carreta': 'Carreta'}
MODOS = {'unica': 'Taxa única', 'veiculo': 'Por tipo de veículo'}
# Frota do cadastro de veículos (FROTAS, em 24/11/2026) → tipo; editável na tela Clientes e taxas. Truck com reboque
# (romeu e julieta) fica truck: vale a frota do veículo do CT-e.
FROTAS_PADRAO = {4: 'carreta', 28: 'carreta', 7: 'carreta', 15: 'carreta',
                 5: 'truck', 25: 'truck', 27: 'truck', 12: 'truck', 6: 'toco'}
# As opções do Estadia (web.py); o cadastro do pagador guarda o valor, estas só preenchem o campo.
TAXAS_SUGERIDAS = [('Alfa', 95.0, 'PADRAO'), ('Químicos', 98.00, 'PADRAO'), ('DELTA', 120.00, 'PADRAO'),
                   ('Gama', 130.00, 'DETALHADO')]
FMT = '%Y-%m-%d %H:%M:%S'
FMT_ESTADIA = '%d/%m/%Y %H:%M'
JANELA_V2 = timedelta(days=8)          # o controle da V2 é limpo com 7 dias
MAX_OBS = 500
_EMAIL = re.compile(r'^[^@\s;,<>"]+@[^@\s;,<>"]+\.[^@\s;,<>"]+$')

_lock_captura = threading.Lock()


class Recusado(Exception):
    """Ação que não pode ser feita no estado atual (mensagem vai para a tela)."""


# --- armazenamento local ---
def pasta_dados():
    return Path(os.environ.get('COBRANCA_DADOS') or (BASE_DIR / 'dados'))


def _arquivo_db():
    return pasta_dados() / 'cobrancas.db'


def _arquivo_planilha(id_):
    return pasta_dados() / 'planilhas' / f'{int(id_)}.xlsx'


_ESQUEMA = """
CREATE TABLE IF NOT EXISTS cobranca (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chave TEXT NOT NULL UNIQUE,
    capturada_em TEXT NOT NULL,
    id_v2 INTEGER, manifesto TEXT, placa TEXT, operacao TEXT,
    codcli INTEGER, cliente TEXT, codpag INTEGER, pagador TEXT,
    documentos TEXT, notas TEXT, ordcom TEXT,
    chegada TEXT NOT NULL, saida TEXT NOT NULL, origem_saida TEXT, minutos_v2 INTEGER, inicio_contagem TEXT,
    data_programada TEXT,
    erp TEXT, erp_erro TEXT,
    ajustes TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pendente',
    planilha TEXT, total REAL,
    validada_por TEXT, validada_em TEXT,
    enviada_por TEXT, enviada_em TEXT, enviada_para TEXT
);
CREATE INDEX IF NOT EXISTS ix_cobranca_status ON cobranca (status, saida);
CREATE TABLE IF NOT EXISTS historico (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cobranca_id INTEGER NOT NULL,
    quando TEXT NOT NULL,
    usuario TEXT,
    acao TEXT NOT NULL,
    detalhe TEXT
);
CREATE INDEX IF NOT EXISTS ix_historico_cobranca ON historico (cobranca_id);
CREATE TABLE IF NOT EXISTS cliente (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    modo TEXT NOT NULL DEFAULT 'unica',
    taxa_hora REAL, taxa_toco REAL, taxa_truck REAL, taxa_carreta REAL,
    layout TEXT NOT NULL DEFAULT 'PADRAO',
    emails TEXT NOT NULL DEFAULT '',
    atualizado_por TEXT,
    atualizado_em TEXT
);
CREATE TABLE IF NOT EXISTS cliente_codigo (
    codpag INTEGER PRIMARY KEY,
    cliente_id INTEGER NOT NULL,
    nome_erp TEXT,
    cidade TEXT
);
CREATE TABLE IF NOT EXISTS frota_tipo (
    codfro INTEGER PRIMARY KEY,
    descri TEXT,
    tipo TEXT
);
CREATE TABLE IF NOT EXISTS pagador (
    codpag INTEGER PRIMARY KEY,
    nome TEXT,
    taxa_hora REAL NOT NULL,
    layout TEXT NOT NULL DEFAULT 'PADRAO',
    emails TEXT NOT NULL DEFAULT '',
    atualizado_por TEXT,
    atualizado_em TEXT
);
"""


def _conectar():
    arq = _arquivo_db()
    arq.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(arq, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.executescript(_ESQUEMA)
    colunas = {r[1] for r in conn.execute('PRAGMA table_info(cobranca)')}
    if 'inicio_contagem' not in colunas:  # arquivos criados antes de 24/11 (regra P25 na cobrança)
        conn.execute('ALTER TABLE cobranca ADD COLUMN inicio_contagem TEXT')
    if 'data_programada' not in colunas:  # P33 (25/11): entrega/coleta programada que a V2 usou na contagem
        conn.execute('ALTER TABLE cobranca ADD COLUMN data_programada TEXT')
    if not conn.execute('SELECT 1 FROM cliente LIMIT 1').fetchone():
        # cadastro antigo (um pagador por linha, até 24/11) vira um cliente com um código cada
        for p in conn.execute('SELECT * FROM pagador').fetchall():
            cur = conn.execute('INSERT INTO cliente (nome, modo, taxa_hora, layout, emails, atualizado_por, atualizado_em) '
                               "VALUES (?, 'unica', ?, ?, ?, ?, ?)",
                               (p['nome'] or f'Pagador {p["codpag"]}', p['taxa_hora'], p['layout'], p['emails'],
                                p['atualizado_por'], p['atualizado_em']))
            conn.execute('INSERT OR IGNORE INTO cliente_codigo (codpag, cliente_id, nome_erp) VALUES (?, ?, ?)',
                         (p['codpag'], cur.lastrowid, p['nome']))
        conn.execute('DELETE FROM pagador')  # migra uma vez só: excluir todos os clientes não traz os antigos de volta
        conn.commit()
    if not conn.execute('SELECT 1 FROM frota_tipo LIMIT 1').fetchone():
        conn.executemany('INSERT INTO frota_tipo (codfro, tipo) VALUES (?, ?)', FROTAS_PADRAO.items())
        conn.commit()
    return conn


def _agora():
    return datetime.now().strftime(FMT)


def _historico(conn, id_, usuario, acao, detalhe=None):
    conn.execute('INSERT INTO historico (cobranca_id, quando, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)',
                 (id_, _agora(), usuario, acao, detalhe))


# --- dados do ERP (como no Estadia) ---
_RE_DOCS = {'CTE': re.compile(r'CT-e:\s*([\d,\s]+)', re.I), 'OST': re.compile(r'OST:\s*([\d,\s]+)', re.I)}


def numeros_documentos(texto):
    """'CT-e: 212475, 212476 - OST: 10742' → [('CTE', 212475), ('CTE', 212476), ('OST', 10742)]."""
    docs = []
    for tipo, rx in _RE_DOCS.items():
        for m in rx.finditer(texto or ''):
            for n in re.findall(r'\d+', m.group(1)):
                if (tipo, int(n)) not in docs:
                    docs.append((tipo, int(n)))
    return docs


def _json_valor(v):
    if isinstance(v, datetime):
        return v.strftime(FMT)
    if isinstance(v, date):
        return v.strftime('%Y-%m-%d')
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, str):
        return v.strip()
    return v


def _lista_unica(valores):
    vistos = []
    for v in valores:
        t = str(v if v is not None else '').strip()
        if t and t != 'None' and t not in vistos:
            vistos.append(t)
    return vistos


def montar_erp(documentos):
    """Junta os documentos da visita (lista de (tipo, dados, notas)) num só, como o Estadia faz com as notas de um
    documento: NFs, OTs e produtos sem repetir; frete peso e valor somados (pernoite = 40% do frete peso da visita)."""
    if not documentos:
        return None
    tipo = 'CTE' if any(t == 'CTE' for t, _, _ in documentos) else 'OST'
    do_tipo = [(d, n) for t, d, n in documentos if t == tipo]
    base = {k: _json_valor(v) for k, v in do_tipo[0][0].items()}
    campo = 'NUM_CTE' if tipo == 'CTE' else 'CODIGO'
    base[campo] = ', '.join(str(d[campo]) for d, _ in do_tipo)
    base['FRETE_PESO'] = round(sum(float(d.get('FRETE_PESO') or 0) for _, d, _ in documentos), 2)
    base['FRETE_TOTAL'] = round(sum(float(d.get('FRETE_TOTAL') or 0) for _, d, _ in documentos), 2)
    notas = [n for _, _, ns in documentos for n in ns]
    item = {'NOTA_FISCAL': ', '.join(_lista_unica(n.get('NOTA_FISCAL') for n in notas)),
            'NUM_OT': ', '.join(_lista_unica(n.get('NUM_OT') for n in notas)),
            'DESCRICAO_PRODUTO': ', '.join(_lista_unica(n.get('DESCRICAO_PRODUTO') for n in notas))}
    pagadores = _lista_unica(d.get('COD_PAGADOR') for _, d, _ in documentos)
    return {'doc_type': tipo, 'base': base, 'item': item,
            'documentos': [{'tipo': t, 'numero': d.get('NUM_CTE' if t == 'CTE' else 'CODIGO'),
                            'pagador': d.get('COD_PAGADOR'), 'pagador_nome': _json_valor(d.get('PAG_NOME')),
                            'programacao': d.get('PROGRAMACAO'), 'coleta_prog': _json_valor(d.get('COLETA_PROG')),
                            'entrega_prog': _json_valor(d.get('ENTREGA_PROG'))}
                           for t, d, _ in documentos],
            'pagadores': pagadores, 'tem_programacao': True,
            'veiculo': {'placa': _json_valor(do_tipo[0][0].get('PLACA')),
                        'placa2': _json_valor(do_tipo[0][0].get('PLACA_REBOQUE')) or None,
                        'codfro': do_tipo[0][0].get('COD_FROTA'), 'frota': _json_valor(do_tipo[0][0].get('FROTA'))}}


def ler_erp(conexao, texto_documentos):
    """(erp ou None, erro ou None) lendo cada CT-e/OST do texto da V2."""
    numeros = numeros_documentos(texto_documentos)
    if not numeros:
        return None, 'A V2 não registrou CT-e nem OST nesta visita: informe o documento.'
    docs, faltando = [], []
    for tipo, numero in numeros:
        dados, notas = conexao.documento_estadia(tipo, numero)
        if dados is None:
            faltando.append(f"{'CT-e' if tipo == 'CTE' else 'OST'} {numero}")
        else:
            docs.append((tipo, dados, notas))
    if not docs:
        return None, f'Documento não encontrado no ERP: {", ".join(faltando)}.'
    erp = montar_erp(docs)
    return erp, (f'Não encontrado no ERP (fora da planilha): {", ".join(faltando)}.' if faltando else None)


# --- captura das saídas cobradas ---
def _chave(v):
    return '|'.join([str(v['MANIFESTO'] or '').strip(), str(v['COD_VEICULO'] or '').strip(), str(v['TIPO_OPERACAO'] or ''),
                     str(v['COD_PAGADOR'] or ''), v['DATA_CHEGADA'].strftime(FMT)])


def desde_configurado():
    texto = (os.environ.get('COBRANCA_DESDE') or '').strip()
    if not texto:
        return None
    try:
        return datetime.strptime(texto, '%Y-%m-%d')
    except ValueError:
        log.warning('COBRANCA_DESDE inválido (use AAAA-MM-DD): %s', texto)
        return None


def capturar(conexao, agora=None):
    """Copia para o arquivo local as saídas cobradas da V2 que ainda não estão lá. Devolve quantas entraram."""
    agora = agora or datetime.now()
    desde = agora - JANELA_V2
    configurado = desde_configurado()
    if configurado and configurado > desde:
        desde = configurado
    with _lock_captura:
        saidas = conexao.saidas_cobradas(desde)
        with closing(_conectar()) as conn:
            existentes = {r['chave']: dict(r) for r in conn.execute(
                'SELECT id, chave, status, inicio_contagem, data_programada, erp, documentos, codpag, pagador '
                'FROM cobranca')}
        novas = 0
        for v in saidas:
            if not v.get('DATA_CHEGADA') or not v.get('DATA_SAIDA'):
                continue
            chave = _chave(v)
            if chave in existentes:
                _completar(conexao, existentes[chave], v)
                continue
            erp, erro = ler_erp(conexao, v.get('DOCUMENTOS'))
            codpag = v.get('COD_PAGADOR')
            pagador = v.get('NOME_PAGADOR')
            if not codpag and erp and erp['pagadores']:
                # vários pagadores sem separação na V2: fica o do primeiro documento (aviso na tela)
                codpag = int(erp['pagadores'][0])
                pagador = erp['documentos'][0]['pagador_nome']
            with closing(_conectar()) as conn, conn:
                cur = conn.execute(
                    """INSERT OR IGNORE INTO cobranca (chave, capturada_em, id_v2, manifesto, placa, operacao, codcli,
                       cliente, codpag, pagador, documentos, notas, ordcom, chegada, saida, origem_saida, minutos_v2,
                       inicio_contagem, data_programada, erp, erp_erro)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (chave, _agora(), v.get('ID'), _json_valor(v.get('MANIFESTO')), _json_valor(v.get('COD_VEICULO')),
                     v.get('TIPO_OPERACAO'), v.get('COD_CLIENTE'), _json_valor(v.get('NOME_CLIENTE')), codpag,
                     _json_valor(pagador), _json_valor(v.get('DOCUMENTOS')), _json_valor(v.get('NOTAS_FISCAIS')),
                     _json_valor(v.get('NUM_OT')), v['DATA_CHEGADA'].strftime(FMT), v['DATA_SAIDA'].strftime(FMT),
                     v.get('ORIGEM_SAIDA'), v.get('MINUTOS_CONTADOS'), _json_valor(v.get('INICIO_CONTAGEM')),
                     _json_valor(v.get('DATA_PROGRAMADA')), json.dumps(erp) if erp else None, erro))
                if cur.rowcount:
                    _historico(conn, cur.lastrowid, None, 'capturada', 'Saída cobrada pela V2')
                    novas += 1
        if novas:
            log.info('Cobranças: %d saída(s) cobrada(s) nova(s) da V2', novas)
        return novas


def _completar(conexao, cob, v):
    """Cobrança capturada antes da regra P25/fim de semana (24/11): grava o início da contagem da V2 e, se ainda aguarda
    validação, relê o ERP para ter a programação (coleta/entrega programada)."""
    if not cob['inicio_contagem'] and v.get('INICIO_CONTAGEM'):
        with closing(_conectar()) as conn, conn:
            conn.execute('UPDATE cobranca SET inicio_contagem = ? WHERE id = ?',
                         (_json_valor(v['INICIO_CONTAGEM']), cob['id']))
    # P33: só grava a programada que a V2 usou; o início já gravado não muda (a cobrança não é recalculada sozinha)
    if not cob.get('data_programada') and v.get('DATA_PROGRAMADA'):
        with closing(_conectar()) as conn, conn:
            conn.execute('UPDATE cobranca SET data_programada = ? WHERE id = ?',
                         (_json_valor(v['DATA_PROGRAMADA']), cob['id']))
    antigo = json.loads(cob['erp']) if cob['erp'] else None
    if cob['status'] == 'pendente' and antigo and ('tem_programacao' not in antigo or 'veiculo' not in antigo):
        # os documentos que a cobrança usa (podem ter sido corrigidos à mão), não o texto da V2
        erp, erro = ler_erp(conexao, cob['documentos'] or v.get('DOCUMENTOS'))
        codpag, pagador = cob['codpag'], cob['pagador']
        if erp:
            if erp['pagadores'] and (len(erp['pagadores']) == 1 or not codpag):
                codpag, pagador = int(erp['pagadores'][0]), erp['documentos'][0]['pagador_nome']
        else:  # não deu para reler: fica sem programação (a tela avisa) e não tenta de novo a cada captura
            erp, erro = {**antigo, 'tem_programacao': True, 'veiculo': antigo.get('veiculo') or {}}, None
        with closing(_conectar()) as conn, conn:
            conn.execute('UPDATE cobranca SET erp = ?, erp_erro = COALESCE(?, erp_erro), codpag = ?, pagador = ? '
                         'WHERE id = ?', (json.dumps(erp), erro, codpag, pagador, cob['id']))


def recarregar_erp(conexao, id_, usuario, documentos=None):
    """Lê de novo o CT-e/OST no ERP (do texto informado, ou do que a V2 registrou)."""
    cob = _obter(id_)
    if cob['status'] != 'pendente':
        raise Recusado('Só dá para recarregar uma cobrança aguardando validação.')
    texto = (documentos or '').strip() or cob['documentos']
    if documentos and not numeros_documentos(texto):
        raise Recusado('Informe os documentos como "CT-e: 213646, 213647" ou "OST: 10742".')
    erp, erro = ler_erp(conexao, texto)
    codpag, pagador = cob['codpag'], cob['pagador']
    if erp and erp['pagadores'] and (len(erp['pagadores']) == 1 or not codpag):
        codpag, pagador = int(erp['pagadores'][0]), erp['documentos'][0]['pagador_nome']
    with closing(_conectar()) as conn, conn:
        conn.execute('UPDATE cobranca SET erp = ?, erp_erro = ?, documentos = ?, codpag = ?, pagador = ? WHERE id = ?',
                     (json.dumps(erp) if erp else None, erro, texto, codpag, pagador, id_))
        _historico(conn, id_, usuario, 'erp', f'Dados do ERP lidos de novo ({texto})' + (f'. {erro}' if erro else ''))


# --- cadastro de clientes (taxas) e frotas ---
_CAMPOS_CLIENTE = ('nome', 'modo', 'taxa_hora', 'taxa_toco', 'taxa_truck', 'taxa_carreta', 'layout', 'emails',
                   'atualizado_por', 'atualizado_em')


def pagadores():
    """{codpag: cadastro do cliente daquele código (com 'cliente_id')}: o que o cálculo e o envio usam."""
    with closing(_conectar()) as conn:
        linhas = conn.execute("""SELECT k.codpag, c.id AS cliente_id, c.* FROM cliente_codigo k
                                 INNER JOIN cliente c ON c.id = k.cliente_id""").fetchall()
    return {r['codpag']: dict(r) for r in linhas}


def frotas():
    """{codfro: {'codfro', 'descri', 'tipo'}} da ligação frota → tipo."""
    with closing(_conectar()) as conn:
        return {r['codfro']: dict(r) for r in conn.execute('SELECT * FROM frota_tipo')}


def emails_validos(texto):
    """'a@x.com; b@y.com' → ['a@x.com', 'b@y.com']; levanta Recusado se algum não parece e-mail."""
    lista = [e.strip() for e in re.split(r'[;,\s]+', texto or '') if e.strip()]
    ruins = [e for e in lista if not _EMAIL.match(e)]
    if ruins:
        raise Recusado(f'E-mail inválido: {", ".join(ruins)}.')
    return list(dict.fromkeys(lista))


def _numero(texto, campo, minimo=None, maximo=None):
    if texto is None or str(texto).strip() == '':
        return None
    t = str(texto).strip()
    if ',' in t:  # "1.500,00" (pt-BR) → "1500.00"
        t = t.replace('.', '').replace(',', '.')
    try:
        v = float(t)
    except ValueError:
        raise Recusado(f'{campo}: informe um número.') from None
    if (minimo is not None and v <= minimo) or (maximo is not None and v >= maximo):
        raise Recusado(f'{campo}: valor fora do esperado.')
    return v


def _cliente_validado(dados, exigir_nome=True):
    """Campos do cliente já conferidos (o mesmo para salvar e para simular)."""
    nome = str(dados.get('nome') or '').strip()[:120]
    if not nome and exigir_nome:
        raise Recusado('Dê um nome ao cliente.')
    codigos = []
    for c in dados.get('codigos') or []:
        try:
            codigos.append({'codpag': int(c['codpag']), 'nome_erp': str(c.get('nome_erp') or '')[:120],
                            'cidade': str(c.get('cidade') or '')[:80]})
        except (KeyError, TypeError, ValueError):
            raise Recusado('Código de pagador inválido.') from None
    if not codigos:
        raise Recusado('Inclua pelo menos um código de pagador do ERP.')
    if len({c['codpag'] for c in codigos}) != len(codigos):
        raise Recusado('Código de pagador repetido.')
    modo = dados.get('modo') or 'unica'
    if modo not in MODOS:
        raise Recusado('Forma de cobrança inválida.')
    taxas = {k: _numero(dados.get(k), rotulo, 0, 100000) for k, rotulo in (
        ('taxa_hora', 'Taxa por hora'), ('taxa_toco', 'Taxa do toco'), ('taxa_truck', 'Taxa do truck'),
        ('taxa_carreta', 'Taxa da carreta'))}
    if modo == 'unica':
        if taxas['taxa_hora'] is None:
            raise Recusado('Informe a taxa por hora.')
        taxas.update(taxa_toco=None, taxa_truck=None, taxa_carreta=None)
    else:
        if not any(taxas[f'taxa_{t}'] for t in TIPOS_VEICULO):
            raise Recusado('Informe a taxa de pelo menos um tipo de veículo.')
        taxas['taxa_hora'] = None
    layout = dados.get('layout') or 'PADRAO'
    if layout not in LAYOUTS:
        raise Recusado('Layout inválido.')
    brutos = dados.get('emails')
    emails = '; '.join(emails_validos('; '.join(brutos) if isinstance(brutos, list) else brutos))
    return {'nome': nome, 'codigos': codigos, 'modo': modo, 'taxas': taxas, 'layout': layout, 'emails': emails}


def salvar_cliente(id_, dados, usuario):
    """Cria (id_ None) ou altera um cliente. Devolve o id."""
    v = _cliente_validado(dados)
    nome, codigos, modo, taxas, layout, emails = (v['nome'], v['codigos'], v['modo'], v['taxas'], v['layout'],
                                                  v['emails'])
    with closing(_conectar()) as conn, conn:
        for c in codigos:
            dono = conn.execute('SELECT k.cliente_id, c.nome FROM cliente_codigo k INNER JOIN cliente c '
                                'ON c.id = k.cliente_id WHERE k.codpag = ?', (c['codpag'],)).fetchone()
            if dono and dono['cliente_id'] != id_:
                raise Recusado(f'O código {c["codpag"]} já está no cliente "{dono["nome"]}".')
        valores = (nome, modo, taxas['taxa_hora'], taxas['taxa_toco'], taxas['taxa_truck'], taxas['taxa_carreta'],
                   layout, emails, usuario, _agora())
        if id_ is None:
            id_ = conn.execute(f'INSERT INTO cliente ({", ".join(_CAMPOS_CLIENTE)}) '
                               f'VALUES ({", ".join("?" * len(_CAMPOS_CLIENTE))})', valores).lastrowid
        else:
            if not conn.execute('SELECT 1 FROM cliente WHERE id = ?', (id_,)).fetchone():
                raise LookupError('Cliente não encontrado.')
            conn.execute(f'UPDATE cliente SET {", ".join(c + " = ?" for c in _CAMPOS_CLIENTE)} WHERE id = ?',
                         valores + (id_,))
            conn.execute('DELETE FROM cliente_codigo WHERE cliente_id = ?', (id_,))
        conn.executemany('INSERT INTO cliente_codigo (codpag, cliente_id, nome_erp, cidade) VALUES (?, ?, ?, ?)',
                         [(c['codpag'], id_, c['nome_erp'], c['cidade']) for c in codigos])
    log.info('Cobranças: %s salvou o cliente %s (%s; códigos %s)', usuario, nome, modo,
             ', '.join(str(c['codpag']) for c in codigos))
    return id_


def simular_cliente(dados):
    """Quanto as cobranças aguardando validação dos códigos deste cliente somariam com o cadastro do formulário,
    sem salvar nada. Para a tela mostrar o efeito da taxa antes de salvar."""
    try:
        v = _cliente_validado(dados, exigir_nome=False)
    except Recusado as e:
        return {'erro': str(e)}
    cad = dict(pagadores())
    entrada = {'nome': v['nome'] or 'este cliente', 'modo': v['modo'], 'layout': v['layout'], 'emails': v['emails'],
               **v['taxas']}
    codigos = {c['codpag'] for c in v['codigos']}
    for cod in codigos:
        cad[cod] = dict(entrada, codpag=cod)
    mapa = frotas()
    r = {'n': 0, 'prontas': 0, 'valor': 0.0, 'travadas': 0, 'motivo': None}
    for c in _pendentes():
        if c['codpag'] not in codigos:
            continue
        calc = calcular(c, cad, mapa)
        r['n'] += 1
        if calc['pendencias'] or not calc['totais']:
            r['travadas'] += 1
            r['motivo'] = r['motivo'] or (calc['pendencias'][0] if calc['pendencias'] else None)
        else:
            r['prontas'] += 1
            r['valor'] = round(r['valor'] + calc['totais']['total_icms'], 2)
    return r


def remover_cliente(id_, usuario):
    with closing(_conectar()) as conn, conn:
        conn.execute('DELETE FROM cliente_codigo WHERE cliente_id = ?', (int(id_),))
        conn.execute('DELETE FROM cliente WHERE id = ?', (int(id_),))
    log.info('Cobranças: %s removeu o cliente %s', usuario, id_)


def clientes_tela():
    """Clientes cadastrados (com os códigos e as cobranças aguardando) e os pagadores que já tiveram cobrança e ainda
    não estão em nenhum cliente."""
    with closing(_conectar()) as conn:
        clientes = [dict(r) for r in conn.execute('SELECT * FROM cliente ORDER BY nome')]
        codigos = [dict(r) for r in conn.execute('SELECT * FROM cliente_codigo ORDER BY codpag')]
        uso = {r['codpag']: dict(r) for r in conn.execute(
            """SELECT codpag, MAX(pagador) AS pagador, COUNT(*) AS n,
                      SUM(CASE WHEN status = 'pendente' THEN 1 ELSE 0 END) AS pendentes,
                      SUM(CASE WHEN status = 'validada' THEN 1 ELSE 0 END) AS validadas,
                      SUM(CASE WHEN status = 'enviada' AND SUBSTR(enviada_em, 1, 7) = ? THEN 1 ELSE 0 END) AS enviadas_mes,
                      SUM(CASE WHEN status = 'enviada' AND SUBSTR(enviada_em, 1, 7) = ? THEN total ELSE 0 END) AS valor_mes
               FROM cobranca WHERE codpag IS NOT NULL GROUP BY codpag""", (_agora()[:7], _agora()[:7]))}
    usados = set()
    for c in clientes:
        c['codigos'] = [k for k in codigos if k['cliente_id'] == c['id']]
        usados.update(k['codpag'] for k in c['codigos'])
        for campo in ('pendentes', 'validadas', 'enviadas_mes'):
            c[campo] = sum(uso.get(k['codpag'], {}).get(campo) or 0 for k in c['codigos'])
        c['valor_mes'] = round(sum(uso.get(k['codpag'], {}).get('valor_mes') or 0 for k in c['codigos']), 2)
        c['emails'] = [e for e in (c['emails'] or '').split('; ') if e]
    sem = [{'codpag': k, 'nome': u['pagador'] or '', 'pendentes': u['pendentes'] or 0, 'cobrancas': u['n']}
           for k, u in uso.items() if k not in usados]
    sem.sort(key=lambda x: (-x['pendentes'], x['nome']))
    return {'clientes': clientes, 'sem_cadastro': sem}


def frotas_tela(lista_erp):
    """Frotas do ERP com o tipo ligado (as que só existem na ligação também aparecem)."""
    mapa = frotas()
    vistas = {}
    for f in lista_erp:
        vistas[f['COD_FROTA']] = {'codfro': f['COD_FROTA'], 'descri': (f.get('DESCRICAO') or '').strip(),
                               'tipo': (mapa.get(f['COD_FROTA']) or {}).get('tipo')}
    for k, m in mapa.items():
        vistas.setdefault(k, {'codfro': k, 'descri': m.get('descri') or '', 'tipo': m.get('tipo')})
    return sorted((v for v in vistas.values() if v['descri'].strip('. ') or v['tipo']),
                  key=lambda v: (v['tipo'] is None, v['descri']))


def salvar_frotas(itens, usuario):
    """itens: [{'codfro', 'descri', 'tipo' ('toco'|'truck'|'carreta'|None)}]."""
    linhas = []
    for i in itens or []:
        tipo = i.get('tipo') or None
        if tipo is not None and tipo not in TIPOS_VEICULO:
            raise Recusado('Tipo de veículo inválido.')
        try:
            linhas.append((int(i['codfro']), str(i.get('descri') or '')[:80], tipo))
        except (KeyError, TypeError, ValueError):
            raise Recusado('Frota inválida.') from None
    with closing(_conectar()) as conn, conn:
        conn.executemany("""INSERT INTO frota_tipo (codfro, descri, tipo) VALUES (?, ?, ?)
                            ON CONFLICT(codfro) DO UPDATE SET descri = excluded.descri, tipo = excluded.tipo""", linhas)
    log.info('Cobranças: %s alterou a ligação frota → tipo (%d frotas)', usuario, len(linhas))


def tipo_veiculo(erp, aj, mapa_frotas):
    """(tipo ou None, de onde veio) para a taxa por tipo de veículo."""
    if aj.get('tipo_veiculo') in TIPOS_VEICULO:
        return aj['tipo_veiculo'], 'ajustado na cobrança'
    v = (erp or {}).get('veiculo') or {}
    if not v.get('codfro') and not v.get('placa'):
        return None, 'sem o veículo do CT-e/OST (recarregue do ERP)'
    nome = v.get('frota') or v.get('codfro') or '?'
    tipo = (mapa_frotas.get(v.get('codfro')) or {}).get('tipo')
    if tipo:
        return tipo, f'frota {nome}'
    if v.get('placa2'):
        return 'carreta', f'frota {nome} com reboque'
    return None, f'a frota {nome} não está ligada a toco/truck/carreta'


# --- cálculo (regra do Estadia) ---
def _dt(texto):
    return datetime.strptime(texto, FMT) if texto else None


def _ajustes(cob):
    try:
        return json.loads(cob['ajustes'] or '{}')
    except ValueError:
        return {}


def periodos(cob, aj=None):
    """{'carga': (ini, fim) | (None, None), 'descarga': (...)} em texto FMT: o período da visita vem da V2 (ou do
    ajuste); o outro só se alguém informou à mão."""
    aj = _ajustes(cob) if aj is None else aj
    visita = (aj.get('chegada') or cob['chegada'], aj.get('saida') or cob['saida'])
    if cob['operacao'] == 'CARGA':
        return {'carga': visita, 'descarga': (aj.get('descarga_ini'), aj.get('descarga_fim'))}
    return {'carga': (aj.get('carga_ini'), aj.get('carga_fim')), 'descarga': visita}


def _programadas(erp, nome):
    """Datas programadas do período nos documentos do ERP (coleta na carga, entrega na descarga)."""
    campo = 'coleta_prog' if nome == 'carga' else 'entrega_prog'
    return [_dt(d.get(campo)) for d in (erp or {}).get('documentos', [])]


def _programada(cob, erp, nome):
    """A programada mais cedo do período (P33): a que a V2 gravou para a visita (DATA_PROGRAMADA) ou, sem ela (antes da
    P33, ou o outro período informado à mão), a mais cedo dos documentos no ERP (mesma programação, pelo
    _SQL_PROGRAMACAO)."""
    visita = 'carga' if cob['operacao'] == 'CARGA' else 'descarga'
    if nome == visita and cob.get('data_programada'):
        return _dt(cob['data_programada'])
    return contagem.mais_cedo(_programadas(erp, nome))


def contagens(cob, aj, erp):
    """Início da contagem de cada período informado (regra da V2 + fim de semana) e as pausas de domingo.
    {'carga'|'descarga': None | {'chegada', 'inicio', 'fim', 'motivo', 'aviso', 'pausas'}} (datas em datetime)."""
    visita = 'carga' if cob['operacao'] == 'CARGA' else 'descarga'
    excecao = bool(aj.get('desde_chegada'))
    res = {}
    for nome, (ini, fim) in periodos(cob, aj).items():
        if not ini or not fim:
            res[nome] = None
            continue
        chegada, saida = _dt(ini), _dt(fim)
        if nome == visita:
            inicio_v2 = _dt(aj.get('inicio_contagem')) if aj.get('chegada') else _dt(cob.get('inicio_contagem'))
        else:
            inicio_v2 = _dt(aj.get(f'inicio_{nome}'))
        inicio, motivo, aviso = contagem.inicio(chegada, inicio_v2, _programadas(erp, nome), excecao,
                                                'coleta' if nome == 'carga' else 'entrega',
                                                _programada(cob, erp, nome))
        if inicio >= saida:
            inicio = saida
            aviso = ' '.join(filter(None, [aviso, f'Pela contagem, a {nome} começa só depois da saída: sem estadia.']))
        res[nome] = {'chegada': chegada, 'inicio': inicio, 'fim': saida, 'motivo': motivo, 'aviso': aviso,
                     'pausas': [] if excecao else contagem.pausas(inicio, saida)}
    return res


def _taxa(cad, aj, tipo, origem_tipo):
    """(taxa por hora, de onde veio, pendência ou None)."""
    if aj.get('taxa_hora'):
        return aj['taxa_hora'], 'ajustada nesta cobrança', None
    if not cad:
        return None, None, 'Pagador sem cadastro em Clientes e taxas (ou ajuste a taxa nesta cobrança).'
    if cad.get('modo') == 'veiculo':
        if not tipo:
            return None, None, (f'O cliente {cad["nome"]} cobra por tipo de veículo e o tipo não foi identificado '
                                f'({origem_tipo}): escolha o tipo nos ajustes.')
        valor = cad.get(f'taxa_{tipo}')
        if not valor:
            return None, None, f'O cliente {cad["nome"]} não tem taxa para {TIPOS_VEICULO[tipo].lower()}.'
        return valor, f'{cad["nome"]} · {TIPOS_VEICULO[tipo].lower()}', None
    if not cad.get('taxa_hora'):
        return None, None, f'O cliente {cad["nome"]} está sem taxa por hora.'
    return cad['taxa_hora'], cad['nome'], None


def calcular(cob, cadastro=None, mapa_frotas=None):
    """Monta os parâmetros do Estadia e calcula. Devolve dict com linhas (com os blocos para a planilha), totais,
    pendências (impedem validar) e avisos (só chamam a atenção)."""
    aj = _ajustes(cob)
    cad = (cadastro if cadastro is not None else pagadores()).get(cob['codpag']) if cob['codpag'] else None
    erp = json.loads(cob['erp']) if cob['erp'] else None
    tipo, origem_tipo = tipo_veiculo(erp, aj, mapa_frotas if mapa_frotas is not None else frotas())
    taxa, taxa_origem, falta_taxa = _taxa(cad, aj, tipo, origem_tipo)
    layout = aj.get('layout') or (cad or {}).get('layout') or 'PADRAO'
    veiculo = (erp or {}).get('veiculo') or {}
    r = {'taxa_hora': taxa, 'layout': layout, 'doc_type': erp['doc_type'] if erp else None, 'linhas': None,
         'contagem': None, 'totais': None, 'pendencias': [], 'avisos': [], 'taxa_origem': taxa_origem,
         'periodos': periodos(cob, aj),
         'veiculo': {'tipo': tipo, 'tipo_texto': TIPOS_VEICULO.get(tipo), 'origem': origem_tipo,
                     'placa': veiculo.get('placa'), 'placa2': veiculo.get('placa2'), 'frota': veiculo.get('frota'),
                     'cliente_cobra_por_tipo': bool(cad and cad.get('modo') == 'veiculo')}}
    if cob['erp_erro']:
        (r['avisos'] if erp else r['pendencias']).append(cob['erp_erro'])
    elif not erp:
        r['pendencias'].append('Sem os dados do CT-e/OST: recarregue do ERP.')
    if falta_taxa:
        if cob['status'] in ('validada', 'enviada'):
            # planilha já congelada: só informa (o cadastro mudou depois), sem pendência e sem recalcular
            r['avisos'].append(f'Hoje não daria para calcular: {falta_taxa}')
            return r
        r['pendencias'].append(falta_taxa)
    if erp and len(erp.get('pagadores') or []) > 1:
        r['avisos'].append('Os documentos desta visita têm pagadores diferentes '
                           f'({", ".join(erp["pagadores"])}); a cobrança ficou com o {cob["codpag"]}. Confira.')
    if erp and len({d['tipo'] for d in erp['documentos']}) > 1:
        r['avisos'].append('Visita com CT-e e OST: a planilha sai como CT-e (ICMS 12%) e o NF / DACTE leva só os '
                           'CT-es. Confira ou recarregue só com os documentos certos.')
    if erp and erp['doc_type'] == 'OST' and aj.get('aliquota') in (None, ''):
        r['pendencias'].append('OST: informe a alíquota de ICMS (%).')
    per = r['periodos']
    for nome, (ini, fim) in per.items():
        if bool(ini) != bool(fim):
            r['pendencias'].append(f'Período da {nome}: informe o início e o fim.')
        elif ini and _dt(fim) <= _dt(ini):
            r['pendencias'].append(f'Período da {nome}: o fim precisa ser depois do início.')
    if r['pendencias']:
        return r

    params = {'doc_type': erp['doc_type'], 'taxa_hora': float(taxa), 'layout': layout,
              'aliquota': aj.get('aliquota'),
              'ignorar_pernoite_carga': bool(aj.get('ignorar_pernoite_carga')),
              'ignorar_pernoite_descarga': bool(aj.get('ignorar_pernoite_descarga'))}
    cont = contagens(cob, aj, erp)
    r['contagem'] = {nome: c and {'chegada': c['chegada'].strftime(FMT), 'inicio': c['inicio'].strftime(FMT),
                                  'motivo': c['motivo'],
                                  'pausas': [[a.strftime(FMT), b.strftime(FMT)] for a, b in c['pausas']]}
                     for nome, c in cont.items()}
    for c in cont.values():
        if c and c['aviso']:
            r['avisos'].append(c['aviso'])
    c_ini = cont['carga']
    d_ini = cont['descarga']
    # o Registro da planilha é o início da contagem (Duração e T excedente batem com ele; o layout detalhado usa fórmulas)
    if c_ini:
        params.update(carga_manual=True, carga_ini=c_ini['inicio'].strftime(FMT_ESTADIA),
                      carga_fim=c_ini['fim'].strftime(FMT_ESTADIA), pausas_carga=c_ini['pausas'])
    elif layout == 'DETALHADO':
        params['carga_automatica'] = False  # como no Estadia: o layout detalhado só leva carregamento informado à mão
    if d_ini:
        params.update(descarga_ini=d_ini['inicio'].strftime(FMT_ESTADIA), descarga_fim=d_ini['fim'].strftime(FMT_ESTADIA),
                      pausas_descarga=d_ini['pausas'])
    try:
        linhas = calculator.calcular_linha(erp['base'], erp['item'], erp['doc_type'], params)
    except ValueError as e:
        r['pendencias'].append(str(e))
        return r
    if veiculo.get('placa2'):
        for linha in linhas:  # o modelo padrão do Estadia tem a segunda coluna "Placa" (o reboque)
            linha['Placa2'] = veiculo['placa2']
    r['params'] = params
    r['linhas'] = linhas
    def exced(bloco):
        # pelos blocos originais: a linha repetida (pernoite do outro lado) repete os campos, mas não o bloco
        return round(sum(l[bloco]['t_excedente'] for l in linhas
                         if l.get(bloco) and l[bloco]['type'] == 'DAYTIME' and l[bloco]['t_excedente'] > 0), 3)
    r['totais'] = {
        'carga': round(sum(l['Estadia_Remetente_Carga'] for l in linhas), 2),
        'descarga': round(sum(l['Estadia_Cliente_Descarga'] for l in linhas), 2),
        'total': round(sum(l['Total_Remetente_Cliente'] for l in linhas), 2),
        'total_icms': round(sum(l['Total_C_ICMS'] for l in linhas), 2),
        'horas_carga': exced('_carga'), 'horas_descarga': exced('_descarga'),
        'pernoites': sum(1 for l in linhas for k in ('_carga', '_descarga')
                         if l.get(k) and l[k]['type'] == 'PERNOITE'),
    }
    if cob['operacao'] == 'DESCARGA' and not c_ini and layout != 'DETALHADO' and r['totais']['carga'] > 0:
        r['avisos'].append('O carregamento automático do Estadia (emissão do CT-e − 1 h) gerou cobrança de pernoite: '
                           'confira ou informe o período da carga.')
    for bloco, nome in (('_carga', 'carga'), ('_descarga', 'descarga')):
        primeiro = linhas[0].get(bloco)
        if primeiro and primeiro['type'] == 'PERNOITE' and primeiro['start'].hour < 6:
            minutos = round((primeiro['end'] - primeiro['start']).total_seconds() / 60)
            r['avisos'].append(f'A {nome} começou às {primeiro["start"]:%H:%M}: pela regra do Estadia isso cobra um '
                               f'pernoite inteiro ({minutos} min antes das 06:00). Se não for o caso, marque "tratar '
                               f'como diurna" no pernoite da {nome}.')
    if any(c and c['pausas'] for c in cont.values()):
        r['avisos'].append('A estadia atravessou o domingo: de domingo 00:00 a segunda 08:00 não conta (regra da V2).')
    if r['totais']['total'] <= 0:
        r['avisos'].append('Esta visita não gera valor: até 3 h contadas, fora do pernoite.')
    if cob['status'] in ('validada', 'enviada') and cob['total'] is not None \
            and abs(cob['total'] - r['totais']['total_icms']) >= 0.01:
        def brl(v):
            return f'R$ {v:.2f}'.replace('.', ',')
        r['avisos'].append(f'A planilha {"enviada" if cob["status"] == "enviada" else "validada"} tem total c/ ICMS '
                           f'{brl(cob["total"])}, mas o cálculo de hoje dá {brl(r["totais"]["total_icms"])} '
                           '(regra ou dados mudaram depois da validação).'
                           + (' Desfaça a validação para gerar de novo.' if cob['status'] == 'validada' else ''))
    return r


def planilha(cob, calc):
    """(nome do arquivo, bytes) no modelo do Estadia."""
    erp = json.loads(cob['erp'])
    if calc['layout'] == 'DETALHADO':
        return export.exportar_excel_detalhado(calc['linhas'], erp['base'], erp['item'], erp['doc_type'], calc['params'])
    ordcom = erp['item'].get('NUM_OT') or erp['base'].get('NUM_CTE' if erp['doc_type'] == 'CTE' else 'CODIGO')
    return export.exportar_excel(calc['linhas'], erp['doc_type'], ordcom, erp['base'].get('DES_NOME', ''))


# --- leitura para a tela ---
def _obter(id_, conn=None):
    if conn is None:
        with closing(_conectar()) as c:
            return _obter(id_, c)
    r = conn.execute('SELECT * FROM cobranca WHERE id = ?', (int(id_),)).fetchone()
    if not r:
        raise LookupError('Cobrança não encontrada.')
    return dict(r)


def por_visita(id_v2):
    """Cobrança capturada de um registro da V2 (página Posição liga a visita ao recibo), ou None."""
    with closing(_conectar()) as conn:
        r = conn.execute('SELECT id, status FROM cobranca WHERE id_v2 = ? ORDER BY id LIMIT 1', (int(id_v2),)).fetchone()
    return {'id': r['id'], 'status': r['status'], 'status_texto': STATUS.get(r['status'], r['status'])} if r else None


def _linha_json(l):
    return {k: v for k, v in l.items() if not k.startswith('_')}


def _resumo(cob, calc):
    return {
        'id': cob['id'], 'status': cob['status'], 'status_texto': STATUS.get(cob['status'], cob['status']),
        'placa': cob['placa'], 'operacao': cob['operacao'], 'cliente': cob['cliente'], 'codcli': cob['codcli'],
        'codpag': cob['codpag'], 'pagador': cob['pagador'], 'documentos': cob['documentos'], 'notas': cob['notas'],
        'chegada': cob['chegada'], 'saida': cob['saida'], 'minutos_v2': cob['minutos_v2'],
        'layout': calc['layout'], 'taxa_hora': calc['taxa_hora'],
        'total_icms': cob['total'] if cob['status'] in ('validada', 'enviada') else
        (calc['totais'] or {}).get('total_icms'),
        'pendencias': len(calc['pendencias']), 'avisos': len(calc['avisos']),
        'pendencia': calc['pendencias'][0] if calc['pendencias'] else None,
        'horas_excedentes': round((calc['totais']['horas_carga'] or 0) + (calc['totais']['horas_descarga'] or 0), 3)
        if calc['totais'] else None,
        'pernoites': calc['totais']['pernoites'] if calc['totais'] else None,
        'enviada_em': cob['enviada_em'], 'validada_em': cob['validada_em'],
    }


def listar(status=None, busca=None, limite=500):
    sql, filtros, params = 'SELECT * FROM cobranca', [], []
    if status and status != 'todas':
        filtros.append('status = ?')
        params.append(status)
    if busca and busca.strip():
        termo = '%' + busca.strip().upper().replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
        filtros.append('(' + ' OR '.join(f"UPPER(IFNULL({c}, '')) LIKE ? ESCAPE '!'" for c in
                                          ('placa', 'cliente', 'pagador', 'documentos', 'notas', 'ordcom')) + ')')
        params += [termo] * 6
    if filtros:
        sql += ' WHERE ' + ' AND '.join(filtros)
    sql += ' ORDER BY saida DESC LIMIT ?'
    params.append(int(limite))
    with closing(_conectar()) as conn:
        linhas = [dict(r) for r in conn.execute(sql, params)]
        contagem = {r['status']: r['n'] for r in conn.execute('SELECT status, COUNT(*) AS n FROM cobranca GROUP BY status')}
    cad, mapa = pagadores(), frotas()
    itens = []
    for c in linhas:
        r = _resumo(c, calcular(c, cad, mapa))
        r['cliente_cadastro'] = (cad.get(c['codpag']) or {}).get('nome') if c['codpag'] else None
        itens.append(r)
    return {'cobrancas': itens,
            'contagem': {s: contagem.get(s, 0) for s in STATUS},
            'totais': totais_por_status(cad, mapa),
            'bloqueios': bloqueios(cad, mapa)}


# --- visão geral da fila (topo da tela e menu) ---
_SUFIXOS_EMPRESA = {'SA', 'S', 'A', 'LTDA', 'LTD', 'ME', 'EPP', 'EIRELI', 'CIA'}


def chave_empresa(nome):
    """Nome do ERP sem acento, pontuação e sufixo societário: 'BETA S.A.' e 'BETA SA' viram 'BETA'. Junta os
    códigos de pagador da mesma empresa (filiais) numa linha só."""
    texto = unicodedata.normalize('NFKD', nome or '').encode('ascii', 'ignore').decode().upper()
    palavras = re.findall(r'[A-Z0-9]+', texto)
    while len(palavras) > 1 and palavras[-1] in _SUFIXOS_EMPRESA:
        palavras.pop()
    return ' '.join(palavras)


def _pendentes():
    with closing(_conectar()) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM cobranca WHERE status = 'pendente' ORDER BY saida DESC")]


def bloqueios(cad=None, mapa=None):
    """Cobranças aguardando validação que não podem ser validadas, agrupadas pela causa: pagador sem cadastro
    (uma linha por empresa, com os códigos juntos) ou a própria pendência. Maior grupo primeiro."""
    cad = pagadores() if cad is None else cad
    mapa = frotas() if mapa is None else mapa
    grupos, total = {}, 0
    for c in _pendentes():
        calc = calcular(c, cad, mapa)
        if not calc['pendencias']:
            continue
        total += 1
        if c['codpag'] and c['codpag'] not in cad and not _ajustes(c).get('taxa_hora'):
            chave = ('sem_cadastro', chave_empresa(c['pagador']) or str(c['codpag']))
            g = grupos.setdefault(chave, {'tipo': 'sem_cadastro', 'nome': c['pagador'] or f'Pagador {c["codpag"]}',
                                          'codigos': [], 'ids': []})
            if c['codpag'] not in g['codigos']:
                g['codigos'].append(c['codpag'])
        else:
            texto = calc['pendencias'][0]
            g = grupos.setdefault(('pendencia', texto), {'tipo': 'pendencia', 'nome': texto, 'codigos': [], 'ids': []})
        g['ids'].append(c['id'])
    lista = sorted(grupos.values(), key=lambda g: (-len(g['ids']), g['nome']))
    for g in lista:
        g['n'] = len(g['ids'])
        g['codigos'].sort()
    return {'total': total, 'grupos': lista}


def totais_por_status(cad=None, mapa=None):
    """{status: {'n', 'valor', 'sem_valor'}}: soma do total c/ ICMS (validada/enviada: o valor congelado;
    pendente: o cálculo de hoje). 'enviada_mes' = enviadas no mês corrente."""
    cad = pagadores() if cad is None else cad
    mapa = frotas() if mapa is None else mapa
    with closing(_conectar()) as conn:
        linhas = [dict(r) for r in conn.execute("SELECT * FROM cobranca WHERE status IN ('pendente', 'validada', 'enviada')")]
    mes = _agora()[:7]
    saida = {s: {'n': 0, 'valor': 0.0, 'sem_valor': 0} for s in ('pendente', 'validada', 'enviada', 'enviada_mes')}
    for c in linhas:
        if c['status'] == 'pendente':
            calc = calcular(c, cad, mapa)
            valor = None if calc['pendencias'] or not calc['totais'] else calc['totais']['total_icms']
        else:
            valor = c['total']
        chaves = [c['status']] + (['enviada_mes'] if c['status'] == 'enviada' and (c['enviada_em'] or '')[:7] == mes else [])
        for k in chaves:
            saida[k]['n'] += 1
            if valor is None:
                saida[k]['sem_valor'] += 1
            else:
                saida[k]['valor'] = round(saida[k]['valor'] + valor, 2)
    return saida


def contadores_menu():
    """Números do menu lateral: cobranças aguardando, quantas estão travadas e quantas empresas sem cadastro."""
    with closing(_conectar()) as conn:
        pendentes = conn.execute("SELECT COUNT(*) FROM cobranca WHERE status = 'pendente'").fetchone()[0]
        validadas = conn.execute("SELECT COUNT(*) FROM cobranca WHERE status = 'validada'").fetchone()[0]
    b = bloqueios()
    return {'pendentes': pendentes, 'validadas': validadas, 'bloqueadas': b['total'],
            'empresas_sem_cadastro': sum(1 for g in b['grupos'] if g['tipo'] == 'sem_cadastro')}


def resumo_mensal(meses=6):
    """Cobranças por mês da saída (histórico local, sem limite de 7 dias): quantas, quanto validado/enviado e quanto
    ainda aguardando. Para a página Tendências."""
    with closing(_conectar()) as conn:
        linhas = [dict(r) for r in conn.execute(
            """SELECT SUBSTR(saida, 1, 7) AS mes, status, COUNT(*) AS n, SUM(IFNULL(total, 0)) AS valor
               FROM cobranca WHERE status <> 'descartada' AND saida IS NOT NULL
               GROUP BY SUBSTR(saida, 1, 7), status""")]
    por_mes = {}
    for r in linhas:
        m = por_mes.setdefault(r['mes'], {'mes': r['mes'], 'n': 0, 'aguardando': 0, 'validado': 0.0, 'enviado': 0.0})
        m['n'] += r['n']
        if r['status'] == 'pendente':
            m['aguardando'] += r['n']
        elif r['status'] == 'validada':
            m['validado'] = round(m['validado'] + r['valor'], 2)
        elif r['status'] == 'enviada':
            m['enviado'] = round(m['enviado'] + r['valor'], 2)
    return [por_mes[k] for k in sorted(por_mes)][-meses:]


def validar_lote(ids, usuario):
    """Valida várias de uma vez. Cada uma passa pelas mesmas regras de validar(); as recusadas voltam com o motivo."""
    feitas, recusadas = [], []
    for id_ in ids:
        try:
            validar(int(id_), usuario)
            feitas.append(int(id_))
        except (Recusado, LookupError) as e:
            recusadas.append({'id': int(id_), 'erro': str(e) if isinstance(e, Recusado) else 'Cobrança não encontrada.'})
    return {'validadas': feitas, 'recusadas': recusadas}


def detalhe(id_):
    with closing(_conectar()) as conn:
        cob = _obter(id_, conn)
        hist = [dict(r) for r in conn.execute(
            'SELECT quando, usuario, acao, detalhe FROM historico WHERE cobranca_id = ? ORDER BY id DESC', (int(id_),))]
    cad = pagadores()
    calc = calcular(cob, cad)
    erp = json.loads(cob['erp']) if cob['erp'] else None
    cliente = cad.get(cob['codpag']) if cob['codpag'] else None
    return {
        'resumo': _resumo(cob, calc),
        'cobranca': {k: cob[k] for k in ('id', 'manifesto', 'placa', 'operacao', 'codcli', 'cliente', 'codpag',
                                         'pagador', 'documentos', 'notas', 'ordcom', 'chegada', 'saida', 'origem_saida',
                                         'minutos_v2', 'status', 'planilha', 'total', 'validada_por', 'validada_em',
                                         'enviada_por', 'enviada_em', 'enviada_para', 'capturada_em')},
        'ajustes': _ajustes(cob),
        'erp': {'doc_type': erp['doc_type'], 'documentos': erp['documentos'], 'item': erp['item'],
                'remetente': erp['base'].get('LOCAL_COLETA_NOME') or erp['base'].get('REM_NOME'),
                'destino': erp['base'].get('DES_NOME'), 'frete_peso': erp['base'].get('FRETE_PESO'),
                'emissao': erp['base'].get('DATA_CADASTRO')} if erp else None,
        'calculo': {'taxa_hora': calc['taxa_hora'], 'taxa_origem': calc['taxa_origem'], 'layout': calc['layout'],
                    'pendencias': calc['pendencias'], 'avisos': calc['avisos'], 'totais': calc['totais'],
                    'periodos': calc['periodos'], 'contagem': calc['contagem'], 'veiculo': calc['veiculo'],
                    'linhas': [_linha_json(l) for l in calc['linhas']] if calc['linhas'] else None},
        'pagador_cadastro': cliente,
        'tipos_veiculo': TIPOS_VEICULO,
        'historico': hist,
    }


# --- ações ---
_CAMPOS_DATA = ('chegada', 'saida', 'carga_ini', 'carga_fim', 'descarga_ini', 'descarga_fim')


def _data_tela(texto, campo):
    if not texto:
        return None
    try:
        return datetime.strptime(str(texto), '%Y-%m-%dT%H:%M').strftime(FMT)
    except ValueError:
        raise Recusado(f'{campo}: data e hora inválidas.') from None


def salvar_ajustes(id_, dados, usuario, abrir_conexao=None):
    """Grava os ajustes. Chegada (ou início do outro período) informada à mão: o início da contagem é perguntado à
    função da V2 no banco (abrir_conexao = banco.Conexao), com a entrega/coleta programada (P33); sem ela, a tela
    avisa e conta desde a chegada."""
    with closing(_conectar()) as conn, conn:
        cob = _obter(id_, conn)
        if cob['status'] != 'pendente':
            raise Recusado('Para ajustar, desfaça a validação antes.')
        aj = {}
        for campo in _CAMPOS_DATA:
            v = _data_tela(dados.get(campo), campo)
            # a tela trabalha em minutos: igual ao da V2 no minuto não é ajuste
            if v and v[:16] != (cob.get(campo) or '')[:16]:
                aj[campo] = v
        taxa = _numero(dados.get('taxa_hora'), 'Taxa por hora', 0, 100000)
        if taxa is not None:
            aj['taxa_hora'] = taxa
        if dados.get('layout'):
            if dados['layout'] not in LAYOUTS:
                raise Recusado('Layout inválido.')
            aj['layout'] = dados['layout']
        aliq = _numero(dados.get('aliquota'), 'Alíquota', -0.0001, 100)
        if aliq is not None:
            aj['aliquota'] = aliq
        antes = _ajustes(cob)
        visita = 'carga' if cob['operacao'] == 'CARGA' else 'descarga'
        outro = 'descarga' if visita == 'carga' else 'carga'
        pedidos = {}
        if aj.get('chegada'):
            pedidos['inicio_contagem'] = (aj['chegada'], aj.get('saida') or cob['saida'])
        if aj.get(f'{outro}_ini') and aj.get(f'{outro}_fim'):
            pedidos[f'inicio_{outro}'] = (aj[f'{outro}_ini'], aj[f'{outro}_fim'])
        # o início já calculado vale enquanto chegada, saída e programada (P33) não mudam: salvar só a taxa não
        # consulta o banco
        erp = json.loads(cob['erp']) if cob.get('erp') else None
        prog = {'inicio_contagem': _json_valor(_programada(cob, erp, visita)),
                f'inicio_{outro}': _json_valor(_programada(cob, erp, outro))}
        origem_antes = {'inicio_contagem': (antes.get('chegada'), antes.get('saida') or cob['saida']),
                        f'inicio_{outro}': (antes.get(f'{outro}_ini'), antes.get(f'{outro}_fim'))}
        for chave, valores in list(pedidos.items()):
            if (antes.get(chave) and origem_antes[chave] == valores
                    and antes.get(f'{chave}_programada') == prog[chave]):
                aj[chave] = antes[chave]
                if prog[chave]:
                    aj[f'{chave}_programada'] = prog[chave]
                del pedidos[chave]
        if pedidos and abrir_conexao:
            with abrir_conexao() as c:
                for chave, (ini, fim) in pedidos.items():
                    # P33: a função da V2 recebe a programada do período (sem a P33 no banco, é ignorada)
                    aj[chave] = _json_valor(c.inicio_contagem(_dt(ini), _dt(fim), _dt(prog[chave])))
                    if prog[chave]:
                        aj[f'{chave}_programada'] = prog[chave]
        if dados.get('tipo_veiculo'):
            if dados['tipo_veiculo'] not in TIPOS_VEICULO:
                raise Recusado('Tipo de veículo inválido.')
            aj['tipo_veiculo'] = dados['tipo_veiculo']
        for campo in ('ignorar_pernoite_carga', 'ignorar_pernoite_descarga', 'desde_chegada'):
            if dados.get(campo):
                aj[campo] = True
        obs = str(dados.get('observacao') or '').strip()
        if obs:
            aj['observacao'] = obs[:MAX_OBS]
        conn.execute('UPDATE cobranca SET ajustes = ? WHERE id = ?', (json.dumps(aj), cob['id']))
        mudou = sorted(k for k in set(antes) | set(aj) if antes.get(k) != aj.get(k))
        if mudou:
            _historico(conn, cob['id'], usuario, 'ajuste', 'Alterado: ' + ', '.join(mudou))


def validar(id_, usuario):
    with closing(_conectar()) as conn, conn:
        cob = _obter(id_, conn)
        if cob['status'] != 'pendente':
            raise Recusado('Esta cobrança não está aguardando validação.')
        calc = calcular(cob)
        if calc['pendencias']:
            raise Recusado('Resolva antes: ' + ' '.join(calc['pendencias']))
        nome, conteudo = planilha(cob, calc)
        arq = _arquivo_planilha(cob['id'])
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_bytes(conteudo)
        total = calc['totais']['total_icms']
        conn.execute("""UPDATE cobranca SET status = 'validada', planilha = ?, total = ?, validada_por = ?,
                        validada_em = ? WHERE id = ?""", (nome, total, usuario, _agora(), cob['id']))
        _historico(conn, cob['id'], usuario, 'validada', f'Planilha "{nome}", total c/ ICMS R$ {total:.2f}')
    log.info('Cobranças: %s validou a cobrança %s', usuario, id_)


def desfazer_validacao(id_, usuario):
    with closing(_conectar()) as conn, conn:
        cob = _obter(id_, conn)
        if cob['status'] != 'validada':
            raise Recusado('Só uma cobrança validada (e ainda não enviada) volta para a validação.')
        conn.execute("""UPDATE cobranca SET status = 'pendente', planilha = NULL, total = NULL, validada_por = NULL,
                        validada_em = NULL WHERE id = ?""", (cob['id'],))
        _historico(conn, cob['id'], usuario, 'validacao_desfeita')
    _arquivo_planilha(id_).unlink(missing_ok=True)


def descartar(id_, motivo, usuario):
    motivo = str(motivo or '').strip()
    if not motivo:
        raise Recusado('Diga o motivo do descarte (ex.: cobrada pelo Estadia, cliente isento).')
    with closing(_conectar()) as conn, conn:
        cob = _obter(id_, conn)
        if cob['status'] != 'pendente':
            raise Recusado('Só uma cobrança aguardando validação pode ser descartada.')
        conn.execute("UPDATE cobranca SET status = 'descartada' WHERE id = ?", (cob['id'],))
        _historico(conn, cob['id'], usuario, 'descartada', motivo[:MAX_OBS])


def restaurar(id_, usuario):
    with closing(_conectar()) as conn, conn:
        cob = _obter(id_, conn)
        if cob['status'] != 'descartada':
            raise Recusado('Esta cobrança não está descartada.')
        conn.execute("UPDATE cobranca SET status = 'pendente' WHERE id = ?", (cob['id'],))
        _historico(conn, cob['id'], usuario, 'restaurada')


def arquivo_planilha(id_):
    """(nome, bytes): a planilha congelada na validação; antes disso, um rascunho calculado agora."""
    cob = _obter(id_)
    if cob['status'] in ('validada', 'enviada') and cob['planilha']:
        arq = _arquivo_planilha(cob['id'])
        if arq.exists():
            return cob['planilha'], arq.read_bytes(), False
    calc = calcular(cob)
    if calc['pendencias']:
        raise Recusado('Ainda não dá para gerar a planilha: ' + ' '.join(calc['pendencias']))
    nome, conteudo = planilha(cob, calc)
    return nome, conteudo, True


def registrar_envio(id_, usuario, destinatarios, real):
    """Envio real: a cobrança passa a 'enviada'. Envio de teste (modo validação): fica só no histórico."""
    with closing(_conectar()) as conn, conn:
        if real:
            conn.execute("""UPDATE cobranca SET status = 'enviada', enviada_por = ?, enviada_em = ?, enviada_para = ?
                            WHERE id = ?""", (usuario, _agora(), '; '.join(destinatarios), int(id_)))
            _historico(conn, int(id_), usuario, 'enviada', 'Para: ' + '; '.join(destinatarios))
        else:
            _historico(conn, int(id_), usuario, 'envio_teste',
                       'Modo validação: enviada só para ' + '; '.join(destinatarios))


def iniciar_captura_periodica(abrir_conexao, minutos):
    """Thread que captura as saídas cobradas a cada `minutos` (0 = desligado)."""
    if minutos <= 0:
        return None

    def laco():
        evento = threading.Event()
        while True:
            try:
                with abrir_conexao() as c:
                    capturar(c)
            except Exception:  # noqa: BLE001 — a captura tenta de novo no próximo ciclo
                log.exception('Cobranças: falha ao capturar as saídas cobradas da V2')
            evento.wait(minutos * 60)

    t = threading.Thread(target=laco, name='captura-cobrancas', daemon=True)
    t.start()
    return t
