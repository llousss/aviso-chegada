-- SP_AVISO_CHEGADA_V2 — segunda versão do aviso de chegada e saída no cliente
--
-- Roda pelo job (03) a cada 5 minutos. Lê os veículos que a view de entregas (VW_ENTREGAS) mostra como
-- "chegada no remetente" (coleta) ou "chegada na descarga", grava um registro por visita na tabela de controle
-- (01) e coloca na fila de e-mails do ERP (FILA_EMAILS) os avisos de chegada, 1 h, 2 h, 3 h e saída.
--
-- Documentos da chegada: vêm do manifesto (MANIFESTO_DOCS), não só do documento que a view traz: CT-e
-- (TIPO_DOC 'C', CONHECIMENTOS) e OST (TIPO_DOC 'O', ORDENS_SERVICO), filtrados pelo cliente onde o veículo está
-- (descarga: LOCAL_ENTREGA senão COD_DESTINATARIO; coleta: LOCAL_COLETA senão COD_REMETENTE). Um pagador só (ou
-- coleta sem documento) → um e-mail para a lista do grupo de operação da programação. Pagadores diferentes → um
-- e-mail por pagador, só com os documentos/NFs/OTs dele, para os contatos do pagador em CLIENTE_CONTATOS com
-- COD_TIPO_CONTATO = 8 (sem contato → e-mail padrão + aviso no corpo). O pagador da OST é ORDENS_SERVICO.COD_PAGADOR.
--
-- NF/OT: CT-e em CONHECIMENTO_NOTAS; OST em ORDEM_SERVICO_ITENS (itens da OST, NUM_OT = OT).
-- Número do documento no e-mail: "CT-e: <CONHECIMENTOS.NUM_CTE>" / "OST: <ORDENS_SERVICO.CODIGO>".
--
-- Saída do cliente, para os grupos com chegada enviada: pela SAIDA_COLETA/SAIDA_ENTREGA dos documentos do grupo
-- (CONHECIMENTOS e ORDENS_SERVICO); se vazio, pela saída da view. Não sai enquanto o veículo estiver com a cerca do
-- cliente aberta (CERCA_PASSAGENS sem DATA_SAIDA). Só manda o e-mail de saída se o veículo ficou 3 h ou mais
-- contadas no cliente (@MINUTOS_MIN_SAIDA; controle 'N' = saída sem e-mail).
--
-- Horário de carga/descarga: o tempo no cliente só conta das 08h às 18h, de segunda a sábado; domingo não conta
-- (FN_MINUTOS_JANELA_V2). Motivo: um veículo que chega à noite e só descarrega de manhã não acumula a noite como
-- espera. Vale para os alertas de 1h/2h/3h e para a regra das 3 h da saída. Chegada fora do horário: o e-mail de
-- chegada sai na hora, com o início da contagem no corpo. O e-mail de saída mostra o tempo total e o tempo cobrado
-- (o que passa de 3 h contadas).
--
-- Validação: tudo vai para @EMAIL_VALIDACAO (equipe interna). Com @MODO_VALIDACAO = 1 os e-mails separados vão
-- para @EMAIL_VALIDACAO + pagador<COD_PAGADOR>@m.m (endereço fictício que só identifica o grupo) e o corpo mostra
-- os contatos tipo 8 que receberiam. As listas reais por grupo de operação ficam comentadas até a liberação.
--
-- Rodar DEPOIS do 01 (usa a coluna CONTROLE_AVISO_CHEGADA_V2.DOCUMENTOS). Este arquivo cria primeiro a função
-- FN_MINUTOS_JANELA_V2 e depois a SP (rodar o arquivo inteiro).

-- minutos entre @INI e @FIM que caem no horário de carga/descarga (08h às 18h, segunda a sábado; domingo não
-- conta) e o início da contagem (o próprio @INI se estiver no horário, senão o próximo 08:00 que não seja
-- domingo). Olha até 40 dias a partir de @INI (o controle é limpo com 7 dias). @FIM NULL → 0 minutos.
CREATE OR ALTER FUNCTION [dbo].[FN_MINUTOS_JANELA_V2] (@INI DATETIME, @FIM DATETIME)
RETURNS TABLE
AS
RETURN
    SELECT ISNULL(SUM(X.MINUTOS), 0) AS MINUTOS, MIN(X.INICIO) AS INICIO_CONTAGEM
    FROM (
        SELECT CASE WHEN W.FIM > W.INI THEN DATEDIFF(MINUTE, W.INI, W.FIM) ELSE 0 END AS MINUTOS,
               CASE WHEN W.FIM_JANELA > @INI THEN W.INI END AS INICIO
        FROM GENERATE_SERIES(0, 39) N
        CROSS APPLY (SELECT DATEADD(DAY, N.value, CAST(CAST(@INI AS DATE) AS DATETIME)) AS DIA) D
        CROSS APPLY (SELECT CASE WHEN @INI > DATEADD(HOUR, 8, D.DIA) THEN @INI ELSE DATEADD(HOUR, 8, D.DIA) END AS INI,
                            CASE WHEN @FIM < DATEADD(HOUR, 18, D.DIA) THEN @FIM
                                 WHEN @FIM >= DATEADD(HOUR, 18, D.DIA) THEN DATEADD(HOUR, 18, D.DIA) END AS FIM,
                            DATEADD(HOUR, 18, D.DIA) AS FIM_JANELA) W
        WHERE DATEDIFF(DAY, '19000107', D.DIA) % 7 <> 0 -- 07/01/1900 foi domingo (não depende do DATEFIRST)
    ) X;
GO

