"""Validação do catálogo de programas SQL (pasta sql/), sem banco e sem dependências (só a biblioteca padrão).

Roda no CI (.github/workflows/testes.yml) e à mão, antes de commitar:

    python ferramentas/validar.py            # valida a pasta sql/ (rodar de dentro dela)
    python ferramentas/validar.py <pasta>    # valida outra cópia (ex.: um worktree)

Confere o cadastro (programa.json) e os scripts, para que um caminho errado, um CREATE que não bate com o objeto
declarado ou um segredo apareça no pull request e não na hora de entregar o script à equipe de banco:

- config.json e todo programa.json: JSON UTF-8 (sem BOM), sem chave repetida, indentação de 2
  espaços; campos obrigatórios e valores permitidos (ver os exemplos em programas/);
- script.caminho e anexos[].arquivo: relativos, sem "..", sem partes começando com "." e existentes
  (script com "repo" mora em outro repositório e não é conferido aqui);
- o .sql de cada objeto tem o CREATE (ou CREATE OR ALTER) do objeto declarado; job: sp_add_job com o
  nome do job + sp_add_jobstep + sp_add_jobschedule + sp_add_jobserver (job sem script completo só
  passa se estiver na tabela "Jobs" do PENDENCIAS.md com "Script completo" diferente de "sim");
- alteracoes/<AAAA-MM-DD>-<slug>/alteracao.json: id, programa, situação, ação e script.sql;
- nenhum arquivo parece ter segredo (.env, credenciais*.json, senha, PWD ou UID com valor, chave privada).

Nunca conecta no banco nem executa SQL: só lê texto. Saída: uma linha por problema; código 1 se
houver erro.
"""
import fnmatch
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath

# ---------- regras do formato ----------

SITUACOES = ('producao', 'teste', 'desativado')
TIPOS = ('procedure', 'funcao', 'view', 'trigger', 'tabela', 'job')
SITUACOES_ALTERACAO = ('preparada', 'enviada', 'aplicada', 'cancelada')
ACOES_ALTERACAO = ('criacao', 'alteracao', 'exclusao')
RE_ID = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
TAM_ID = 60
RE_ID_ALTERACAO = re.compile(r'^\d{4}-\d{2}-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*$')
RE_NOME_OBJETO = re.compile(r'^[A-Za-z_][\w$#@]{0,127}\.[A-Za-z_][\w$#@]{0,127}$')
RE_NOME_JOB = re.compile(r'^[^\x00-\x1f\'"]{1,128}$')
RE_REPO = re.compile(r'^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$')
CAMPOS_PROGRAMA = ('id', 'nome', 'descricao', 'situacao', 'banco', 'sistema_relacionado', 'objetos',
                   'anexos', 'observacoes', 'atualizado_em')
EXT_ANEXO = ('png', 'jpg', 'jpeg', 'webp', 'gif', 'pdf', 'txt', 'md', 'sql', 'html', 'drawio')
FUSO = timedelta(hours=-3)

TIPO_DO_COMANDO = {'PROC': 'procedure', 'PROCEDURE': 'procedure', 'FUNCTION': 'funcao', 'VIEW': 'view',
                   'TRIGGER': 'trigger', 'TABLE': 'tabela'}


class Resultado:
    def __init__(self, raiz):
        self.raiz = Path(raiz)
        self.erros = []
        self.avisos = []
        self.programas = 0
        self.objetos = 0

    def _rel(self, caminho):
        try:
            return Path(caminho).resolve().relative_to(self.raiz.resolve()).as_posix()
        except ValueError:
            return str(caminho)

    def erro(self, caminho, msg):
        self.erros.append(f'{self._rel(caminho)}: {msg}')

    def aviso(self, caminho, msg):
        self.avisos.append(f'{self._rel(caminho)}: {msg}')


# ---------- leitura de texto e JSON ----------

