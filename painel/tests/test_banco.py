import re

import banco

ESCRITA = re.compile(r'\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE|GRANT|REVOKE|DENY|'
                     r'BACKUP|RESTORE|DBCC|SHUTDOWN|KILL|INTO|OPENROWSET|OPENQUERY|SP_\w+|XP_\w+)\b', re.I)


def test_toda_consulta_e_select_sem_escrita():
    assert banco.CONSULTAS
    for sql in banco.CONSULTAS:
        assert sql.strip().upper().startswith('SELECT'), sql[:60]
        assert not ESCRITA.search(sql), ESCRITA.search(sql).group(0)
        assert ';' not in sql


def test_visitas_com_origem_so_quando_a_coluna_existe():
    assert 'C.ORIGEM_SAIDA' in banco._SQL_VISITAS_ORIGEM and 'ORIGEM_SAIDA' not in banco._SQL_VISITAS

    class Falsa(banco.Conexao):
        def __init__(self, tem):
            self.tem, self.usadas = tem, []

        def _ler(self, sql, *params):
            self.usadas.append(sql)
            return [{'origem': 10 if self.tem else None}] if sql is banco._SQL_TEM_ORIGEM else []

    for tem, esperada in ((True, banco._SQL_VISITAS_ORIGEM), (False, banco._SQL_VISITAS)):
        c = Falsa(tem)
        c.visitas(None, None, True)
        assert c.usadas[-1] is esperada


def test_emails_so_da_v2():
    for sql in (banco._SQL_EMAILS, banco._SQL_EMAIL_CONTEUDO):
        assert "ORIGEM LIKE 'ALERTA[_]RAIO[_]V2[_]%'" in sql


def test_consulta_fora_da_lista_e_recusada():
    c = banco.Conexao.__new__(banco.Conexao)
    try:
        c._ler('SELECT 1')
    except ValueError:
        return
    raise AssertionError('consulta livre deveria ser recusada')


def test_senha_com_ponto_e_virgula_nao_quebra_a_conexao(monkeypatch):
    monkeypatch.setenv('DB_PASSWORD', 'a;b}c')
    monkeypatch.setenv('DB_USERNAME', 'u')
    monkeypatch.setenv('DB_TRUSTED_CONNECTION', 'no')
    assert 'PWD={a;b}}c}' in banco._string_conexao()


def test_usuario_do_banco_aceita_db_user_do_config_comum(monkeypatch):
    monkeypatch.delenv('DB_USERNAME', raising=False)
    monkeypatch.setenv('DB_USER', 'comum')
    monkeypatch.setenv('DB_TRUSTED_CONNECTION', 'no')
    assert 'UID={comum}' in banco._string_conexao()
    monkeypatch.setenv('DB_USERNAME', 'proprio')
    assert 'UID={proprio}' in banco._string_conexao()


def test_perguntas_so_com_a_p26_no_banco():
    assert 'C.ID_PERGUNTA' in banco._SQL_VISITAS_PERGUNTA and 'C.ORIGEM_SAIDA' in banco._SQL_VISITAS_PERGUNTA
    assert 'TELEFONE' not in banco._SQL_PERGUNTAS and 'ERRO_ENVIO,' not in banco._SQL_PERGUNTAS

    class Falsa(banco.Conexao):
        def __init__(self, tem):
            self.tem, self.usadas = tem, []

        def _ler(self, sql, *params):
            self.usadas.append(sql)
            if sql is banco._SQL_AGORA:
                return [{'agora': None, 'log_id': 1, 'origem': 10, 'pergunta': 4 if self.tem else None}]
            return []

    com, sem = Falsa(True), Falsa(False)
    for c in (com, sem):
        c.agora()
        c.visitas(None, None, True)
        c.perguntas(None)
    assert com.usadas[1] is banco._SQL_VISITAS_PERGUNTA and com.usadas[2] is banco._SQL_PERGUNTAS
    assert sem.usadas[1] is banco._SQL_VISITAS_ORIGEM and len(sem.usadas) == 2


# --- P33: entrega/coleta programada (DATA_PROGRAMADA + FN_MINUTOS_CONTADOS_V2) ---
def test_consultas_da_p33_trocam_so_a_funcao_e_as_colunas():
    for antiga, nova in banco._PROGRAMADA.items():
        assert nova in banco.CONSULTAS and antiga in banco.CONSULTAS
        assert 'FN_MINUTOS_CONTADOS_V2' in nova and 'FN_MINUTOS_JANELA_V2' not in nova
        assert 'FN_MINUTOS_JANELA_V2' in antiga
        assert 'PELA_PROGRAMADA' in antiga or antiga is banco._SQL_INICIO_CONTAGEM
    nova = banco._PROGRAMADA[banco._SQL_VISITAS_PERGUNTA]
    assert 'C.DATA_PROGRAMADA, J.PELA_PROGRAMADA' in nova and 'CAST(NULL AS DATETIME)' not in nova
    assert 'ISNULL(C.DATA_SAIDA, GETDATE()), C.DATA_PROGRAMADA) J' in nova
    assert 'C.DATA_SAIDA, C.DATA_PROGRAMADA) J' in banco._PROGRAMADA[banco._SQL_SAIDAS_COBRADAS_ORIGEM]
    # sem a P33 no banco, as consultas de hoje trazem as duas colunas vazias (a tela não precisa saber)
    assert 'CAST(NULL AS DATETIME) AS DATA_PROGRAMADA, CAST(0 AS BIT) AS PELA_PROGRAMADA' in banco._SQL_VISITAS


