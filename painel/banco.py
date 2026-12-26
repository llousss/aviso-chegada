"""Leitura do banco do ERP. Único arquivo do app que conecta no banco.

O login é compartilhado com outros sistemas e PODE gravar. A garantia de "só leitura" é deste módulo:

- Toda consulta é uma constante _SQL_* deste arquivo, registrada em CONSULTAS. tests/test_banco.py
  confere que todas são SELECT e não têm comando de escrita. Nenhuma rota recebe SQL do navegador.
- Valores entram só como parâmetro (?), nunca concatenados.
- Conexão curta (abre, lê, fecha), autocommit, timeout de login e de consulta e APP=auditoria-alerta-raio
  (aparece no sp_who/Activity Monitor do DBA).
- Só lê o que é da V2: o controle, o log de execução, a função de minutos e os e-mails da fila com
  ORIGEM ALERTA_RAIO_V2_* (o filtro fica dentro da consulta, inclusive na leitura do HTML do e-mail).
- A view do painel GR (VW_ENTREGAS) não é lida: é pesada e já é lida pela SP a cada 5 min.
- WITH (NOLOCK) em tudo: a tela nunca segura a SP (o job) nem o robô de envio; uma leitura suja só dura até a
  próxima atualização.

Chaves DB_* padrão dos sistemas internos. Valores nunca vão para log nem para a tela.
"""
import logging
import os
import time

try:
    import pyodbc
except ImportError:  # sem a dependência, a tela mostra o erro
    pyodbc = None

log = logging.getLogger('auditoria.banco')

TIMEOUT_LOGIN = 10
TIMEOUT_CONSULTA = 20
APP = 'auditoria-alerta-raio'

_SQL_AGORA = """
SELECT GETDATE() AS agora, OBJECT_ID(N'dbo.LOG_EXECUCAO_AVISO_V2', N'U') AS log_id,
       COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'ORIGEM_SAIDA') AS origem,
       COL_LENGTH('dbo.PERGUNTA_MOTORISTA_V2', 'ID_VISITA') AS pergunta,
       COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'DATA_PROGRAMADA') AS programada,
       OBJECT_ID(N'dbo.FN_MINUTOS_CONTADOS_V2') AS fn_programada
"""

# P33 (25/11): coluna DATA_PROGRAMADA no controle + função FN_MINUTOS_CONTADOS_V2(@INI, @FIM, @PROGRAMADA). O painel
# pode estar no ar antes do SQL: sem as duas no banco, valem as consultas de hoje (DATA_PROGRAMADA nula e
# PELA_PROGRAMADA 0). Para as leituras que não passam por agora() (cobrança), a resposta fica guardada por 10 min.
_SQL_TEM_PROGRAMADA = """
SELECT COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'DATA_PROGRAMADA') AS programada,
       OBJECT_ID(N'dbo.FN_MINUTOS_CONTADOS_V2') AS fn_programada
"""
RECHECAR_PROGRAMADA = 600  # segundos

# Visitas do dia (chegada ou saída no dia) e, com o último parâmetro = 1, também todas as que ainda estão sem saída.
# Tempo contado pela própria função da SP (chegada entre 05h e 08h a partir das 08h; dom. 00h–seg. 08h não conta;
# P33: chegada antes do dia da entrega/coleta programada conta das 08h desse dia): a regra não é copiada para o Python.
# CERCA_ABERTA: mesma trava da saída na SP (registro aberto na cerca do cliente desde 12 h antes da chegada).
_SQL_VISITAS = """
SELECT C.ID, C.MANIFESTO, C.COD_VEICULO, C.TIPO_OPERACAO, C.COD_PAGADOR, C.NOME_PAGADOR, C.COD_CLIENTE, C.NOME_CLIENTE,
       C.DATA_CHEGADA, C.DATA_SAIDA, C.ALERTA_CHEGADA, C.ALERTA_1H, C.ALERTA_2H, C.ALERTA_3H, C.ALERTA_SAIDA,
       C.DOCUMENTOS, C.NOTAS_FISCAIS, C.NUM_OT, C.EMAIL_DESTINO, C.ANOTACAO, C.DATA_INCLUSAO,
       J.MINUTOS AS MINUTOS_CONTADOS, J.INICIO_CONTAGEM,
       CAST(NULL AS DATETIME) AS DATA_PROGRAMADA, CAST(0 AS BIT) AS PELA_PROGRAMADA,
       CASE WHEN ISNULL(C.ALERTA_SAIDA, 'P') = 'P' AND EXISTS (
                SELECT 1
                FROM VEICULOS V WITH (NOLOCK)
                INNER JOIN CERCA_PASSAGENS H WITH (NOLOCK) ON H.VEICULO = V.COD_VEICULO
                INNER JOIN CERCA CR WITH (NOLOCK) ON CR.ID = H.CERCA_ID
                WHERE V.PLACA_VEICULO = C.COD_VEICULO AND CR.COD_PARCEIRO = C.COD_CLIENTE
                  AND H.DATA_SAIDA IS NULL
                  AND H.DATA_ENTRADA >= DATEADD(HOUR, -12, C.DATA_CHEGADA))
            THEN 1 ELSE 0 END AS CERCA_ABERTA
FROM CONTROLE_AVISO_CHEGADA_V2 C WITH (NOLOCK)
CROSS APPLY dbo.FN_MINUTOS_JANELA_V2(C.DATA_CHEGADA, ISNULL(C.DATA_SAIDA, GETDATE())) J
WHERE (C.DATA_CHEGADA >= ? AND C.DATA_CHEGADA < ?)
   OR (C.DATA_SAIDA >= ? AND C.DATA_SAIDA < ?)
   OR (? = 1 AND ISNULL(C.ALERTA_SAIDA, 'P') = 'P')
"""
# ORIGEM_SAIDA (DOC, VIEW, GPS, DUPLICADA) chegou com a P23 (13/10): sem a coluna no banco, a consulta antiga continua
_SQL_VISITAS_ORIGEM = _SQL_VISITAS.replace('C.DATA_INCLUSAO,', 'C.DATA_INCLUSAO, C.ORIGEM_SAIDA,', 1)
_SQL_TEM_ORIGEM = """
SELECT COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'ORIGEM_SAIDA') AS origem
"""
# P26 (18/11): a pergunta ao motorista a cada hora (HORA, MINUTOS_PRAZO, ID_VISITA). O controle aponta para a pergunta
# da visita (ID_PERGUNTA, desde a P24); sem as colunas no banco, a tela segue sem as perguntas.
_SQL_VISITAS_PERGUNTA = _SQL_VISITAS_ORIGEM.replace('C.ORIGEM_SAIDA,', 'C.ORIGEM_SAIDA, C.ID_PERGUNTA,', 1)