def decodificar(dados):
    """Como o painel (sql_scripts.decodificar): UTF-16 com BOM, UTF-8 (com ou sem BOM) ou cp1252."""
    if dados.startswith((b'\xff\xfe', b'\xfe\xff')):
        return dados.decode('utf-16', 'replace')
    try:
        return dados.decode('utf-8-sig')
    except UnicodeDecodeError:
        return dados.decode('cp1252', 'replace')


def _sem_repetidas(pares):
    vistas = {}
    for chave, valor in pares:
        if chave in vistas:
            raise ValueError(f'chave "{chave}" repetida')
        vistas[chave] = valor
    return vistas


def ler_json(caminho, res):
    """Conteúdo do JSON ou None (com o erro registrado). Exige UTF-8 sem BOM e indentação de 2 espaços."""
    try:
        dados = Path(caminho).read_bytes()
    except OSError as e:
        res.erro(caminho, f'não foi possível ler ({e})')
        return None
    if dados.startswith(b'\xef\xbb\xbf'):
        res.erro(caminho, 'tem BOM no início; salve como UTF-8 sem BOM')
        dados = dados[3:]
    try:
        texto = dados.decode('utf-8')
    except UnicodeDecodeError as e:
        res.erro(caminho, f'não é UTF-8 ({e})')
        return None
    try:
        conteudo = json.loads(texto, object_pairs_hook=_sem_repetidas)
    except ValueError as e:
        res.erro(caminho, f'JSON inválido: {e}')
        return None
    for n, linha in enumerate(texto.splitlines(), 1):
        recuo = linha[:len(linha) - len(linha.lstrip(' \t'))]
        if '\t' in recuo:
            res.erro(caminho, f'linha {n}: recuo com tabulação (use 2 espaços)')
            break
        if len(recuo) % 2:
            res.erro(caminho, f'linha {n}: recuo de {len(recuo)} espaços (use múltiplos de 2)')
            break
    return conteudo


def caminho_relativo_ok(relativo):
    """Motivo do problema do caminho relativo, ou None se estiver ok (mesma regra do painel, mais
    nada de parte começando com "."; ver catalogo_sql.caminho_seguro e validar_objeto)."""
    if not isinstance(relativo, str) or not relativo.strip():
        return 'vazio'
    if '\x00' in relativo:
        return 'tem caractere nulo'
    rel = relativo.replace('\\', '/').strip()
    p = PurePosixPath(rel)
    if p.is_absolute() or ':' in rel or rel.startswith('/'):
        return 'precisa ser relativo à pasta do programa'
    if any(parte in ('..', '') for parte in rel.split('/')):
        return 'não pode ter ".." nem partes vazias'
    if any(parte.startswith('.') for parte in rel.split('/')):
        return 'não pode ter pasta/arquivo começando com "."'
    return None


def ext(nome):
    return nome.rsplit('.', 1)[-1].lower() if '.' in nome else ''


# ---------- SQL ----------

def _apagar(trecho):
    return re.sub(r'[^\n]', ' ', trecho)