class _FalsaP33(banco.Conexao):
    """Banco falso: `coluna`/`funcao` dizem se o SQL da P33 já foi aplicado."""

    def __init__(self, coluna, funcao=True):
        self.coluna, self.funcao, self.usadas = coluna, funcao, []

    def _ler(self, sql, *params):
        self.usadas.append((sql, params))
        r = {'programada': 8 if self.coluna else None, 'fn_programada': 123 if self.funcao else None}
        if sql is banco._SQL_AGORA:
            return [{'agora': None, 'log_id': 1, 'origem': 10, 'pergunta': 4, **r}]
        if sql is banco._SQL_TEM_PROGRAMADA:
            return [r]
        if sql is banco._SQL_TEM_ORIGEM:
            return [{'origem': None}]
        if sql in (banco._SQL_INICIO_CONTAGEM, banco._SQL_INICIO_CONTAGEM_PROGRAMADA):
            return [{'INICIO_CONTAGEM': 'inicio'}]
        return []


def test_visitas_sem_a_p33_usam_a_consulta_de_hoje(monkeypatch):
    monkeypatch.setattr(banco, '_programada_cache', None)
    for coluna, funcao in ((False, True), (True, False), (False, False)):
        c = _FalsaP33(coluna, funcao)
        c.agora()
        c.visitas(None, None, True)
        assert c.usadas[-1][0] is banco._SQL_VISITAS_PERGUNTA
    c = _FalsaP33(True)
    c.agora()
    c.visitas(None, None, True)
    assert c.usadas[-1][0] is banco._PROGRAMADA[banco._SQL_VISITAS_PERGUNTA]
    assert len(c.usadas) == 2  # a conferência foi junto com a hora do banco


def test_cobranca_confere_a_p33_uma_vez_a_cada_10_min(monkeypatch):
    monkeypatch.setattr(banco, '_programada_cache', None)
    relogio = [1000.0]
    monkeypatch.setattr(banco.time, 'monotonic', lambda: relogio[0])
    c = _FalsaP33(False)
    c.saidas_cobradas(None)
    assert [s for s, _ in c.usadas].count(banco._SQL_TEM_PROGRAMADA) == 1
    assert c.usadas[-1][0] is banco._SQL_SAIDAS_COBRADAS
    # outra conexão em menos de 10 min: não pergunta de novo, mesmo com o SQL aplicado nesse meio-tempo
    relogio[0] += 300
    c = _FalsaP33(True)
    c.saidas_cobradas(None)
    assert [s for s, _ in c.usadas].count(banco._SQL_TEM_PROGRAMADA) == 0
    assert c.usadas[-1][0] is banco._SQL_SAIDAS_COBRADAS
    # passados 10 min: confere de novo e passa para a função nova sem reiniciar o app
    relogio[0] += 301
    c = _FalsaP33(True)
    c.saidas_cobradas(None)
    assert [s for s, _ in c.usadas].count(banco._SQL_TEM_PROGRAMADA) == 1
    assert c.usadas[-1][0] is banco._PROGRAMADA[banco._SQL_SAIDAS_COBRADAS]


def test_inicio_contagem_passa_a_programada_so_com_a_p33(monkeypatch):
    monkeypatch.setattr(banco, '_programada_cache', None)
    c = _FalsaP33(False)
    assert c.inicio_contagem('chegada', 'saida', 'programada') == 'inicio'
    assert c.usadas[-1] == (banco._SQL_INICIO_CONTAGEM, ('chegada', 'saida'))
    monkeypatch.setattr(banco, '_programada_cache', None)
    c = _FalsaP33(True)
    c.inicio_contagem('chegada', 'saida', 'programada')
    assert c.usadas[-1] == (banco._SQL_INICIO_CONTAGEM_PROGRAMADA, ('chegada', 'saida', 'programada'))
    c.inicio_contagem('chegada', 'saida')  # sem programação: NULL (igual à função antiga)
    assert c.usadas[-1] == (banco._SQL_INICIO_CONTAGEM_PROGRAMADA, ('chegada', 'saida', None))