# Perguntas criadas desde a chegada mais antiga da tela (a pergunta nasce depois da chegada). Sem telefone (LGPD) e sem o
# texto do erro da Meta: só se a pergunta foi substituída pela da hora seguinte.
_SQL_PERGUNTAS = """
SELECT P.ID, P.ID_VISITA, P.HORA, P.STATUS, P.NOME_MOTORISTA, P.DATA_ENVIO, P.MINUTOS_PRAZO, P.RESPOSTA,
       P.ORIGEM_RESPOSTA, P.DATA_RESPOSTA, P.DATA_INCLUSAO,
       CASE WHEN P.ERRO_ENVIO LIKE N'%substituída pela pergunta da hora seguinte%' THEN 1 ELSE 0 END AS SUBSTITUIDA
FROM dbo.PERGUNTA_MOTORISTA_V2 P WITH (NOLOCK)
WHERE P.DATA_INCLUSAO >= ?
"""

# Sem CONTEUDO (HTML pesado): só carrega na prévia de um e-mail.
_SQL_EMAILS = """
SELECT F.ID, F.EMAIL, F.ASSUNTO, F.ORIGEM, F.STATUS, F.DATA_INCLUSAO
FROM FILA_EMAILS F WITH (NOLOCK)
WHERE F.ORIGEM LIKE 'ALERTA[_]RAIO[_]V2[_]%' AND F.DATA_INCLUSAO >= ?
"""

_SQL_EMAIL_CONTEUDO = """
SELECT F.ID, F.ASSUNTO, F.CONTEUDO
FROM FILA_EMAILS F WITH (NOLOCK)
WHERE F.ID = ? AND F.ORIGEM LIKE 'ALERTA[_]RAIO[_]V2[_]%'
"""

# ~25 h de execuções (uma a cada 5 min).
_SQL_LOG = """
SELECT TOP (300) L.ID, L.INICIO, L.FIM, L.GRUPOS, L.EMAILS, L.ERROS, L.ERRO
FROM dbo.LOG_EXECUCAO_AVISO_V2 L WITH (NOLOCK)
ORDER BY L.ID DESC
"""

# --- posições do rastreador (POSICOES_RASTREADOR: uma a cada ~1,5 min; COD_VEICULO = placa sem hífen) ---
# Busca pelo índice IX_POSICOES_VEICULO_DATA (COD_VEICULO, DATA_HORA). TOP 2001: o app limita a janela a 24 h (~1.000 posições);
# a linha a mais só avisa que a janela veio cortada.
_SQL_POSICOES = """
SELECT TOP (2001) V.DATA_HORA, V.LAT, V.LON, V.IGNICAO, V.VELOCIDADE, V.REFERENCIA
FROM POSICOES_RASTREADOR V WITH (NOLOCK)
WHERE V.COD_VEICULO = ? AND V.DATA_HORA >= ? AND V.DATA_HORA <= ?
ORDER BY V.DATA_HORA
"""

# Posição mais próxima antes do início e depois do fim da janela (para "sem posição nesse período").
_SQL_POSICOES_VIZINHAS = """
SELECT * FROM (
    SELECT TOP (1) 'antes' AS LADO, V.DATA_HORA, V.LAT, V.LON, V.IGNICAO, V.VELOCIDADE, V.REFERENCIA
    FROM POSICOES_RASTREADOR V WITH (NOLOCK)
    WHERE V.COD_VEICULO = ? AND V.DATA_HORA < ? AND V.DATA_HORA >= ?
    ORDER BY V.DATA_HORA DESC) A
UNION ALL
SELECT * FROM (
    SELECT TOP (1) 'depois' AS LADO, V.DATA_HORA, V.LAT, V.LON, V.IGNICAO, V.VELOCIDADE, V.REFERENCIA
    FROM POSICOES_RASTREADOR V WITH (NOLOCK)
    WHERE V.COD_VEICULO = ? AND V.DATA_HORA > ? AND V.DATA_HORA <= ?
    ORDER BY V.DATA_HORA) D
"""

# Cercas (círculos) e ponto/raio do cadastro do cliente, para medir a distância.
_SQL_CERCAS = """
SELECT CR.ID, CR.NOME, CR.RAIO, CR.LATITUDE, CR.LONGITUDE
FROM CERCA CR WITH (NOLOCK)
WHERE CR.COD_PARCEIRO = ? AND CR.LATITUDE IS NOT NULL AND CR.LONGITUDE IS NOT NULL
"""