def mascarar(texto, strings=True):
    """Texto do mesmo tamanho com comentários (-- e /* */ aninhados) e, com strings=True, o conteúdo
    das strings trocados por espaços. Identificadores entre [ ] e " " ficam como estão."""
    saida = []
    i, n = 0, len(texto)
    while i < n:
        c = texto[i]
        if c == '-' and texto.startswith('--', i):
            j = texto.find('\n', i)
            j = n if j < 0 else j
            saida.append(' ' * (j - i))
            i = j
        elif c == '/' and texto.startswith('/*', i):
            prof, j = 1, i + 2
            while j < n and prof:
                if texto.startswith('/*', j):
                    prof, j = prof + 1, j + 2
                elif texto.startswith('*/', j):
                    prof, j = prof - 1, j + 2
                else:
                    j += 1
            saida.append(_apagar(texto[i:j]))
            i = j
        elif c == "'":
            j = i + 1
            while j < n:
                if texto[j] == "'":
                    if j + 1 < n and texto[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            trecho = texto[i:j]
            saida.append("'" + _apagar(trecho[1:-1]) + "'" if strings and len(trecho) >= 2 and trecho.endswith("'")
                         else (_apagar(trecho) if strings else trecho))
            i = j
        elif c in '["':
            fecha = ']' if c == '[' else '"'
            j = i + 1
            while j < n:
                if texto[j] == fecha:
                    if j + 1 < n and texto[j + 1] == fecha:
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            saida.append(texto[i:j])
            i = j
        else:
            saida.append(c)
            i += 1
    return ''.join(saida)


_PARTE = r'(?:\[(?:[^\]]|\]\])+\]|"(?:[^"]|"")+"|[A-Za-z_@#][\w@$#]*)'
NOME_SQL = rf'{_PARTE}(?:\s*\.\s*{_PARTE}){{0,3}}'
_RE_PARTE = re.compile(_PARTE)
_RE_CRIA = re.compile(
    rf'\b(?:(CREATE)(?:\s+OR\s+(ALTER))?|(ALTER))\s+(PROCEDURE|PROC|FUNCTION|VIEW|TRIGGER|TABLE)\s+({NOME_SQL})', re.I)


def partes_nome(bruto):
    lista = []
    for p in _RE_PARTE.findall(bruto):
        if p.startswith('['):
            p = p[1:-1].replace(']]', ']')
        elif p.startswith('"'):
            p = p[1:-1].replace('""', '"')
        lista.append(p)
    return lista


def normalizar_nome(bruto, esquema_padrao='dbo'):
    """'X', '[dbo].[X]', 'db.dbo.X' -> 'dbo.X'. None para temporários (#x) e variáveis (@x)."""
    p = partes_nome(bruto)
    if not p or p[-1].startswith(('#', '@')):
        return None
    if len(p) == 1:
        return f'{esquema_padrao}.{p[0]}'
    return f'{p[-2] or esquema_padrao}.{p[-1]}'


def objetos_criados(texto):
    """CREATE/ALTER de procedure, função, view, trigger e tabela fora de comentários e strings:
    [{tipo, nome, comando}], comando 'create', 'create_or_alter' ou 'alter'."""
    achados = []
    for m in _RE_CRIA.finditer(mascarar(texto)):
        tipo = TIPO_DO_COMANDO[m.group(4).upper()]
        comando = 'alter' if m.group(3) else ('create_or_alter' if m.group(2) else 'create')
        nome = normalizar_nome(m.group(5))
        if nome:
            achados.append({'tipo': tipo, 'nome': nome, 'comando': comando})
    return achados


PROCS_JOB = ('sp_add_job', 'sp_add_jobstep', 'sp_add_jobschedule', 'sp_add_schedule', 'sp_add_jobserver')
_RE_EXEC_PROC = re.compile(rf'\bEXEC(?:UTE)?\s+(?:@\w+\s*=\s*)?({NOME_SQL})', re.I)


def jobs_do_script(texto):
    """[{nome, passos, agendas, servidor}] na ordem do script; cada passo/agenda/servidor pertence ao
    sp_add_job anterior (ordem do SSMS, como o painel lê)."""
    sem_coment = mascarar(texto, strings=False)
    jobs = []
    for m in _RE_EXEC_PROC.finditer(mascarar(texto)):
        proc = (partes_nome(m.group(1)) or [''])[-1].lower()
        if proc not in PROCS_JOB:
            continue
        if proc == 'sp_add_job':
            nome = None
            # @job_name pode não ser o primeiro parâmetro: procura até o fim do comando (próximo EXEC/GO).
            trecho = sem_coment[m.end():m.end() + 4000]
            corte = re.search(r'\bEXEC(?:UTE)?\b|^\s*GO\s*$', mascarar(trecho), re.I | re.M)
            trecho = trecho[:corte.start()] if corte else trecho
            for pm in re.finditer(r"@job_name\s*=\s*N?'((?:[^']|'')*)'", trecho, re.I):
                nome = pm.group(1).replace("''", "'")
                break
            jobs.append({'nome': nome, 'passos': 0, 'agendas': 0, 'servidor': False})
        elif not jobs:
            continue
        elif proc == 'sp_add_jobstep':
            jobs[-1]['passos'] += 1
        elif proc in ('sp_add_jobschedule', 'sp_add_schedule'):
            jobs[-1]['agendas'] += 1
        elif proc == 'sp_add_jobserver':
            jobs[-1]['servidor'] = True
    return jobs


def faltando_no_job(texto, nome_job):
    """Lista do que falta no script para criar o job (vazia = completo)."""
    jobs = jobs_do_script(texto)
    job = next((j for j in jobs if (j['nome'] or '').lower() == nome_job.lower()), None)
    if not job:
        outros = [j['nome'] for j in jobs if j['nome']]
        extra = f' (o script cria {", ".join(outros)})' if outros else ''
        return [f'criação do job "{nome_job}" (sp_add_job com @job_name){extra}']
    faltando = []
    if not job['passos']:
        faltando.append('passos (sp_add_jobstep)')
    if not job['agendas']:
        faltando.append('agenda (sp_add_jobschedule)')
    if not job['servidor']:
        faltando.append('servidor (sp_add_jobserver)')
    return faltando


def jobs_pendentes(raiz):
    """Jobs da tabela "Jobs" do PENDENCIAS.md cuja coluna "Script completo" não é "sim"."""
    try:
        texto = (Path(raiz) / 'PENDENCIAS.md').read_text(encoding='utf-8')
    except OSError:
        return set()
    pendentes, na_tabela, col_script = set(), False, None
    for linha in texto.splitlines():
        if linha.startswith('#'):
            na_tabela, col_script = linha.strip().lower() == '## jobs', None
            continue
        if not na_tabela or not linha.lstrip().startswith('|'):
            continue
        celulas = [c.strip() for c in linha.strip().strip('|').split('|')]
        if col_script is None:
            if any(c.lower() == 'script completo' for c in celulas):
                col_script = [c.lower() for c in celulas].index('script completo')
            continue
        if col_script >= len(celulas) or set(celulas[0]) <= set('-: '):
            continue
        nome = celulas[0].strip('`* ')
        if nome and celulas[col_script].strip('* ').lower() != 'sim':
            pendentes.add(nome.lower())
    return pendentes


# ---------- programa.json ----------

def _data_iso(valor, campo, caminho, res, obrigatorio=True):
    if valor is None and not obrigatorio:
        return
    if not isinstance(valor, str):
        res.erro(caminho, f'"{campo}" precisa ser uma data ISO em texto (ex.: 2026-10-02T10:00:00-03:00)')
        return
    try:
        data = datetime.fromisoformat(valor)
    except ValueError:
        res.erro(caminho, f'"{campo}" não é uma data ISO: {valor!r}')
        return
    if data.utcoffset() != FUSO:
        res.erro(caminho, f'"{campo}" precisa ter o fuso -03:00: {valor!r}')


def validar_script_objeto(obj, nome, tipo, pasta, arq, res, pendentes):
    s = obj.get('script')
    if s is None:
        if tipo == 'job':
            if nome.lower() in pendentes:
                res.aviso(arq, f'job {nome} sem script (pendência no PENDENCIAS.md)')
            else:
                res.erro(arq, f'o job {nome} precisa de "script" (o painel só conhece o job pelo script)')
        return
    if not isinstance(s, dict) or not isinstance(s.get('caminho'), str) or not s['caminho'].strip():
        res.erro(arq, f'"script" de {nome} precisa ser um objeto com "caminho"')
        return
    caminho = s['caminho']
    partes = caminho.replace('\\', '/').split('/')
    if ext(partes[-1]) != 'sql':
        res.erro(arq, f'"script.caminho" de {nome} precisa ser um arquivo .sql: {caminho!r}')
        return
    problema = caminho_relativo_ok(caminho)
    if problema:
        res.erro(arq, f'"script.caminho" de {nome} {problema}: {caminho!r}')
        return
    repo = s.get('repo')
    if repo is not None:
        if not isinstance(repo, str) or not RE_REPO.match(repo):
            res.erro(arq, f'"script.repo" de {nome} precisa ser "org/repositorio": {repo!r}')
        else:
            res.aviso(arq, f'{nome}: script em {repo} ({caminho}), não conferido aqui')
        return
    alvo = pasta.joinpath(*caminho.replace('\\', '/').split('/'))
    if not alvo.is_file():
        res.erro(arq, f'script de {nome} não encontrado: {caminho}')
        return
    texto = decodificar(alvo.read_bytes())
    if tipo == 'job':
        faltando = faltando_no_job(texto, nome)
        if faltando:
            msg = f'script do job {nome} ({caminho}) incompleto, falta: {"; ".join(faltando)}'
            if nome.lower() in pendentes:
                res.aviso(arq, msg + ' (pendência no PENDENCIAS.md)')
            else:
                res.erro(arq, msg)
        return
    achados = [o for o in objetos_criados(texto) if o['nome'].lower() == nome.lower()]
    if any(o['tipo'] == tipo and o['comando'] != 'alter' for o in achados):
        return
    if any(o['tipo'] == tipo for o in achados):
        res.erro(arq, f'{caminho} só tem ALTER de {nome}; o script precisa do CREATE (ou CREATE OR ALTER)')
    elif achados:
        res.erro(arq, f'{caminho} cria {nome} como {achados[0]["tipo"]}, mas o cadastro diz {tipo}')
    else:
        res.erro(arq, f'{caminho} não tem o CREATE de {nome} ({tipo})')


def validar_programa(pasta, res, pendentes):
    pasta = Path(pasta)
    pid = pasta.name
    arq = pasta / 'programa.json'
    if not RE_ID.match(pid) or len(pid) > TAM_ID:
        res.erro(pasta, f'pasta "{pid}" não está em kebab-case (ex.: aviso-chegada-v2)')
    if not arq.is_file():
        res.erro(pasta, 'pasta de programa sem programa.json')
        return
    res.programas += 1
    dados = ler_json(arq, res)
    if dados is None:
        return
    if not isinstance(dados, dict):
        res.erro(arq, 'não é um objeto JSON')
        return
    faltam = [c for c in CAMPOS_PROGRAMA if c not in dados]
    if faltam:
        res.erro(arq, f'faltam campos: {", ".join(faltam)}')
    if 'id' in dados and dados['id'] != pid:
        res.erro(arq, f'"id" ({dados["id"]!r}) é diferente do nome da pasta ({pid})')
    for campo in ('nome', 'banco'):
        if campo in dados and (not isinstance(dados[campo], str) or not dados[campo].strip()):
            res.erro(arq, f'"{campo}" precisa ser um texto não vazio')
    for campo in ('descricao', 'observacoes'):
        if campo in dados and not isinstance(dados[campo], str):
            res.erro(arq, f'"{campo}" precisa ser um texto')
    if 'situacao' in dados and dados['situacao'] not in SITUACOES:
        res.erro(arq, f'"situacao" inválida: {dados["situacao"]!r} (use {", ".join(SITUACOES)})')
    rel = dados.get('sistema_relacionado')
    if rel is not None and not isinstance(rel, str):
        res.erro(arq, '"sistema_relacionado" precisa ser texto ou null')
    if 'atualizado_em' in dados:
        _data_iso(dados['atualizado_em'], 'atualizado_em', arq, res)

    objetos = dados.get('objetos', [])
    if not isinstance(objetos, list):
        res.erro(arq, '"objetos" precisa ser uma lista')
        objetos = []
    vistos = set()
    for i, obj in enumerate(objetos, 1):
        if not isinstance(obj, dict):
            res.erro(arq, f'objeto {i} não é um objeto JSON')
            continue
        tipo, nome = obj.get('tipo'), obj.get('nome')
        if tipo not in TIPOS:
            res.erro(arq, f'tipo inválido em {nome or f"objeto {i}"}: {tipo!r} (use {", ".join(TIPOS)})')
            continue
        regra = RE_NOME_JOB if tipo == 'job' else RE_NOME_OBJETO
        if not isinstance(nome, str) or not regra.match(nome):
            dica = '' if tipo == 'job' else ' (use esquema.nome, ex.: dbo.SP_X)'
            res.erro(arq, f'nome inválido no objeto {i}: {nome!r}{dica}')
            continue
        chave = (tipo == 'job', nome.lower())
        if chave in vistos:
            res.erro(arq, f'{nome} aparece duas vezes em "objetos"')
            continue
        vistos.add(chave)
        if obj.get('observacao') is not None and not isinstance(obj.get('observacao'), str):
            res.erro(arq, f'"observacao" de {nome} precisa ser um texto')
        res.objetos += 1
        validar_script_objeto(obj, nome, tipo, pasta, arq, res, pendentes)

    anexos = dados.get('anexos', [])
    if not isinstance(anexos, list):
        res.erro(arq, '"anexos" precisa ser uma lista')
        anexos = []
    for i, a in enumerate(anexos, 1):
        if not isinstance(a, dict) or not isinstance(a.get('arquivo'), str):
            res.erro(arq, f'anexo {i} sem "arquivo"')
            continue
        arquivo = a['arquivo']
        problema = caminho_relativo_ok(arquivo)
        if problema:
            res.erro(arq, f'anexo {arquivo!r}: {problema}')
            continue
        if ext(arquivo) not in EXT_ANEXO:
            res.erro(arq, f'anexo {arquivo!r}: extensão não aceita (use {", ".join(EXT_ANEXO)})')
        if not pasta.joinpath(*arquivo.replace('\\', '/').split('/')).is_file():
            res.erro(arq, f'anexo não encontrado: {arquivo}')
        for campo in ('titulo', 'descricao'):
            if a.get(campo) is not None and not isinstance(a.get(campo), str):
                res.erro(arq, f'"{campo}" do anexo {arquivo} precisa ser um texto')

    alteracoes = pasta / 'alteracoes'
    if alteracoes.is_dir():
        for sub in sorted(p for p in alteracoes.iterdir() if p.is_dir()):
            validar_alteracao(sub, pid, res)


def validar_alteracao(pasta, pid, res):
    arq = pasta / 'alteracao.json'
    if not RE_ID_ALTERACAO.match(pasta.name):
        res.erro(pasta, 'pasta de alteração precisa ser <AAAA-MM-DD>-<slug> (slug em kebab-case)')
    if not arq.is_file():
        res.erro(pasta, 'pasta de alteração sem alteracao.json')
        return
    if not (pasta / 'script.sql').is_file():
        res.erro(pasta, 'pasta de alteração sem script.sql')
    dados = ler_json(arq, res)
    if dados is None:
        return
    if not isinstance(dados, dict):
        res.erro(arq, 'não é um objeto JSON')
        return
    if dados.get('id') != pasta.name:
        res.erro(arq, f'"id" ({dados.get("id")!r}) é diferente do nome da pasta ({pasta.name})')
    if dados.get('programa') != pid:
        res.erro(arq, f'"programa" ({dados.get("programa")!r}) é diferente do programa da pasta ({pid})')
    if dados.get('situacao') not in SITUACOES_ALTERACAO:
        res.erro(arq, f'"situacao" inválida: {dados.get("situacao")!r} (use {", ".join(SITUACOES_ALTERACAO)})')
    objetos = dados.get('objetos')
    if not isinstance(objetos, list) or not objetos:
        res.erro(arq, '"objetos" precisa ser uma lista com pelo menos um objeto')
        objetos = []
    for i, o in enumerate(objetos, 1):
        if not isinstance(o, dict):
            res.erro(arq, f'objeto {i} não é um objeto JSON')
            continue
        if o.get('tipo') not in TIPOS:
            res.erro(arq, f'tipo inválido no objeto {i}: {o.get("tipo")!r}')
        if not isinstance(o.get('nome'), str) or not o['nome'].strip():
            res.erro(arq, f'objeto {i} sem "nome"')
        if o.get('acao') not in ACOES_ALTERACAO:
            res.erro(arq, f'"acao" inválida no objeto {i}: {o.get("acao")!r} (use {", ".join(ACOES_ALTERACAO)})')
    for campo in ('criada_em', 'enviada_em', 'aplicada_em'):
        if dados.get(campo) is not None:
            _data_iso(dados[campo], campo, arq, res)


def validar_config(raiz, res):
    arq = Path(raiz) / 'config.json'
    if not arq.is_file():
        res.erro(arq, 'config.json não existe')
        return
    dados = ler_json(arq, res)
    if dados is None:
        return
    if not isinstance(dados, dict):
        res.erro(arq, 'não é um objeto JSON')
        return
    if not isinstance(dados.get('banco'), str) or not dados['banco'].strip():
        res.erro(arq, '"banco" precisa ser um texto não vazio')
    for chave in ('padroes_descoberta', 'ignorar'):
        valor = dados.get(chave)
        if not isinstance(valor, list) or not all(isinstance(v, str) and v.strip() for v in valor):
            res.erro(arq, f'"{chave}" precisa ser uma lista de textos')


# ---------- segredos ----------

ARQUIVOS_PROIBIDOS = ('.env', '.env.*', '*.env', 'credenciais*.json')
ARQUIVOS_PERMITIDOS = ('.env.example',)
EXT_BINARIO = {'pdf', 'png', 'jpg', 'jpeg', 'gif', 'webp', 'ico', 'bmp', 'zip', '7z', 'rar', 'gz', 'xlsx', 'xls',
               'docx', 'doc', 'pptx', 'exe', 'dll', 'pyc', 'mp4', 'mp3', 'woff', 'woff2', 'ttf'}
MAX_VARREDURA = 20 * 1024 * 1024

# Valores que são claramente exemplo (.env.example, documentação), não segredo.
_RE_PLACEHOLDER = re.compile(
    r'^(?:|<[^>]*>|\*+|x+|\.\.\.|\{[^}]*\}|\$\{?\w+\}?|%\w+%|\?|'
    r'senha|sua[_-]?senha|minha[_-]?senha|nova[_-]?senha|password|changeme|segredo|token|seu[_-]?token|'
    r'usuario|seu[_-]?usuario|null|none)$', re.I)
# PWD, UID, User ID ou Password com valor numa string de conexão (sem espaço em volta do sinal de igual).
_RE_CONEXAO = re.compile(r'(?<![\w@])(PWD|UID|User ID|Password)=([^;\'"`\s{}]*)', re.I)
# Senha entre aspas atribuída num SQL (@password = N'...'), Python (senha = '...') ou JSON ("senha": "...").
_RE_LITERAL = re.compile(
    r'(?<![\w@])@?["\']?(\w*?(?:password|passwd|senha|pwd|secret|api_?key))["\']?\s*[:=]\s*N?(["\'])([^"\'\n]*)\2',
    re.I)
# DB_PASSWORD (e afins) com valor numa linha de .env, também comentada.
_RE_ENV = re.compile(
    r'^\s*#?\s*(?:export\s+|set\s+)?([A-Z][A-Z0-9_]*(?:PASSWORD|PASSWD|SENHA|PWD|SECRET|TOKEN|API_KEY|APIKEY))'
    r'\s*=\s*(["\']?)([^\s"\'#(]*)\2\s*$')
_RE_CHAVE_PRIVADA = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----')


def arquivos_do_repo(raiz):
    """Arquivos que estão (ou entrariam) no git: rastreados + novos não ignorados. Sem git, a pasta toda."""
    raiz = Path(raiz)
    try:
        saida = subprocess.run(['git', '-C', str(raiz), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                               capture_output=True, check=True, timeout=60).stdout
        topo = subprocess.run(['git', '-C', str(raiz), 'rev-parse', '--show-toplevel'],
                              capture_output=True, check=True, timeout=60, text=True).stdout.strip()
        if Path(topo).resolve() == raiz.resolve():
            return [raiz / p for p in sorted(set(saida.decode('utf-8').split('\0'))) if p and (raiz / p).is_file()]
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        pass
    return sorted(p for p in raiz.rglob('*') if p.is_file() and '.git' not in p.relative_to(raiz).parts
                  and '__pycache__' not in p.relative_to(raiz).parts)


def segredos_no_texto(texto):
    """[(linha, descrição)] de trechos que parecem segredo."""
    achados = []
    for n, linha in enumerate(texto.splitlines(), 1):
        if _RE_CHAVE_PRIVADA.search(linha):
            achados.append((n, 'chave privada'))
        for m in _RE_CONEXAO.finditer(linha):
            if re.search(r'[^\W_]', m.group(2)) and not _RE_PLACEHOLDER.match(m.group(2)):
                achados.append((n, f'{m.group(1)}= com valor'))
        for m in _RE_LITERAL.finditer(linha):
            if not _RE_PLACEHOLDER.match(m.group(3).strip()):
                achados.append((n, f'{m.group(1)} com valor'))
        m = _RE_ENV.match(linha)
        if m and not _RE_PLACEHOLDER.match(m.group(3)):
            achados.append((n, f'{m.group(1)} com valor'))
    return achados


def validar_segredos(raiz, res):
    for arq in arquivos_do_repo(raiz):
        nome = arq.name.lower()
        if nome not in ARQUIVOS_PERMITIDOS and any(fnmatch.fnmatch(nome, p) for p in ARQUIVOS_PROIBIDOS):
            res.erro(arq, 'arquivo de configuração/credencial não pode ir para o repositório (.env, *.env, credenciais*.json)')
            continue
        if ext(nome) in EXT_BINARIO:
            continue
        try:
            dados = arq.read_bytes()[:MAX_VARREDURA]
        except OSError:
            continue
        if b'\x00' in dados[:8192] and not dados.startswith((b'\xff\xfe', b'\xfe\xff')):
            continue  # binário
        for linha, desc in segredos_no_texto(decodificar(dados)):
            res.erro(arq, f'linha {linha}: parece segredo ({desc}); nunca commitar senha ou login real')


# ---------- principal ----------

def validar_repo(raiz):
    raiz = Path(raiz)
    res = Resultado(raiz)
    validar_config(raiz, res)
    base = raiz / 'programas'
    if not base.is_dir():
        res.erro(base, 'pasta "programas" não existe')
    else:
        pendentes = jobs_pendentes(raiz)
        for pasta in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith('.')):
            validar_programa(pasta, res, pendentes)
    validar_segredos(raiz, res)
    return res


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    raiz = Path(argv[0]) if argv else Path(__file__).resolve().parent.parent
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass
    res = validar_repo(raiz)
    for a in res.avisos:
        print(f'AVISO {a}')
    for e in res.erros:
        print(f'ERRO  {e}')
    print(f'{res.programas} programa(s), {res.objetos} objeto(s) conferido(s): '
          f'{len(res.erros)} erro(s), {len(res.avisos)} aviso(s).')
    return 1 if res.erros else 0


if __name__ == '__main__':
    sys.exit(main())