CREATE OR ALTER PROCEDURE [dbo].[SP_AVISO_CHEGADA_V2]
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @EMAIL_VALIDACAO VARCHAR(MAX) = 'equipe-ti@transportadora.exemplo;operacao@transportadora.exemplo'; -- validação: só a equipe interna
    DECLARE @DEFAULT_EMAIL VARCHAR(MAX) = @EMAIL_VALIDACAO;
    DECLARE @MODO_VALIDACAO BIT = 1;   -- 1 = e-mails separados só para nós (ver cabeçalho)
    DECLARE @COD_TIPO_CONTATO_ALERTA SMALLINT = 8; -- TIPOS_CONTATO: ALERTA CARGA/DESCARGA (EMAIL)
    DECLARE @MINUTOS_CONFIRMA_SAIDA INT = 10; -- saída só vale depois de X min fora do raio (falha de GPS; 29/09: 5 → 10, a cerca grava a reentrada com até ~6 min de atraso)
    DECLARE @MINUTOS_MIN_SAIDA INT = 180; -- e-mail de saída só com 3 h ou mais contadas no cliente (a cobrança começa após 3 h; contagem 08h–18h, seg. a sáb.)

    DECLARE @HTML_TOPO VARCHAR(MAX) = '<html><head><style>td {padding-left:5px;padding-right:5px;padding-top:1px;padding-bottom:1px;font-size:10pt;} </style></head><body><table cellpadding=0 cellspacing=0 border=0 width=100%><tr bgcolor="white"><td width="25"></td> <td width="100%"> <font coloR = "';
    DECLARE @HTML_RODAPE VARCHAR(MAX) = '<br><br><h6>Mensagem enviada automaticamente pelo sistema, <b>não responder.</b></h6></body></html>';

    -- veículos atuais no raio (mesmo filtro da produção, mais a coleta ainda sem manifesto)

    SELECT
        CAST(MANIFESTO AS VARCHAR(100)) AS MANIFESTO, -- 100 = controle (cabe a chave provisória)
        CAST(NULL AS VARCHAR(100)) AS CHAVE_PROVISORIA,
        CAVALO AS COD_VEICULO,
        DEST_LINHA AS CLIENTE_DESTINO,
        TOMADOR AS CLIENTE_REMETENTE,
        CASE
            WHEN STATUS = '04 CHEG. REMETENTE' THEN 'CARGA'
            WHEN STATUS = '06 CHEG. DESCARGA' THEN 'DESCARGA'
        END AS TIPO_OPERACAO,
        CASE
            WHEN STATUS = '04 CHEG. REMETENTE' THEN CHEG_CARGA_DATE
            WHEN STATUS = '06 CHEG. DESCARGA' THEN INI_DESCARGA_DATE
        END AS DATA_CHEGADA,
        -- cliente onde o veículo está: "codigo - nome" da view
        CASE
            WHEN STATUS = '04 CHEG. REMETENTE' AND CHARINDEX(' - ', TOMADOR) > 0
                THEN TRY_CAST(LEFT(TOMADOR, CHARINDEX(' - ', TOMADOR) - 1) AS INT)
            WHEN STATUS = '06 CHEG. DESCARGA' AND CHARINDEX(' - ', DEST_LINHA) > 0
                THEN TRY_CAST(LEFT(DEST_LINHA, CHARINDEX(' - ', DEST_LINHA) - 1) AS INT)
        END AS COD_CLIENTE,
        FILIAL_PC,
        CODIGO_PC,
        FIL_CTE,
        SER_CTE,
        COD_CTE,
        FIL_OST,
        SER_OST,
        COD_OST,
        FILMDF,
        SERMDF,
        CODMDF,
        OT
    INTO #TEMP_VEICULOS_RAIO_BASICO
    FROM VW_ENTREGAS
    WHERE STATUS IN ('06 CHEG. DESCARGA','04 CHEG. REMETENTE')
    AND (
        (STATUS = '04 CHEG. REMETENTE' AND SAI_CARGA IS NULL)
        OR
        (STATUS = '06 CHEG. DESCARGA' AND FIM_DESCARGA IS NULL)
    )
    AND DEST_LINHA NOT IN ('10001 - CLIENTE EXCLUIDO A - CIDADE A','10002 - CLIENTE EXCLUIDO B - CIDADE B')
    AND TOMADOR NOT IN ('10001 - CLIENTE EXCLUIDO A - CIDADE A','10002 - CLIENTE EXCLUIDO B - CIDADE B')
    AND (MANIFESTO IS NOT NULL OR STATUS = '04 CHEG. REMETENTE');

    -- COLETA SEM MANIFESTO: o manifesto da coleta é emitido depois da
    -- chegada (30/09–01/10: 42 de 42 coletas; em 25 só depois da saída, sem alerta nenhum). Sem manifesto, a chegada
    -- usa a chave provisória 'SEM MANIFESTO <remetente> <1ª chegada>' (veículo + remetente + chegada; o PV não serve,
    -- há visitas com 2 PVs). Quando o manifesto aparece, o registro do controle passa para a chave real (ver
    -- "controle"). Destinatário: lista do grupo de operação pela programação (P3); NF/OT: OT da programação até ter documento.
    -- Ficam de fora as transferências internas sem manifesto (remetente = destinatário, ex.: de uma unidade para outra do mesmo cliente).
    DELETE FROM #TEMP_VEICULOS_RAIO_BASICO
    WHERE MANIFESTO IS NULL
      AND (COD_CLIENTE IS NULL OR DATA_CHEGADA IS NULL
           OR COD_CLIENTE = CASE WHEN CHARINDEX(' - ', CLIENTE_DESTINO) > 0
                            THEN TRY_CAST(LEFT(CLIENTE_DESTINO, CHARINDEX(' - ', CLIENTE_DESTINO) - 1) AS INT) END);

    -- chave provisória de toda coleta no raio (também das que já têm manifesto, para achar o registro provisório);
    -- linha sem manifesto de uma visita em que outro PV já tem manifesto entra no manifesto dele
    UPDATE B SET CHAVE_PROVISORIA = K.CHAVE,
                 MANIFESTO = ISNULL(B.MANIFESTO, ISNULL(K.MANIFESTO_VISITA, K.CHAVE))
    FROM #TEMP_VEICULOS_RAIO_BASICO B
    INNER JOIN (SELECT COD_VEICULO, COD_CLIENTE, MAX(MANIFESTO) AS MANIFESTO_VISITA,
                       'SEM MANIFESTO ' + CAST(COD_CLIENTE AS VARCHAR(10)) + ' ' + CONVERT(VARCHAR(16), MIN(DATA_CHEGADA), 120) AS CHAVE
                FROM #TEMP_VEICULOS_RAIO_BASICO
                WHERE TIPO_OPERACAO = 'CARGA'
                GROUP BY COD_VEICULO, COD_CLIENTE) K ON K.COD_VEICULO = B.COD_VEICULO AND K.COD_CLIENTE = B.COD_CLIENTE
    WHERE B.TIPO_OPERACAO = 'CARGA';

    DELETE FROM #TEMP_VEICULOS_RAIO_BASICO WHERE MANIFESTO IS NULL;

    -- a chegada da view pode mudar entre execuções (antes de a cerca gravar a entrada, com 1,5–6 min de atraso, a
    -- view calcula a chegada pelo GPS no raio do cadastro de clientes) e mudaria a chave provisória → chegada duplicada. Por isso a
    -- coleta reaproveita o registro provisório ainda aberto (saída não confirmada) do mesmo veículo no mesmo remetente,
    -- com chegada a até 12 h desta (mesma janela da trava da cerca; não pega registro órfão de outro dia).
    UPDATE B SET CHAVE_PROVISORIA = P.MANIFESTO,
                 MANIFESTO = CASE WHEN B.MANIFESTO = B.CHAVE_PROVISORIA THEN P.MANIFESTO ELSE B.MANIFESTO END
    FROM #TEMP_VEICULOS_RAIO_BASICO B
    CROSS APPLY (SELECT TOP 1 C.MANIFESTO
                 FROM CONTROLE_AVISO_CHEGADA_V2 C
                 WHERE C.MANIFESTO LIKE 'SEM MANIFESTO %' AND C.COD_VEICULO = B.COD_VEICULO AND C.TIPO_OPERACAO = 'CARGA'
                   AND C.COD_CLIENTE = B.COD_CLIENTE AND ISNULL(C.ALERTA_SAIDA, 'P') = 'P'
                   AND C.DATA_CHEGADA BETWEEN DATEADD(HOUR, -12, B.DATA_CHEGADA) AND DATEADD(HOUR, 12, B.DATA_CHEGADA)
                 ORDER BY C.ID DESC) P
    WHERE B.TIPO_OPERACAO = 'CARGA';

    -- uma linha por chegada (MANIFESTO + VEÍCULO + OPERAÇÃO), com a lista do grupo de operação como na produção
    SELECT
        B.MANIFESTO,
        B.COD_VEICULO,
        B.TIPO_OPERACAO,
        MAX(B.DATA_CHEGADA) AS DATA_CHEGADA,
        MAX(B.COD_CLIENTE) AS COD_CLIENTE,
        MAX(B.FILMDF) AS FILIAL_MANIF,
        MAX(B.SERMDF) AS SERIE_MANIF,
        MAX(B.CODMDF) AS NUM_MANIF,
        MAX(B.CHAVE_PROVISORIA) AS CHAVE_PROVISORIA,

        --CASE
        --    WHEN PRC.GRUPO_OPERACAO = 'GRUPO_A' THEN 'contato1@cliente-a.exemplo;operacao@transportadora.exemplo'
        --    WHEN PRC.GRUPO_OPERACAO = 'GRUPO_B' THEN 'contato1@cliente-b.exemplo;contato2@cliente-b.exemplo;operacao@transportadora.exemplo'
        --    WHEN PRC.GRUPO_OPERACAO = 'GRUPO_C' THEN 'contato1@cliente-c.exemplo;operacao@transportadora.exemplo'
        --    ELSE @DEFAULT_EMAIL
        --END AS EMAIL_DESTINO,

        MAX(CASE
            WHEN PRC.GRUPO_OPERACAO = 'GRUPO_A' THEN @EMAIL_VALIDACAO + ';grupo-a@m.m'
            WHEN PRC.GRUPO_OPERACAO = 'GRUPO_B' THEN @EMAIL_VALIDACAO + ';grupo-b@m.m'
            WHEN PRC.GRUPO_OPERACAO = 'GRUPO_C' THEN @EMAIL_VALIDACAO + ';grupo-c@m.m'
            ELSE @DEFAULT_EMAIL
        END) AS EMAIL_GRUPO,
        MAX(CASE WHEN B.TIPO_OPERACAO = 'CARGA' THEN B.CLIENTE_REMETENTE ELSE B.CLIENTE_DESTINO END) AS CLIENTE_VIEW
    INTO #TEMP_CHEGADAS
    FROM #TEMP_VEICULOS_RAIO_BASICO B
    LEFT JOIN PROGRAMACOES_CARGA PRC (NOLOCK) ON PRC.COD_FILIAL = B.FILIAL_PC AND PRC.CODIGO = B.CODIGO_PC
    GROUP BY B.MANIFESTO, B.COD_VEICULO, B.TIPO_OPERACAO;

    -- documentos da chegada (CT-e e OST) — todos os do manifesto que são deste cliente.
    -- CT-e: CONHECIMENTOS com SITUACAO E/D. OST: ORDENS_SERVICO com SITUACAO E/D/B (como a view); mesmos campos de
    -- cliente (LOCAL_ENTREGA/COD_DESTINATARIO, LOCAL_COLETA/COD_REMETENTE) e pagador (COD_PAGADOR) do CT-e.
    CREATE TABLE #TEMP_DOCS_BASE (
        MANIFESTO     VARCHAR(100) COLLATE DATABASE_DEFAULT,
        COD_VEICULO        VARCHAR(20)  COLLATE DATABASE_DEFAULT,
        TIPO_OPERACAO VARCHAR(50)  COLLATE DATABASE_DEFAULT,
        TIPO_DOC        CHAR(1),                -- 'C' = CT-e (CONHECIMENTOS), 'O' = OST (ORDENS_SERVICO)
        COD_FILIAL        SMALLINT,
        SERIE_DOC        VARCHAR(3)   COLLATE DATABASE_DEFAULT,
        NUM_DOC        INT,                    -- CONHECIMENTOS.NUM_CTE / ORDENS_SERVICO.CODIGO
        COD_PAGADOR        INT NULL                -- NULL = documento da view, sem separar
    );

    INSERT INTO #TEMP_DOCS_BASE (MANIFESTO, COD_VEICULO, TIPO_OPERACAO, TIPO_DOC, COD_FILIAL, SERIE_DOC, NUM_DOC, COD_PAGADOR)
    SELECT T.MANIFESTO, T.COD_VEICULO, T.TIPO_OPERACAO, 'C', CON.COD_FILIAL, CON.SERIE_CTE, CON.NUM_CTE, CON.COD_PAGADOR
    FROM #TEMP_CHEGADAS T
    INNER JOIN MANIFESTO_DOCS IMA (NOLOCK) ON IMA.FILIAL_MANIF = T.FILIAL_MANIF AND IMA.SERIE_MANIF = T.SERIE_MANIF AND IMA.NUM_MANIF = T.NUM_MANIF
                                  AND IMA.TIPO_DOC = 'C'
    INNER JOIN CONHECIMENTOS CON (NOLOCK) ON CON.COD_FILIAL = IMA.FILIAL_DOC AND CON.SERIE_CTE = IMA.SERIE_DOC AND CON.NUM_CTE = IMA.NUM_DOC
    WHERE CON.SITUACAO IN ('E','D')
      AND T.COD_CLIENTE = CASE WHEN T.TIPO_OPERACAO = 'DESCARGA'
                          THEN ISNULL(NULLIF(CON.LOCAL_ENTREGA, 0), CON.COD_DESTINATARIO)
                          ELSE ISNULL(NULLIF(CON.LOCAL_COLETA, 0), CON.COD_REMETENTE) END
    UNION
    SELECT T.MANIFESTO, T.COD_VEICULO, T.TIPO_OPERACAO, 'O', ORD.COD_FILIAL, ORD.SERIE_OS, ORD.CODIGO, ORD.COD_PAGADOR
    FROM #TEMP_CHEGADAS T
    INNER JOIN MANIFESTO_DOCS IMA (NOLOCK) ON IMA.FILIAL_MANIF = T.FILIAL_MANIF AND IMA.SERIE_MANIF = T.SERIE_MANIF AND IMA.NUM_MANIF = T.NUM_MANIF
                                  AND IMA.TIPO_DOC = 'O'
    INNER JOIN ORDENS_SERVICO ORD (NOLOCK) ON ORD.COD_FILIAL = IMA.FILIAL_DOC AND ORD.SERIE_OS = IMA.SERIE_DOC AND ORD.CODIGO = IMA.NUM_DOC
    WHERE ORD.SITUACAO IN ('E','D','B')
      AND T.COD_CLIENTE = CASE WHEN T.TIPO_OPERACAO = 'DESCARGA'
                          THEN ISNULL(NULLIF(ORD.LOCAL_ENTREGA, 0), ORD.COD_DESTINATARIO)
                          ELSE ISNULL(NULLIF(ORD.LOCAL_COLETA, 0), ORD.COD_REMETENTE) END;

    -- sem documento pelo manifesto: usa o CT-e/OST que a view trouxe (comportamento da produção), sem separar
    INSERT INTO #TEMP_DOCS_BASE (MANIFESTO, COD_VEICULO, TIPO_OPERACAO, TIPO_DOC, COD_FILIAL, SERIE_DOC, NUM_DOC, COD_PAGADOR)
    SELECT DISTINCT B.MANIFESTO, B.COD_VEICULO, B.TIPO_OPERACAO, V.TIPO_DOC, V.COD_FILIAL, V.SERIE_DOC, V.NUM_DOC, NULL
    FROM #TEMP_VEICULOS_RAIO_BASICO B
    CROSS APPLY (VALUES ('C', B.FIL_CTE, B.SER_CTE, B.COD_CTE),
                        ('O', B.FIL_OST, B.SER_OST, B.COD_OST)) V (TIPO_DOC, COD_FILIAL, SERIE_DOC, NUM_DOC)
    WHERE V.NUM_DOC IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM #TEMP_DOCS_BASE X
                      WHERE X.MANIFESTO = B.MANIFESTO AND X.COD_VEICULO = B.COD_VEICULO AND X.TIPO_OPERACAO = B.TIPO_OPERACAO);

    -- pagador do grupo: só preenchido quando a chegada tem mais de um pagador
    SELECT X.*,
           CASE WHEN MIN(X.COD_PAGADOR) OVER (PARTITION BY X.MANIFESTO, X.COD_VEICULO, X.TIPO_OPERACAO)
                  <> MAX(X.COD_PAGADOR) OVER (PARTITION BY X.MANIFESTO, X.COD_VEICULO, X.TIPO_OPERACAO)
                THEN X.COD_PAGADOR END AS COD_PAGADOR_GRUPO
    INTO #TEMP_DOCS
    FROM #TEMP_DOCS_BASE X;

    -- NFs/OTs dos documentos: CT-e na CONHECIMENTO_NOTAS; OST na ORDEM_SERVICO_ITENS (itens da OST, NUM_OT = OT)
    SELECT X.MANIFESTO, X.COD_VEICULO, X.TIPO_OPERACAO, X.COD_PAGADOR_GRUPO, N.NOTA_FISCAL, N.NUM_OT
    INTO #TEMP_NFS
    FROM #TEMP_DOCS X
    INNER JOIN CONHECIMENTO_NOTAS N (NOLOCK) ON N.COD_FILIAL = X.COD_FILIAL AND N.SERIE_CTE = X.SERIE_DOC AND N.NUM_CTE = X.NUM_DOC
    WHERE X.TIPO_DOC = 'C'
    UNION ALL
    SELECT X.MANIFESTO, X.COD_VEICULO, X.TIPO_OPERACAO, X.COD_PAGADOR_GRUPO, I.NOTA_FISCAL, I.NUM_OT
    FROM #TEMP_DOCS X
    INNER JOIN ORDEM_SERVICO_ITENS I (NOLOCK) ON I.FILIAL_OS = X.COD_FILIAL AND I.SERIE_OS = X.SERIE_DOC AND I.NUM_OS = X.NUM_DOC
    WHERE X.TIPO_DOC = 'O';

    -- grupos (chegada + pagador) e destinatários

    SELECT DISTINCT T.MANIFESTO, T.COD_VEICULO, T.TIPO_OPERACAO, X.COD_PAGADOR_GRUPO AS COD_PAGADOR
    INTO #TEMP_GRUPOS
    FROM #TEMP_CHEGADAS T
    LEFT JOIN #TEMP_DOCS X ON X.MANIFESTO = T.MANIFESTO AND X.COD_VEICULO = T.COD_VEICULO AND X.TIPO_OPERACAO = T.TIPO_OPERACAO;

    SELECT R.*, DOC.DOCUMENTOS,
        CASE WHEN R.TIPO_OPERACAO = 'CARGA' THEN 'Carga' ELSE 'Descarga' END AS OPERACAO_TXT,
        -- trecho comum do corpo: "no cliente (X) - Pagador - CT-e/OST - NF - OT"
        ' no cliente (<b>' + ISNULL(R.NOME_CLIENTE, '') + '</b>)'
            + ISNULL(' - Pagador: <b>' + R.NOME_PAGADOR + '</b>', '')
            + ISNULL(' - ' + DOC.DOCUMENTOS, '')
            + CASE WHEN R.TIPO_OPERACAO = 'DESCARGA' THEN ISNULL(' - NF: ' + R.NOTAS_FISCAIS_STR, '') ELSE '' END
            + ISNULL(' - OT: ' + R.NUM_OT, '') AS TEXTO_CLIENTE,
        -- tempo contado até agora (08h–18h, seg. a sáb.) para os alertas de 1h/2h/3h
        J.MINUTOS AS MINUTOS_CONTADOS,
        CASE WHEN J.INICIO_CONTAGEM > R.DATA_CHEGADA
             THEN '<br><b>Contagem do tempo a partir de:</b> ' + CONVERT(VARCHAR(10), J.INICIO_CONTAGEM, 103) + ' às ' + CONVERT(VARCHAR(5), J.INICIO_CONTAGEM, 108)
                  + ' (horário de carga/descarga: 08h às 18h, de segunda a sábado)'
             ELSE '' END AS TEXTO_CONTAGEM
    INTO #TEMP_VEICULOS_RAIO
    FROM (
    SELECT
        G.MANIFESTO, G.COD_VEICULO, G.TIPO_OPERACAO, G.COD_PAGADOR,
        T.DATA_CHEGADA, T.COD_CLIENTE, T.FILIAL_MANIF, T.SERIE_MANIF, T.NUM_MANIF,
        ISNULL(CLI.RAZAO_SOCIAL, T.CLIENTE_VIEW) AS NOME_CLIENTE,
        PAG.RAZAO_SOCIAL AS NOME_PAGADOR,
        CTC.CONTATOS,
        CASE
            WHEN G.COD_PAGADOR IS NULL THEN T.EMAIL_GRUPO
            WHEN @MODO_VALIDACAO = 1 THEN @EMAIL_VALIDACAO + ';pagador' + CAST(G.COD_PAGADOR AS VARCHAR(10)) + '@m.m'
            ELSE ISNULL(CTC.CONTATOS, @DEFAULT_EMAIL)
        END AS EMAIL_DESTINO,
        CASE
            WHEN G.COD_PAGADOR IS NULL THEN NULL
            WHEN @MODO_VALIDACAO = 1 THEN
                '<br><br><font color="#808080"><b>[Validação]</b> E-mail separado por pagador (' + CAST(G.COD_PAGADOR AS VARCHAR(10)) + ' - ' + ISNULL(PAG.RAZAO_SOCIAL, '?') + '). '
                + ISNULL('Contatos tipo 8 que receberiam: ' + CTC.CONTATOS,
                         'Pagador <b>sem contato tipo 8</b> em CLIENTE_CONTATOS: iria para o e-mail padrão (' + @DEFAULT_EMAIL + ').')
                + '</font>'
            WHEN CTC.CONTATOS IS NULL THEN
                '<br><br><font color="#ff0000"><b>Aviso:</b> pagador ' + CAST(G.COD_PAGADOR AS VARCHAR(10)) + ' sem contato tipo 8 (ALERTA CARGA/DESCARGA) cadastrado. Cadastrar para o cliente passar a receber.</font>'
        END AS ANOTACAO,
        (SELECT STRING_AGG(CAST(D.NOTA_FISCAL AS VARCHAR(MAX)), ', ')
         FROM (SELECT DISTINCT N.NOTA_FISCAL
               FROM #TEMP_NFS N
               WHERE N.MANIFESTO = G.MANIFESTO AND N.COD_VEICULO = G.COD_VEICULO AND N.TIPO_OPERACAO = G.TIPO_OPERACAO
                 AND (G.COD_PAGADOR IS NULL OR N.COD_PAGADOR_GRUPO = G.COD_PAGADOR)) D) AS NOTAS_FISCAIS_STR,
        COALESCE((SELECT STRING_AGG(CAST(D.NUM_OT AS VARCHAR(MAX)), ', ')
         FROM (SELECT DISTINCT LTRIM(RTRIM(N.NUM_OT)) AS NUM_OT
               FROM #TEMP_NFS N
               WHERE N.MANIFESTO = G.MANIFESTO AND N.COD_VEICULO = G.COD_VEICULO AND N.TIPO_OPERACAO = G.TIPO_OPERACAO
                 AND (G.COD_PAGADOR IS NULL OR N.COD_PAGADOR_GRUPO = G.COD_PAGADOR)
                 AND N.NUM_OT IS NOT NULL AND LTRIM(RTRIM(N.NUM_OT)) <> '') D)
        -- coleta sem manifesto e sem documento: OT da programação (view)
        , (SELECT STRING_AGG(CAST(D.OT AS VARCHAR(MAX)), ', ')
           FROM (SELECT DISTINCT LTRIM(RTRIM(B.OT)) AS OT
                 FROM #TEMP_VEICULOS_RAIO_BASICO B
                 WHERE B.MANIFESTO = G.MANIFESTO AND B.COD_VEICULO = G.COD_VEICULO AND B.TIPO_OPERACAO = G.TIPO_OPERACAO
                   AND G.MANIFESTO = T.CHAVE_PROVISORIA
                   AND NOT EXISTS (SELECT 1 FROM #TEMP_DOCS X
                                   WHERE X.MANIFESTO = G.MANIFESTO AND X.COD_VEICULO = G.COD_VEICULO AND X.TIPO_OPERACAO = G.TIPO_OPERACAO)
                   AND B.OT IS NOT NULL AND LTRIM(RTRIM(B.OT)) <> '') D)) AS NUM_OT,
        -- número dos documentos do grupo: CT-e = CONHECIMENTOS.NUM_CTE, OST = ORDENS_SERVICO.CODIGO
        (SELECT STRING_AGG(CAST(D.NUM_DOC AS VARCHAR(MAX)), ', ') WITHIN GROUP (ORDER BY D.NUM_DOC)
         FROM (SELECT DISTINCT X.NUM_DOC
               FROM #TEMP_DOCS X
               WHERE X.MANIFESTO = G.MANIFESTO AND X.COD_VEICULO = G.COD_VEICULO AND X.TIPO_OPERACAO = G.TIPO_OPERACAO
                 AND (G.COD_PAGADOR IS NULL OR X.COD_PAGADOR_GRUPO = G.COD_PAGADOR)
                 AND X.TIPO_DOC = 'C') D) AS CTES_STR,
        (SELECT STRING_AGG(CAST(D.NUM_DOC AS VARCHAR(MAX)), ', ') WITHIN GROUP (ORDER BY D.NUM_DOC)
         FROM (SELECT DISTINCT X.NUM_DOC
               FROM #TEMP_DOCS X
               WHERE X.MANIFESTO = G.MANIFESTO AND X.COD_VEICULO = G.COD_VEICULO AND X.TIPO_OPERACAO = G.TIPO_OPERACAO
                 AND (G.COD_PAGADOR IS NULL OR X.COD_PAGADOR_GRUPO = G.COD_PAGADOR)
                 AND X.TIPO_DOC = 'O') D) AS OSTS_STR
    FROM #TEMP_GRUPOS G
    INNER JOIN #TEMP_CHEGADAS T ON T.MANIFESTO = G.MANIFESTO AND T.COD_VEICULO = G.COD_VEICULO AND T.TIPO_OPERACAO = G.TIPO_OPERACAO
    LEFT JOIN CLIENTES CLI (NOLOCK) ON CLI.COD_PARCEIRO = T.COD_CLIENTE
    LEFT JOIN CLIENTES PAG (NOLOCK) ON PAG.COD_PARCEIRO = G.COD_PAGADOR
    OUTER APPLY (
        SELECT STRING_AGG(CAST(C.EMAIL AS VARCHAR(MAX)), ';') AS CONTATOS
        FROM (SELECT DISTINCT LTRIM(RTRIM(CT.EMAIL)) AS EMAIL
              FROM CLIENTE_CONTATOS CT (NOLOCK)
              WHERE CT.COD_PARCEIRO = G.COD_PAGADOR AND CT.COD_TIPO_CONTATO = @COD_TIPO_CONTATO_ALERTA
                AND CT.SITUACAO = 'A' AND ISNULL(CT.INATIVO, 'N') = 'N'
                AND CT.EMAIL LIKE '%_@_%') C
    ) CTC
    ) R
    -- "CT-e: 212475, 212476 - OST: 10742" (NULL se o grupo não tem documento)
    CROSS APPLY (SELECT STUFF(ISNULL(' - CT-e: ' + R.CTES_STR, '') + ISNULL(' - OST: ' + R.OSTS_STR, ''), 1, 3, '') AS DOCUMENTOS) DOC
    CROSS APPLY dbo.FN_MINUTOS_JANELA_V2(R.DATA_CHEGADA, GETDATE()) J;

    CREATE CLUSTERED INDEX IX_TEMP_RAIO_V2 ON #TEMP_VEICULOS_RAIO(MANIFESTO, COD_VEICULO, TIPO_OPERACAO, COD_PAGADOR);

    -- controle (chave com COD_PAGADOR; NULL = sem separação)

    -- coleta que começou sem manifesto e agora tem: o registro provisório passa para o manifesto real (sem nova
    -- chegada; 1h/2h/3h/saída seguem do mesmo registro). Se os documentos tiverem pagadores diferentes, o grupo sem
    -- pagador vira 'X' logo abaixo, como qualquer coleta que começou sem CT-e.
    UPDATE C SET MANIFESTO = T.MANIFESTO
    FROM CONTROLE_AVISO_CHEGADA_V2 C
    INNER JOIN #TEMP_CHEGADAS T ON C.MANIFESTO = T.CHAVE_PROVISORIA AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
    WHERE T.MANIFESTO <> T.CHAVE_PROVISORIA
      AND NOT EXISTS (SELECT 1 FROM CONTROLE_AVISO_CHEGADA_V2 C2
                      WHERE C2.MANIFESTO = T.MANIFESTO AND C2.COD_VEICULO = T.COD_VEICULO AND C2.TIPO_OPERACAO = T.TIPO_OPERACAO);

    INSERT INTO CONTROLE_AVISO_CHEGADA_V2 (MANIFESTO, COD_VEICULO, TIPO_OPERACAO, COD_PAGADOR, DATA_CHEGADA)
    SELECT T.MANIFESTO, T.COD_VEICULO, T.TIPO_OPERACAO, T.COD_PAGADOR, T.DATA_CHEGADA
    FROM #TEMP_VEICULOS_RAIO T
    LEFT JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                         AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
    WHERE C.ID IS NULL;

    -- chegada que começou sem separação (ex.: coleta antes de emitir os CT-es) e passou a ter
    -- pagadores diferentes: o grupo sem pagador para de gerar 1h/2h/3h/saída ('X' = substituído),
    -- para não mandar as NFs de todos os pagadores para a lista do grupo de operação.
    UPDATE C SET
        ALERTA_1H = CASE WHEN C.ALERTA_1H = 'P' THEN 'X' ELSE C.ALERTA_1H END,
        ALERTA_2H = CASE WHEN C.ALERTA_2H = 'P' THEN 'X' ELSE C.ALERTA_2H END,
        ALERTA_3H = CASE WHEN C.ALERTA_3H = 'P' THEN 'X' ELSE C.ALERTA_3H END,
        ALERTA_SAIDA = CASE WHEN C.ALERTA_SAIDA = 'P' THEN 'X' ELSE C.ALERTA_SAIDA END
    FROM CONTROLE_AVISO_CHEGADA_V2 C
    WHERE C.COD_PAGADOR IS NULL
      AND EXISTS (SELECT 1 FROM #TEMP_VEICULOS_RAIO T
                  WHERE T.MANIFESTO = C.MANIFESTO AND T.COD_VEICULO = C.COD_VEICULO AND T.TIPO_OPERACAO = C.TIPO_OPERACAO
                    AND T.COD_PAGADOR IS NOT NULL);

    -- guarda o grupo para o e-mail de saída (atualiza enquanto o veículo está no cliente)
    UPDATE C SET
        FILIAL_MANIF = T.FILIAL_MANIF, SERIE_MANIF = T.SERIE_MANIF, NUM_MANIF = T.NUM_MANIF, COD_CLIENTE = T.COD_CLIENTE,
        EMAIL_DESTINO = T.EMAIL_DESTINO, NOME_CLIENTE = T.NOME_CLIENTE,
        DOCUMENTOS = T.DOCUMENTOS, NOTAS_FISCAIS = T.NOTAS_FISCAIS_STR, NUM_OT = T.NUM_OT,
        NOME_PAGADOR = T.NOME_PAGADOR, ANOTACAO = T.ANOTACAO
    FROM CONTROLE_AVISO_CHEGADA_V2 C
    INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                    AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0);

    -- ALERTA DE CHEGADA (0 HORAS)
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            T.EMAIL_DESTINO AS EMAIL,
            @HTML_TOPO + '#4682B4"><h2>Notificação de Chegada em Cliente.</td></tr></table>' +
            'Chegada do veículo <b>' + T.COD_VEICULO + '</b> para ' + CASE WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END + T.TEXTO_CLIENTE +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            T.TEXTO_CONTAGEM +
            ISNULL(T.ANOTACAO, '') + @HTML_RODAPE AS CONTEUDO,
            'Chegada (' + T.OPERACAO_TXT + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_V2_CHEGADA' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                              AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_CHEGADA, 'P') = 'P' AND T.DATA_CHEGADA IS NOT NULL;

        UPDATE C SET ALERTA_CHEGADA = 'E'
        FROM CONTROLE_AVISO_CHEGADA_V2 C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                        AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_CHEGADA, 'P') = 'P' AND T.DATA_CHEGADA IS NOT NULL;
        COMMIT TRAN;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
    END CATCH;

    -- ALERTA DE 1 HORA
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            T.EMAIL_DESTINO AS EMAIL,
            @HTML_TOPO + '#fca903"><h2>Notificação de Tempo no Cliente (1 Hora).</td></tr></table>' +
            'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a ' + CASE WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END + ' há 1 hora' + T.TEXTO_CLIENTE +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            T.TEXTO_CONTAGEM +
            ISNULL(T.ANOTACAO, '') + @HTML_RODAPE AS CONTEUDO,
            'Alerta 1 Hora (' + T.OPERACAO_TXT + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_V2_1H' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                              AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_1H, 'P') = 'P' AND T.MINUTOS_CONTADOS >= 60;

        UPDATE C SET ALERTA_1H = 'E'
        FROM CONTROLE_AVISO_CHEGADA_V2 C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                        AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_1H, 'P') = 'P' AND T.MINUTOS_CONTADOS >= 60;
        COMMIT TRAN;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
    END CATCH;

    -- ALERTA DE 2 HORAS
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            T.EMAIL_DESTINO AS EMAIL,
            @HTML_TOPO + '#ff6347"><h2>Notificação de Tempo no Cliente (2 Horas).</td></tr></table>' +
            'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a ' + CASE WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END + ' há 2 horas' + T.TEXTO_CLIENTE +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            T.TEXTO_CONTAGEM +
            ISNULL(T.ANOTACAO, '') + @HTML_RODAPE AS CONTEUDO,
            'Alerta 2 Horas (' + T.OPERACAO_TXT + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_V2_2H' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                              AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_2H, 'P') = 'P' AND T.MINUTOS_CONTADOS >= 120;

        UPDATE C SET ALERTA_2H = 'E'
        FROM CONTROLE_AVISO_CHEGADA_V2 C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                        AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_2H, 'P') = 'P' AND T.MINUTOS_CONTADOS >= 120;
        COMMIT TRAN;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
    END CATCH;

    -- ALERTA DE 3 HORAS
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            T.EMAIL_DESTINO AS EMAIL,
            @HTML_TOPO + '#ff0000"><h2>Notificação de Tempo no Cliente (3 Horas).</td></tr></table>' +
            'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a ' + CASE WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END + ' há 3 horas' + T.TEXTO_CLIENTE +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            T.TEXTO_CONTAGEM +
            ISNULL(T.ANOTACAO, '') + @HTML_RODAPE AS CONTEUDO,
            'Alerta 3 Horas (' + T.OPERACAO_TXT + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_V2_3H' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                              AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_3H, 'P') = 'P' AND T.MINUTOS_CONTADOS >= 180;

        UPDATE C SET ALERTA_3H = 'E'
        FROM CONTROLE_AVISO_CHEGADA_V2 C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                        AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_3H, 'P') = 'P' AND T.MINUTOS_CONTADOS >= 180;
        COMMIT TRAN;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
    END CATCH;

    -- ALERTA DE SAÍDA DO CLIENTE
    -- parte do controle (chegada enviada, saída pendente) e só para grupos que já não estão no raio
    -- (evita avisar a saída de uma coleta onde o CT-e já tem SAIDA_COLETA enquanto o veículo ainda está lá).
    -- Confirmação: a saída precisa ter pelo menos @MINUTOS_CONFIRMA_SAIDA minutos e o veículo continuar
    -- fora do raio nesta execução. Se o GPS falhar e marcar saída com o veículo ainda no cliente, ele volta
    -- ao filtro da chegada na execução seguinte e o e-mail não sai. como o job roda a cada 5 min, o e-mail
    -- de saída chega entre 10 e 15 min depois da saída.

    SELECT C.ID, C.MANIFESTO, C.COD_VEICULO, C.TIPO_OPERACAO, C.COD_PAGADOR, C.COD_CLIENTE,
           C.FILIAL_MANIF, C.SERIE_MANIF, C.NUM_MANIF, C.DATA_CHEGADA, CAST(NULL AS DATETIME) AS DATA_SAIDA
    INTO #TEMP_SAIDA
    FROM CONTROLE_AVISO_CHEGADA_V2 C
    WHERE C.ALERTA_CHEGADA = 'E' AND ISNULL(C.ALERTA_SAIDA, 'P') = 'P'
      AND C.DATA_CHEGADA IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM #TEMP_VEICULOS_RAIO T
                      WHERE T.MANIFESTO = C.MANIFESTO AND T.COD_VEICULO = C.COD_VEICULO AND T.TIPO_OPERACAO = C.TIPO_OPERACAO);

    IF EXISTS (SELECT 1 FROM #TEMP_SAIDA)
    BEGIN
        -- 7a. Saída pelos documentos do grupo: CT-e (CONHECIMENTOS) e OST (ORDENS_SERVICO), SAIDA_COLETA / SAIDA_ENTREGA
        UPDATE S SET DATA_SAIDA = R.DATA_SAIDA
        FROM #TEMP_SAIDA S
        INNER JOIN (
            SELECT D.ID, MAX(D.DATA_SAIDA) AS DATA_SAIDA
            FROM (
                SELECT S2.ID, CASE WHEN S2.TIPO_OPERACAO = 'CARGA' THEN CON.SAIDA_COLETA ELSE CON.SAIDA_ENTREGA END AS DATA_SAIDA
                FROM #TEMP_SAIDA S2
                INNER JOIN MANIFESTO_DOCS IMA (NOLOCK) ON IMA.FILIAL_MANIF = S2.FILIAL_MANIF AND IMA.SERIE_MANIF = S2.SERIE_MANIF AND IMA.NUM_MANIF = S2.NUM_MANIF
                                              AND IMA.TIPO_DOC = 'C'
                INNER JOIN CONHECIMENTOS CON (NOLOCK) ON CON.COD_FILIAL = IMA.FILIAL_DOC AND CON.SERIE_CTE = IMA.SERIE_DOC AND CON.NUM_CTE = IMA.NUM_DOC
                WHERE CON.SITUACAO IN ('E','D')
                  AND (S2.COD_PAGADOR IS NULL OR CON.COD_PAGADOR = S2.COD_PAGADOR)
                  AND S2.COD_CLIENTE = CASE WHEN S2.TIPO_OPERACAO = 'DESCARGA'
                                       THEN ISNULL(NULLIF(CON.LOCAL_ENTREGA, 0), CON.COD_DESTINATARIO)
                                       ELSE ISNULL(NULLIF(CON.LOCAL_COLETA, 0), CON.COD_REMETENTE) END
                UNION ALL
                SELECT S2.ID, CASE WHEN S2.TIPO_OPERACAO = 'CARGA' THEN ORD.SAIDA_COLETA ELSE ORD.SAIDA_ENTREGA END
                FROM #TEMP_SAIDA S2
                INNER JOIN MANIFESTO_DOCS IMA (NOLOCK) ON IMA.FILIAL_MANIF = S2.FILIAL_MANIF AND IMA.SERIE_MANIF = S2.SERIE_MANIF AND IMA.NUM_MANIF = S2.NUM_MANIF
                                              AND IMA.TIPO_DOC = 'O'
                INNER JOIN ORDENS_SERVICO ORD (NOLOCK) ON ORD.COD_FILIAL = IMA.FILIAL_DOC AND ORD.SERIE_OS = IMA.SERIE_DOC AND ORD.CODIGO = IMA.NUM_DOC
                WHERE ORD.SITUACAO IN ('E','D','B')
                  AND (S2.COD_PAGADOR IS NULL OR ORD.COD_PAGADOR = S2.COD_PAGADOR)
                  AND S2.COD_CLIENTE = CASE WHEN S2.TIPO_OPERACAO = 'DESCARGA'
                                       THEN ISNULL(NULLIF(ORD.LOCAL_ENTREGA, 0), ORD.COD_DESTINATARIO)
                                       ELSE ISNULL(NULLIF(ORD.LOCAL_COLETA, 0), ORD.COD_REMETENTE) END
            ) D
            GROUP BY D.ID
        ) R ON R.ID = S.ID
        WHERE R.DATA_SAIDA > S.DATA_CHEGADA;

        -- TEMPORARIO ATE CONFIRMAR SOBRE CAMPOS DA CONHECIMENTOS: sem data na CONHECIMENTOS → saída calculada pela view,
        -- lida só para os manifestos que ainda estão sem saída
        IF EXISTS (SELECT 1 FROM #TEMP_SAIDA WHERE DATA_SAIDA IS NULL)
        BEGIN
            SELECT V.MANIFESTO, V.CAVALO AS COD_VEICULO,
                   CASE WHEN CHARINDEX(' - ', V.TOMADOR) > 0 THEN TRY_CAST(LEFT(V.TOMADOR, CHARINDEX(' - ', V.TOMADOR) - 1) AS INT) END AS COD_REM,
                   CASE WHEN CHARINDEX(' - ', V.DEST_LINHA) > 0 THEN TRY_CAST(LEFT(V.DEST_LINHA, CHARINDEX(' - ', V.DEST_LINHA) - 1) AS INT) END AS COD_DES,
                   V.CHEG_CARGA_DATE, V.SAI_CARGA_DATE, V.FIM_DESCARGA_DATE
            INTO #TEMP_SAIDA_VIEW
            FROM VW_ENTREGAS V
            WHERE V.MANIFESTO IN (SELECT MANIFESTO FROM #TEMP_SAIDA WHERE DATA_SAIDA IS NULL)
               -- coleta que saiu sem manifesto: pela placa (o manifesto pode ter sido emitido depois)
               OR V.CAVALO IN (SELECT COD_VEICULO FROM #TEMP_SAIDA WHERE DATA_SAIDA IS NULL AND MANIFESTO LIKE 'SEM MANIFESTO %');

            UPDATE S SET DATA_SAIDA = R.DATA_SAIDA
            FROM #TEMP_SAIDA S
            INNER JOIN (
                SELECT S2.ID,
                       MAX(CASE WHEN S2.TIPO_OPERACAO = 'CARGA' AND (S2.COD_CLIENTE IS NULL OR V.COD_REM = S2.COD_CLIENTE) THEN V.SAI_CARGA_DATE
                                WHEN S2.TIPO_OPERACAO = 'DESCARGA' AND (S2.COD_CLIENTE IS NULL OR V.COD_DES = S2.COD_CLIENTE) THEN V.FIM_DESCARGA_DATE END) AS DATA_SAIDA
                FROM #TEMP_SAIDA S2
                INNER JOIN #TEMP_SAIDA_VIEW V ON V.MANIFESTO = S2.MANIFESTO AND V.COD_VEICULO = S2.COD_VEICULO
                WHERE S2.DATA_SAIDA IS NULL
                GROUP BY S2.ID
            ) R ON R.ID = S.ID
            WHERE R.DATA_SAIDA > S.DATA_CHEGADA;

            -- coleta com chave provisória (saiu sem manifesto): primeira saída da view, pela placa e pelo remetente,
            -- de uma linha com chegada a até 12 h da do controle (a chegada da view pode ter mudado um pouco)
            UPDATE S SET DATA_SAIDA = R.DATA_SAIDA
            FROM #TEMP_SAIDA S
            INNER JOIN (
                SELECT S2.ID, MIN(V.SAI_CARGA_DATE) AS DATA_SAIDA
                FROM #TEMP_SAIDA S2
                INNER JOIN #TEMP_SAIDA_VIEW V ON V.COD_VEICULO = S2.COD_VEICULO AND V.COD_REM = S2.COD_CLIENTE
                                             AND V.CHEG_CARGA_DATE BETWEEN DATEADD(HOUR, -12, S2.DATA_CHEGADA) AND DATEADD(HOUR, 12, S2.DATA_CHEGADA)
                WHERE S2.DATA_SAIDA IS NULL AND S2.MANIFESTO LIKE 'SEM MANIFESTO %' AND S2.TIPO_OPERACAO = 'CARGA'
                  AND V.SAI_CARGA_DATE > S2.DATA_CHEGADA
                GROUP BY S2.ID
            ) R ON R.ID = S.ID;

            DROP TABLE #TEMP_SAIDA_VIEW;
        END

        -- veículo ainda dentro da cerca do cliente (CERCA_PASSAGENS sem DATA_SAIDA) → não saiu, mesmo com
        -- saída calculada. A view, quando a cerca não tem saída, calcula a saída pelo raio do cadastro de clientes, e os dois
        -- nem sempre batem (caso observado: veículo parado no cliente a ~196 m do ponto do cadastro, raio 184 m,
        -- dentro da cerca → a view marcou a saída e o veículo nunca voltava ao filtro da chegada).
        -- Só conta a entrada desta visita (até 12 h antes da chegada), para não travar em registro antigo aberto.
        UPDATE S SET DATA_SAIDA = NULL
        FROM #TEMP_SAIDA S
        WHERE S.DATA_SAIDA IS NOT NULL
          AND EXISTS (SELECT 1
                      FROM VEICULOS V (NOLOCK)
                      INNER JOIN CERCA_PASSAGENS H (NOLOCK) ON H.VEICULO = V.COD_VEICULO
                      INNER JOIN CERCA CR (NOLOCK) ON CR.ID = H.CERCA_ID
                      WHERE V.PLACA_VEICULO = S.COD_VEICULO AND CR.COD_PARCEIRO = S.COD_CLIENTE
                        AND H.DATA_SAIDA IS NULL
                        AND H.DATA_ENTRADA >= DATEADD(HOUR, -12, S.DATA_CHEGADA));

        BEGIN TRY
            BEGIN TRAN;
            INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
            SELECT
                ISNULL(C.EMAIL_DESTINO, @DEFAULT_EMAIL) AS EMAIL,
                @HTML_TOPO + '#2E8B57"><h2>Notificação de Saída do Cliente.</td></tr></table>' +
                'Saída do veículo <b>' + C.COD_VEICULO + '</b> após a ' + CASE WHEN C.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END +
                ' no cliente (<b>' + ISNULL(C.NOME_CLIENTE, '') + '</b>)' +
                ISNULL(' - Pagador: <b>' + C.NOME_PAGADOR + '</b>', '') +
                ISNULL(' - ' + C.DOCUMENTOS, '') +
                CASE WHEN C.TIPO_OPERACAO = 'DESCARGA' THEN ISNULL(' - NF: ' + C.NOTAS_FISCAIS, '') ELSE '' END +
                ISNULL(' - OT: ' + C.NUM_OT, '') +
                '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), C.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), C.DATA_CHEGADA, 108) +
                '<br><b>Saída registrada em:</b> ' + CONVERT(VARCHAR(10), S.DATA_SAIDA, 103) + ' às ' + CONVERT(VARCHAR(5), S.DATA_SAIDA, 108) +
                '<br><b>Tempo total no cliente:</b> ' + F.TOTAL +
                '<br><b>Tempo cobrado (acima de 3 h):</b> ' + F.COBRADO +
                ISNULL(C.ANOTACAO, '') + @HTML_RODAPE AS CONTEUDO,
                'Saída (' + CASE WHEN C.TIPO_OPERACAO = 'CARGA' THEN 'Carga' ELSE 'Descarga' END + ') - Veículo ' + C.COD_VEICULO AS ASSUNTO,
                'ALERTA_RAIO_V2_SAIDA' AS ORIGEM,
                'P' AS STATUS,
                GETDATE() AS DATA_INCLUSAO
            FROM #TEMP_SAIDA S
            INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.ID = S.ID
            CROSS APPLY dbo.FN_MINUTOS_JANELA_V2(C.DATA_CHEGADA, S.DATA_SAIDA) J
            -- "16h18min": total corrido e cobrado (tempo contado na janela 08h–18h - 3 h; o contado não aparece no e-mail)
            CROSS APPLY (SELECT DATEDIFF(MINUTE, C.DATA_CHEGADA, S.DATA_SAIDA) AS TOTAL,
                                J.MINUTOS - @MINUTOS_MIN_SAIDA AS COBRADO) M
            CROSS APPLY (SELECT CAST(M.TOTAL / 60 AS VARCHAR(10)) + 'h' + RIGHT('0' + CAST(M.TOTAL % 60 AS VARCHAR(2)), 2) + 'min' AS TOTAL,
                                CAST(M.COBRADO / 60 AS VARCHAR(10)) + 'h' + RIGHT('0' + CAST(M.COBRADO % 60 AS VARCHAR(2)), 2) + 'min' AS COBRADO) F
            WHERE S.DATA_SAIDA IS NOT NULL AND ISNULL(C.ALERTA_SAIDA, 'P') = 'P'
              AND S.DATA_SAIDA <= DATEADD(MINUTE, -@MINUTOS_CONFIRMA_SAIDA, GETDATE())
              AND J.MINUTOS >= @MINUTOS_MIN_SAIDA;

            -- saída confirmada: 'E' = e-mail enviado; 'N' = menos de 3 h contadas, sem e-mail (só registra a saída)
            UPDATE C SET ALERTA_SAIDA = CASE WHEN J.MINUTOS >= @MINUTOS_MIN_SAIDA THEN 'E' ELSE 'N' END,
                         DATA_SAIDA = S.DATA_SAIDA
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_SAIDA S ON S.ID = C.ID
            CROSS APPLY dbo.FN_MINUTOS_JANELA_V2(C.DATA_CHEGADA, S.DATA_SAIDA) J
            WHERE S.DATA_SAIDA IS NOT NULL AND ISNULL(C.ALERTA_SAIDA, 'P') = 'P'
              AND S.DATA_SAIDA <= DATEADD(MINUTE, -@MINUTOS_CONFIRMA_SAIDA, GETDATE());
            COMMIT TRAN;
        END TRY
        BEGIN CATCH
            IF @@TRANCOUNT > 0 ROLLBACK TRAN;
        END CATCH;
    END

    -- limpeza de registros antigos da tabela de controle (viagens com mais de 7 dias)
    DELETE FROM CONTROLE_AVISO_CHEGADA_V2 WHERE DATA_CHEGADA < GETDATE() - 7;

    DROP TABLE #TEMP_SAIDA;
    DROP TABLE #TEMP_VEICULOS_RAIO;
    DROP TABLE #TEMP_GRUPOS;
    DROP TABLE #TEMP_NFS;
    DROP TABLE #TEMP_DOCS;
    DROP TABLE #TEMP_DOCS_BASE;
    DROP TABLE #TEMP_CHEGADAS;
    DROP TABLE #TEMP_VEICULOS_RAIO_BASICO;
END
GO
