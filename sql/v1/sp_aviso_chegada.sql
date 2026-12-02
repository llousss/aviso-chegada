-- V1 (produção): avisos de chegada, 1 h, 2 h e 3 h, sem aviso de saída, sem separação por pagador e com
-- tempo corrido (sem janela de horário). Mantida aqui para comparação com a V2.

CREATE OR ALTER PROCEDURE [dbo].[SP_AVISO_CHEGADA]
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @DEFAULT_EMAIL VARCHAR(MAX) = 'operacao@transportadora.exemplo';

    -- pega os veículos atuais no raio (passo 1)
    SELECT
        MANIFESTO,
        CAVALO AS COD_VEICULO,
        DEST_LINHA AS CLIENTE_DESTINO,
        TOMADOR AS CLIENTE_REMETENTE,
        STATUS,
        CASE
            WHEN STATUS = '04 CHEG. REMETENTE' THEN 'CARGA'
            WHEN STATUS = '06 CHEG. DESCARGA' THEN 'DESCARGA'
        END AS TIPO_OPERACAO,
        CASE
            WHEN STATUS = '04 CHEG. REMETENTE' THEN CHEG_CARGA_DATE
            WHEN STATUS = '06 CHEG. DESCARGA' THEN INI_DESCARGA_DATE
        END AS DATA_CHEGADA,
        FILIAL_PC,
        CODIGO_PC,
        FIL_CTE,
        SER_CTE,
        COD_CTE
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
    AND MANIFESTO IS NOT NULL;

    -- Enriquecimento (Passo 2): Agrupamento por Veículo para evitar E-mails duplicados
    SELECT
        T_INNER.MANIFESTO,
        T_INNER.COD_VEICULO,
        T_INNER.TIPO_OPERACAO,
        MAX(T_INNER.DATA_CHEGADA) AS DATA_CHEGADA,

        --CASE
        --    WHEN PRC.GRUPO_OPERACAO = 'GRUPO_A' THEN 'contato1@cliente-a.exemplo;operacao@transportadora.exemplo'
        --    WHEN PRC.GRUPO_OPERACAO = 'GRUPO_B' THEN 'contato1@cliente-b.exemplo;contato2@cliente-b.exemplo;operacao@transportadora.exemplo'
        --    WHEN PRC.GRUPO_OPERACAO = 'GRUPO_C' THEN 'contato1@cliente-c.exemplo;operacao@transportadora.exemplo'
        --    ELSE @DEFAULT_EMAIL
        --END AS EMAIL_DESTINO,

		MAX(CASE
            WHEN PRC.GRUPO_OPERACAO = 'GRUPO_A' THEN 'operacao@transportadora.exemplo;grupo-a@m.m'
            WHEN PRC.GRUPO_OPERACAO = 'GRUPO_B' THEN 'operacao@transportadora.exemplo;grupo-b@m.m'
            WHEN PRC.GRUPO_OPERACAO = 'GRUPO_C' THEN 'operacao@transportadora.exemplo;grupo-c@m.m'
            ELSE @DEFAULT_EMAIL
        END) AS EMAIL_DESTINO,
        MAX(ISNULL(CLI.RAZAO_SOCIAL, CASE WHEN T_INNER.TIPO_OPERACAO = 'CARGA' THEN T_INNER.CLIENTE_REMETENTE ELSE T_INNER.CLIENTE_DESTINO END)) AS NOME_CLIENTE,
        (
            SELECT STUFF((
                SELECT DISTINCT ', ' + CAST(N.NOTA_FISCAL AS VARCHAR)
                FROM #TEMP_VEICULOS_RAIO_BASICO B
                INNER JOIN CONHECIMENTO_NOTAS N (NOLOCK) ON N.COD_FILIAL = B.FIL_CTE AND N.SERIE_CTE = B.SER_CTE AND N.NUM_CTE = B.COD_CTE
                WHERE B.MANIFESTO = T_INNER.MANIFESTO AND B.COD_VEICULO = T_INNER.COD_VEICULO AND B.TIPO_OPERACAO = T_INNER.TIPO_OPERACAO
                FOR XML PATH('')
            ), 1, 2, '')
        ) AS NOTAS_FISCAIS_STR,
        (
            SELECT STUFF((
                SELECT DISTINCT ', ' + CAST(N.NUM_OT AS VARCHAR)
                FROM #TEMP_VEICULOS_RAIO_BASICO B
                INNER JOIN CONHECIMENTO_NOTAS N (NOLOCK) ON N.COD_FILIAL = B.FIL_CTE AND N.SERIE_CTE = B.SER_CTE AND N.NUM_CTE = B.COD_CTE
                WHERE B.MANIFESTO = T_INNER.MANIFESTO AND B.COD_VEICULO = T_INNER.COD_VEICULO AND B.TIPO_OPERACAO = T_INNER.TIPO_OPERACAO
                  AND N.NUM_OT IS NOT NULL AND RTRIM(LTRIM(N.NUM_OT)) <> ''
                FOR XML PATH('')
            ), 1, 2, '')
        ) AS NUM_OT
    INTO #TEMP_VEICULOS_RAIO
    FROM #TEMP_VEICULOS_RAIO_BASICO T_INNER
    LEFT JOIN PROGRAMACOES_CARGA PRC (NOLOCK) ON PRC.COD_FILIAL = T_INNER.FILIAL_PC AND PRC.CODIGO = T_INNER.CODIGO_PC
    LEFT JOIN CLIENTES CLI (NOLOCK) ON CLI.COD_PARCEIRO =
        CASE
            WHEN T_INNER.TIPO_OPERACAO = 'CARGA' AND CHARINDEX(' - ', T_INNER.CLIENTE_REMETENTE) > 0
        THEN CAST(LEFT(T_INNER.CLIENTE_REMETENTE, CHARINDEX(' - ', T_INNER.CLIENTE_REMETENTE) - 1) AS INT)
            WHEN T_INNER.TIPO_OPERACAO = 'DESCARGA' AND CHARINDEX(' - ', T_INNER.CLIENTE_DESTINO) > 0
                THEN CAST(LEFT(T_INNER.CLIENTE_DESTINO, CHARINDEX(' - ', T_INNER.CLIENTE_DESTINO) - 1) AS INT)
        END
    GROUP BY T_INNER.MANIFESTO, T_INNER.COD_VEICULO, T_INNER.TIPO_OPERACAO;

    -- OTIMIZACAO: PK Temporaria para acelerar JOINs subsequentes
    CREATE CLUSTERED INDEX IX_TEMP_RAIO ON #TEMP_VEICULOS_RAIO(MANIFESTO, COD_VEICULO, TIPO_OPERACAO);

    -- insere os novos veículos/viagens na tabela de controle
    INSERT INTO CONTROLE_AVISO_CHEGADA (MANIFESTO, COD_VEICULO, TIPO_OPERACAO, DATA_CHEGADA)
    SELECT T.MANIFESTO, T.COD_VEICULO, T.TIPO_OPERACAO, T.DATA_CHEGADA
    FROM #TEMP_VEICULOS_RAIO T
    LEFT JOIN CONTROLE_AVISO_CHEGADA C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
    WHERE C.ID IS NULL;

    -- =========================================================================
    -- ALERTA DE CHEGADA (0 HORAS)
    -- =========================================================================
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            T.EMAIL_DESTINO AS EMAIL,
            '<html><head><style>td {padding-left:5px;padding-right:5px;padding-top:1px;padding-bottom:1px;font-size:10pt;} </style></head><body><table cellpadding=0 cellspacing=0 border=0 width=100%><tr bgcolor="white"><td width="25"></td> <td width="100%"> <font coloR = "#4682B4"><h2>Notificação de Chegada em Cliente.</td></tr></table>' +
            CASE
                WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'Chegada do veículo <b>' + T.COD_VEICULO + '</b> para descarga no cliente (<b>' + T.NOME_CLIENTE + '</b>)' + ISNULL(' - NF: ' + T.NOTAS_FISCAIS_STR, '') + ISNULL(' - OT: ' + T.NUM_OT, '')
                ELSE 'Chegada do veículo <b>' + T.COD_VEICULO + '</b> para coleta no cliente (<b>' + T.NOME_CLIENTE + '</b>)' + ISNULL(' - OT: ' + T.NUM_OT, '')
            END +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            '<br><br><h6>Mensagem enviada automaticamente pelo sistema, <b>não responder.</b></h6></body></html>' AS CONTEUDO,
            'Chegada (' + CASE WHEN T.TIPO_OPERACAO='CARGA' THEN 'Carga' ELSE 'Descarga' END + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_CHEGADA' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
        WHERE ISNULL(C.ALERTA_CHEGADA, 'P') = 'P' AND T.DATA_CHEGADA IS NOT NULL;

        UPDATE C SET ALERTA_CHEGADA = 'E'
        FROM CONTROLE_AVISO_CHEGADA C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
        WHERE ISNULL(C.ALERTA_CHEGADA, 'P') = 'P' AND T.DATA_CHEGADA IS NOT NULL;
        COMMIT TRAN;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
    END CATCH;

    -- =========================================================================
    -- ALERTA DE 1 HORA
    -- =========================================================================
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            T.EMAIL_DESTINO AS EMAIL,
            '<html><head><style>td {padding-left:5px;padding-right:5px;padding-top:1px;padding-bottom:1px;font-size:10pt;} </style></head><body><table cellpadding=0 cellspacing=0 border=0 width=100%><tr bgcolor="white"><td width="25"></td> <td width="100%"> <font coloR = "#fca903"><h2>Notificação de Tempo no Cliente (1 Hora).</td></tr></table>' +
            CASE
                WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a descarga há 1 hora no cliente (<b>' + T.NOME_CLIENTE + '</b>)' + ISNULL(' - NF: ' + T.NOTAS_FISCAIS_STR, '') + ISNULL(' - OT: ' + T.NUM_OT, '')
                ELSE 'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a coleta há 1 hora no cliente (<b>' + T.NOME_CLIENTE + '</b>)' + ISNULL(' - OT: ' + T.NUM_OT, '')
            END +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            '<br><br><h6>Mensagem enviada automaticamente pelo sistema, <b>não responder.</b></h6></body></html>' AS CONTEUDO,
            'Alerta 1 Hora (' + CASE WHEN T.TIPO_OPERACAO='CARGA' THEN 'Carga' ELSE 'Descarga' END + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_1H' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
        WHERE ISNULL(C.ALERTA_1H, 'P') = 'P' AND T.DATA_CHEGADA <= DATEADD(MINUTE, -60, GETDATE());

        UPDATE C SET ALERTA_1H = 'E'
        FROM CONTROLE_AVISO_CHEGADA C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
        WHERE ISNULL(C.ALERTA_1H, 'P') = 'P' AND T.DATA_CHEGADA <= DATEADD(MINUTE, -60, GETDATE());
        COMMIT TRAN;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
    END CATCH;

    -- =========================================================================
    -- ALERTA DE 2 HORAS
    -- =========================================================================
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            T.EMAIL_DESTINO AS EMAIL,
            '<html><head><style>td {padding-left:5px;padding-right:5px;padding-top:1px;padding-bottom:1px;font-size:10pt;} </style></head><body><table cellpadding=0 cellspacing=0 border=0 width=100%><tr bgcolor="white"><td width="25"></td> <td width="100%"> <font coloR = "#ff6347"><h2>Notificação de Tempo no Cliente (2 Horas).</td></tr></table>' +
            CASE
                WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a descarga há 2 horas no cliente (<b>' + T.NOME_CLIENTE + '</b>)' + ISNULL(' - NF: ' + T.NOTAS_FISCAIS_STR, '') + ISNULL(' - OT: ' + T.NUM_OT, '')
                ELSE 'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a coleta há 2 horas no cliente (<b>' + T.NOME_CLIENTE + '</b>)' + ISNULL(' - OT: ' + T.NUM_OT, '')
            END +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            '<br><br><h6>Mensagem enviada automaticamente pelo sistema, <b>não responder.</b></h6></body></html>' AS CONTEUDO,
            'Alerta 2 Horas (' + CASE WHEN T.TIPO_OPERACAO='CARGA' THEN 'Carga' ELSE 'Descarga' END + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_2H' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
        WHERE ISNULL(C.ALERTA_2H, 'P') = 'P' AND T.DATA_CHEGADA <= DATEADD(MINUTE, -120, GETDATE());

        UPDATE C SET ALERTA_2H = 'E'
        FROM CONTROLE_AVISO_CHEGADA C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
        WHERE ISNULL(C.ALERTA_2H, 'P') = 'P' AND T.DATA_CHEGADA <= DATEADD(MINUTE, -120, GETDATE());
        COMMIT TRAN;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
    END CATCH;

    -- =========================================================================
    -- ALERTA DE 3 HORAS
    -- =========================================================================
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            T.EMAIL_DESTINO AS EMAIL,
            '<html><head><style>td {padding-left:5px;padding-right:5px;padding-top:1px;padding-bottom:1px;font-size:10pt;} </style></head><body><table cellpadding=0 cellspacing=0 border=0 width=100%><tr bgcolor="white"><td width="25"></td> <td width="100%"> <font coloR = "#ff0000"><h2>Notificação de Tempo no Cliente (3 Horas).</td></tr></table>' +
            CASE
                WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a descarga há 3 horas no cliente (<b>' + T.NOME_CLIENTE + '</b>)' + ISNULL(' - NF: ' + T.NOTAS_FISCAIS_STR, '') + ISNULL(' - OT: ' + T.NUM_OT, '')
                ELSE 'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a coleta há 3 horas no cliente (<b>' + T.NOME_CLIENTE + '</b>)' + ISNULL(' - OT: ' + T.NUM_OT, '')
            END +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            '<br><br><h6>Mensagem enviada automaticamente pelo sistema, <b>não responder.</b></h6></body></html>' AS CONTEUDO,
            'Alerta 3 Horas (' + CASE WHEN T.TIPO_OPERACAO='CARGA' THEN 'Carga' ELSE 'Descarga' END + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_3H' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
        WHERE ISNULL(C.ALERTA_3H, 'P') = 'P' AND T.DATA_CHEGADA <= DATEADD(MINUTE, -180, GETDATE());

        UPDATE C SET ALERTA_3H = 'E'
        FROM CONTROLE_AVISO_CHEGADA C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
        WHERE ISNULL(C.ALERTA_3H, 'P') = 'P' AND T.DATA_CHEGADA <= DATEADD(MINUTE, -180, GETDATE());
        COMMIT TRAN;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
    END CATCH;

    -- limpeza de registros antigos da tabela de controle (viagens com mais de 7 dias)
    DELETE FROM CONTROLE_AVISO_CHEGADA WHERE DATA_CHEGADA < GETDATE() - 7;

    DROP TABLE #TEMP_VEICULOS_RAIO_BASICO;
    DROP TABLE #TEMP_VEICULOS_RAIO;
END
