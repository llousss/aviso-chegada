"""Testes da validação do catálogo (ferramentas/validar.py), em repositórios montados numa pasta temporária.

Os valores de "segredo" usados aqui são montados por concatenação, para este próprio arquivo não
cair na varredura de segredos do validar.py.
"""
import contextlib
import copy
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'ferramentas'))
import validar  # noqa: E402

SP = """-- Processa os alertas
CREATE OR ALTER FUNCTION [dbo].[FN_X] (@A INT)
RETURNS INT AS BEGIN RETURN @A END
GO
CREATE OR ALTER PROCEDURE [dbo].[SP_X]
AS
BEGIN
    SELECT dbo.FN_X(1);
END
GO
"""
TABELA = """IF OBJECT_ID(N'[dbo].[TB_X]', N'U') IS NULL
BEGIN
    CREATE TABLE [dbo].[TB_X] (ID INT NOT NULL);
END
GO
"""
TRIGGER = 'CREATE TRIGGER TR_X ON TB_X AFTER INSERT AS BEGIN SET NOCOUNT ON; END\nGO\n'
JOB = """USE msdb;
GO
DECLARE @jobId BINARY(16);
EXEC msdb.dbo.sp_add_job
    @job_name = N'JOB_X',
    @enabled = 1,
    @job_id = @jobId OUTPUT;
EXEC msdb.dbo.sp_add_jobstep @job_id = @jobId, @step_name = N'Passo', @command = N'EXEC dbo.SP_X;';
EXEC msdb.dbo.sp_add_jobschedule @job_id = @jobId, @name = N'A cada 5 min', @freq_type = 4;
EXEC msdb.dbo.sp_add_jobserver @job_id = @jobId, @server_name = N'(local)';
GO
"""

PROGRAMA = {
    'id': 'prog-x',
    'nome': 'Programa X',
    'descricao': 'Teste.',
    'situacao': 'teste',
    'banco': 'db_teste',
    'sistema_relacionado': None,
    'objetos': [
        {'tipo': 'tabela', 'nome': 'dbo.TB_X', 'script': {'caminho': 'sql/01_TB_X.sql'}, 'observacao': ''},
        {'tipo': 'funcao', 'nome': 'dbo.FN_X', 'script': {'caminho': 'sql/02_SP_X.sql'}, 'observacao': ''},
        {'tipo': 'procedure', 'nome': 'dbo.SP_X', 'script': {'caminho': 'sql/02_SP_X.sql'}, 'observacao': ''},
        {'tipo': 'trigger', 'nome': 'dbo.TR_X', 'script': {'caminho': 'sql/03_TR_X.sql'}, 'observacao': ''},
        {'tipo': 'job', 'nome': 'JOB_X', 'script': {'caminho': 'sql/04_JOB_X.sql'}, 'observacao': ''},
    ],
    'anexos': [{'arquivo': 'docs/fluxo.md', 'titulo': 'Fluxo', 'descricao': ''}],
    'observacoes': '',
    'atualizado_em': '2026-10-02T10:00:00-03:00',
}
CONFIG = {'banco': 'db_teste', 'padroes_descoberta': ['%X%'], 'ignorar': ['SP_DBA%']}
ALTERACAO = {
    'id': '2026-10-05-ajuste',
    'programa': 'prog-x',
    'objetos': [{'tipo': 'procedure', 'nome': 'dbo.SP_X', 'acao': 'alteracao', 'modify_date_antes': None}],
    'motivo': 'Ajuste.',
    'situacao': 'preparada',
    'chamado': None,
    'criada_em': '2026-10-05T09:00:00-03:00',
    'enviada_em': None,
    'aplicada_em': None,
}
PENDENCIAS = """# Pendências

## Jobs

| Job | Programa | Script completo | Pendência |
|---|---|---|---|
| `JOB_X` | prog-x | sim | — |
"""


def json2(dados):
    return json.dumps(dados, ensure_ascii=False, indent=2) + '\n'


