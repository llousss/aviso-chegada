"""Histórico de paradas de um veículo num período de até 31 dias: onde e por quanto tempo ficou parado. Sem acesso ao
banco (testável sem ODBC).

A parada é a mesma da tela Posição (posicoes.paradas: velocidade 0 por pelo menos 5 min). Cada parada ganha um local:

1. dentro de uma cerca (polígono da CERCA_VERTICES; sem polígono, o círculo da CERCA), com o cliente da cerca. Cerca da
   própria transportadora vira "base";
2. senão, dentro do raio do cadastro de um cliente (CLIENTES: ponto e RAIO_METROS). Fica como "cadastro", não "cliente": o
   cadastro tem também fornecedores, postos e pessoas físicas (a casa de um agregado, por exemplo);
3. senão, a referência do rastreador (REFERENCIA: "0.14KM A OSO DE PONTO - UF" ou "UF - CIDADE - RUA"), com o cliente
   cadastrado mais perto (até 1,5 km) só como pista.

E as visitas da V2 da placa que se sobrepõem à parada (o controle guarda 7 dias), que dizem a operação e o documento.
"""
import math
import re
from datetime import datetime, timedelta

import posicoes as pos

PERIODO_MAXIMO = timedelta(days=31)
LIMITE_POSICOES = 50000          # TOP 50001 no banco: a linha a mais indica período cortado
TOLERANCIA_CERCA_M = 30          # parado colado na borda da cerca (GPS oscila) ainda conta como dentro
RAIO_CADASTRO_PADRAO_M = 300     # cliente sem RAIO_METROS no cadastro
RAIO_CADASTRO_MIN_M, RAIO_CADASTRO_MAX_M = 100, 1000
PERTO_M = 1500                   # cliente mais perto mostrado como pista, fora de cerca e de raio
REF_PERTO_KM = 0.5               # referência do rastreador a até 500 m vira o nome do local
_GRADE = 0.02                    # graus (~2 km): grade para achar clientes perto sem olhar o cadastro inteiro
_BASE = re.compile(r'\bBASE\b', re.I)  # nome da cerca ou do cadastro: "BASE CIDADE A"
CODIGOS_BASE = {10001}           # cliente da própria transportadora no cadastro (código fictício)
_REF_PONTO = re.compile(r'^\s*(\d+(?:[.,]\d+)?)\s*KM\s+A\s+([NSLOE]{1,3})\s+DE\s+(.+?)\s*$', re.I)
_REF_RUA = re.compile(r'^\s*([A-Z]{2})\s+-\s+(.+?)\s+-\s+(.+?)\s*$')
_REF_UF = re.compile(r'^(.*?)\s+-\s+([A-Z]{2})$')


def _txt(v):
    return (v or '').strip() if isinstance(v, str) else (str(v).strip() if v is not None else '')


def referencia(texto):
    """REFERENCIA do rastreador em partes. '0.14KM A OSO DE POSTO EXEMPLO - SP' -> ponto/km/dir/uf;
    'SP - CIDADE A - R UM' -> uf/cidade/rua; outro formato -> só o texto."""
    texto = _txt(texto)
    if not texto:
        return None
    m = _REF_PONTO.match(texto)
    if m:
        ponto, uf = m.group(3), None
        mu = _REF_UF.match(ponto)
        if mu:
            ponto, uf = mu.group(1), mu.group(2)
        return {'texto': texto, 'tipo': 'ponto', 'km': float(m.group(1).replace(',', '.')), 'dir': m.group(2).upper(),
                'ponto': ponto.strip(), 'uf': uf}
    m = _REF_RUA.match(texto)
    if m:
        return {'texto': texto, 'tipo': 'rua', 'uf': m.group(1), 'cidade': m.group(2).strip(), 'rua': m.group(3).strip()}
    return {'texto': texto, 'tipo': 'outro'}


def _celula(lat, lon):
    return math.floor(lat / _GRADE), math.floor(lon / _GRADE)