# Polígono de cada cerca do cliente (CERCA_VERTICES, em ORDEM; a SP usa o mesmo polígono na saída pelo GPS, P23).
# Ponto 0/0 é cadastro incompleto e fica de fora; cerca com menos de 3 pontos fica só com o círculo.
_SQL_CERCA_PONTOS = """
SELECT CP.CERCA_ID, CP.ORDEM, CP.LATITUDE, CP.LONGITUDE
FROM CERCA_VERTICES CP WITH (NOLOCK)
INNER JOIN CERCA CR WITH (NOLOCK) ON CR.ID = CP.CERCA_ID
WHERE CR.COD_PARCEIRO = ? AND NOT (CP.LATITUDE = 0 AND CP.LONGITUDE = 0)
ORDER BY CP.CERCA_ID, CP.ORDEM, CP.ID
"""

_SQL_CLIENTE_GEO = """
SELECT CLI.COD_PARCEIRO, CLI.RAZAO_SOCIAL, CLI.LAT, CLI.LON, CLI.RAIO_METROS
FROM CLIENTES CLI WITH (NOLOCK)
WHERE CLI.COD_PARCEIRO = ?
"""

# Entradas e saídas registradas pela cerca (as oficiais, que a SP usa), dentro da janela.
_SQL_CERCA_EVENTOS = """
SELECT H.CERCA_ID, H.DATA_ENTRADA, H.DATA_SAIDA
FROM CERCA_PASSAGENS H WITH (NOLOCK)
INNER JOIN CERCA CR WITH (NOLOCK) ON CR.ID = H.CERCA_ID
WHERE H.VEICULO = ? AND CR.COD_PARCEIRO = ?
  AND H.DATA_ENTRADA <= ? AND (H.DATA_SAIDA IS NULL OR H.DATA_SAIDA >= ?)
  AND H.DATA_ENTRADA >= DATEADD(DAY, -30, ?)  -- registro aberto esquecido há meses não entra
ORDER BY H.DATA_ENTRADA
"""

# --- histórico de paradas (paradas.py) ---
# Posições de um veículo num período de até 31 dias (mesmo índice COD_VEICULO+DATA_HORA). TOP 50001: a linha
# a mais só avisa que o período veio cortado.
_SQL_POSICOES_PERIODO = """
SELECT TOP (50001) V.DATA_HORA, V.LAT, V.LON, V.IGNICAO, V.VELOCIDADE, V.REFERENCIA
FROM POSICOES_RASTREADOR V WITH (NOLOCK)
WHERE V.COD_VEICULO = ? AND V.DATA_HORA >= ? AND V.DATA_HORA <= ?
ORDER BY V.DATA_HORA
"""

# Todas as cercas (com o cliente e a cidade) e todos os pontos dos polígonos, para dizer em que cliente cada parada
# aconteceu. Tabelas pequenas; o app guarda por 1 h.
_SQL_CERCAS_TODAS = """
SELECT CR.ID, CR.NOME, CR.RAIO, CR.LATITUDE, CR.LONGITUDE, CR.COD_PARCEIRO, CLI.RAZAO_SOCIAL, MUN.DESCRICAO AS CIDADE, MUN.ESTADO
FROM CERCA CR WITH (NOLOCK)
LEFT JOIN CLIENTES CLI WITH (NOLOCK) ON CLI.COD_PARCEIRO = CR.COD_PARCEIRO
LEFT JOIN MUNICIPIOS MUN WITH (NOLOCK) ON MUN.COD_MUNICIPIO = CLI.COD_MUNICIPIO
"""

_SQL_CERCA_PONTOS_TODOS = """
SELECT CP.CERCA_ID, CP.ORDEM, CP.LATITUDE, CP.LONGITUDE
FROM CERCA_VERTICES CP WITH (NOLOCK)
WHERE NOT (CP.LATITUDE = 0 AND CP.LONGITUDE = 0)
ORDER BY CP.CERCA_ID, CP.ORDEM, CP.ID
"""

# Clientes com coordenada no cadastro: parada fora de cerca, perto do ponto do cadastro. Guardado por 1 h.
_SQL_CLIENTES_GEO_TODOS = """
SELECT CLI.COD_PARCEIRO, CLI.RAZAO_SOCIAL, CLI.LAT, CLI.LON, CLI.RAIO_METROS, MUN.DESCRICAO AS CIDADE, MUN.ESTADO
FROM CLIENTES CLI WITH (NOLOCK)
LEFT JOIN MUNICIPIOS MUN WITH (NOLOCK) ON MUN.COD_MUNICIPIO = CLI.COD_MUNICIPIO
WHERE CLI.LAT IS NOT NULL AND CLI.LON IS NOT NULL AND NOT (CLI.LAT = 0 AND CLI.LON = 0)
"""

# Visitas da V2 da placa que se sobrepõem ao período (o controle guarda 7 dias). Placa como no controle (ABC-1D23).
_SQL_VISITAS_PLACA = """
SELECT C.ID, C.COD_CLIENTE, C.NOME_CLIENTE, C.TIPO_OPERACAO, C.MANIFESTO, C.DOCUMENTOS, C.DATA_CHEGADA, C.DATA_SAIDA,
       C.ALERTA_SAIDA
FROM CONTROLE_AVISO_CHEGADA_V2 C WITH (NOLOCK)
WHERE C.COD_VEICULO = ? AND C.DATA_CHEGADA <= ? AND (C.DATA_SAIDA IS NULL OR C.DATA_SAIDA >= ?)
ORDER BY C.DATA_CHEGADA
"""

