"""Quando a estadia começa a contar na cobrança (regra de negócio).

1. Regra da V2 (P25): o início vem pronto da função da V2 (INICIO_CONTAGEM): chegada entre 05:00 e 07:59 conta das
   08:00; domingo e segunda antes das 08:00 contam de segunda 08:00; senão, da chegada. P33 (25/11): chegada num dia
   anterior ao da entrega (descarga) / coleta (carga) programada conta das 08:00 do dia programado, a qualquer hora.
   A regra não é copiada para cá: para um horário informado à mão, o app pergunta à própria função
   (banco.Conexao.inicio_contagem, com a programada). Aqui só se reconhece o caso para explicar na tela.
2. Fim de semana (só na cobrança): chegada no sábado ou no domingo sem a entrega (descarga) / coleta (carga) programada
   para aquele fim de semana conta só de segunda 08:00. Sem programação achada no ERP, vale o mesmo (com aviso).
   Com a P33 os dois caminhos chegam ao mesmo ponto (sábado com entrega na segunda → segunda 08:00); com a entrega
   mais tarde (terça), vale a P33 (terça 08:00), que é depois de segunda 08:00.
3. Pausa da V2 no meio da estadia: de domingo 00:00 a segunda 08:00 não conta (nem estadia, nem pernoite).
"""
from datetime import datetime, time, timedelta

SABADO, DOMINGO = 5, 6


def mais_cedo(programadas):
    """A data programada mais cedo (None se nenhuma): é a que a V2 usa (P33)."""
    validas = [p for p in programadas if p]
    return min(validas) if validas else None


def pela_programada(chegada, inicio_v2, programada):
    """O início que a V2 devolveu é o adiamento da P33? (chegou num dia anterior ao programado e a contagem só começa
    nas 08:00 do dia programado ou depois, ex. segunda 08:00 quando o dia programado é domingo)."""
    return bool(programada and inicio_v2 and inicio_v2 > chegada and programada.date() > chegada.date()
                and inicio_v2 >= datetime.combine(programada.date(), time(8, 0)))


def segunda_8h(quando):
    """Segunda-feira 08:00 seguinte a um sábado/domingo."""
    return datetime.combine(quando.date() + timedelta(days=7 - quando.weekday()), datetime.min.time()) + timedelta(hours=8)


def programado_no_fim_de_semana(chegada, programadas):
    """Alguma data programada cai no sábado/domingo do fim de semana da chegada?"""
    sabado = chegada.date() - timedelta(days=chegada.weekday() - SABADO)
    return any(p and p.date() in (sabado, sabado + timedelta(days=1)) for p in programadas)


def inicio(chegada, inicio_v2, programadas, desde_chegada=False, nome_programacao='entrega', programada=None):
    """(início da contagem, explicação para a tela, aviso ou None).

    chegada: a chegada (da V2 ou ajustada); inicio_v2: INICIO_CONTAGEM da função da V2 para essa chegada (None = não
    veio); programadas: datas programadas (entrega na descarga, coleta na carga) dos documentos da visita;
    programada: a que a V2 usou (DATA_PROGRAMADA, P33); sem ela, a mais cedo de `programadas`."""
    if desde_chegada:
        return chegada, 'desde a chegada (exceção marcada na cobrança)', None
    aviso = None
    programada = programada or mais_cedo(programadas)
    if inicio_v2 is None:
        ini, motivo = chegada, 'desde a chegada'
        aviso = 'Sem o início da contagem da V2 para esta chegada: contando desde a chegada.'
    elif pela_programada(chegada, inicio_v2, programada):
        ini = inicio_v2
        motivo = (f'chegou antes da {nome_programacao} programada: conta das {inicio_v2:%H:%M} '
                  f'de {inicio_v2:%d/%m}')
    elif inicio_v2 > chegada:
        ini, motivo = inicio_v2, 'regra da V2: chegada entre 05h e 08h, ou domingo/segunda antes das 08h'
    else:  # a V2 conta desde a chegada (nunca antes dela)
        ini, motivo = chegada, 'desde a chegada'
    if chegada.weekday() in (SABADO, DOMINGO):
        # sem programação nos documentos do ERP, vale a que a V2 gravou (P33)
        validas = [p for p in programadas if p] or ([programada] if programada else [])
        if validas and programado_no_fim_de_semana(chegada, validas):
            motivo += f' ({nome_programacao} programada para o fim de semana)'
        else:
            segunda = segunda_8h(chegada)
            if segunda > ini:
                ini = segunda
                motivo = (f'chegou no fim de semana e a {nome_programacao} não estava programada para ele: '
                          'conta de segunda 08:00')
            if not validas:
                aviso = (f'Sem {nome_programacao} programada no ERP para os documentos: contando de segunda 08:00 '
                         'por ter chegado no fim de semana. Confira.')
    return ini, motivo, aviso


def pausas(ini, fim):
    """Janelas de domingo 00:00 a segunda 08:00 que cruzam [ini, fim]."""
    if not ini or not fim or fim <= ini:
        return []
    domingo = datetime.combine(ini.date() - timedelta(days=(ini.weekday() - DOMINGO) % 7), datetime.min.time())
    janelas = []
    while domingo < fim:
        janela = (domingo, domingo + timedelta(hours=32))
        if janela[1] > ini:
            janelas.append(janela)
        domingo += timedelta(days=7)
    return janelas
