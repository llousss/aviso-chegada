"""Trajeto de um veículo numa janela de tempo (posições do rastreador), sem acesso ao banco (testável sem ODBC).

A distância ao cliente é calculada aqui só para mostrar na tela. Entrada e saída oficiais continuam sendo as do
registro da cerca (CERCA_PASSAGENS), que vêm junto, como marcas. Assim fica visível quando GPS e cerca discordam.
"""
import math
import re
from datetime import timedelta

JANELA_MAXIMA = timedelta(hours=24)
LIMITE_POSICOES = 2000          # TOP 2001 no banco: a linha a mais indica janela cortada
BURACO = timedelta(minutes=10)  # o rastreador manda a cada ~1,5 min; acima disso é falta de sinal
JUNTAR = timedelta(minutes=5)   # saída de menos de 5 min (GPS oscilando na borda da cerca) não separa a visita
PARADA_MIN = timedelta(minutes=5)  # parada = velocidade 0 por pelo menos isso (fila na rua, pátio, posto, cliente)
PARADA_MESMO_LUGAR_M = 150      # sem sinal no meio da parada: continua a mesma se voltou parado a menos disso
RAIO_TERRA_M = 6371008.8
_PLACA = re.compile(r'^[A-Z0-9]{6,8}$')


def codvei(placa):
    """'abc-1d23' -> 'ABC1D23' (código do veículo no rastreador e na cerca), ou None se não parece placa."""
    p = re.sub(r'[\s-]', '', placa or '').upper()
    return p if _PLACA.match(p) else None


def placa_exibicao(cod):
    """'ABC1D23' -> 'ABC-1D23' (como no controle e no ERP)."""
    return f'{cod[:3]}-{cod[3:]}' if len(cod) == 7 and cod[:3].isalpha() else cod


def distancia_m(lat1, lon1, lat2, lon2):
    """Distância em metros (haversine)."""
    f1, f2 = math.radians(lat1), math.radians(lat2)
    df, dl = f2 - f1, math.radians(lon2 - lon1)
    a = math.sin(df / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(dl / 2) ** 2
    return 2 * RAIO_TERRA_M * math.asin(math.sqrt(a))


def _iso(d):
    return d.isoformat(timespec='seconds') if d else None


def _coord(lat, lon):
    """(lat, lon) como float, ou (None, None) sem coordenada (nula, ou 0/0 do rastreador sem sinal de GPS)."""
    if lat is None or lon is None:
        return None, None
    lat, lon = float(lat), float(lon)  # o pyodbc pode trazer Decimal de uma tabela e float de outra
    return (None, None) if lat == 0 and lon == 0 else (lat, lon)


def _xy(lat, lon, lat0, lon0):
    """(x, y) em metros num plano local em volta de (lat0, lon0): basta para as poucas centenas de metros de uma cerca."""
    return (math.radians(lon - lon0) * RAIO_TERRA_M * math.cos(math.radians(lat0)),
            math.radians(lat - lat0) * RAIO_TERRA_M)


def poligonos(pontos):
    """{CERCA_ID: [(lat, lon), ...]} a partir das linhas da CERCA_VERTICES (já em ORDEM); menos de 3 pontos não vale."""
    por_cerca = {}
    for p in pontos or []:
        lat, lon = _coord(p['LATITUDE'], p['LONGITUDE'])
        if lat is not None:
            por_cerca.setdefault(p['CERCA_ID'], []).append((lat, lon))
    return {k: v for k, v in por_cerca.items() if len(v) >= 3}


def distancia_borda(lat, lon, poligono):
    """Distância em metros até a borda do polígono: negativa dentro, positiva fora (como distância − raio no círculo)."""
    pts = [_xy(a, b, lat, lon) for a, b in poligono]
    dentro, menor = False, float('inf')
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        if (y1 > 0) != (y2 > 0) and 0 < (x2 - x1) * (0 - y1) / (y2 - y1) + x1:  # raio para a direita a partir de (0, 0)
            dentro = not dentro
        dx, dy = x2 - x1, y2 - y1
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(x1 * dx + y1 * dy) / (dx * dx + dy * dy)))
        menor = min(menor, math.hypot(x1 + t * dx, y1 + t * dy))
    return -menor if dentro else menor


