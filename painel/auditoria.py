"""Monta a tela do dia a partir das linhas lidas do banco. Sem acesso ao banco (testável sem ODBC).

Princípio: mostrar o que a SP decidiu, nunca recalcular as regras dela. O tempo contado (chegada entre 05h e 08h a partir das 08h; dom. 00h–seg. 08h não conta;
P33: chegada num dia anterior ao da entrega/coleta programada conta das 08h do dia programado) vem da própria função
da V2 (FN_MINUTOS_CONTADOS_V2, ou FN_MINUTOS_JANELA_V2 antes da P33); aqui só se compara com os limites que a
SP usa (60/120/180 min).
"""
import html
import re
from datetime import datetime, time, timedelta

MINUTOS_COBRANCA = 180          # @MINUTOS_MIN_SAIDA da SP
MINUTOS_PERTO = 150             # só destaque na tela ("cobra em 30 min"); não é regra da SP
JOB_PARADO = timedelta(minutes=12)        # job a cada 5 min: duas execuções perdidas
EXECUCAO_INTERROMPIDA = timedelta(minutes=10)
FILA_PARADA = timedelta(minutes=10)       # robô do ERP envia o que entra com 'P'
VISITA_LONGA = timedelta(hours=12)
JANELA_FILA = timedelta(hours=24)      # avisos da fila: sempre as últimas 24 h, qualquer que seja o dia escolhido

TIPOS_EMAIL = {
    'ALERTA_RAIO_V2_CHEGADA': 'chegada',
    'ALERTA_RAIO_V2_1H': '1h',
    'ALERTA_RAIO_V2_2H': '2h',
    'ALERTA_RAIO_V2_3H': '3h',
    'ALERTA_RAIO_V2_SAIDA': 'saida',
    'ALERTA_RAIO_V2_CHAMADO': 'chamado',  # P26: aviso interno "motorista chamado" (resposta SIM)
    'ALERTA_RAIO_V2_FALHA': 'falha',      # P31: aviso interno "pergunta não enviada - N h" (vira falha_1h/2h/3h)
}
FLAG_DO_TIPO = {'chegada': 'ALERTA_CHEGADA', '1h': 'ALERTA_1H', '2h': 'ALERTA_2H', '3h': 'ALERTA_3H',
                'saida': 'ALERTA_SAIDA', 'chamado': 'ALERTA_3H',
                'falha_1h': 'ALERTA_1H', 'falha_2h': 'ALERTA_2H', 'falha_3h': 'ALERTA_3H'}
# estado do controle que o e-mail daquele tipo exige: o aviso "motorista chamado" sai junto com o 'R'
FLAG_DO_EMAIL = {'chamado': 'R', 'falha_1h': 'I', 'falha_2h': 'I', 'falha_3h': 'I'}
NOME_TIPO = {'chegada': 'chegada', '1h': '1 h', '2h': '2 h', '3h': '3 h', 'saida': 'saída',
             'chamado': 'motorista chamado (interno)', 'falha_1h': 'pergunta não enviada de 1 h (interno)',
             'falha_2h': 'pergunta não enviada de 2 h (interno)', 'falha_3h': 'pergunta não enviada de 3 h (interno)'}
HORAS = {1: 'ALERTA_1H', 2: 'ALERTA_2H', 3: 'ALERTA_3H'}
_ASSUNTO = re.compile(r'\((Carga|Descarga)\) - Veículo (.+?)\s*$')
_HORA_FALHA = re.compile(r'- ([123]) h \(')  # "Pergunta não enviada - 2 h (Descarga) - Veículo ..." (P31)
_TAG = re.compile(r'<[^>]+>')


def _iso(d):
    return d.isoformat(timespec='seconds') if d else None


def _texto(trecho_html):
    """Trecho HTML da SP (ANOTACAO) em texto simples."""
    if not trecho_html:
        return None
    return re.sub(r'\s+', ' ', html.unescape(_TAG.sub(' ', trecho_html))).strip() or None


def _lista(valor, sep):
    return [x.strip() for x in (valor or '').split(sep) if x.strip()]