class Base(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp(prefix='catalogo-sql-'))
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)
        self.prog = self.raiz / 'programas' / 'prog-x'
        self.escrever('config.json', json2(CONFIG))
        self.escrever('PENDENCIAS.md', PENDENCIAS)
        self.escrever('programas/prog-x/sql/01_TB_X.sql', TABELA)
        self.escrever('programas/prog-x/sql/02_SP_X.sql', SP)
        self.escrever('programas/prog-x/sql/03_TR_X.sql', TRIGGER)
        self.escrever('programas/prog-x/sql/04_JOB_X.sql', JOB)
        self.escrever('programas/prog-x/docs/fluxo.md', '# Fluxo\n')
        alt = 'programas/prog-x/alteracoes/2026-10-05-ajuste/'
        self.escrever(alt + 'alteracao.json', json2(ALTERACAO))
        self.escrever(alt + 'script.sql', SP)
        self.programa(PROGRAMA)

    def escrever(self, rel, conteudo):
        arq = self.raiz / rel
        arq.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(conteudo, bytes):
            arq.write_bytes(conteudo)
        else:
            arq.write_text(conteudo, encoding='utf-8', newline='\n')
        return arq

    def programa(self, dados, pasta='prog-x'):
        self.escrever(f'programas/{pasta}/programa.json', json2(dados) if isinstance(dados, dict) else dados)

    def mudar(self, funcao):
        dados = copy.deepcopy(PROGRAMA)
        funcao(dados)
        self.programa(dados)

    def validar(self):
        return validar.validar_repo(self.raiz)

    def assertErro(self, trecho, res=None):
        res = res or self.validar()
        self.assertTrue(any(trecho in e for e in res.erros), f'esperava erro com {trecho!r}; erros: {res.erros}')

    def assertSemErros(self, res=None):
        res = res or self.validar()
        self.assertEqual(res.erros, [])
        return res


class RepositorioValido(Base):
    def test_repositorio_minimo_passa(self):
        res = self.assertSemErros()
        self.assertEqual(res.programas, 1)
        self.assertEqual(res.objetos, 5)

    def test_main_retorna_0_e_1(self):
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(validar.main([str(self.raiz)]), 0)
            self.escrever('config.json', '{')
            self.assertEqual(validar.main([str(self.raiz)]), 1)
        self.assertIn('ERRO  config.json: JSON inválido', saida.getvalue())


class FormatoJson(Base):
    def test_json_invalido(self):
        self.programa('{"id": "prog-x",}')
        self.assertErro('JSON inválido')

    def test_bom(self):
        self.escrever('programas/prog-x/programa.json', b'\xef\xbb\xbf' + json2(PROGRAMA).encode('utf-8'))
        self.assertErro('BOM')

    def test_nao_utf8(self):
        self.escrever('programas/prog-x/programa.json', json2(PROGRAMA).replace('Teste.', 'Ação.').encode('cp1252'))
        self.assertErro('não é UTF-8')

    def test_recuo_de_4_espacos_passa_mas_impar_e_tab_nao(self):
        self.programa(json.dumps(PROGRAMA, ensure_ascii=False, indent=4))
        self.assertSemErros()
        self.programa(json2(PROGRAMA).replace('\n  "nome"', '\n   "nome"'))
        self.assertErro('múltiplos de 2')
        self.programa(json2(PROGRAMA).replace('\n  "nome"', '\n\t"nome"'))
        self.assertErro('tabulação')

    def test_chave_repetida(self):
        self.programa(json2(PROGRAMA).replace('"nome": "Programa X",', '"nome": "Programa X",\n  "nome": "Outro",'))
        self.assertErro('chave "nome" repetida')

    def test_crlf_passa(self):
        self.escrever('programas/prog-x/programa.json', json2(PROGRAMA).replace('\n', '\r\n').encode('utf-8'))
        self.assertSemErros()


class CamposDoPrograma(Base):
    def test_campo_obrigatorio(self):
        self.mudar(lambda d: d.pop('atualizado_em'))
        self.assertErro('faltam campos: atualizado_em')

    def test_id_diferente_da_pasta(self):
        self.mudar(lambda d: d.update(id='outro'))
        self.assertErro('diferente do nome da pasta')

    def test_pasta_fora_de_kebab_case(self):
        dados = dict(PROGRAMA, id='Prog_Y')
        self.programa(dados, pasta='Prog_Y')
        self.escrever('programas/Prog_Y/sql/01_TB_X.sql', TABELA)
        self.assertErro('kebab-case')

    def test_pasta_sem_programa_json(self):
        (self.raiz / 'programas' / 'vazio').mkdir()
        self.assertErro('sem programa.json')

    def test_situacao_e_tipo(self):
        self.mudar(lambda d: d.update(situacao='ativo'))
        self.assertErro('"situacao" inválida')
        self.mudar(lambda d: d['objetos'][0].update(tipo='table'))
        self.assertErro("tipo inválido em dbo.TB_X: 'table'")

    def test_nome_sem_esquema_e_duplicado(self):
        self.mudar(lambda d: d['objetos'][2].update(nome='SP_X'))
        self.assertErro('use esquema.nome')
        self.mudar(lambda d: d['objetos'].append(copy.deepcopy(d['objetos'][2])))
        self.assertErro('aparece duas vezes')

    def test_atualizado_em(self):
        self.mudar(lambda d: d.update(atualizado_em='02/10/2026'))
        self.assertErro('não é uma data ISO')
        self.mudar(lambda d: d.update(atualizado_em='2026-10-02T10:00:00'))
        self.assertErro('fuso -03:00')
        self.mudar(lambda d: d.update(atualizado_em='2026-10-02T13:00:00+00:00'))
        self.assertErro('fuso -03:00')

    def test_textos(self):
        self.mudar(lambda d: d.update(nome=' '))
        self.assertErro('"nome" precisa ser um texto não vazio')
        self.mudar(lambda d: d.update(sistema_relacionado=3))
        self.assertErro('"sistema_relacionado"')
        self.mudar(lambda d: d.update(objetos={}))
        self.assertErro('"objetos" precisa ser uma lista')