def _alvos(cliente, cercas, polis=None):
    """Referências do cliente: as cercas (polígono da CERCA_VERTICES quando existe; senão o círculo da CERCA); sem cerca,
    o ponto e o raio do cadastro (CLIENTES)."""
    alvos = []
    for c in cercas:
        lat, lon = _coord(c['LATITUDE'], c['LONGITUDE'])
        poli = (polis or {}).get(c['ID'])
        if lat is None and poli:
            lat, lon = sum(p[0] for p in poli) / len(poli), sum(p[1] for p in poli) / len(poli)
        if lat is not None:
            raio = float(c['RAIO'] or 0)
            if poli:  # tamanho para a faixa do gráfico: o vértice mais longe do centro
                raio = max(raio, max(distancia_m(lat, lon, a, b) for a, b in poli))
            alvos.append({'nome': (c['NOME'] or f"cerca {c['ID']}").strip(), 'tipo': 'cerca', 'lat': lat, 'lon': lon,
                          'raio': raio, 'poligono': poli})
    if not alvos and cliente:
        lat, lon = _coord(cliente['LAT'], cliente['LON'])
        if lat is not None:
            alvos.append({'nome': 'raio do cadastro', 'tipo': 'cadastro', 'lat': lat, 'lon': lon,
                          'raio': float(cliente['RAIO_METROS'] or 0), 'poligono': None})
    return alvos


def _posicao(p, alvos, raio_ref):
    lat, lon = _coord(p['LAT'], p['LON'])
    r = {'t': _iso(p['DATA_HORA']), 'lat': lat, 'lon': lon,
         'ign': None if p['IGNICAO'] is None else bool(p['IGNICAO']), 'vel': p['VELOCIDADE'],
         'ref': (p['REFERENCIA'] or '').strip() or None, 'dist': None, 'dentro': None, 'alvo': None, 'plot': None}
    if alvos and lat is not None:
        # alvo = a cerca mais "perto da borda" (vale para cliente com mais de uma cerca). Borda: polígono quando há;
        # círculo (distância ao centro − raio) quando não
        def borda(a):
            if a['poligono']:
                return distancia_borda(lat, lon, a['poligono'])
            return distancia_m(lat, lon, a['lat'], a['lon']) - a['raio']
        b, i = min((borda(a), i) for i, a in enumerate(alvos))
        a = alvos[i]
        # dist: até a borda no polígono (0 dentro); até o centro no círculo, como antes
        dist = max(0, b) if a['poligono'] else distancia_m(lat, lon, a['lat'], a['lon'])
        # no gráfico: a faixa vai até raio_ref; plot = raio_ref + (distância até a borda do alvo), então abaixo da
        # linha da faixa = dentro de alguma cerca, mesmo com cercas de tamanhos diferentes
        r.update(dist=round(dist), dentro=b <= 0, alvo=i, plot=max(0, round(raio_ref + b)))
    return r