def _aberta(v):
    return (v['ALERTA_SAIDA'] or 'P') == 'P'


def situacao(v):
    s = v['ALERTA_SAIDA'] or 'P'
    if s == 'E':
        return 'saida_email'
    if s == 'N':
        return 'saida_curta'
    if s == 'X':
        return 'substituida'
    if s == 'F':
        return 'sem_visita'  # P23: nenhuma posição do rastreador no cliente nem entrada na cerca desde a chegada
    if s == 'R':
        return 'motorista_sim'  # P26: o motorista respondeu no WhatsApp que já foi chamado (sem e-mail ao cliente, não cobra)
    return 'no_cliente' if v['CERCA_ABERTA'] else 'aberta'


def _parse_email(e):
    tipo = TIPOS_EMAIL.get((e['ORIGEM'] or '').strip())
    m = _ASSUNTO.search(e['ASSUNTO'] or '')
    if tipo == 'falha':
        h = _HORA_FALHA.search(e['ASSUNTO'] or '')
        tipo = f'falha_{h.group(1)}h' if h else None
    if not tipo or not m:
        return None
    return {'id': e['ID'], 'tipo': tipo, 'operacao': m.group(1).upper(), 'placa': m.group(2).strip(),
            'para': (e['EMAIL'] or '').strip(), 'status': (e['STATUS'] or '').strip(), 'datinc': e['DATA_INCLUSAO']}


def ligar_emails(visitas, emails):
    """{ID da visita: {tipo: e-mail}}.

    A fila não guarda o ID do controle, então o e-mail é ligado pela placa e operação do assunto, pelo tipo
    (ORIGEM) e pelos destinatários. Só liga se o controle diz que aquele alerta foi enviado ('E'), e escolhe a
    visita mais recente registrada antes do e-mail (um veículo pode ter mais de uma visita no período).
    """
    ligados = {v['ID']: {} for v in visitas}
    tolerancia = timedelta(minutes=1)
    for e in sorted(filter(None, map(_parse_email, emails)), key=lambda x: (x['datinc'], x['id'])):
        candidatas = []
        for v in visitas:
            if v['COD_VEICULO'] != e['placa'] or v['TIPO_OPERACAO'] != e['operacao']:
                continue
            if (v[FLAG_DO_TIPO[e['tipo']]] or '') != FLAG_DO_EMAIL.get(e['tipo'], 'E') or e['tipo'] in ligados[v['ID']]:
                continue
            if v['DATA_INCLUSAO'] and e['datinc'] < v['DATA_INCLUSAO'] - tolerancia:
                continue
            if e['tipo'] == 'saida':
                # o e-mail de saída sai depois da saída (10 min de confirmação; mais se a cerca segurar)
                if not v['DATA_SAIDA'] or not (v['DATA_SAIDA'] - tolerancia <= e['datinc'] <= v['DATA_SAIDA'] + timedelta(hours=24)):
                    continue
            elif v['DATA_SAIDA'] and e['datinc'] > v['DATA_SAIDA'] + timedelta(minutes=30):
                continue
            mesmo_destino = (v['EMAIL_DESTINO'] or '').strip() == e['para']
            candidatas.append((mesmo_destino, v['DATA_INCLUSAO'] or v['DATA_CHEGADA'], v['ID']))
        # com alguma candidata do mesmo destinatário, o destinatário vira filtro (e-mails separados por pagador)
        if any(c[0] for c in candidatas):
            candidatas = [c for c in candidatas if c[0]]
        if candidatas:
            ligados[max(candidatas)[2]][e['tipo']] = e
    return ligados


def _prazo(p):
    """Fim do prazo da pergunta: envio (ou criação, se não saiu) + MINUTOS_PRAZO (como a SP)."""
    base = p['DATA_ENVIO'] or p['DATA_INCLUSAO']
    return base + timedelta(minutes=int(p['MINUTOS_PRAZO'] or 30)) if base else None