class Localizador:
    """Diz onde fica um ponto: cerca, raio do cadastro de cliente ou nada (com o cliente mais perto)."""

    def __init__(self, cercas, pontos, clientes):
        polis = pos.poligonos(pontos)
        self.cercas = []
        for c in cercas or []:
            poli = polis.get(c['ID'])
            lat, lon = pos._coord(c.get('LATITUDE'), c.get('LONGITUDE'))
            if poli:
                lat, lon = sum(p[0] for p in poli) / len(poli), sum(p[1] for p in poli) / len(poli)
            if lat is None:
                continue
            raio = float(c.get('RAIO') or 0)
            alcance = max(pos.distancia_m(lat, lon, a, b) for a, b in poli) if poli else raio
            if alcance <= 0:
                continue
            nome, razsoc = _txt(c.get('NOME')) or f"cerca {c['ID']}", _txt(c.get('RAZAO_SOCIAL'))
            self.cercas.append({
                'id': c['ID'], 'nome': nome, 'lat': lat, 'lon': lon, 'raio': raio, 'poligono': poli,
                'alcance': alcance, 'base': bool(c.get('COD_PARCEIRO') in CODIGOS_BASE or _BASE.search(nome) or _BASE.search(razsoc)),
                'cliente': ({'cod': c['COD_PARCEIRO'], 'nome': razsoc} if c.get('COD_PARCEIRO') else None),
                'cidade': _txt(c.get('CIDADE')) or None, 'uf': _txt(c.get('ESTADO')) or None})
        self.grade = {}
        for c in clientes or []:
            lat, lon = pos._coord(c.get('LAT'), c.get('LON'))
            if lat is None:
                continue
            raio = float(c.get('RAIO_METROS') or 0) or RAIO_CADASTRO_PADRAO_M
            item = {'cod': c['COD_PARCEIRO'], 'nome': _txt(c.get('RAZAO_SOCIAL')), 'lat': lat, 'lon': lon,
                    'raio': min(RAIO_CADASTRO_MAX_M, max(RAIO_CADASTRO_MIN_M, raio)),
                    'cidade': _txt(c.get('CIDADE')) or None, 'uf': _txt(c.get('ESTADO')) or None}
            self.grade.setdefault(_celula(lat, lon), []).append(item)

    def _cerca(self, lat, lon):
        melhor = None
        graus = 1 / 111320  # metros -> graus de latitude (aprox.; só para descartar o que está longe)
        for c in self.cercas:
            folga = (c['alcance'] + TOLERANCIA_CERCA_M) * graus * 1.5
            if abs(lat - c['lat']) > folga or abs(lon - c['lon']) > folga / max(0.2, math.cos(math.radians(lat))):
                continue
            if c['poligono']:
                borda = pos.distancia_borda(lat, lon, c['poligono'])
            else:
                borda = pos.distancia_m(lat, lon, c['lat'], c['lon']) - c['raio']
            if borda <= TOLERANCIA_CERCA_M and (melhor is None or borda < melhor[0]):
                melhor = (borda, c)
        return melhor[1] if melhor else None

    def _clientes_perto(self, lat, lon):
        i, j = _celula(lat, lon)
        res = []
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for c in self.grade.get((i + di, j + dj), ()):
                    d = pos.distancia_m(lat, lon, c['lat'], c['lon'])
                    if d <= PERTO_M:
                        res.append((d, c))
        res.sort(key=lambda x: x[0])
        return res

    def onde(self, lat, lon):
        """{'tipo': base|cerca|cliente|None, ...} e o cliente mais perto (pista) quando não está em nenhum."""
        if lat is None:
            return {'tipo': None, 'perto': None}
        c = self._cerca(lat, lon)
        if c:
            return {'tipo': 'base' if c['base'] else 'cerca', 'chave': f"cerca:{c['id']}", 'nome': c['nome'],
                    'cliente': c['cliente'], 'cidade': c['cidade'], 'uf': c['uf'], 'perto': None}
        perto = self._clientes_perto(lat, lon)
        dentro = [(d, x) for d, x in perto if d <= x['raio']]
        if dentro:
            d, x = dentro[0]
            return {'tipo': 'base' if x['cod'] in CODIGOS_BASE or _BASE.search(x['nome']) else 'cliente', 'chave': f"cli:{x['cod']}",
                    'nome': x['nome'], 'cliente': {'cod': x['cod'], 'nome': x['nome']}, 'cidade': x['cidade'],
                    'uf': x['uf'], 'dist': round(d), 'perto': None}
        if perto:
            d, x = perto[0]
            return {'tipo': None, 'perto': {'cod': x['cod'], 'nome': x['nome'], 'dist': round(d),
                                            'cidade': x['cidade'], 'uf': x['uf']}}
        return {'tipo': None, 'perto': None}