class CaminhoDoScript(Base):
    def caminho(self, valor, indice=0):
        self.mudar(lambda d: d['objetos'][indice].update(script={'caminho': valor}))

    def test_script_inexistente(self):
        self.caminho('sql/99_NAO_EXISTE.sql')
        self.assertErro('não encontrado: sql/99_NAO_EXISTE.sql')

    def test_caminhos_recusados(self):
        for valor, trecho in (('C:/x/a.sql', 'relativo'), ('/x/a.sql', 'relativo'), ('../outro/sql/a.sql', '".."'),
                              ('sql//a.sql', 'partes vazias'), ('.env/a.sql', 'começando com "."'),
                              ('sql/.oculto.sql', 'começando com "."'), ('sql/01_TB_X.txt', 'arquivo .sql')):
            with self.subTest(valor=valor):
                self.caminho(valor)
                self.assertErro(trecho)

    def test_barra_invertida_aceita(self):
        self.caminho('sql\\01_TB_X.sql')
        self.assertSemErros()

    def test_script_em_outro_repo_vira_aviso(self):
        self.mudar(lambda d: d['objetos'][0].update(script={'repo': 'empresa/outro-sistema', 'caminho': 'TB_X.sql'}))
        res = self.assertSemErros()
        self.assertTrue(any('empresa/outro-sistema' in a for a in res.avisos))
        self.mudar(lambda d: d['objetos'][0].update(script={'repo': 'outro-sistema', 'caminho': 'TB_X.sql'}))
        self.assertErro('"org/repositorio"')

    def test_script_null_so_fora_de_job(self):
        self.mudar(lambda d: d['objetos'][0].update(script=None))
        self.assertSemErros()
        self.mudar(lambda d: d['objetos'][4].update(script=None))
        self.assertErro('o job JOB_X precisa de "script"')

    def test_script_sem_caminho(self):
        self.mudar(lambda d: d['objetos'][0].update(script={}))
        self.assertErro('precisa ser um objeto com "caminho"')


class CreateDoObjeto(Base):
    def test_sem_create(self):
        self.escrever('programas/prog-x/sql/03_TR_X.sql', 'SELECT 1\nGO\n')
        self.assertErro('não tem o CREATE de dbo.TR_X')

    def test_create_em_comentario_ou_string_nao_conta(self):
        self.escrever('programas/prog-x/sql/03_TR_X.sql',
                      "-- CREATE TRIGGER TR_X\n/* CREATE TRIGGER dbo.TR_X /* aninhado */ */\nEXEC('CREATE TRIGGER TR_X')\n")
        self.assertErro('não tem o CREATE de dbo.TR_X')

    def test_so_alter(self):
        self.escrever('programas/prog-x/sql/03_TR_X.sql', 'ALTER TRIGGER [dbo].[TR_X] ON TB_X AFTER INSERT AS SELECT 1\n')
        self.assertErro('só tem ALTER')

    def test_tipo_diferente(self):
        self.mudar(lambda d: d['objetos'][1].update(tipo='view'))
        self.assertErro('cria dbo.FN_X como funcao')

    def test_esquema_colchetes_e_maiusculas(self):
        for sql in ('CREATE TRIGGER dbo.TR_X ON T AS SELECT 1', 'create   trigger [dbo] . [tr_x] on T as select 1',
                    'CREATE OR ALTER TRIGGER "dbo"."TR_X" ON T AS SELECT 1',
                    'CREATE TRIGGER [db_teste].[dbo].[TR_X] ON T AS SELECT 1'):
            with self.subTest(sql=sql):
                self.escrever('programas/prog-x/sql/03_TR_X.sql', sql + '\nGO\n')
                self.assertSemErros()

    def test_outro_esquema_nao_conta(self):
        self.escrever('programas/prog-x/sql/03_TR_X.sql', 'CREATE TRIGGER [rh].[TR_X] ON T AS SELECT 1\n')
        self.assertErro('não tem o CREATE de dbo.TR_X')

    def test_arquivos_utf16_e_cp1252(self):
        self.escrever('programas/prog-x/sql/03_TR_X.sql', b'\xff\xfe' + ('-- Ação\n' + TRIGGER).encode('utf-16-le'))
        self.assertSemErros()
        self.escrever('programas/prog-x/sql/03_TR_X.sql', ('-- Ação\n' + TRIGGER).encode('cp1252'))
        self.assertSemErros()