def situacao_pergunta(p, agora):
    """O que aconteceu com a pergunta: sim, nao, aguardando, sem_resposta, a_enviar, falhou, substituida, nao_enviada."""
    resposta = (p['RESPOSTA'] or '').strip()
    if resposta == 'SIM':
        return 'sim'
    if resposta == 'NAO':
        return 'nao'
    status = (p['STATUS'] or '').strip()
    if status == 'P':
        return 'a_enviar'
    if status == 'F':
        return 'falhou'
    if status == 'C':
        return 'substituida' if p.get('SUBSTITUIDA') else 'nao_enviada'
    prazo = _prazo(p)
    return 'aguardando' if prazo and prazo > agora else 'sem_resposta'


def ligar_perguntas(visitas, perguntas):
    """{ID da visita: {hora: pergunta}}. O controle aponta para uma pergunta da visita (ID_PERGUNTA); as perguntas de
    1 h/2 h/3 h da mesma visita têm o mesmo ID_VISITA (vale também para os grupos de outro pagador e os registros
    duplicados). Com mais de uma pergunta da mesma hora, vale a mais nova (como a SP)."""
    por_id = {p['ID']: p for p in perguntas}
    por_visita = {}
    for p in sorted(perguntas, key=lambda x: x['ID']):
        por_visita.setdefault(p['ID_VISITA'] or p['ID'], {})[int(p['HORA'] or 3)] = p
    ligadas = {}
    for v in visitas:
        p = por_id.get(v.get('ID_PERGUNTA'))
        ligadas[v['ID']] = por_visita.get(p['ID_VISITA'] or p['ID'], {}) if p else {}
    return ligadas


def _pergunta_json(p, agora):
    return {
        'id': p['ID'],
        'hora': int(p['HORA'] or 3),
        'motorista': (p['NOME_MOTORISTA'] or '').strip() or None,
        'criada': _iso(p['DATA_INCLUSAO']),
        'enviada': _iso(p['DATA_ENVIO']),
        'prazo': _iso(_prazo(p)),
        'minutos_prazo': int(p['MINUTOS_PRAZO'] or 30),
        'resposta': (p['RESPOSTA'] or '').strip() or None,
        'origem_resposta': (p['ORIGEM_RESPOSTA'] or '').strip() or None,
        'respondida': _iso(p['DATA_RESPOSTA']),
        'situacao': situacao_pergunta(p, agora),
    }


def saude(agora, log_instalado, execucoes):
    """Situação do job pelo LOG_EXECUCAO_AVISO_V2 (sem a tabela, só avisa que falta instalar)."""
    if not log_instalado:
        return {'instalado': False, 'nivel': 'neutro', 'texto': 'Sem log do job (aguardando P22)'}
    if not execucoes:
        return {'instalado': True, 'nivel': 'perigo', 'texto': 'Nenhuma execução registrada'}
    ultima = execucoes[0]  # ORDER BY ID DESC
    dia = agora - timedelta(hours=24)
    recentes = [x for x in execucoes if x['INICIO'] >= dia]
    interrompidas = [x for x in recentes if x['FIM'] is None and x['INICIO'] < agora - EXECUCAO_INTERROMPIDA]
    com_erro = [x for x in recentes if x['ERROS']]
    duracoes = [(x['FIM'] - x['INICIO']).total_seconds() for x in recentes if x['FIM']]
    r = {
        'instalado': True,
        'ultima_inicio': _iso(ultima['INICIO']),
        'ultima_fim': _iso(ultima['FIM']),
        'execucoes_24h': len(recentes),
        'interrompidas_24h': len(interrompidas),
        'com_erro_24h': len(com_erro),
        'ultimo_erro': ({'inicio': _iso(com_erro[0]['INICIO']), 'texto': com_erro[0]['ERRO']} if com_erro else None),
        'duracao_media_s': round(sum(duracoes) / len(duracoes), 1) if duracoes else None,
    }
    if ultima['INICIO'] < agora - JOB_PARADO:
        r.update(nivel='perigo', texto='O job não roda desde ' + ultima['INICIO'].strftime('%d/%m %H:%M'))
    elif com_erro or interrompidas:
        r.update(nivel='perigo', texto='Execuções com problema nas últimas 24 h')
    else:
        r.update(nivel='ok', texto='Job rodando normalmente')
    return r