def _mediana(valores):
    v = sorted(valores)
    n = len(v)
    return None if not n else (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2)


def _local(onde, ref, lat, lon):
    """Nome e chave (para agrupar) do local da parada."""
    if onde['tipo']:
        return {k: onde.get(k) for k in ('tipo', 'chave', 'nome', 'cliente', 'cidade', 'uf')}
    r = referencia(ref)
    if r and r['tipo'] == 'ponto' and r['km'] <= REF_PERTO_KM:
        return {'tipo': 'referencia', 'chave': f"ref:{r['ponto'].upper()}", 'nome': r['ponto'], 'cliente': None,
                'cidade': None, 'uf': r['uf']}
    if r and r['tipo'] == 'rua':
        rua = '' if r['rua'].upper() == 'SEM NOME' else r['rua']
        return {'tipo': 'endereco', 'chave': f"rua:{r['cidade'].upper()}|{rua.upper()}", 'nome': rua or r['cidade'],
                'cliente': None, 'cidade': r['cidade'] if rua else None, 'uf': r['uf']}
    if r and r['tipo'] == 'ponto':  # referência longe: não é o lugar, é "a 1,6 km de X" (e não agrupa com X)
        km = f"{r['km']:.1f}".replace('.', ',')
        return {'tipo': 'referencia', 'chave': f"ref-longe:{r['ponto'].upper()}", 'nome': f"A {km} km de {r['ponto']}",
                'cliente': None, 'cidade': None, 'uf': r['uf']}
    if lat is not None:
        return {'tipo': 'coordenada', 'chave': f'xy:{lat:.3f},{lon:.3f}', 'nome': f'{lat:.5f}, {lon:.5f}',
                'cliente': None, 'cidade': None, 'uf': None}
    return {'tipo': 'coordenada', 'chave': 'xy:?', 'nome': 'sem coordenada', 'cliente': None, 'cidade': None, 'uf': None}


def _visitas(visitas, de, ate, codcli):
    """Visitas da V2 desta parada. Só o horário não basta (a visita pode ficar aberta com o veículo já em outro
    lugar): vale se o local é do cliente da visita; senão, visita encerrada cobrindo a maior parte da parada, ou
    visita aberta cuja chegada cai na parada."""
    res = []
    for v in visitas:
        cheg, said = v['DATA_CHEGADA'], v['DATA_SAIDA']
        if not cheg or cheg > ate or (said is not None and said < de):
            continue
        if codcli is not None and v['COD_CLIENTE'] == codcli:
            vale = True
        elif said is not None:
            vale = (min(ate, said) - max(de, cheg)) * 2 >= (ate - de)
        else:
            vale = de - pos.BURACO <= cheg <= ate
        if vale:
            res.append({'id': v['ID'], 'codcli': v['COD_CLIENTE'], 'cliente': _txt(v['NOME_CLIENTE']),
                        'operacao': _txt(v['TIPO_OPERACAO']).lower() or None, 'manifesto': _txt(v['MANIFESTO']) or None,
                        'documentos': _txt(v['DOCUMENTOS']) or None, 'chegada': pos._iso(v['DATA_CHEGADA']),
                        'saida': pos._iso(v['DATA_SAIDA'])})
    return res


def _por_dia(faixas, inicio, fim):
    """Minutos andando, parado e sem sinal em cada dia do período (das faixas da linha do tempo)."""
    dias = {}
    d = inicio.replace(hour=0, minute=0, second=0, microsecond=0)
    while d < fim:
        dias[d.date().isoformat()] = {'dia': d.date().isoformat(), 'andando': 0, 'parado': 0, 'sem_sinal': 0}
        d += timedelta(days=1)
    for f in faixas:
        de, ate = datetime.fromisoformat(f['de']), datetime.fromisoformat(f['ate'])
        while de < ate:
            meia_noite = de.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            pedaco = min(ate, meia_noite)
            chave = de.date().isoformat()
            if chave in dias:
                est = f['estado'] if f['estado'] in ('andando', 'sem_sinal') else 'parado'
                dias[chave][est] += (pedaco - de).total_seconds() / 60
            de = pedaco
    return [{k: (round(v) if isinstance(v, float) else v) for k, v in x.items()} for x in dias.values()]