# --- cobrança de estadia (cobrancas.py) ---
# Saídas cobradas da V2 ('E' = e-mail de saída enviado, mais de 3 h contadas). O controle só guarda 7 dias: o app copia
# cada uma para o arquivo local de cobranças (dados/cobrancas.db) na primeira leitura.
_SQL_SAIDAS_COBRADAS = """
SELECT C.ID, C.MANIFESTO, C.COD_VEICULO, C.TIPO_OPERACAO, C.COD_PAGADOR, C.NOME_PAGADOR, C.COD_CLIENTE, C.NOME_CLIENTE,
       C.DATA_CHEGADA, C.DATA_SAIDA, C.DOCUMENTOS, C.NOTAS_FISCAIS, C.NUM_OT, J.MINUTOS AS MINUTOS_CONTADOS,
       J.INICIO_CONTAGEM, CAST(NULL AS DATETIME) AS DATA_PROGRAMADA, CAST(0 AS BIT) AS PELA_PROGRAMADA
FROM CONTROLE_AVISO_CHEGADA_V2 C WITH (NOLOCK)
CROSS APPLY dbo.FN_MINUTOS_JANELA_V2(C.DATA_CHEGADA, C.DATA_SAIDA) J
WHERE C.ALERTA_SAIDA = 'E' AND C.DATA_SAIDA IS NOT NULL AND C.DATA_SAIDA >= ?
"""
_SQL_SAIDAS_COBRADAS_ORIGEM = _SQL_SAIDAS_COBRADAS.replace('C.NUM_OT,', 'C.NUM_OT, C.ORIGEM_SAIDA,', 1)

# Documento da planilha: as mesmas consultas do sistema Estadia (ESTADIA\db.py), mais o pagador (COD_PAGADOR, chave do
# cadastro de taxas) e a filial/série do documento (para ler as notas do documento certo, em vez de filial 1 série 3
# / filial 1 série A1 fixas como no Estadia). TOP (1): o número do CT-e/OST vem do texto DOCUMENTOS da V2, sem filial;
# fica o emitido/entregue mais recente.
_SQL_ESTADIA_CTE = """
SELECT TOP (1) c.NUM_CTE, c.COD_FILIAL, c.SERIE_CTE, c.PLACA, c.COD_REMETENTE, c.LOCAL_COLETA, c.MUNICIPIO_COLETA, c.DATA_CADASTRO, c.COD_DESTINATARIO, c.FRETE_PESO,
       c.FRETE_TOTAL, c.COD_PAGADOR, pag_cli.RAZAO_SOCIAL AS PAG_NOME, c.PLACA_REBOQUE, vei.COD_FROTA, fro.DESCRICAO AS FROTA,
       rem_cli.RAZAO_SOCIAL AS REM_NOME, rem_mun.DESCRICAO AS CIDADE_COLETA, rem_mun.ESTADO AS UF_COLETA,
       ter_cli.RAZAO_SOCIAL AS LOCAL_COLETA_NOME,
       des_cli.RAZAO_SOCIAL AS DES_NOME, des_mun.DESCRICAO AS DES_CIDADE, des_mun.ESTADO AS DES_UF
FROM CONHECIMENTOS c WITH (NOLOCK)
LEFT JOIN CLIENTES rem_cli WITH (NOLOCK) ON c.COD_REMETENTE = rem_cli.COD_PARCEIRO
LEFT JOIN MUNICIPIOS rem_mun WITH (NOLOCK) ON c.MUNICIPIO_COLETA = rem_mun.COD_MUNICIPIO
LEFT JOIN CLIENTES ter_cli WITH (NOLOCK) ON c.LOCAL_COLETA = ter_cli.COD_PARCEIRO
LEFT JOIN CLIENTES des_cli WITH (NOLOCK) ON c.COD_DESTINATARIO = des_cli.COD_PARCEIRO
LEFT JOIN MUNICIPIOS des_mun WITH (NOLOCK) ON des_cli.COD_MUNICIPIO = des_mun.COD_MUNICIPIO
LEFT JOIN CLIENTES pag_cli WITH (NOLOCK) ON c.COD_PAGADOR = pag_cli.COD_PARCEIRO
LEFT JOIN VEICULOS vei WITH (NOLOCK) ON vei.COD_VEICULO = c.PLACA
LEFT JOIN FROTAS fro WITH (NOLOCK) ON fro.COD_FROTA = vei.COD_FROTA
WHERE c.NUM_CTE = ?
ORDER BY CASE WHEN c.SITUACAO IN ('E', 'D') THEN 0 ELSE 1 END, c.DATA_CADASTRO DESC
"""
_SQL_ESTADIA_NFC = """
SELECT n.NOTA_FISCAL, n.NUM_OT, p.DESCRICAO AS DESCRICAO_PRODUTO, p.PALLET
FROM CONHECIMENTO_NOTAS n WITH (NOLOCK)
JOIN PRODUTOS p WITH (NOLOCK) ON n.COD_PRODUTO = p.COD_PRODUTO
WHERE n.NUM_CTE = ? AND n.SERIE_CTE = ? AND n.COD_FILIAL = ?
"""
_SQL_ESTADIA_OST = """
SELECT TOP (1) o.CODIGO, o.COD_FILIAL, o.SERIE_OS, o.PLACA, o.COD_REMETENTE, o.LOCAL_COLETA, o.DATA_CADASTRO, o.COD_DESTINATARIO, o.FRETE_PESO, o.FRETE_TOTAL,
       o.COD_PAGADOR, pag_cli.RAZAO_SOCIAL AS PAG_NOME, o.PLACA_REBOQUE, vei.COD_FROTA, fro.DESCRICAO AS FROTA,
       rem_cli.RAZAO_SOCIAL AS REM_NOME, rem_cli.COD_MUNICIPIO AS REM_CODMUN, rem_mun.DESCRICAO AS CIDADE_COLETA, rem_mun.ESTADO AS UF_COLETA,
       ter_cli.RAZAO_SOCIAL AS LOCAL_COLETA_NOME,
       des_cli.RAZAO_SOCIAL AS DES_NOME, des_mun.DESCRICAO AS DES_CIDADE, des_mun.ESTADO AS DES_UF
FROM ORDENS_SERVICO o WITH (NOLOCK)
LEFT JOIN CLIENTES rem_cli WITH (NOLOCK) ON o.COD_REMETENTE = rem_cli.COD_PARCEIRO
LEFT JOIN MUNICIPIOS rem_mun WITH (NOLOCK) ON rem_cli.COD_MUNICIPIO = rem_mun.COD_MUNICIPIO
LEFT JOIN CLIENTES ter_cli WITH (NOLOCK) ON o.LOCAL_COLETA = ter_cli.COD_PARCEIRO
LEFT JOIN CLIENTES des_cli WITH (NOLOCK) ON o.COD_DESTINATARIO = des_cli.COD_PARCEIRO
LEFT JOIN MUNICIPIOS des_mun WITH (NOLOCK) ON des_cli.COD_MUNICIPIO = des_mun.COD_MUNICIPIO
LEFT JOIN CLIENTES pag_cli WITH (NOLOCK) ON o.COD_PAGADOR = pag_cli.COD_PARCEIRO
LEFT JOIN VEICULOS vei WITH (NOLOCK) ON vei.COD_VEICULO = o.PLACA
LEFT JOIN FROTAS fro WITH (NOLOCK) ON fro.COD_FROTA = vei.COD_FROTA
WHERE o.CODIGO = ?
ORDER BY CASE WHEN o.SITUACAO IN ('E', 'D', 'B') THEN 0 ELSE 1 END, o.DATA_CADASTRO DESC
"""
_SQL_ESTADIA_IOS = """
SELECT i.NOTA_FISCAL, i.NUM_OT, p.DESCRICAO AS DESCRICAO_PRODUTO, p.PALLET
FROM ORDEM_SERVICO_ITENS i WITH (NOLOCK)
JOIN PRODUTOS p WITH (NOLOCK) ON i.COD_PRODUTO = p.COD_PRODUTO
WHERE i.NUM_OS = ? AND i.FILIAL_OS = ? AND i.SERIE_OS = ?
"""