class Jobs(Base):
    def test_job_incompleto(self):
        self.escrever('programas/prog-x/sql/04_JOB_X.sql', JOB.replace('EXEC msdb.dbo.sp_add_jobserver', '-- EXEC msdb.dbo.sp_add_jobserver'))
        self.assertErro('falta: servidor (sp_add_jobserver)')

    def test_job_com_outro_nome(self):
        self.escrever('programas/prog-x/sql/04_JOB_X.sql', JOB.replace("N'JOB_X'", "N'JOB_Y'"))
        self.assertErro('o script cria JOB_Y')

    def test_job_name_fora_da_primeira_posicao_e_varios_jobs(self):
        outro = JOB.replace("N'JOB_X'", "N'JOB_Y'")
        texto = JOB.replace("    @job_name = N'JOB_X',\n    @enabled = 1,", "    @enabled = 1,\n    @job_name = N'JOB_X',")
        self.escrever('programas/prog-x/sql/04_JOB_X.sql', outro + texto)
        self.assertSemErros()

    def test_partes_de_outro_job_nao_contam(self):
        sem_partes = JOB.split('EXEC msdb.dbo.sp_add_jobstep')[0]
        outro = JOB.replace("N'JOB_X'", "N'JOB_Y'")
        self.escrever('programas/prog-x/sql/04_JOB_X.sql', sem_partes + '\nGO\n' + outro)
        self.assertErro('falta: passos (sp_add_jobstep); agenda (sp_add_jobschedule); servidor (sp_add_jobserver)')

    def test_job_incompleto_na_pendencia_vira_aviso(self):
        self.escrever('programas/prog-x/sql/04_JOB_X.sql', JOB.split('EXEC msdb.dbo.sp_add_jobstep')[0])
        self.escrever('PENDENCIAS.md', PENDENCIAS.replace('| prog-x | sim |', '| prog-x | não |'))
        res = self.assertSemErros()
        self.assertTrue(any('PENDENCIAS.md' in a for a in res.avisos))

    def test_pendencias_le_so_a_coluna_script_completo(self):
        texto = PENDENCIAS + '| `JOB_Z` | prog-z | **não** | gerar no SSMS |\n\n## Outras\n\n| `JOB_W` | a | não |\n'
        self.escrever('PENDENCIAS.md', texto)
        self.assertEqual(validar.jobs_pendentes(self.raiz), {'job_z'})


class Anexos(Base):
    def test_anexo_inexistente(self):
        self.mudar(lambda d: d['anexos'].append({'arquivo': 'docs/nao.pdf', 'titulo': 'X', 'descricao': ''}))
        self.assertErro('anexo não encontrado: docs/nao.pdf')

    def test_anexo_recusado(self):
        for valor, trecho in (('../x.md', '".."'), ('docs/.env', 'começando com "."'), ('C:/x.md', 'relativo')):
            with self.subTest(valor=valor):
                self.mudar(lambda d: d['anexos'].append({'arquivo': valor}))
                self.assertErro(trecho)

    def test_extensao_do_anexo(self):
        self.escrever('programas/prog-x/docs/desenho.svg', '<svg/>')
        self.mudar(lambda d: d['anexos'].append({'arquivo': 'docs/desenho.svg'}))
        self.assertErro('extensão não aceita')


class Config(Base):
    def test_config_ausente(self):
        (self.raiz / 'config.json').unlink()
        self.assertErro('config.json não existe')

    def test_config_invalido(self):
        self.escrever('config.json', json2(dict(CONFIG, ignorar='SP_DBA%')))
        self.assertErro('"ignorar" precisa ser uma lista de textos')
        self.escrever('config.json', json2(dict(CONFIG, banco='')))
        self.assertErro('"banco"')