def montar(cod, inicio, fim, agora, linhas, geo, visitas):
    """geo = Localizador; visitas = linhas do controle da V2 desta placa no período."""
    cortado = len(linhas) > LIMITE_POSICOES
    linhas = linhas[:LIMITE_POSICOES]
    registros = [pos._posicao(p, [], 0) for p in linhas]
    tempos = [p['DATA_HORA'] for p in linhas]
    fim_visivel = min(fim, agora) if agora and agora > inicio else fim
    primeira_com_coord = next((i for i, p in enumerate(registros) if p['lat'] is not None), None)
    saida = []
    for p in pos.paradas(registros, tempos):
        de, ate = tempos[p['i_de']], tempos[p['i_ate']]
        trecho = [registros[i] for i in range(p['i_de'], p['i_ate'] + 1)
                  if registros[i]['lat'] is not None and not registros[i]['vel']]
        lat, lon = _mediana([x['lat'] for x in trecho]), _mediana([x['lon'] for x in trecho])
        onde = geo.onde(lat, lon)
        local = _local(onde, p['ref'], lat, lon)
        v2 = _visitas(visitas, de, ate, (local['cliente'] or {}).get('cod'))
        # cliente = cerca de cliente ou visita da V2 (as duas fontes da operação); cadastro = só perto do ponto do
        # cadastro de alguém (pode ser cliente sem cerca, fornecedor, posto ou a casa de um agregado)
        if local['tipo'] == 'base':
            categoria = 'base'
        elif local['tipo'] == 'cerca' or v2:
            categoria = 'cliente'
        else:
            categoria = 'cadastro' if local['tipo'] == 'cliente' else 'fora'
        saida.append({
            'de': p['de'], 'ate': p['ate'], 'min': p['min'], 'lat': lat, 'lon': lon,
            'local': local, 'perto': onde.get('perto'), 'ref': p['ref'], 'v2': v2, 'categoria': categoria,
            'ign_desligada': p['ign_desligada'], 'sem_sinal_min': p['sem_sinal_min'],
            # a última posição do período é desta parada e o período chega até agora: ainda está parado
            'aberta': bool(p['aberta'] and agora and fim >= agora - pos.BURACO and tempos[-1] >= agora - pos.BURACO),
            # a 1ª posição do período já era desta parada: ela começou antes do início pedido
            'comecou_antes': p['i_de'] == primeira_com_coord and de - inicio <= pos.BURACO,
            'pernoite': de.date() != ate.date(),
        })
    faixas = pos.estados(registros, tempos, inicio, fim_visivel)
    return {
        'placa': pos.placa_exibicao(cod),
        'inicio': pos._iso(inicio),
        'fim': pos._iso(fim),
        'agora': pos._iso(agora),
        'cortado': cortado,
        'n_posicoes': len(linhas),
        'paradas': saida,
        'sem_sinal': [{'de': f['de'], 'ate': f['ate']} for f in faixas if f['estado'] == 'sem_sinal'],
        'dias': _por_dia(faixas, inicio, fim_visivel),
        'ultima': ({'t': registros[-1]['t'], 'ref': registros[-1]['ref'], 'vel': registros[-1]['vel']}
                   if registros else None),
    }


# --- planilha Excel (Baixar planilha) ---
CATEGORIA_NOME = {'cliente': 'Cliente', 'cadastro': 'Endereço cadastrado', 'base': 'Base', 'fora': 'Fora de cliente'}
TIPO_NOME = {'cerca': 'Cerca do cliente', 'cliente': 'Endereço cadastrado', 'base': 'Base',
             'referencia': 'Referência do rastreador', 'endereco': 'Endereço pelo rastreador',
             'coordenada': 'Sem referência'}
_SEMANA = ['seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom']
_FORMULA = re.compile(r'^[=+\-@\t\r]')


def _dia_excel(minutos):
    """Minutos como fração de dia: no Excel, com o formato [h]:mm, soma e mostra como duração."""
    return round((minutos or 0) / 1440, 8)