# Início da contagem pela regra da V2 (P25) para um horário informado à mão na tela: a regra fica só na função da SP.
_SQL_INICIO_CONTAGEM = """
SELECT J.INICIO_CONTAGEM
FROM dbo.FN_MINUTOS_JANELA_V2(?, ?) J
"""
# P33: a mesma pergunta com a entrega/coleta programada (NULL = sem programação, igual à antiga)
_SQL_INICIO_CONTAGEM_PROGRAMADA = """
SELECT J.INICIO_CONTAGEM, J.PELA_PROGRAMADA
FROM dbo.FN_MINUTOS_CONTADOS_V2(?, ?, ?) J
"""

# Programação de carga do documento (PROGRAMACOES_CARGA.DATA_COLETA_PROG = coleta programada, DATA_ENTREGA_PROG = entrega programada), para a regra de
# fim de semana da cobrança. Caminho da view do painel: documento → PV (DOCUMENTO_PROGRAMACAO tipo 'V') → programação (DOCUMENTO_PROGRAMACAO 'V'→'C');
# alguns CT-es ligam direto na programação (DOCUMENTO_PROGRAMACAO 'C'→'C'). Programação inativa/cancelada não conta.
_SQL_PROGRAMACAO = """
SELECT TOP (1) X.COD_FILIAL, X.CODIGO, X.DATA_COLETA_PROG, X.DATA_ENTREGA_PROG
FROM (
    SELECT 0 AS ORDEM, PRC.COD_FILIAL, PRC.CODIGO, PRC.DATA_COLETA_PROG, PRC.DATA_ENTREGA_PROG
    FROM DOCUMENTO_PROGRAMACAO D1 WITH (NOLOCK)
    INNER JOIN DOCUMENTO_PROGRAMACAO D2 WITH (NOLOCK) ON D2.FILIAL_DOC = D1.FILIAL_PROG AND D2.NUM_DOC = D1.NUM_PROG
                                      AND D2.TIPO_DOC = 'V' AND D2.TIPO_PROG = 'C'
    INNER JOIN PROGRAMACOES_CARGA PRC WITH (NOLOCK) ON PRC.COD_FILIAL = D2.FILIAL_PROG AND PRC.CODIGO = D2.NUM_PROG
    WHERE D1.TIPO_DOC = ? AND D1.TIPO_PROG = 'V' AND D1.FILIAL_DOC = ? AND D1.SERIE_DOC = ? AND D1.NUM_DOC = ?
      AND NOT (PRC.SITUACAO IN ('I', 'C'))
    UNION ALL
    SELECT 1 AS ORDEM, PRC.COD_FILIAL, PRC.CODIGO, PRC.DATA_COLETA_PROG, PRC.DATA_ENTREGA_PROG
    FROM DOCUMENTO_PROGRAMACAO D1 WITH (NOLOCK)
    INNER JOIN PROGRAMACOES_CARGA PRC WITH (NOLOCK) ON PRC.COD_FILIAL = D1.FILIAL_PROG AND PRC.CODIGO = D1.NUM_PROG
    WHERE D1.TIPO_DOC = ? AND D1.TIPO_PROG = 'C' AND D1.FILIAL_DOC = ? AND D1.SERIE_DOC = ? AND D1.NUM_DOC = ?
      AND NOT (PRC.SITUACAO IN ('I', 'C'))
) X
ORDER BY X.ORDEM, X.CODIGO DESC
"""