class Alteracoes(Base):
    PASTA = 'programas/prog-x/alteracoes/2026-10-05-ajuste/'

    def alterar(self, **mudancas):
        self.escrever(self.PASTA + 'alteracao.json', json2(dict(ALTERACAO, **mudancas)))

    def test_campos(self):
        self.alterar(id='outro')
        self.assertErro('"id"')
        self.alterar(programa='prog-y')
        self.assertErro('"programa"')
        self.alterar(situacao='feita')
        self.assertErro('"situacao" inválida')
        self.alterar(objetos=[{'tipo': 'procedure', 'nome': 'dbo.SP_X', 'acao': 'mudanca'}])
        self.assertErro('"acao" inválida')
        self.alterar(aplicada_em='2026-10-05 10:00')
        self.assertErro('"aplicada_em" precisa ter o fuso -03:00')

    def test_sem_script(self):
        (self.raiz / self.PASTA / 'script.sql').unlink()
        self.assertErro('sem script.sql')

    def test_pasta_fora_do_padrao(self):
        self.escrever('programas/prog-x/alteracoes/ajuste/alteracao.json', json2(dict(ALTERACAO, id='ajuste')))
        self.escrever('programas/prog-x/alteracoes/ajuste/script.sql', SP)
        self.assertErro('<AAAA-MM-DD>-<slug>')


class Segredos(Base):
    def test_arquivos_proibidos(self):
        for nome in ('.env', 'ferramentas/.env.local', 'config-comum.env', 'credenciais.json', 'docs/credenciais-google.json'):
            with self.subTest(nome=nome):
                arq = self.escrever(nome, 'X=1\n')
                self.assertErro('não pode ir para o repositório')
                arq.unlink()

    def test_env_example_com_placeholder_passa(self):
        self.escrever('ferramentas/.env.example', 'DB_SERVER=IP,1433\nDB_USERNAME=usuario\nDB_PASS' + 'WORD=senha\n'
                      '# DB_PASS' + 'WORD=\nAPI_' + 'TOKEN=<seu token>\n')
        self.assertSemErros()

    def test_env_example_com_valor_real(self):
        self.escrever('ferramentas/.env.example', 'DB_PASS' + 'WORD=Abc@1234\n')
        self.assertErro('DB_PASSWORD com valor')

    def test_string_de_conexao(self):
        self.escrever('programas/prog-x/sql/05_LINK.sql', "SELECT * FROM OPENROWSET('SQLNCLI', 'Server=x;UID=" + "sa;P" + "WD=Abc123', 'SELECT 1')\n")
        res = self.validar()
        self.assertErro('UID= com valor', res)
        self.assertErro('PWD= com valor', res)

    def test_string_de_conexao_com_variaveis_passa(self):
        self.escrever('ferramentas/consulta.py',
                      'conn_str = f"DRIVER={driver};SERVER={server};UID={uid};P' + 'WD={pwd}"\n'
                      "pwd = os.environ.get('DB_" + "PASSWORD', '')\n")
        self.assertSemErros()

    def test_senha_literal(self):
        for texto in ("EXEC sp_addlinkedsrvlogin @rmtuser = N'u', @rmtpass" + "word = N'Abc123';\n",
                      "CREATE LOGIN x WITH PASS" + "WORD = 'Abc123'\n",
                      'cfg = {"se' + 'nha": "Abc123"}\n'):
            with self.subTest(texto=texto):
                arq = self.escrever('programas/prog-x/sql/05_X.sql', texto)
                self.assertErro('parece segredo')
                arq.unlink()

    def test_mencao_em_documentacao_passa(self):
        self.escrever('LEIAME.md', 'Nunca commitar `P' + 'WD=` nem `U' + 'ID=` (P' + 'WD=, U' + 'ID=).\n')
        self.assertSemErros()

    def test_chave_privada(self):
        self.escrever('docs/chave.txt', '-----BEGIN RSA ' + 'PRIVATE KEY-----\nabc\n')
        self.assertErro('chave privada')

    def test_binario_ignorado(self):
        self.escrever('programas/prog-x/docs/fluxo.png', b'\x89PNG\x00\x00P' + b'WD=abc')
        self.assertSemErros()


class RepositorioReal(unittest.TestCase):
    def test_validador_nao_acusa_a_si_mesmo(self):
        raiz = Path(__file__).resolve().parent.parent
        for arq in (raiz / 'ferramentas' / 'validar.py', Path(__file__)):
            with self.subTest(arquivo=arq.name):
                self.assertEqual(validar.segredos_no_texto(arq.read_text(encoding='utf-8')), [])

    def test_catalogo_deste_repositorio_passa(self):
        res = validar.validar_repo(Path(__file__).resolve().parent.parent)
        self.assertEqual(res.erros, [])
        self.assertEqual(res.programas, 2)


if __name__ == '__main__':
    unittest.main()