def planilha(dados, indices, minimo, filtro, usuario, agora):
    """Bytes do .xlsx com as paradas escolhidas (índices em dados['paradas'], na ordem da tela) em 3 abas: Paradas,
    Por local e Por dia. Texto que viria do cadastro começando com = + - @ entra como texto, nunca como fórmula."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    escolhidas = sorted((dados['paradas'][i] for i in indices), key=lambda p: p['de'])
    wb = Workbook()
    negrito, titulo = Font(bold=True), Font(bold=True, size=14)
    cab_fill, cab_font = PatternFill('solid', fgColor='185FA5'), Font(bold=True, color='FFFFFF')
    cinza = Font(color='5F5E5A')
    periodo = f"{dados['inicio'][8:10]}/{dados['inicio'][5:7]}/{dados['inicio'][:4]} a " \
              f"{(datetime.fromisoformat(dados['fim']) - timedelta(days=1)):%d/%m/%Y}"

    def escrever(ws, linha, valores, fonte=None, formatos=None, formulas=False):
        for col, v in enumerate(valores, 1):
            c = ws.cell(row=linha, column=col, value=v)
            if isinstance(v, str) and _FORMULA.match(v) and not formulas:
                c.data_type = 's'  # texto do banco: nunca fórmula (só a linha de total, montada aqui, tem fórmula)
            if fonte:
                c.font = fonte
            if formatos and formatos.get(col):
                c.number_format = formatos[col]

    def topo(ws, nome):
        ws['A1'] = f"{nome} · {dados['placa']}"
        ws['A1'].font = titulo
        ws['A2'] = f"Período: {periodo} · paradas de {minimo} min ou mais" + (f" · filtro: {filtro}" if filtro else '')
        ws['A3'] = f"Gerada em {agora:%d/%m/%Y %H:%M} por {usuario} · posições do rastreador (GPS) · Auditoria de alertas"
        ws['A2'].font = ws['A3'].font = cinza
        return 5

    def tabela(ws, linha_cab, cabecalho, larguras, n_linhas):
        for col, (nome, largura) in enumerate(zip(cabecalho, larguras), 1):
            c = ws.cell(row=linha_cab, column=col, value=nome)
            c.font, c.fill = cab_font, cab_fill
            c.alignment = Alignment(vertical='center', wrap_text=True)
            ws.column_dimensions[get_column_letter(col)].width = largura
        ws.freeze_panes = ws.cell(row=linha_cab + 1, column=1)
        ws.auto_filter.ref = f"A{linha_cab}:{get_column_letter(len(cabecalho))}{linha_cab + max(n_linhas, 1)}"

    # aba 1: uma linha por parada
    ws = wb.active
    ws.title = 'Paradas'
    lin = topo(ws, 'Paradas do veículo')
    cab = ['Data', 'Dia', 'Início', 'Fim', 'Duração', 'Minutos', 'Categoria', 'Local', 'Tipo do local', 'Cliente',
           'Cód. cliente', 'Cidade', 'UF', 'Referência do rastreador', 'Cliente cadastrado mais perto', 'Distância (m)',
           'Visita V2', 'Operação', 'Documentos', 'Motor ligado', 'Sem sinal (min)', 'Observação', 'Latitude',
           'Longitude', 'Mapa']
    tabela(ws, lin, cab, [11, 6, 16, 16, 9, 9, 18, 34, 22, 34, 11, 16, 5, 40, 32, 11, 10, 11, 30, 11, 10, 30, 12, 12, 10],
           len(escolhidas))
    fmt = {1: 'dd/mm/yyyy', 3: 'dd/mm/yyyy hh:mm', 4: 'dd/mm/yyyy hh:mm', 5: '[h]:mm', 23: '0.0000000', 24: '0.0000000'}
    for p in escolhidas:
        lin += 1
        de, ate = datetime.fromisoformat(p['de']), datetime.fromisoformat(p['ate'])
        l, v2, perto = p['local'], p['v2'], p['perto']
        cliente = (l['cliente'] or {}).get('nome') or (v2[0]['cliente'] if v2 else None)
        codcli = (l['cliente'] or {}).get('cod') or (v2[0]['codcli'] if v2 else None)
        obs = [t for t, sim in (('parado agora', p['aberta']), ('já parado no início do período', p['comecou_antes']),
                                ('pernoite', p['pernoite'])) if sim]
        escrever(ws, lin, [
            de.date(), _SEMANA[de.weekday()], de, ate, _dia_excel(p['min']), p['min'], CATEGORIA_NOME[p['categoria']],
            l['nome'], TIPO_NOME.get(l['tipo'], l['tipo']), cliente, codcli, l.get('cidade'), l.get('uf'), p['ref'],
            perto['nome'] if perto else None, perto['dist'] if perto else None,
            ' '.join(str(x['id']) for x in v2) or None, ' '.join(x['operacao'] or '' for x in v2).strip() or None,
            ' | '.join(x['documentos'] for x in v2 if x['documentos']) or None,
            'não' if p['ign_desligada'] else 'sim', p['sem_sinal_min'] or 0, ', '.join(obs) or None,
            p['lat'], p['lon'], None], formatos=fmt)
        if p['lat'] is not None:
            c = ws.cell(row=lin, column=25, value='abrir')
            c.hyperlink = f"https://www.google.com/maps?q={p['lat']:.6f},{p['lon']:.6f}"
            c.font = Font(color='185FA5', underline='single')
    if escolhidas:
        lin += 1
        escrever(ws, lin, ['Total', None, None, None, f'=SUBTOTAL(9,E6:E{lin - 1})', f'=SUBTOTAL(9,F6:F{lin - 1})'],
                 fonte=negrito, formatos={5: '[h]:mm'}, formulas=True)

    # aba 2: soma por local
    ws = wb.create_sheet('Por local')
    lin = topo(ws, 'Onde ficou mais tempo')
    grupos = {}
    for p in escolhidas:
        g = grupos.setdefault(p['local']['chave'], {'p': p, 'min': 0, 'n': 0, 'cats': {}, 'primeira': p['de'],
                                                    'ultima': p['de']})
        g['min'] += p['min']
        g['n'] += 1
        g['cats'][p['categoria']] = g['cats'].get(p['categoria'], 0) + p['min']
        g['ultima'] = max(g['ultima'], p['de'])
    ordem = sorted(grupos.values(), key=lambda g: -g['min'])
    tabela(ws, lin, ['Local', 'Categoria', 'Tipo do local', 'Cliente', 'Cidade', 'UF', 'Paradas', 'Tempo parado',
                     'Minutos', 'Primeira', 'Última'], [36, 18, 22, 34, 16, 5, 9, 12, 9, 16, 16], len(ordem))
    for g in ordem:
        lin += 1
        l = g['p']['local']
        escrever(ws, lin, [l['nome'], CATEGORIA_NOME[max(g['cats'], key=g['cats'].get)], TIPO_NOME.get(l['tipo']),
                           (l['cliente'] or {}).get('nome'), l.get('cidade'), l.get('uf'), g['n'], _dia_excel(g['min']),
                           g['min'], datetime.fromisoformat(g['primeira']), datetime.fromisoformat(g['ultima'])],
                 formatos={8: '[h]:mm', 10: 'dd/mm/yyyy hh:mm', 11: 'dd/mm/yyyy hh:mm'})

    # aba 3: dia a dia (parada cortada na meia-noite, como a faixa da tela)
    ws = wb.create_sheet('Por dia')
    lin = topo(ws, 'Dia a dia')
    tabela(ws, lin, ['Dia', 'Dia da semana', 'Paradas (começaram no dia)', 'Parado', 'Em cliente', 'Na base',
                     'Fora de cliente', 'Rodando', 'Sem sinal', 'Parado (inclui paradas curtas)'],
           [11, 9, 14, 10, 10, 10, 12, 10, 10, 16], len(dados['dias']))
    for dia in dados['dias']:
        ini = datetime.fromisoformat(dia['dia'])
        fim = ini + timedelta(days=1)
        por_cat = {'cliente': 0, 'base': 0, 'fora': 0}
        n = 0
        for p in escolhidas:
            de, ate = datetime.fromisoformat(p['de']), datetime.fromisoformat(p['ate'])
            n += ini <= de < fim
            corte = (min(ate, fim) - max(de, ini)).total_seconds() / 60
            if corte > 0:
                por_cat['fora' if p['categoria'] == 'cadastro' else p['categoria']] += corte
        lin += 1
        escrever(ws, lin, [ini.date(), _SEMANA[ini.weekday()], n, _dia_excel(sum(por_cat.values())),
                           _dia_excel(por_cat['cliente']), _dia_excel(por_cat['base']), _dia_excel(por_cat['fora']),
                           _dia_excel(dia['andando']), _dia_excel(dia['sem_sinal']), _dia_excel(dia['parado'])],
                 formatos={1: 'dd/mm/yyyy', **{c: '[h]:mm' for c in range(4, 11)}})

    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()