# Frotas do cadastro de veículos (VEICULOS.COD_FROTA → FROTAS), para ligar cada uma a toco/truck/carreta na tela.
_SQL_FROTAS = """
SELECT F.COD_FROTA, F.DESCRICAO
FROM FROTAS F WITH (NOLOCK)
"""

# Busca de cliente no ERP para o cadastro de taxas: pelo nome ou pelo código, com a cidade e quantos CT-es ele pagou
# nos últimos 90 dias (para saber qual dos vários códigos do mesmo cliente está em uso).
_SQL_BUSCA_CLIENTES = """
SELECT TOP (20) CLI.COD_PARCEIRO, CLI.RAZAO_SOCIAL, MUN.DESCRICAO AS CIDADE, MUN.ESTADO,
       (SELECT COUNT(*) FROM CONHECIMENTOS C WITH (NOLOCK)
        WHERE C.COD_PAGADOR = CLI.COD_PARCEIRO AND C.DATA_CADASTRO >= DATEADD(DAY, -90, GETDATE())) AS CTES_90D
FROM CLIENTES CLI WITH (NOLOCK)
LEFT JOIN MUNICIPIOS MUN WITH (NOLOCK) ON MUN.COD_MUNICIPIO = CLI.COD_MUNICIPIO
WHERE CLI.RAZAO_SOCIAL LIKE ? OR CLI.COD_PARCEIRO = ?
ORDER BY CTES_90D DESC, CLI.RAZAO_SOCIAL
"""

# Contatos "ALERTA CARGA/DESCARGA (EMAIL)" (CLIENTE_CONTATOS.COD_TIPO_CONTATO = 8) dos pagadores, com o mesmo filtro da SP V2: a SP só usa
# esses contatos quando o manifesto tem mais de um pagador (sem contato → e-mail padrão). Lista de códigos separada por
# vírgula (STRING_SPLIT), para uma ida só ao banco.
_SQL_CONTATOS_ALERTA = """
SELECT CT.COD_PARCEIRO, LTRIM(RTRIM(CT.EMAIL)) AS EMAIL, MAX(LTRIM(RTRIM(CT.NOME_CONTATO))) AS NOME
FROM CLIENTE_CONTATOS CT WITH (NOLOCK)
WHERE CT.COD_TIPO_CONTATO = 8 AND CT.SITUACAO = 'A' AND ISNULL(CT.INATIVO, 'N') = 'N' AND CT.EMAIL LIKE '%_@_%'
  AND CT.COD_PARCEIRO IN (SELECT TRY_CAST(value AS INT) FROM STRING_SPLIT(?, ','))
GROUP BY CT.COD_PARCEIRO, LTRIM(RTRIM(CT.EMAIL))
ORDER BY CT.COD_PARCEIRO, EMAIL
"""


def _com_programada(sql):
    """Versão P33 de uma consulta do controle: a função nova com C.DATA_PROGRAMADA e as duas colunas de verdade."""
    nulas = 'CAST(NULL AS DATETIME) AS DATA_PROGRAMADA, CAST(0 AS BIT) AS PELA_PROGRAMADA'
    for fim in ('ISNULL(C.DATA_SAIDA, GETDATE())', 'C.DATA_SAIDA'):
        antiga = f'dbo.FN_MINUTOS_JANELA_V2(C.DATA_CHEGADA, {fim}) J'
        if antiga in sql:
            nova = f'dbo.FN_MINUTOS_CONTADOS_V2(C.DATA_CHEGADA, {fim}, C.DATA_PROGRAMADA) J'
            break
    else:
        raise ValueError('consulta sem a função de minutos da V2')
    if sql.count(nulas) != 1:
        raise ValueError('consulta sem as colunas nulas da P33')
    return sql.replace(antiga, nova, 1).replace(nulas, 'C.DATA_PROGRAMADA, J.PELA_PROGRAMADA', 1)


# consulta de hoje → a mesma com a P33
_PROGRAMADA = {sql: _com_programada(sql) for sql in (_SQL_VISITAS, _SQL_VISITAS_ORIGEM, _SQL_VISITAS_PERGUNTA,
                                                     _SQL_SAIDAS_COBRADAS, _SQL_SAIDAS_COBRADAS_ORIGEM)}
_PROGRAMADA[_SQL_INICIO_CONTAGEM] = _SQL_INICIO_CONTAGEM_PROGRAMADA

CONSULTAS = (_SQL_AGORA, _SQL_TEM_PROGRAMADA, _SQL_VISITAS, _SQL_VISITAS_ORIGEM, _SQL_TEM_ORIGEM, _SQL_VISITAS_PERGUNTA,
             _SQL_PERGUNTAS, _SQL_EMAILS, _SQL_EMAIL_CONTEUDO, _SQL_LOG, _SQL_POSICOES,
             _SQL_POSICOES_VIZINHAS, _SQL_CERCAS, _SQL_CERCA_PONTOS, _SQL_CLIENTE_GEO, _SQL_CERCA_EVENTOS,
             _SQL_SAIDAS_COBRADAS, _SQL_SAIDAS_COBRADAS_ORIGEM, _SQL_ESTADIA_CTE, _SQL_ESTADIA_NFC,
             _SQL_ESTADIA_OST, _SQL_ESTADIA_IOS, _SQL_INICIO_CONTAGEM, _SQL_PROGRAMACAO,
             _SQL_FROTAS, _SQL_BUSCA_CLIENTES, _SQL_CONTATOS_ALERTA, _SQL_POSICOES_PERIODO, _SQL_CERCAS_TODAS,
             _SQL_CERCA_PONTOS_TODOS, _SQL_CLIENTES_GEO_TODOS, _SQL_VISITAS_PLACA, *_PROGRAMADA.values())