def passagens(posicoes, tempos):
    """Trechos dentro do cliente pelo GPS. entrada = 1ª posição dentro; saida = 1ª posição fora depois (None: a
    última posição do período ainda está dentro); ultima_dentro = última posição dentro antes da saída (entre ela e
    a saída o veículo cruzou a borda, ou ficou sem sinal). Voltar para dentro em menos de JUNTAR não separa
    (GPS oscilando na borda). Falta de sinal com o veículo dentro antes e depois também não separa."""
    res = []
    for i, p in enumerate(posicoes):
        if p['dentro'] is None:
            continue
        t = tempos[i]
        atual = res[-1] if res else None
        if p['dentro']:
            if atual and atual['i_saida'] is not None and t - tempos[atual['i_saida']] < JUNTAR:
                atual['i_saida'] = None  # voltou logo: a mesma visita continua
            if not atual or atual['i_saida'] is not None:
                atual = {'i_entrada': i, 'i_ultima': i, 'i_saida': None}
                res.append(atual)
            atual['i_ultima'] = i
        elif atual and atual['i_saida'] is None:
            atual['i_saida'] = i
    saida = []
    for r in res:
        fim = tempos[r['i_saida']] if r['i_saida'] is not None else tempos[r['i_ultima']]
        saida.append({'entrada': _iso(tempos[r['i_entrada']]),
                      'saida': _iso(tempos[r['i_saida']]) if r['i_saida'] is not None else None,
                      'ultima_dentro': _iso(tempos[r['i_ultima']]),
                      'min': int((fim - tempos[r['i_entrada']]).total_seconds() // 60),
                      # já estava dentro na 1ª posição com coordenada do período (antes dela, não dá para saber)
                      'desde_inicio': all(p['dentro'] is None for p in posicoes[:r['i_entrada']]),
                      'i_entrada': r['i_entrada'], 'i_saida': r['i_saida']})
    return saida


def estado(p):
    """Estado de uma posição para a linha do tempo."""
    if p['lat'] is None:
        return 'sem_sinal'  # posição sem coordenada (0/0 do rastreador sem GPS)
    if p['dentro']:
        return 'dentro'
    return 'andando' if p['vel'] else 'parado'


def estados(posicoes, tempos, inicio, fim_visivel):
    """Faixas da linha do tempo, de inicio a fim_visivel: [{de, ate, estado}] com estado andando | parado (fora do
    cliente) | dentro | sem_sinal. Cada posição vale até a próxima; mais de BURACO sem posição (inclusive antes da
    primeira e depois da última) é sem_sinal."""
    faixas = []

    def juntar(de, ate, est):
        if ate <= de:
            return
        if faixas and faixas[-1][2] == est and faixas[-1][1] == de:
            faixas[-1][1] = ate
        else:
            faixas.append([de, ate, est])

    if not posicoes:
        juntar(inicio, fim_visivel, 'sem_sinal')
    else:
        if tempos[0] - inicio > BURACO:
            juntar(inicio, tempos[0], 'sem_sinal')
        for i, p in enumerate(posicoes):
            prox = tempos[i + 1] if i + 1 < len(tempos) else fim_visivel
            juntar(tempos[i], max(prox, tempos[i]), 'sem_sinal' if prox - tempos[i] > BURACO else estado(p))
    return [{'de': _iso(a), 'ate': _iso(b), 'estado': e} for a, b, e in faixas]


def paradas(posicoes, tempos):
    """Velocidade 0 por pelo menos PARADA_MIN. Sem sinal no meio continua a mesma parada se o veículo voltou
    parado a menos de PARADA_MESMO_LUGAR_M (o tempo sem sinal fica em sem_sinal_min). dentro: a maioria das
    posições da parada dentro do cliente (None sem cliente); aberta: a última posição do período ainda é dela."""
    grupos, atual = [], None
    for i, p in enumerate(posicoes):
        parado = p['lat'] is not None and not p['vel']
        if parado and atual:
            ant = posicoes[atual[-1]]
            if (tempos[i] - tempos[atual[-1]] <= BURACO
                    or distancia_m(ant['lat'], ant['lon'], p['lat'], p['lon']) <= PARADA_MESMO_LUGAR_M):
                atual.append(i)
                continue
        if atual:
            grupos.append(atual)
        atual = [i] if parado else None
    if atual:
        grupos.append(atual)
    res = []
    for g in grupos:
        de, ate = tempos[g[0]], tempos[g[-1]]
        if ate - de < PARADA_MIN:
            continue
        ps = [posicoes[i] for i in g]
        refs = [x['ref'] for x in ps if x['ref']]
        com_cliente = [x['dentro'] for x in ps if x['dentro'] is not None]
        sem_sinal = sum((tempos[b] - tempos[a]).total_seconds() // 60
                        for a, b in zip(g, g[1:]) if tempos[b] - tempos[a] > BURACO)
        res.append({'de': _iso(de), 'ate': _iso(ate), 'min': int((ate - de).total_seconds() // 60),
                    'i_de': g[0], 'i_ate': g[-1], 'lat': ps[0]['lat'], 'lon': ps[0]['lon'],
                    'ref': max(refs, key=refs.count) if refs else None,
                    'dentro': (sum(com_cliente) * 2 > len(com_cliente)) if com_cliente else None,
                    'ign_desligada': any(x['ign'] is False for x in ps),
                    'sem_sinal_min': int(sem_sinal), 'aberta': g[-1] == len(posicoes) - 1})
    return res


def montar(cod, inicio, fim, agora, linhas, vizinhas, cliente, cercas, eventos, pontos=()):
    alvos = _alvos(cliente, cercas, poligonos(pontos))
    raio_ref = max((a['raio'] for a in alvos), default=0)
    cortado = len(linhas) > LIMITE_POSICOES
    posicoes = [_posicao(p, alvos, raio_ref) for p in linhas[:LIMITE_POSICOES]]
    dentro = [p['t'] for p in posicoes if p['dentro']]
    tempos = [p['DATA_HORA'] for p in linhas[:LIMITE_POSICOES]]
    buracos = []
    for a, b in zip(linhas, linhas[1:LIMITE_POSICOES]):
        if b['DATA_HORA'] - a['DATA_HORA'] > BURACO:
            buracos.append({'de': _iso(a['DATA_HORA']), 'ate': _iso(b['DATA_HORA']),
                            'min': int((b['DATA_HORA'] - a['DATA_HORA']).total_seconds() // 60)})
    nomes = {c['ID']: (c['NOME'] or f"cerca {c['ID']}").strip() for c in cercas}
    return {
        'placa': placa_exibicao(cod),
        'inicio': _iso(inicio),
        'fim': _iso(fim),
        'agora': _iso(agora),
        'cortado': cortado,
        'modo': 'distancia' if alvos else 'velocidade',
        'cliente': ({'cod': cliente['COD_PARCEIRO'], 'nome': (cliente['RAZAO_SOCIAL'] or '').strip()} if cliente else None),
        'alvos': [{'nome': a['nome'], 'tipo': a['tipo'], 'raio': round(a['raio']),
                   'forma': 'poligono' if a['poligono'] else 'circulo', 'lat': a['lat'], 'lon': a['lon'],
                   'poligono': [[round(x, 7), round(y, 7)] for x, y in a['poligono']] if a['poligono'] else None}
                  for a in alvos],
        'raio_ref': round(raio_ref),
        'posicoes': posicoes,
        'antes': _posicao(vizinhas['antes'], alvos, raio_ref) if vizinhas.get('antes') else None,
        'depois': _posicao(vizinhas['depois'], alvos, raio_ref) if vizinhas.get('depois') else None,
        'cerca_eventos': [{'cerca': nomes.get(e['CERCA_ID'], f"cerca {e['CERCA_ID']}"),
                           'entrada': _iso(e['DATA_ENTRADA']), 'saida': _iso(e['DATA_SAIDA'])} for e in eventos],
        'passagens': passagens(posicoes, tempos),
        'estados': estados(posicoes, tempos, inicio, min(fim, agora) if agora and agora > inicio else fim),
        'paradas': paradas(posicoes, tempos),
        'resumo': {
            'n': len(posicoes),
            'primeira_dentro': dentro[0] if dentro else None,
            'ultima_dentro': dentro[-1] if dentro else None,
            'buracos': buracos,
        },
    }