def _chave(v):
    """Uma visita = manifesto + veículo + operação (um manifesto separado por pagador conta uma vez só)."""
    return v['MANIFESTO'], v['COD_VEICULO'], v['TIPO_OPERACAO']


def _aberta_longa(v, agora):
    """(horas, motivo) da visita em aberto há mais de VISITA_LONGA; None se não for o caso."""
    if not (_aberta(v) and v['DATA_CHEGADA'] and v['DATA_CHEGADA'] < agora - VISITA_LONGA):
        return None
    horas = int((agora - v['DATA_CHEGADA']).total_seconds() // 3600)
    if v['CERCA_ABERTA']:
        motivo = 'a cerca do cliente continua aberta, então a saída não é enviada'
    elif (v['MANIFESTO'] or '').startswith('SEM MANIFESTO'):
        motivo = 'coleta sem manifesto e sem saída encontrada'
    else:
        motivo = 'nenhuma saída encontrada no CT-e/OST, na view nem no rastreador'
    return horas, motivo


def _descarga_sem_nf(v):
    return (v['TIPO_OPERACAO'] == 'DESCARGA' and (v['ALERTA_CHEGADA'] or '') == 'E'
            and not v['NOTAS_FISCAIS'] and (v['ALERTA_SAIDA'] or '') not in ('X', 'F'))


def _pagador_sem_contato(v):
    return bool(v['COD_PAGADOR']) and 'sem contato tipo 8' in (v['ANOTACAO'] or '')


def _problemas(v, emails_da_visita, agora, perguntas_da_visita=None):
    """O que marca a linha da visita: os mesmos motivos do 'precisa de atenção', mais os e-mails dela com erro
    no envio ou parados na fila."""
    itens = []
    for hora, coluna in HORAS.items():
        if (v[coluna] or '') != 'W':  # P26: o e-mail daquela hora espera a resposta do motorista
            continue
        p = (perguntas_da_visita or {}).get(hora)
        prazo = _prazo(p) if p else None
        texto = f'Aguardando a resposta do motorista à pergunta de {hora} h no WhatsApp'
        if p and (p['STATUS'] or '').strip() == 'P':
            texto = f'Pergunta de {hora} h ao motorista aguardando o envio pelo WhatsApp'
        elif prazo and prazo > agora:
            texto += f' (prazo até {prazo:%H:%M})'
        itens.append({'nivel': 'info', 'texto': texto})
    for hora, coluna in HORAS.items():
        if (v[coluna] or '') == 'I':  # P31: a pergunta daquela hora não chegou ao motorista; o cliente não recebeu a hora
            itens.append({'nivel': 'aviso', 'texto': f'Pergunta de {hora} h não chegou ao motorista: aviso só interno, '
                                                     f'sem e-mail de {hora} h ao cliente'})
    longa = _aberta_longa(v, agora)
    if longa:
        itens.append({'nivel': 'aviso', 'texto': f'Em aberto há {longa[0]} h: {longa[1]}'})
    if _descarga_sem_nf(v):
        itens.append({'nivel': 'aviso', 'texto': 'Descarga sem NF no e-mail'})
    for tipo, nome in NOME_TIPO.items():
        e = emails_da_visita.get(tipo)
        if not e:
            continue
        if e['status'] == 'X':
            itens.append({'nivel': 'perigo', 'texto': f'Erro no envio do e-mail de {nome} (status X na fila)'})
        elif e['status'] == 'P' and e['datinc'] < agora - FILA_PARADA:
            itens.append({'nivel': 'aviso', 'texto': f"E-mail de {nome} parado na fila desde {e['datinc']:%d/%m %H:%M}"})
    if _pagador_sem_contato(v):
        itens.append({'nivel': 'info', 'texto': f"Pagador {v['COD_PAGADOR']} sem contato tipo 8 na CLIENTE_CONTATOS"})
    ordem = {'perigo': 0, 'aviso': 1, 'info': 2}
    return sorted(itens, key=lambda i: ordem[i['nivel']])


def tempo_fase(v):
    """Visita em aberto: 'contando', 'perto' (a menos de 30 min de cobrar) ou 'acima' (3 h ou mais contadas)."""
    if not _aberta(v):
        return None
    contados = int(v['MINUTOS_CONTADOS'] or 0)
    if contados >= MINUTOS_COBRANCA:
        return 'acima'
    return 'perto' if contados >= MINUTOS_PERTO else 'contando'


def _pausa(t):
    """De domingo 00h a segunda 08h o tempo não conta (mesma regra da FN_MINUTOS_JANELA_V2)."""
    return t.weekday() == 6 or (t.weekday() == 0 and t.hour < 8)


def previsao_cobranca(agora, contados, inicio_contagem=None):
    """Hora em que a visita em aberto completa 3 h contadas, se o veículo continuar no cliente. Só projeção para a
    tela ("cobra às 15:22"): pula a pausa de domingo e espera o início da contagem (chegada entre 05h e 08h, ou antes
    do dia da entrega/coleta programada, P33)."""
    falta = MINUTOS_COBRANCA - int(contados or 0)
    if falta <= 0:
        return None
    t = max(agora, inicio_contagem) if inicio_contagem else agora
    restante = timedelta(minutes=falta)
    for _ in range(3):
        if _pausa(t):
            segunda = t.date() + timedelta(days=1 if t.weekday() == 6 else 0)
            t = datetime.combine(segunda, time(8, 0))
        domingo = datetime.combine(t.date() + timedelta(days=6 - t.weekday()), time(0, 0))
        if t + restante <= domingo:
            return t + restante
        restante -= domingo - t
        t = domingo
    return t + restante


def nome_programada(operacao):
    """Na descarga vale a entrega programada (PROGRAMACOES_CARGA.DATA_ENTREGA_PROG); na carga, a coleta programada (PROGRAMACOES_CARGA.DATA_COLETA_PROG)."""
    return 'coleta' if operacao == 'CARGA' else 'entrega'


def explicacao_programada(v):
    """P33: texto curto quando a V2 adiou o início para as 08h do dia programado (PELA_PROGRAMADA); senão None."""
    inicio = v.get('INICIO_CONTAGEM')
    if not v.get('PELA_PROGRAMADA') or not inicio:
        return None
    nome = nome_programada(v['TIPO_OPERACAO'])
    prog = v.get('DATA_PROGRAMADA')
    quando = f' ({prog:%d/%m %H:%M})' if prog else ''
    return f'chegou antes da {nome} programada{quando}: conta de {inicio:%d/%m %H:%M}'


def _visita_json(v, emails_da_visita, agora, perguntas_da_visita=None):
    sem_visita = (v['ALERTA_SAIDA'] or '') == 'F'
    fim = v['DATA_SAIDA'] or agora
    total = int((fim - v['DATA_CHEGADA']).total_seconds() // 60) if v['DATA_CHEGADA'] and not sem_visita else None
    contados = 0 if sem_visita else int(v['MINUTOS_CONTADOS'] or 0)
    inicio_contagem = v['INICIO_CONTAGEM']
    sem_manifesto = (v['MANIFESTO'] or '').startswith('SEM MANIFESTO')
    pela_programada = bool(v.get('PELA_PROGRAMADA')) and not sem_visita
    return {
        'id': v['ID'],
        'placa': v['COD_VEICULO'],
        'operacao': v['TIPO_OPERACAO'],
        'manifesto': None if sem_manifesto else v['MANIFESTO'],
        'sem_manifesto': sem_manifesto,
        'cliente': v['NOME_CLIENTE'],
        'codcli': v['COD_CLIENTE'],
        'pagador': v['NOME_PAGADOR'],
        'codpag': v['COD_PAGADOR'],
        'documentos': v['DOCUMENTOS'],
        'nfs': v['NOTAS_FISCAIS'],
        'ots': v['NUM_OT'],
        'destinatarios': _lista(v['EMAIL_DESTINO'], ';'),
        'anotacao': _texto(v['ANOTACAO']),
        'chegada': _iso(v['DATA_CHEGADA']),
        'saida': _iso(v['DATA_SAIDA']),
        'origem_saida': v.get('ORIGEM_SAIDA'),
        'inicio_contagem': _iso(inicio_contagem) if inicio_contagem and v['DATA_CHEGADA']
                           and inicio_contagem > v['DATA_CHEGADA'] else None,
        # P33: entrega (descarga) / coleta (carga) programada mais cedo dos documentos, gravada pela SP; e se o início
        # da contagem foi adiado para as 08h do dia programado (o motorista chegou num dia anterior)
        'programada': ({'tipo': nome_programada(v['TIPO_OPERACAO']), 'data': _iso(v['DATA_PROGRAMADA'])}
                       if v.get('DATA_PROGRAMADA') else None),
        'pela_programada': pela_programada,
        'contagem_explicacao': explicacao_programada(v) if pela_programada else None,
        'minutos_total': total,
        'minutos_contados': contados,
        'minutos_cobrados': max(0, contados - MINUTOS_COBRANCA) if (v['ALERTA_SAIDA'] or '') == 'E' else 0,
        'cerca_aberta': bool(v['CERCA_ABERTA']),
        'situacao': situacao(v),
        'tempo_fase': tempo_fase(v),
        # projeção de quando completa 3 h contadas (só visita em aberto que ainda não chegou lá)
        'cobra_as': _iso(previsao_cobranca(agora, contados, inicio_contagem)) if _aberta(v) and not sem_visita else None,
        'problemas': _problemas(v, emails_da_visita, agora, perguntas_da_visita),
        'alertas': {t: (v[c] or 'P') for t, c in FLAG_DO_TIPO.items()},
        'emails': {t: {'id': e['id'], 'datinc': _iso(e['datinc']), 'status': e['status']}
                   for t, e in emails_da_visita.items()},
        # P26: pergunta ao motorista de cada hora ('1', '2', '3'), só as que existem
        'perguntas': {str(h): _pergunta_json(p, agora) for h, p in sorted((perguntas_da_visita or {}).items())},
        'registrado': _iso(v['DATA_INCLUSAO']),
    }


def _atencao(agora, visitas, emails, sau):
    itens = []
    if sau.get('instalado'):
        if sau['nivel'] == 'perigo' and sau.get('ultima_inicio') and sau['texto'].startswith('O job'):
            itens.append({'nivel': 'perigo', 'texto': sau['texto'] + '. Os alertas não estão sendo gerados.'})
        if sau.get('interrompidas_24h'):
            itens.append({'nivel': 'perigo',
                          'texto': f"{sau['interrompidas_24h']} execução(ões) interrompida(s) nas últimas 24 h"})
        if sau.get('ultimo_erro'):
            itens.append({'nivel': 'perigo', 'texto': f"{sau['com_erro_24h']} execução(ões) com erro nas últimas 24 h",
                          'detalhe': sau['ultimo_erro']['texto']})

    emails = [e for e in emails if e['DATA_INCLUSAO'] >= agora - JANELA_FILA]
    parados = [e for e in emails if (e['STATUS'] or '').strip() == 'P' and e['DATA_INCLUSAO'] < agora - FILA_PARADA]
    if parados:
        mais_antigo = min(e['DATA_INCLUSAO'] for e in parados)
        itens.append({'nivel': 'aviso', 'texto': f'{len(parados)} e-mail(s) parado(s) na fila desde '
                                                 f'{mais_antigo:%d/%m %H:%M}: confira o robô de envio do ERP'})
    com_erro = [e for e in emails if (e['STATUS'] or '').strip() == 'X']
    if com_erro:
        itens.append({'nivel': 'perigo', 'texto': f'{len(com_erro)} e-mail(s) com erro no envio nas últimas 24 h (status X na fila)'})

    pagadores_sem_contato = {}
    for v in visitas:
        rot = f"{v['COD_VEICULO']} · {v['NOME_CLIENTE'] or 'cliente ?'}"
        longa = _aberta_longa(v, agora)
        if longa:
            itens.append({'nivel': 'aviso', 'visita': v['ID'], 'texto': f'{rot}: em aberto há {longa[0]} h ({longa[1]})'})
        if _descarga_sem_nf(v):
            itens.append({'nivel': 'aviso', 'visita': v['ID'], 'texto': f'{rot}: descarga sem NF no e-mail'})
        if _pagador_sem_contato(v):
            pagadores_sem_contato.setdefault(v['COD_PAGADOR'], (v['NOME_PAGADOR'], v['ID']))
    for codpag, (nome, id_visita) in sorted(pagadores_sem_contato.items()):
        itens.append({'nivel': 'info', 'visita': id_visita,
                      'texto': f'Pagador {codpag} - {nome or "?"} sem contato tipo 8 na CLIENTE_CONTATOS'})
    ordem = {'perigo': 0, 'aviso': 1, 'info': 2}
    return sorted(itens, key=lambda i: ordem[i['nivel']])


def montar_dia(agora, dia_inicio, dia_fim, visitas, emails, log_instalado, execucoes, perguntas=()):
    """JSON da tela: resumo, saúde do job, 'precisa de atenção' e as visitas com os e-mails e as perguntas ao
    motorista ligados."""
    ligados = ligar_emails(visitas, emails)
    ligadas = ligar_perguntas(visitas, list(perguntas))
    sau = saude(agora, log_instalado, execucoes)
    no_dia = [v for v in visitas if v['DATA_CHEGADA'] and dia_inicio <= v['DATA_CHEGADA'] < dia_fim]
    saidas_cobradas = [v for v in visitas if (v['ALERTA_SAIDA'] or '') == 'E'
                       and v['DATA_SAIDA'] and dia_inicio <= v['DATA_SAIDA'] < dia_fim]
    lista = [_visita_json(v, ligados[v['ID']], agora, ligadas[v['ID']]) for v in visitas]
    abertas_banco = [v for v in visitas if _aberta(v)]
    emails_dia = [e for e in emails if dia_inicio <= e['DATA_INCLUSAO'] < dia_fim]
    # em aberto primeiro (a mais antiga no topo), depois as encerradas da mais recente para a mais antiga
    abertas = sorted((x for x in lista if x['situacao'] in ('no_cliente', 'aberta')), key=lambda x: x['chegada'] or '')
    fechadas = sorted((x for x in lista if x['situacao'] not in ('no_cliente', 'aberta')),
                      key=lambda x: x['chegada'] or '', reverse=True)
    return {
        'agora': _iso(agora),
        'dia': dia_inicio.date().isoformat(),
        'limites': {'aviso': MINUTOS_PERTO, 'cobranca': MINUTOS_COBRANCA},
        'resumo': {
            'visitas': len({_chave(v) for v in no_dia}),
            'coletas': len({_chave(v) for v in no_dia if v['TIPO_OPERACAO'] == 'CARGA'}),
            'descargas': len({_chave(v) for v in no_dia if v['TIPO_OPERACAO'] == 'DESCARGA'}),
            'em_aberto': len({_chave(v) for v in abertas_banco}),
            'perto_de_cobrar': len({_chave(v) for v in abertas_banco if tempo_fase(v) == 'perto'}),
            'acima_3h': len({_chave(v) for v in abertas_banco if tempo_fase(v) == 'acima'}),
            'emails': len(emails_dia),
            'emails_fila': sum(1 for e in emails_dia if (e['STATUS'] or '').strip() == 'P'),
            'emails_erro': sum(1 for e in emails_dia if (e['STATUS'] or '').strip() == 'X'),
            'saidas_cobradas': len(saidas_cobradas),
            'minutos_cobrados': sum(max(0, int(v['MINUTOS_CONTADOS'] or 0) - MINUTOS_COBRANCA) for v in saidas_cobradas),
        },
        'saude': sau,
        'atencao': _atencao(agora, visitas, emails, sau),
        'visitas': abertas + fechadas,
    }