# (tem a P33 no banco, time.monotonic() da última conferência); None = ainda não conferiu neste processo
_programada_cache = None


def _guardar_programada(r):
    global _programada_cache
    tem = bool(r) and r.get('programada') is not None and r.get('fn_programada') is not None
    _programada_cache = (tem, time.monotonic())
    return tem


class ErroBanco(Exception):
    """Mensagem já amigável e sem dados do .env."""


def _amigavel(erro):
    estado = str(erro.args[0]) if getattr(erro, 'args', None) else ''
    if estado == 'IM002':
        return 'Driver ODBC não encontrado (confira DB_DRIVER no .env).'
    if estado == '28000':
        return 'O banco recusou o login (confira DB_USERNAME e DB_PASSWORD no .env).'
    if estado in ('08001', '08S01', 'HYT00', 'HYT01'):
        return 'Não consegui falar com o banco (servidor fora do ar, rede ou porta bloqueada).'
    if estado == '42000':
        return 'O login do banco não tem permissão para esta leitura.'
    return f'Erro do banco (SQLSTATE {estado or "?"}).'


def configurado():
    return bool(os.environ.get('DB_SERVER'))


def _valor_odbc(v):
    # Entre chaves, um ";" ou "}" na senha não quebra a connection string.
    return '{' + v.replace('}', '}}') + '}'


def _string_conexao():
    driver = os.environ.get('DB_DRIVER', '{ODBC Driver 17 for SQL Server}')
    partes = [f'DRIVER={driver}', f"SERVER={os.environ.get('DB_SERVER', 'localhost')}",
              f"DATABASE={os.environ.get('DB_DATABASE', 'ERP')}", f'APP={APP}']
    if os.environ.get('DB_TRUSTED_CONNECTION', 'no').strip().lower() in ('yes', 'sim', 'true', '1'):
        partes.append('Trusted_Connection=yes')
    else:
        # DB_USERNAME é o padrão; o config-comum.env comum do servidor usa DB_USER
        usuario = os.environ.get('DB_USERNAME') or os.environ.get('DB_USER', 'sa')
        partes += [f"UID={_valor_odbc(usuario)}",
                   f"PWD={_valor_odbc(os.environ.get('DB_PASSWORD', ''))}"]
    return ';'.join(partes)


