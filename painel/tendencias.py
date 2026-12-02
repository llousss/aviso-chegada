"""Tendências dos últimos dias a partir do mesmo JSON do dia (auditoria.montar_dia), sem consulta nova ao banco.

Cada visita conta no dia da chegada, uma vez só (o mesmo registro aparece no dia da chegada e no da saída, e as abertas
aparecem em "hoje"): vale a versão do dia mais recente, que é a mais atualizada. Registros substituídos (separação
por pagador ou duplicado) e "não esteve no cliente" ficam de fora, para não contar a mesma visita duas vezes.
"""
from collections import defaultdict

LIMITE = 180          # 3 h contadas (MINUTOS_COBRANCA da auditoria)
FORA = ('substituida', 'sem_visita')
TOP_CLIENTES = 10


def _visitas_unicas(dias):
    por_id = {}
    for d in dias:  # do mais antigo para o mais novo: a versão mais nova fica
        for v in d['visitas']:
            if v['situacao'] in FORA or not v['chegada']:
                continue
            por_id[v['id']] = v
    validos = {d['dia'] for d in dias}
    return [v for v in por_id.values() if v['chegada'][:10] in validos]


def montar(dias):
    """dias: JSON de montar_dia de cada dia, do mais antigo para hoje."""
    lista = [d['dia'] for d in dias]
    visitas = _visitas_unicas(dias)
    por_dia = {dia: {'dia': dia, 'visitas': 0, 'coletas': 0, 'descargas': 0, 'ate_3h': 0, 'acima_3h': 0,
                     'motorista': 0, 'cobradas': 0, 'minutos_cobrados': 0, 'abertas': 0} for dia in lista}
    calor = {dia: [0] * 24 for dia in lista}
    clientes = defaultdict(lambda: {'nome': None, 'codcli': None, 'visitas': 0, 'minutos': 0, 'acima_3h': 0,
                                    'cobradas': 0, 'minutos_cobrados': 0, 'motorista': 0})
    for v in visitas:
        dia = v['chegada'][:10]
        contados = v['minutos_contados'] or 0
        d = por_dia[dia]
        d['visitas'] += 1
        d['coletas' if v['operacao'] == 'CARGA' else 'descargas'] += 1
        if v['situacao'] == 'motorista_sim':
            d['motorista'] += 1
        elif contados >= LIMITE:
            d['acima_3h'] += 1
        else:
            d['ate_3h'] += 1
        if v['situacao'] == 'saida_email':
            d['cobradas'] += 1
            d['minutos_cobrados'] += v['minutos_cobrados'] or 0
        if v['situacao'] in ('no_cliente', 'aberta'):
            d['abertas'] += 1
        calor[dia][int(v['chegada'][11:13])] += 1
        c = clientes[v['codcli'] or v['cliente'] or '?']
        c['nome'] = v['cliente'] or c['nome'] or 'Cliente não identificado'
        c['codcli'] = v['codcli']
        c['visitas'] += 1
        c['minutos'] += contados
        c['acima_3h'] += contados >= LIMITE and v['situacao'] != 'motorista_sim'
        c['motorista'] += v['situacao'] == 'motorista_sim'
        if v['situacao'] == 'saida_email':
            c['cobradas'] += 1
            c['minutos_cobrados'] += v['minutos_cobrados'] or 0
    ranking = sorted(clientes.values(), key=lambda c: (-c['minutos'], c['nome']))[:TOP_CLIENTES]
    for c in ranking:
        c['media'] = round(c['minutos'] / c['visitas']) if c['visitas'] else 0
    total = len(visitas)
    acima = sum(d['acima_3h'] for d in por_dia.values())
    return {
        'dias': lista,
        'agora': dias[-1]['agora'] if dias else None,
        'resumo': {
            'visitas': total,
            'media_dia': round(total / len(lista), 1) if lista else 0,
            'acima_3h': acima,
            'pct_acima_3h': round(100 * acima / total) if total else 0,
            'motorista': sum(d['motorista'] for d in por_dia.values()),
            'minutos_cobrados': sum(d['minutos_cobrados'] for d in por_dia.values()),
            'media_contada': round(sum(v['minutos_contados'] or 0 for v in visitas) / total) if total else 0,
        },
        'por_dia': [por_dia[d] for d in lista],
        'clientes': ranking,
        'calor': [{'dia': d, 'horas': calor[d]} for d in lista],
    }