class Conexao:
    """with Conexao() as c: c.visitas(...) (fecha sozinha)."""

    def __enter__(self):
        if pyodbc is None:
            raise ErroBanco('pyodbc não está instalado (pip install -r requirements.txt).')
        if not configurado():
            raise ErroBanco('Banco não configurado: faltam as chaves DB_* no .env.')
        try:
            self.conn = pyodbc.connect(_string_conexao(), timeout=TIMEOUT_LOGIN, autocommit=True)
            self.conn.timeout = TIMEOUT_CONSULTA
        except pyodbc.Error as e:
            log.warning('Falha ao conectar no banco (SQLSTATE %s)', e.args[0] if e.args else '?')
            raise ErroBanco(_amigavel(e)) from None
        return self

    def __exit__(self, *exc):
        try:
            self.conn.close()
        except pyodbc.Error:
            pass

    def _ler(self, sql, *params):
        if sql not in CONSULTAS:
            raise ValueError('Só as consultas fixas deste módulo podem ir ao banco.')
        cur = self.conn.cursor()
        try:
            cur.execute(sql, *params)
            colunas = [d[0] for d in cur.description]
            return [dict(zip(colunas, linha)) for linha in cur.fetchall()]
        except pyodbc.Error as e:
            log.warning('Falha numa consulta (SQLSTATE %s)', e.args[0] if e.args else '?')
            raise ErroBanco(_amigavel(e)) from None
        finally:
            cur.close()

    def agora(self):
        """(hora do banco, se a tabela de log existe)."""
        r = self._ler(_SQL_AGORA)[0]
        self._tem_origem = r['origem'] is not None  # visitas() usa sem perguntar de novo ao banco
        self._tem_pergunta = r.get('pergunta') is not None
        self._tem_programada = _guardar_programada(r)
        return r['agora'], r['log_id'] is not None

    def _programada(self, sql):
        """A consulta com a P33 se o banco já tem a coluna e a função; senão a de hoje (com as colunas nulas)."""
        tem = getattr(self, '_tem_programada', None)
        if tem is None:
            cache = _programada_cache
            if cache and time.monotonic() - cache[1] < RECHECAR_PROGRAMADA:
                tem = cache[0]
            else:
                linhas = self._ler(_SQL_TEM_PROGRAMADA)
                tem = _guardar_programada(linhas[0] if linhas else None)
            self._tem_programada = tem
        return _PROGRAMADA[sql] if tem else sql

    def visitas(self, inicio, fim, incluir_abertas):
        tem_origem = getattr(self, '_tem_origem', None)
        if tem_origem is None:
            tem_origem = self._ler(_SQL_TEM_ORIGEM)[0]['origem'] is not None
        sql = _SQL_VISITAS_ORIGEM if tem_origem else _SQL_VISITAS
        if tem_origem and getattr(self, '_tem_pergunta', False):
            sql = _SQL_VISITAS_PERGUNTA
        return self._ler(self._programada(sql), inicio, fim, inicio, fim, 1 if incluir_abertas else 0)

    def perguntas(self, desde):
        """Perguntas ao motorista criadas desde `desde` ([] se o banco ainda não tem a P26)."""
        if not getattr(self, '_tem_pergunta', False):
            return []
        return self._ler(_SQL_PERGUNTAS, desde)

    def emails(self, desde):
        return self._ler(_SQL_EMAILS, desde)

    def email_conteudo(self, id_email):
        linhas = self._ler(_SQL_EMAIL_CONTEUDO, id_email)
        return linhas[0] if linhas else None

    def log_execucoes(self):
        return self._ler(_SQL_LOG)

    def posicoes(self, codvei, inicio, fim):
        return self._ler(_SQL_POSICOES, codvei, inicio, fim)

    def posicoes_vizinhas(self, codvei, inicio, fim, limite_antes, limite_depois):
        """{'antes': linha|None, 'depois': linha|None}: a última antes do início e a primeira depois do fim."""
        linhas = self._ler(_SQL_POSICOES_VIZINHAS, codvei, inicio, limite_antes, codvei, fim, limite_depois)
        r = {'antes': None, 'depois': None}
        for x in linhas:
            r[x['LADO']] = x
        return r

    def geo_cliente(self, codcli):
        """(linha da CLIENTES ou None, [cercas do cliente])."""
        cli = self._ler(_SQL_CLIENTE_GEO, codcli)
        return (cli[0] if cli else None), self._ler(_SQL_CERCAS, codcli)

    def cerca_pontos(self, codcli):
        """Pontos dos polígonos das cercas do cliente, em ordem."""
        return self._ler(_SQL_CERCA_PONTOS, codcli)

    def posicoes_periodo(self, codvei, inicio, fim):
        return self._ler(_SQL_POSICOES_PERIODO, codvei, inicio, fim)

    def geo_todos(self):
        """(cercas, pontos dos polígonos, clientes com coordenada): tudo o que identifica onde o veículo parou."""
        return self._ler(_SQL_CERCAS_TODAS), self._ler(_SQL_CERCA_PONTOS_TODOS), self._ler(_SQL_CLIENTES_GEO_TODOS)

    def visitas_placa(self, placa, inicio, fim):
        return self._ler(_SQL_VISITAS_PLACA, placa, fim, inicio)

    def cerca_eventos(self, codvei, codcli, inicio, fim):
        return self._ler(_SQL_CERCA_EVENTOS, codvei, codcli, fim, inicio, inicio)

    # --- cobrança de estadia ---
    def saidas_cobradas(self, desde):
        """Visitas da V2 com saída cobrada ('E') a partir de `desde` (o controle guarda só 7 dias)."""
        tem_origem = getattr(self, '_tem_origem', None)
        if tem_origem is None:
            tem_origem = self._ler(_SQL_TEM_ORIGEM)[0]['origem'] is not None
        return self._ler(self._programada(_SQL_SAIDAS_COBRADAS_ORIGEM if tem_origem else _SQL_SAIDAS_COBRADAS), desde)

    def documento_estadia(self, tipo, numero):
        """(dados do CT-e/OST, notas) como no Estadia; (None, []) se o documento não existe. tipo: 'CTE' ou 'OST'.
        Os dados trazem também COLETA_PROG e ENTREGA_PROG (programação de carga; None se não achou)."""
        if tipo == 'CTE':
            base = self._ler(_SQL_ESTADIA_CTE, numero)
            if not base:
                return None, []
            b = dict(base[0])
            notas = self._ler(_SQL_ESTADIA_NFC, b['NUM_CTE'], b['SERIE_CTE'], b['COD_FILIAL'])
            chave = ('C', b['COD_FILIAL'], b['SERIE_CTE'], b['NUM_CTE'])
        else:
            base = self._ler(_SQL_ESTADIA_OST, numero)
            if not base:
                return None, []
            b = dict(base[0])
            notas = self._ler(_SQL_ESTADIA_IOS, b['CODIGO'], b['COD_FILIAL'], b['SERIE_OS'])
            chave = ('O', b['COD_FILIAL'], b['SERIE_OS'], b['CODIGO'])
        prog = self._ler(_SQL_PROGRAMACAO, *chave, *chave)
        b['COLETA_PROG'] = prog[0]['DATA_COLETA_PROG'] if prog else None
        b['ENTREGA_PROG'] = prog[0]['DATA_ENTREGA_PROG'] if prog else None
        b['PROGRAMACAO'] = f"{prog[0]['COD_FILIAL']}-{prog[0]['CODIGO']}" if prog else None
        return b, notas

    def frotas(self):
        return self._ler(_SQL_FROTAS)

    def buscar_clientes(self, texto):
        """Clientes do ERP pelo nome (contém) ou pelo código exato."""
        t = (texto or '').strip()
        codigo = int(t) if t.isdigit() and len(t) <= 9 else -1
        termo = '%' + t.replace('[', '[[]').replace('%', '[%]').replace('_', '[_]') + '%'
        return self._ler(_SQL_BUSCA_CLIENTES, termo, codigo)

    def contatos_alerta(self, codigos):
        """Contatos tipo 8 (alerta de carga/descarga) dos pagadores informados: {codpag: [{'nome', 'email'}]}."""
        cods = sorted({int(c) for c in codigos})
        if not cods:
            return {}
        saida = {}
        for l in self._ler(_SQL_CONTATOS_ALERTA, ','.join(map(str, cods))):
            saida.setdefault(l['COD_PARCEIRO'], []).append({'nome': l['NOME'] or '', 'email': l['EMAIL']})
        return saida

    def inicio_contagem(self, chegada, saida, programada=None):
        """Início da contagem da V2 para uma chegada informada à mão: P25 e, com a P33 no banco, a entrega/coleta
        programada mais cedo dos documentos (None = sem programação; sem a P33 no banco, ela é ignorada)."""
        sql = self._programada(_SQL_INICIO_CONTAGEM)
        params = (chegada, saida, programada) if sql is not _SQL_INICIO_CONTAGEM else (chegada, saida)
        linhas = self._ler(sql, *params)
        return linhas[0]['INICIO_CONTAGEM'] if linhas else chegada
