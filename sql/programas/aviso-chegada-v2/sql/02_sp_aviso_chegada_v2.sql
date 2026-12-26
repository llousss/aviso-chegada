-- SP_AVISO_CHEGADA_V2 — segunda versão do aviso de chegada e saída no cliente
--
-- Roda pelo job (03) a cada 5 minutos. Lê os veículos que a view de entregas (VW_ENTREGAS) mostra como
-- "chegada no remetente" (coleta) ou "chegada na descarga", grava um registro por visita na tabela de controle
-- (01) e coloca na fila de e-mails do ERP (FILA_EMAILS) os avisos de chegada, 1 h, 2 h, 3 h e saída.
--
-- Revisões citadas nos comentários (e nos do painel):
--   P23 saída pelo GPS do rastreador quando nem o documento nem a view mostram a saída
--   P24 pergunta ao motorista pelo WhatsApp; P26 a cada hora contada; P27/P30 prazo de 15 min nas três perguntas
--   P25 início da contagem (05h–08h, domingo e segunda cedo)
--   P31 e-mail da hora ao cliente só com NÃO do motorista
--   P32 saída durante uma falha de sinal do rastreador
--   P33 chegada num dia anterior ao da entrega/coleta programada
--   P34 saída da view desmentida pelo GPS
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
-- Início da contagem (P25): chegada entre 05:00 e 07:59 começa a contar às 08:00 do mesmo dia; chegada no domingo ou na
-- segunda antes das 08h, na segunda às 08:00; qualquer outra chegada conta desde a hora da chegada. Depois do início,
-- conta corrido até a saída, menos domingo 00h → segunda 08h. Chegada num dia anterior ao programado (P33: o motorista
-- dorme no cliente para fazer a entrega ou a coleta no dia certo) conta a partir das 08:00 do dia programado. Vale para
-- os alertas de 1h/2h/3h e para a regra das 3 h da saída. Chegada com início adiado: o e-mail de chegada sai na hora,
-- com o início da contagem no corpo. O e-mail de saída mostra só o tempo cobrado (o que passa de 3 h contadas).
--
-- Pergunta ao motorista (P24/P26): ao completar 1 h, 2 h e 3 h contadas, antes do e-mail daquela hora a SP grava uma
-- pergunta (PERGUNTA_MOTORISTA_V2, 05) e o gateway de WhatsApp manda ao motorista: "já foi chamado para a
-- carga/descarga?". O alerta da hora fica 'W' enquanto espera. SIM → 'R' nos alertas pendentes e na saída (sem e-mail ao
-- cliente nem cobrança; só um aviso para a equipe interna). NÃO → e-mail daquela hora. Quando a pergunta vai ao celular
-- do próprio motorista (P31), sem resposta não gera e-mail ('S') e pergunta que não chega vira aviso interno ('I').
--
-- Saída do cliente, para os grupos com chegada enviada, nesta ordem:
--   1) SAIDA_COLETA/SAIDA_ENTREGA dos documentos do grupo (ORIGEM_SAIDA 'DOC');
--   2) saída da view ('VIEW'). Se o rastreador mostra o veículo de volta dentro do cliente nos @MINUTOS_CONFIRMA_SAIDA min
--      seguintes, essa saída é descartada e vale a do GPS (P34);
--   3) saída pelo GPS ('GPS', P23): primeira posição fora do cliente, sem voltar;
--   4) falha de sinal ('SEM_SINAL', P32): se o rastreador ficou alguns minutos sem posição bem na saída, vale a última
--      posição dentro do cliente, para não cobrar minutos que o veículo não ficou.
-- Não sai enquanto o veículo estiver com a cerca do cliente aberta (CERCA_PASSAGENS sem DATA_SAIDA). Só manda o e-mail de
-- saída se o veículo ficou 3 h ou mais contadas no cliente (@MINUTOS_MIN_SAIDA; controle 'N' = saída sem e-mail).
-- Visita já encerrada em outro registro → 'X'; nenhuma posição no cliente → 'F'.
--
-- Destinatários (P26): chegada e avisos internos → @EMAIL_INTERNO; 1h/2h/3h e saída → cliente.
--
-- Nesta cópia o modo de validação vem ligado: tudo vai para @EMAIL_VALIDACAO (equipe interna). Com ele, os e-mails separados vão
-- para @EMAIL_VALIDACAO + pagador<COD_PAGADOR>@m.m (endereço fictício que só identifica o grupo) e o corpo mostra
-- os contatos tipo 8 que receberiam. As listas por grupo de operação ficam comentadas, com endereços fictícios.
--
-- Rodar DEPOIS do 01 (colunas do controle), do 04 (LOG_EXECUCAO_AVISO_V2) e do 05 (PERGUNTA_MOTORISTA_V2). Este arquivo
-- cria primeiro as funções FN_MINUTOS_CONTADOS_V2 e FN_MINUTOS_JANELA_V2 e depois a SP (rodar o arquivo inteiro).

-- minutos contados entre @INI (chegada) e @FIM e o início da contagem:
-- chegada num dia anterior ao da entrega/coleta programada (@PROGRAMADA, P33) → 08:00 do dia programado (PELA_PROGRAMADA
-- = 1); chegada entre 05:00 e 07:59 → 08:00 do mesmo dia; chegada de domingo 00:00 a segunda 07:59 → segunda 08:00; senão
-- a própria chegada (programada caindo no domingo → segunda 08:00 pela mesma regra). Depois do início conta corrido,
-- menos a pausa de domingo 00:00 a segunda 08:00 de cada semana (a faixa 05h–08h dos outros dias só vale no dia da
-- chegada). Olha 6 semanas (o controle é limpo com 7 dias). @FIM NULL ou antes do início → 0 minutos.
-- @PROGRAMADA NULL, no mesmo dia da chegada ou antes dela → regra de antes (P25).
CREATE OR ALTER FUNCTION [dbo].[FN_MINUTOS_CONTADOS_V2] (@INI DATETIME, @FIM DATETIME, @PROGRAMADA DATETIME)
RETURNS TABLE
AS
RETURN
    SELECT CASE WHEN @FIM > I.INICIO
                THEN DATEDIFF(MINUTE, I.INICIO, @FIM) - ISNULL((
                    SELECT SUM(O.MINUTOS) -- o SUM só pode ter coluna de dentro (erro 8124): o trecho vem pronto do APPLY
                    FROM GENERATE_SERIES(0, 5) N
                    CROSS APPLY (SELECT DATEADD(DAY, 7 * N.value, D.DOMINGO) AS INI,
                                        DATEADD(HOUR, 32, DATEADD(DAY, 7 * N.value, D.DOMINGO)) AS FIM) P -- dom 00:00 → seg 08:00
                    CROSS APPLY (SELECT DATEDIFF(MINUTE, CASE WHEN P.INI > I.INICIO THEN P.INI ELSE I.INICIO END,
                                                         CASE WHEN P.FIM < @FIM THEN P.FIM ELSE @FIM END) AS MINUTOS) O
                    WHERE P.INI < @FIM AND P.FIM > I.INICIO), 0)
                ELSE 0 END AS MINUTOS,
           I.INICIO AS INICIO_CONTAGEM,
           CAST(B.PELA_PROGRAMADA AS BIT) AS PELA_PROGRAMADA
    -- base: a chegada, ou 08:00 do dia programado quando a chegada é num dia anterior a ele (P33: o motorista chega na
    -- véspera para dormir no cliente e fazer a entrega/coleta no dia programado)
    FROM (SELECT CASE WHEN CAST(@PROGRAMADA AS DATE) > CAST(@INI AS DATE)
                      THEN DATEADD(HOUR, 8, CAST(CAST(@PROGRAMADA AS DATE) AS DATETIME)) ELSE @INI END AS BASE,
                 CASE WHEN CAST(@PROGRAMADA AS DATE) > CAST(@INI AS DATE) THEN 1 ELSE 0 END AS PELA_PROGRAMADA) B
    CROSS APPLY (SELECT CAST(CAST(B.BASE AS DATE) AS DATETIME) AS DIA,
                        DATEDIFF(DAY, '19000107', B.BASE) % 7 AS DIA_SEMANA) A -- 0 = domingo, 1 = segunda (07/01/1900 foi domingo; não depende do DATEFIRST)
    CROSS APPLY (SELECT CASE WHEN A.DIA_SEMANA = 0 THEN DATEADD(HOUR, 32, A.DIA)
                             WHEN A.DIA_SEMANA = 1 AND CAST(B.BASE AS TIME) < '08:00' THEN DATEADD(HOUR, 8, A.DIA)
                             WHEN CAST(B.BASE AS TIME) >= '05:00' AND CAST(B.BASE AS TIME) < '08:00' THEN DATEADD(HOUR, 8, A.DIA)
                             ELSE B.BASE END AS INICIO) I
    -- domingo da semana do início (a pausa dessa semana e das próximas)
    CROSS APPLY (SELECT DATEADD(DAY, -(DATEDIFF(DAY, '19000107', I.INICIO) % 7), CAST(CAST(I.INICIO AS DATE) AS DATETIME)) AS DOMINGO) D;
GO

-- função de antes (P25), mesma assinatura: continua para quem ainda chama com 2 parâmetros (dashboard de auditoria
-- antes da atualização). Sem a data programada = regra de antes.
CREATE OR ALTER FUNCTION [dbo].[FN_MINUTOS_JANELA_V2] (@INI DATETIME, @FIM DATETIME)
RETURNS TABLE
AS
RETURN
    SELECT F.MINUTOS, F.INICIO_CONTAGEM
    FROM dbo.FN_MINUTOS_CONTADOS_V2(@INI, @FIM, NULL) F;
GO

CREATE OR ALTER PROCEDURE [dbo].[SP_AVISO_CHEGADA_V2]
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @EMAIL_VALIDACAO VARCHAR(MAX) = 'equipe-ti@transportadora.exemplo;operacao@transportadora.exemplo'; -- validação: só a equipe interna
    DECLARE @DEFAULT_EMAIL VARCHAR(MAX) = @EMAIL_VALIDACAO;
    DECLARE @EMAIL_INTERNO VARCHAR(MAX) = @EMAIL_VALIDACAO; -- P26: chegada e "motorista chamado" (só a equipe interna; lista definitiva a definir na liberação)
    DECLARE @MODO_VALIDACAO BIT = 1;   -- 1 = e-mails separados só para nós (ver cabeçalho)
    DECLARE @COD_TIPO_CONTATO_ALERTA SMALLINT = 8; -- TIPOS_CONTATO: ALERTA CARGA/DESCARGA (EMAIL)
    DECLARE @MINUTOS_CONFIRMA_SAIDA INT = 10; -- saída só vale depois de X min fora do raio (falha de GPS; a cerca grava a reentrada com até ~6 min de atraso)
    DECLARE @MINUTOS_MIN_SAIDA INT = 180; -- e-mail de saída só com 3 h ou mais contadas no cliente (a cobrança começa após 3 h; ver FN_MINUTOS_CONTADOS_V2)
    DECLARE @MINUTOS_ESPERA_GPS INT = 60; -- saída pelo GPS só depois de X min (antes, o CT-e/OST e a view têm a vez) — P23
    DECLARE @HORAS_SEM_POSICAO INT = 2;   -- 'F' (não esteve no cliente) só com a chegada há X h ou mais — P23
    DECLARE @MINUTOS_SEM_SINAL INT = 5;       -- P32: intervalo sem posição que conta como buraco de sinal
    DECLARE @MINUTOS_SEM_SINAL_MAX INT = 60;  -- P32: buraco maior que isso não muda a saída (não dá para saber quando saiu)
    DECLARE @PERGUNTA_MOTORISTA BIT = 1;       -- 1 = às 3 h pergunta ao motorista pelo WhatsApp antes do e-mail; 0 = e-mail de 3 h direto
    DECLARE @MINUTOS_ESPERA_RESPOSTA INT = 15;    -- perguntas de 1h/2h: sem resposta em X min (desde o envio) → segue como NÃO
    DECLARE @MINUTOS_ESPERA_RESPOSTA_3H INT = 15; -- pergunta das 3 h: sem resposta em X min → NÃO; depois disso nenhuma resposta da visita vale (o gateway manda um lembrete 5 min antes)
    DECLARE @DIAS_HISTORICO_PERGUNTA INT = 30; -- perguntas/respostas guardadas por X dias (o controle fica só 7)
    IF OBJECT_ID(N'dbo.PERGUNTA_MOTORISTA_V2', N'U') IS NULL SET @PERGUNTA_MOTORISTA = 0;
    -- P31: 1 = a última pergunta enviada foi ao celular do próprio motorista (gateway fora do modo de validação) → e-mail da
    -- hora ao cliente só com NÃO; sem resposta → sem e-mail; pergunta que não chega ao motorista → aviso interno.
    -- 0 = validação (pergunta no celular da equipe interna) ou nenhuma pergunta enviada ainda → regra de antes.
    DECLARE @PERGUNTA_AO_MOTORISTA BIT = 0;
    IF @PERGUNTA_MOTORISTA = 1
        SELECT TOP 1 @PERGUNTA_AO_MOTORISTA = CASE WHEN RIGHT(REPLACE(TRANSLATE(ISNULL(P.TELEFONE_ENVIO, ''), '()-./+', '      '), ' ', ''), 8)
                                                        = RIGHT(REPLACE(TRANSLATE(ISNULL(P.TELEFONE, ''), '()-./+', '      '), ' ', ''), 8) THEN 1 ELSE 0 END
        FROM PERGUNTA_MOTORISTA_V2 P
        WHERE P.STATUS = 'E' AND P.TELEFONE_ENVIO IS NOT NULL AND P.TELEFONE IS NOT NULL
        ORDER BY P.DATA_ENVIO DESC;

    DECLARE @HTML_TOPO VARCHAR(MAX) = '<html><head><style>td {padding-left:5px;padding-right:5px;padding-top:1px;padding-bottom:1px;font-size:10pt;} </style></head><body><table cellpadding=0 cellspacing=0 border=0 width=100%><tr bgcolor="white"><td width="25"></td> <td width="100%"> <font coloR = "';
    DECLARE @HTML_RODAPE VARCHAR(MAX) = '<br><br><h6>Mensagem enviada automaticamente pelo sistema, <b>não responder.</b></h6></body></html>';

    -- log da execução (dashboard): FIM vazio = execução interrompida; erros dos blocos de e-mail em ERRO.
    -- O log nunca segura os alertas: sem a tabela ou com lock por mais de 5 s, segue sem log.
    DECLARE @ID_LOG INT, @GRUPOS INT, @EMAILS INT = 0, @N INT, @ERROS INT = 0, @ERRO NVARCHAR(2000);
    IF OBJECT_ID(N'dbo.LOG_EXECUCAO_AVISO_V2', N'U') IS NOT NULL
    BEGIN
        BEGIN TRY
            SET LOCK_TIMEOUT 5000;
            INSERT INTO dbo.LOG_EXECUCAO_AVISO_V2 (INICIO) VALUES (GETDATE());
            SET @ID_LOG = SCOPE_IDENTITY();
        END TRY
        BEGIN CATCH
            SET @ID_LOG = NULL;
        END CATCH;
    END
    SET LOCK_TIMEOUT -1;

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
        -- P33: coleta programada (carga, PROGRAMACOES_CARGA.DATA_COLETA_PROG) / entrega programada (descarga, PROGRAMACOES_CARGA.DATA_ENTREGA_PROG) do documento
        CASE
            WHEN STATUS = '04 CHEG. REMETENTE' THEN DATA_COLETA
            WHEN STATUS = '06 CHEG. DESCARGA' THEN ENTREGA_PROGRAMADA
        END AS DATA_PROGRAMADA,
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
    -- chegada (às vezes só depois da saída, e aí não havia alerta nenhum). Sem manifesto, a chegada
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
        MIN(B.DATA_PROGRAMADA) AS DATA_PROGRAMADA, -- P33: a mais cedo dos documentos da visita
        MAX(B.COD_CLIENTE) AS COD_CLIENTE,
        MAX(B.FILMDF) AS FILIAL_MANIF,
        MAX(B.SERMDF) AS SERIE_MANIF,
        MAX(B.CODMDF) AS NUM_MANIF,
        MAX(B.CHAVE_PROVISORIA) AS CHAVE_PROVISORIA,
        MAX(B.FILIAL_PC) AS FILIAL_PC, -- programação (PV → motorista quando ainda não há manifesto)
        MAX(B.CODIGO_PC) AS CODIGO_PC,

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
        -- tempo contado até agora (FN_MINUTOS_CONTADOS_V2) para os alertas de 1h/2h/3h
        J.MINUTOS AS MINUTOS_CONTADOS,
        CASE WHEN J.PELA_PROGRAMADA = 1
             THEN '<br><b>Contagem do tempo a partir de:</b> ' + CONVERT(VARCHAR(10), J.INICIO_CONTAGEM, 103) + ' às ' + CONVERT(VARCHAR(5), J.INICIO_CONTAGEM, 108)
                  + ' (chegada antes do dia da ' + CASE WHEN R.TIPO_OPERACAO = 'CARGA' THEN 'coleta' ELSE 'entrega' END
                  + ' programada para ' + CONVERT(VARCHAR(10), R.DATA_PROGRAMADA, 103) + ' às ' + CONVERT(VARCHAR(5), R.DATA_PROGRAMADA, 108)
                  + ': conta a partir das 08h do dia programado)'
             WHEN J.INICIO_CONTAGEM > R.DATA_CHEGADA
             THEN '<br><b>Contagem do tempo a partir de:</b> ' + CONVERT(VARCHAR(10), J.INICIO_CONTAGEM, 103) + ' às ' + CONVERT(VARCHAR(5), J.INICIO_CONTAGEM, 108)
                  + ' (chegada entre 05h e 08h conta a partir das 08h; de domingo 00h a segunda 08h não conta)'
             ELSE '' END AS TEXTO_CONTAGEM,
        J.INICIO_CONTAGEM,
        -- domingo 00:00 seguinte ao início da contagem (início da pausa de domingo 00h a segunda 08h; o início nunca cai nela)
        DATEADD(DAY, 7 - DATEDIFF(DAY, '19000107', J.INICIO_CONTAGEM) % 7, CAST(CAST(J.INICIO_CONTAGEM AS DATE) AS DATETIME)) AS PROXIMA_PAUSA
    INTO #TEMP_VEICULOS_RAIO
    FROM (
    SELECT
        G.MANIFESTO, G.COD_VEICULO, G.TIPO_OPERACAO, G.COD_PAGADOR,
        T.DATA_CHEGADA, T.DATA_PROGRAMADA, T.COD_CLIENTE, T.FILIAL_MANIF, T.SERIE_MANIF, T.NUM_MANIF,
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
                         'Pagador <b>sem contato tipo 8</b> no cadastro de contatos: iria para o e-mail padrão (' + @DEFAULT_EMAIL + ').')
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
    -- "CT-e: 100001, 100002 - OST: 20001" (NULL se o grupo não tem documento)
    CROSS APPLY (SELECT STUFF(ISNULL(' - CT-e: ' + R.CTES_STR, '') + ISNULL(' - OST: ' + R.OSTS_STR, ''), 1, 3, '') AS DOCUMENTOS) DOC
    CROSS APPLY dbo.FN_MINUTOS_CONTADOS_V2(R.DATA_CHEGADA, GETDATE(), R.DATA_PROGRAMADA) J;

    CREATE CLUSTERED INDEX IX_TEMP_RAIO_V2 ON #TEMP_VEICULOS_RAIO(MANIFESTO, COD_VEICULO, TIPO_OPERACAO, COD_PAGADOR);
    SELECT @GRUPOS = COUNT(*) FROM #TEMP_VEICULOS_RAIO;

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

    INSERT INTO CONTROLE_AVISO_CHEGADA_V2 (MANIFESTO, COD_VEICULO, TIPO_OPERACAO, COD_PAGADOR, DATA_CHEGADA, DATA_PROGRAMADA)
    SELECT T.MANIFESTO, T.COD_VEICULO, T.TIPO_OPERACAO, T.COD_PAGADOR, T.DATA_CHEGADA, T.DATA_PROGRAMADA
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
        NOME_PAGADOR = T.NOME_PAGADOR, ANOTACAO = T.ANOTACAO,
        DATA_PROGRAMADA = T.DATA_PROGRAMADA -- P33: a mesma que a contagem desta execução usou
    FROM CONTROLE_AVISO_CHEGADA_V2 C
    INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                    AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0);

    -- ALERTA DE CHEGADA (0 HORAS) — só para a equipe interna desde a P26 (o cliente recebe a partir do alerta de 1 h)
    BEGIN TRY
        BEGIN TRAN;
        INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
        SELECT
            @EMAIL_INTERNO AS EMAIL,
            @HTML_TOPO + '#4682B4"><h2>Notificação de Chegada em Cliente.</td></tr></table>' +
            'Chegada do veículo <b>' + T.COD_VEICULO + '</b> para ' + CASE WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END + T.TEXTO_CLIENTE +
            '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
            T.TEXTO_CONTAGEM +
            ISNULL(T.ANOTACAO, '') +
            '<br><br><font color="#808080">Aviso só para a equipe interna (não vai para o cliente).</font>' +
            @HTML_RODAPE AS CONTEUDO,
            'Chegada (' + T.OPERACAO_TXT + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
            'ALERTA_RAIO_V2_CHEGADA' AS ORIGEM,
            'P' AS STATUS,
            GETDATE() AS DATA_INCLUSAO
        FROM #TEMP_VEICULOS_RAIO T
        INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                              AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_CHEGADA, 'P') = 'P' AND T.DATA_CHEGADA IS NOT NULL;
        SET @N = @@ROWCOUNT;

        UPDATE C SET ALERTA_CHEGADA = 'E'
        FROM CONTROLE_AVISO_CHEGADA_V2 C
        INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                        AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
        WHERE ISNULL(C.ALERTA_CHEGADA, 'P') = 'P' AND T.DATA_CHEGADA IS NOT NULL;
        COMMIT TRAN;
        SET @EMAILS += @N;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRAN;
        SELECT @ERROS += 1, @ERRO = LEFT(ISNULL(@ERRO + N' | ', N'') + CONCAT(N'CHEGADA: ', ERROR_NUMBER(), N' linha ', ERROR_LINE(), N' - ', ERROR_MESSAGE()), 2000);
    END CATCH;

    -- PERGUNTA AO MOTORISTA A CADA HORA (P24/P26).
    -- Ao completar cada hora contada no cliente, a SP grava uma pergunta (PERGUNTA_MOTORISTA_V2, HORA 1/2/3) e o
    -- gateway de WhatsApp manda WhatsApp ao motorista: "já foi chamado para a carga/descarga?". O alerta daquela hora fica
    -- 'W' (esperando) e o e-mail ao cliente só sai com a resposta NÃO ou sem resposta no prazo:
    --   SIM (em qualquer pergunta da visita, até o fim do prazo da pergunta das 3 h) → a visita para: 1h/2h/3h pendentes ou
    --       esperando → 'R' e ALERTA_SAIDA 'P' → 'R' (sem e-mail ao cliente e sem cobrança); a equipe interna recebe um aviso;
    --   NÃO, sem resposta em MINUTOS_PRAZO min desde o envio (@MINUTOS_ESPERA_RESPOSTA nas de 1h/2h, 15 min desde a P27;
    --       @MINUTOS_ESPERA_RESPOSTA_3H na de 3 h), falha no envio ou pergunta não enviada no prazo → e-mail daquela hora
    --       ('E'); se o veículo já saiu do raio, 'N' (sem e-mail; a saída segue a regra normal).
    --   Depois do prazo da pergunta das 3 h nenhuma resposta vale (a SP_AVISO_V2_PERGUNTA_RESPOSTA recusa) e a cobrança
    --   segue pelo raio. NÃO atrasado a uma pergunta anterior vale para a pergunta da hora atual.
    -- Uma pergunta por hora por visita (manifesto + veículo + operação, mesmo com a visita separada por pagador; grupo novo
    -- da mesma visita ou registro duplicado — manifesto trocado/chave provisória — usa as perguntas da visita).
    -- Se a visita pula horas (ex.: chegada vista já com 2 h), só a hora atual pergunta; as anteriores ficam 'X'.
    -- Motorista: o do manifesto (MANIFESTOS.COD_MOTORISTA_1), senão o da PV da programação (PROGRAMACAO_VEICULOS.COD_MOTORISTA_1), senão o fixo do veículo
    -- (VEICULOS.COD_MOTORISTA). Sem celular (MOTORISTAS.CELULAR sem 10 a 13 dígitos) → e-mails de 1h/2h/3h direto, como antes.
    -- Desligar: @PERGUNTA_MOTORISTA = 0 (quem estiver em 'W' segue como NÃO). Erro aqui vai para o log e não segura os
    -- e-mails: quem continua 'P' recebe o e-mail da hora.
    -- DESTINO (P31): 'C' e-mail da hora ao cliente; 'I' aviso só interno (pergunta não chegou ao motorista); 'S' sem e-mail
    -- (motorista não respondeu). 'I' e 'S' só com @PERGUNTA_AO_MOTORISTA = 1.
    CREATE TABLE #TEMP_LIBERADAS (ID INT NOT NULL, HORA TINYINT NOT NULL, TEXTO VARCHAR(400),
                                  DESTINO CHAR(1) NOT NULL DEFAULT 'C', PRIMARY KEY (ID, HORA));

    IF @PERGUNTA_MOTORISTA = 1
    BEGIN
        BEGIN TRY
            -- perguntas sem visita (gravadas por uma SP anterior à P26): a visita é a própria pergunta
            IF EXISTS (SELECT 1 FROM PERGUNTA_MOTORISTA_V2 WHERE ID_VISITA IS NULL)
                UPDATE PERGUNTA_MOTORISTA_V2
                SET ID_VISITA = ID, HORA = ISNULL(HORA, 3), MINUTOS_PRAZO = ISNULL(MINUTOS_PRAZO, @MINUTOS_ESPERA_RESPOSTA)
                WHERE ID_VISITA IS NULL;

            -- 1) grupo no cliente sem pergunta, de uma visita que já tem: liga às perguntas dela. Mesma visita = mesmo
            --    manifesto e cliente (outro pagador), ou (como na P23) mesmo veículo, operação e cliente com saída ainda
            --    pendente ('P', ou 'R' sem saída registrada); nos dois casos com chegada a até 12 h (não pega visita antiga).
            UPDATE C SET ID_PERGUNTA = O.ID_PERGUNTA
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                            AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
            CROSS APPLY (SELECT MAX(C2.ID_PERGUNTA) AS ID_PERGUNTA
                         FROM CONTROLE_AVISO_CHEGADA_V2 C2
                         WHERE C2.ID <> C.ID AND C2.COD_VEICULO = C.COD_VEICULO AND C2.TIPO_OPERACAO = C.TIPO_OPERACAO
                           AND C2.ID_PERGUNTA IS NOT NULL
                           AND (C2.COD_CLIENTE = C.COD_CLIENTE OR (C2.COD_CLIENTE IS NULL AND C.COD_CLIENTE IS NULL))
                           AND C2.DATA_CHEGADA BETWEEN DATEADD(HOUR, -12, C.DATA_CHEGADA) AND DATEADD(HOUR, 12, C.DATA_CHEGADA)
                           AND (C2.MANIFESTO = C.MANIFESTO
                                OR ISNULL(C2.ALERTA_SAIDA, 'P') = 'P' OR (C2.ALERTA_SAIDA = 'R' AND C2.DATA_SAIDA IS NULL))) O
            WHERE C.ID_PERGUNTA IS NULL AND O.ID_PERGUNTA IS NOT NULL;

        END TRY
        BEGIN CATCH
            IF @@TRANCOUNT > 0 ROLLBACK TRAN;
            SELECT @ERROS += 1, @ERRO = LEFT(ISNULL(@ERRO + N' | ', N'') + CONCAT(N'PERGUNTA_LIGA: ', ERROR_NUMBER(), N' linha ', ERROR_LINE(), N' - ', ERROR_MESSAGE()), 2000);
        END CATCH;

        -- 2) SIM: a visita para (só se o e-mail de 3 h ainda não foi liberado e o SIM veio antes do fim do prazo das 3 h).
        --    Marca e aviso interno na mesma transação (falhou → nada muda e tenta de novo na próxima execução).
        BEGIN TRY
            CREATE TABLE #TEMP_SIM (ID INT PRIMARY KEY, ID_SIM INT);
            BEGIN TRAN;

            UPDATE C SET
                ALERTA_1H = CASE WHEN ISNULL(C.ALERTA_1H, 'P') IN ('P', 'W') THEN 'R' ELSE C.ALERTA_1H END,
                ALERTA_2H = CASE WHEN ISNULL(C.ALERTA_2H, 'P') IN ('P', 'W') THEN 'R' ELSE C.ALERTA_2H END,
                ALERTA_3H = 'R',
                ALERTA_SAIDA = CASE WHEN ISNULL(C.ALERTA_SAIDA, 'P') = 'P' THEN 'R' ELSE C.ALERTA_SAIDA END
            OUTPUT INSERTED.ID, S.ID INTO #TEMP_SIM (ID, ID_SIM)
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN PERGUNTA_MOTORISTA_V2 P ON P.ID = C.ID_PERGUNTA
            CROSS APPLY (SELECT TOP 1 S.ID
                         FROM PERGUNTA_MOTORISTA_V2 S
                         WHERE S.ID_VISITA = P.ID_VISITA AND S.RESPOSTA = 'SIM'
                           AND NOT EXISTS (SELECT 1 FROM PERGUNTA_MOTORISTA_V2 Q3
                                           WHERE Q3.ID_VISITA = P.ID_VISITA AND Q3.HORA = 3
                                             AND S.DATA_RESPOSTA > DATEADD(MINUTE, Q3.MINUTOS_PRAZO, ISNULL(Q3.DATA_ENVIO, Q3.DATA_INCLUSAO)))
                         ORDER BY S.DATA_RESPOSTA) S
            WHERE ISNULL(C.ALERTA_3H, 'P') IN ('P', 'W');

            -- aviso interno (uma vez por visita): o motorista foi chamado, sem e-mail ao cliente e sem cobrança
            IF EXISTS (SELECT 1 FROM #TEMP_SIM)
            BEGIN
                INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
                SELECT
                    @EMAIL_INTERNO AS EMAIL,
                    @HTML_TOPO + '#808080"><h2>Motorista Chamado no Cliente (aviso interno).</td></tr></table>' +
                    'O motorista <b>' + ISNULL(S.NOME_MOTORISTA, '?') + '</b> do veículo <b>' + C.COD_VEICULO + '</b> respondeu que já foi chamado para a '
                    + CASE WHEN C.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END
                    + ' no cliente (<b>' + ISNULL(C.NOME_CLIENTE, '') + '</b>)' + ISNULL(' - ' + C.DOCUMENTOS, '') +
                    '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), C.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), C.DATA_CHEGADA, 108) +
                    '<br><b>Resposta:</b> SIM à pergunta de ' + CAST(S.HORA AS VARCHAR(1)) + ' h, em ' + CONVERT(VARCHAR(10), S.DATA_RESPOSTA, 103)
                    + ' às ' + CONVERT(VARCHAR(5), S.DATA_RESPOSTA, 108)
                    + CASE S.ORIGEM_RESPOSTA WHEN 'PAINEL' THEN ' (registrada pelo painel)' WHEN 'TEXTO' THEN ' (por mensagem de texto)' ELSE '' END +
                    '<br>Sem cobrança: os alertas seguintes e o e-mail de saída não vão para o cliente.' +
                    '<br><br><font color="#808080">Aviso só para a equipe interna (não vai para o cliente).</font>' +
                    @HTML_RODAPE AS CONTEUDO,
                    'Motorista chamado (' + CASE WHEN C.TIPO_OPERACAO = 'CARGA' THEN 'Carga' ELSE 'Descarga' END + ') - Veículo ' + C.COD_VEICULO AS ASSUNTO,
                    'ALERTA_RAIO_V2_CHAMADO' AS ORIGEM,
                    'P' AS STATUS,
                    GETDATE() AS DATA_INCLUSAO
                FROM (SELECT MIN(X.ID) AS ID, MIN(X.ID_SIM) AS ID_SIM
                      FROM #TEMP_SIM X
                      INNER JOIN PERGUNTA_MOTORISTA_V2 SX ON SX.ID = X.ID_SIM
                      -- visita que já tinha parado antes (grupo novo ligado agora) não avisa de novo
                      WHERE NOT EXISTS (SELECT 1
                                        FROM CONTROLE_AVISO_CHEGADA_V2 C2
                                        INNER JOIN PERGUNTA_MOTORISTA_V2 P2 ON P2.ID = C2.ID_PERGUNTA
                                        WHERE P2.ID_VISITA = SX.ID_VISITA AND C2.ALERTA_3H = 'R'
                                          AND NOT EXISTS (SELECT 1 FROM #TEMP_SIM Y WHERE Y.ID = C2.ID))
                      GROUP BY SX.ID_VISITA) V
                INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.ID = V.ID
                INNER JOIN PERGUNTA_MOTORISTA_V2 S ON S.ID = V.ID_SIM;
                SET @EMAILS += @@ROWCOUNT;
            END
            COMMIT TRAN;
        END TRY
        BEGIN CATCH
            IF @@TRANCOUNT > 0 ROLLBACK TRAN;
            SELECT @ERROS += 1, @ERRO = LEFT(ISNULL(@ERRO + N' | ', N'') + CONCAT(N'PERGUNTA_SIM: ', ERROR_NUMBER(), N' linha ', ERROR_LINE(), N' - ', ERROR_MESSAGE()), 2000);
        END CATCH;
        DROP TABLE IF EXISTS #TEMP_SIM;

        -- passos 3 e 4. Se falharem, a hora atual continua 'P' e o e-mail dela sai direto, sem pergunta (como na P24:
        -- erro na pergunta não segura o alerta ao cliente); o erro fica no LOG_EXECUCAO_AVISO_V2.
        BEGIN TRY
            -- 3) perguntas que liberam o e-mail da hora: NÃO (desta pergunta, ou atrasado a uma anterior, depois que esta foi
            --    criada), sem resposta no prazo, falha/não enviada, ou pergunta apagada
            INSERT INTO #TEMP_LIBERADAS (ID, HORA, TEXTO, DESTINO)
            SELECT C.ID, F.HORA,
                   CASE WHEN Q.ID IS NULL THEN 'pergunta não encontrada'
                        WHEN N.DATA_NAO IS NOT NULL THEN 'motorista respondeu que ainda não foi chamado para a '
                             + CASE WHEN C.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END
                             + ' (' + CONVERT(VARCHAR(5), N.DATA_NAO, 108) + ')'
                        WHEN Q.STATUS IN ('F', 'C') AND Q.RESPOSTA IS NULL THEN 'WhatsApp não enviado ao motorista'
                        ELSE 'motorista não respondeu em ' + CAST(Q.MINUTOS_PRAZO AS VARCHAR(10)) + ' min' END,
                   -- P31: NÃO → cliente; na validação, tudo → cliente (regra de antes); não chegou ao motorista → interno;
                   -- sem resposta de uma pergunta que foi ao celular do próprio motorista → sem e-mail
                   CASE WHEN N.DATA_NAO IS NOT NULL OR @PERGUNTA_AO_MOTORISTA = 0 THEN 'C'
                        WHEN Q.ID IS NULL OR (Q.STATUS IN ('F', 'C') AND Q.RESPOSTA IS NULL) THEN 'I'
                        WHEN Q.AO_MOTORISTA = 1 THEN 'S'
                        ELSE 'C' END
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            CROSS APPLY (VALUES (CAST(1 AS TINYINT), C.ALERTA_1H), (2, C.ALERTA_2H), (3, C.ALERTA_3H)) F (HORA, FLAG)
            LEFT JOIN PERGUNTA_MOTORISTA_V2 P ON P.ID = C.ID_PERGUNTA
            OUTER APPLY (SELECT TOP 1 Q.ID, Q.STATUS, Q.RESPOSTA, Q.DATA_INCLUSAO, Q.MINUTOS_PRAZO,
                                DATEADD(MINUTE, Q.MINUTOS_PRAZO, ISNULL(Q.DATA_ENVIO, Q.DATA_INCLUSAO)) AS PRAZO,
                                CASE WHEN Q.TELEFONE_ENVIO IS NOT NULL AND RIGHT(REPLACE(TRANSLATE(ISNULL(Q.TELEFONE_ENVIO, ''), '()-./+', '      '), ' ', ''), 8)
                                          = RIGHT(REPLACE(TRANSLATE(ISNULL(Q.TELEFONE, ''), '()-./+', '      '), ' ', ''), 8) THEN 1 ELSE 0 END AS AO_MOTORISTA
                         FROM PERGUNTA_MOTORISTA_V2 Q
                         WHERE Q.ID_VISITA = P.ID_VISITA AND Q.HORA = F.HORA
                         ORDER BY Q.ID DESC) Q
            OUTER APPLY (SELECT MIN(N.DATA_RESPOSTA) AS DATA_NAO
                         FROM PERGUNTA_MOTORISTA_V2 N
                         WHERE N.ID_VISITA = P.ID_VISITA AND N.RESPOSTA = 'NAO' AND N.DATA_RESPOSTA >= Q.DATA_INCLUSAO) N
            WHERE F.FLAG = 'W' AND C.ID_PERGUNTA IS NOT NULL
              AND (Q.ID IS NULL OR N.DATA_NAO IS NOT NULL
                   OR (Q.STATUS IN ('F', 'C') AND Q.RESPOSTA IS NULL)
                   OR Q.PRAZO <= GETDATE());

            -- 4) pergunta da hora atual (a maior hora completada) para os grupos no cliente com essa hora pendente
            SELECT C.ID, C.MANIFESTO, C.COD_VEICULO, C.TIPO_OPERACAO, H.HORA, P.ID_VISITA
            INTO #TEMP_HORA
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                            AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
            CROSS APPLY (SELECT CAST(CASE WHEN T.MINUTOS_CONTADOS >= 180 THEN 3 WHEN T.MINUTOS_CONTADOS >= 120 THEN 2 ELSE 1 END AS TINYINT) AS HORA) H
            LEFT JOIN PERGUNTA_MOTORISTA_V2 P ON P.ID = C.ID_PERGUNTA
            WHERE T.MINUTOS_CONTADOS >= 60
              AND ISNULL(CASE H.HORA WHEN 1 THEN C.ALERTA_1H WHEN 2 THEN C.ALERTA_2H ELSE C.ALERTA_3H END, 'P') = 'P';

            IF EXISTS (SELECT 1 FROM #TEMP_HORA)
            BEGIN
                SELECT MANIFESTO, COD_VEICULO, TIPO_OPERACAO, MAX(HORA) AS HORA, MAX(ID_VISITA) AS ID_VISITA
                INTO #TEMP_VISITAS_HORA
                FROM #TEMP_HORA
                GROUP BY MANIFESTO, COD_VEICULO, TIPO_OPERACAO;

                CREATE TABLE #TEMP_PERGUNTAS_NOVAS (ID INT, MANIFESTO VARCHAR(100) COLLATE DATABASE_DEFAULT,
                                                    COD_VEICULO VARCHAR(20) COLLATE DATABASE_DEFAULT,
                                                    TIPO_OPERACAO VARCHAR(50) COLLATE DATABASE_DEFAULT, ID_VISITA INT);
                BEGIN TRAN;
                INSERT INTO PERGUNTA_MOTORISTA_V2 (MANIFESTO, COD_VEICULO, TIPO_OPERACAO, COD_CLIENTE, NOME_CLIENTE, DATA_CHEGADA,
                                                        COD_MOTORISTA, NOME_MOTORISTA, TELEFONE, HORA, MINUTOS_PRAZO, ID_VISITA)
                OUTPUT INSERTED.ID, INSERTED.MANIFESTO, INSERTED.COD_VEICULO, INSERTED.TIPO_OPERACAO, INSERTED.ID_VISITA INTO #TEMP_PERGUNTAS_NOVAS
                SELECT V.MANIFESTO, V.COD_VEICULO, V.TIPO_OPERACAO, CH.COD_CLIENTE, R.NOME_CLIENTE, CH.DATA_CHEGADA,
                       M.COD_MOTORISTA, LTRIM(RTRIM(MO.NOME_MOTORISTA)), LTRIM(RTRIM(MO.CELULAR)),
                       V.HORA, CASE WHEN V.HORA = 3 THEN @MINUTOS_ESPERA_RESPOSTA_3H ELSE @MINUTOS_ESPERA_RESPOSTA END, V.ID_VISITA
                FROM #TEMP_VISITAS_HORA V
                INNER JOIN #TEMP_CHEGADAS CH ON CH.MANIFESTO = V.MANIFESTO AND CH.COD_VEICULO = V.COD_VEICULO AND CH.TIPO_OPERACAO = V.TIPO_OPERACAO
                CROSS APPLY (SELECT TOP 1 T.NOME_CLIENTE FROM #TEMP_VEICULOS_RAIO T
                             WHERE T.MANIFESTO = V.MANIFESTO AND T.COD_VEICULO = V.COD_VEICULO AND T.TIPO_OPERACAO = V.TIPO_OPERACAO) R
                CROSS APPLY (SELECT COALESCE(
                                 (SELECT MAN.COD_MOTORISTA_1 FROM MANIFESTOS MAN (NOLOCK)
                                  WHERE MAN.COD_FILIAL = CH.FILIAL_MANIF AND MAN.SERIE_MANIF = CH.SERIE_MANIF AND MAN.NUM_MANIF = CH.NUM_MANIF),
                                 (SELECT TOP 1 LPR.COD_MOTORISTA_1 FROM PROGRAMACAO_VEICULOS LPR (NOLOCK)
                                  WHERE LPR.FILIAL_PROG = CH.FILIAL_PC AND LPR.NUM_PROG = CH.CODIGO_PC AND ISNULL(LPR.SITUACAO, '') <> 'C'
                                  ORDER BY LPR.NUM_LINHA_PROG DESC),
                                 (SELECT TOP 1 VEI.COD_MOTORISTA FROM VEICULOS VEI (NOLOCK) WHERE VEI.PLACA_VEICULO = V.COD_VEICULO)) AS COD_MOTORISTA) M
                INNER JOIN MOTORISTAS MO (NOLOCK) ON MO.COD_MOTORISTA = M.COD_MOTORISTA
                CROSS APPLY (SELECT REPLACE(TRANSLATE(ISNULL(MO.CELULAR, ''), '()-./+', '      '), ' ', '') AS DIGITOS) TEL
                WHERE TEL.DIGITOS NOT LIKE '%[^0-9]%' AND LEN(TEL.DIGITOS) BETWEEN 10 AND 13
                  -- a visita já tem a pergunta desta hora (em outro grupo/registro): só liga, abaixo
                  AND NOT EXISTS (SELECT 1 FROM PERGUNTA_MOTORISTA_V2 Q
                                  WHERE Q.ID_VISITA = V.ID_VISITA AND Q.HORA = V.HORA);

                -- primeira pergunta da visita: a visita é ela mesma
                UPDATE Q SET ID_VISITA = Q.ID
                FROM PERGUNTA_MOTORISTA_V2 Q
                INNER JOIN #TEMP_PERGUNTAS_NOVAS N ON N.ID = Q.ID
                WHERE Q.ID_VISITA IS NULL;

                UPDATE N SET ID_VISITA = N.ID FROM #TEMP_PERGUNTAS_NOVAS N WHERE N.ID_VISITA IS NULL;

                -- pergunta de hora anterior que ainda não saiu não sai mais (o motorista recebe só a da hora atual)
                UPDATE Q SET STATUS = 'C',
                             ERRO_ENVIO = LEFT(ISNULL(Q.ERRO_ENVIO + N' | ', N'') + N'substituída pela pergunta da hora seguinte', 500)
                FROM PERGUNTA_MOTORISTA_V2 Q
                INNER JOIN #TEMP_PERGUNTAS_NOVAS N ON N.ID_VISITA = Q.ID_VISITA AND Q.ID <> N.ID
                WHERE Q.STATUS = 'P';

                -- liga os grupos à pergunta da hora (nova ou já existente na visita) e passa a esperar a resposta; horas
                -- anteriores ainda pendentes, ou esperando sem liberação no passo 3, ficam 'X' (puladas: vale a pergunta da
                -- hora atual). Hora anterior já liberada (NÃO/sem resposta) segue para o e-mail dela.
                UPDATE C SET
                    ID_PERGUNTA = Q.ID,
                    ALERTA_1H = CASE WHEN H.HORA = 1 THEN 'W'
                                     WHEN ISNULL(C.ALERTA_1H, 'P') = 'P' OR (C.ALERTA_1H = 'W' AND L1.ID IS NULL) THEN 'X'
                                     ELSE C.ALERTA_1H END,
                    ALERTA_2H = CASE WHEN H.HORA = 2 THEN 'W'
                                     WHEN H.HORA = 3 AND (ISNULL(C.ALERTA_2H, 'P') = 'P' OR (C.ALERTA_2H = 'W' AND L2.ID IS NULL)) THEN 'X'
                                     ELSE C.ALERTA_2H END,
                    ALERTA_3H = CASE WHEN H.HORA = 3 THEN 'W' ELSE C.ALERTA_3H END
                FROM CONTROLE_AVISO_CHEGADA_V2 C
                INNER JOIN #TEMP_HORA H ON H.ID = C.ID
                LEFT JOIN #TEMP_LIBERADAS L1 ON L1.ID = C.ID AND L1.HORA = 1
                LEFT JOIN #TEMP_LIBERADAS L2 ON L2.ID = C.ID AND L2.HORA = 2
                CROSS APPLY (SELECT TOP 1 Q.ID
                             FROM PERGUNTA_MOTORISTA_V2 Q
                             WHERE Q.HORA = H.HORA
                               AND (Q.ID_VISITA = H.ID_VISITA
                                    OR Q.ID IN (SELECT N.ID FROM #TEMP_PERGUNTAS_NOVAS N
                                                WHERE N.MANIFESTO = H.MANIFESTO AND N.COD_VEICULO = H.COD_VEICULO AND N.TIPO_OPERACAO = H.TIPO_OPERACAO))
                             ORDER BY Q.ID DESC) Q;
                COMMIT TRAN;

                DROP TABLE #TEMP_PERGUNTAS_NOVAS;
                DROP TABLE #TEMP_VISITAS_HORA;
            END
            DROP TABLE #TEMP_HORA;
        END TRY
        BEGIN CATCH
            IF @@TRANCOUNT > 0 ROLLBACK TRAN;
            SELECT @ERROS += 1, @ERRO = LEFT(ISNULL(@ERRO + N' | ', N'') + CONCAT(N'PERGUNTA: ', ERROR_NUMBER(), N' linha ', ERROR_LINE(), N' - ', ERROR_MESSAGE()), 2000);
        END CATCH;
        DROP TABLE IF EXISTS #TEMP_SIM;
        DROP TABLE IF EXISTS #TEMP_PERGUNTAS_NOVAS;
        DROP TABLE IF EXISTS #TEMP_VISITAS_HORA;
        DROP TABLE IF EXISTS #TEMP_HORA;
    END
    ELSE
        -- pergunta desligada: quem estava esperando resposta recebe o e-mail da hora
        INSERT INTO #TEMP_LIBERADAS (ID, HORA, TEXTO)
        SELECT C.ID, F.HORA, 'pergunta ao motorista desligada'
        FROM CONTROLE_AVISO_CHEGADA_V2 C
        CROSS APPLY (VALUES (CAST(1 AS TINYINT), C.ALERTA_1H), (2, C.ALERTA_2H), (3, C.ALERTA_3H)) F (HORA, FLAG)
        WHERE F.FLAG = 'W';

    -- ALERTAS DE 1, 2 E 3 HORAS (ao cliente): sem pergunta ao motorista (sem celular / pergunta desligada) ou com a
    -- pergunta daquela hora respondida NÃO / sem resposta no prazo. Um bloco por hora (erro em uma não segura as outras).
    -- P31, com a pergunta indo ao próprio motorista: só NÃO vai ao cliente ('E'); sem celular, falha no envio ou erro na
    -- pergunta → aviso interno ('I', um por grupo); sem resposta → 'S', sem e-mail.
    -- O e-mail mostra a chegada e o momento em que completou a hora (o e-mail sai depois, com a espera da resposta).
    DECLARE @H TINYINT = 1;
    WHILE @H <= 3
    BEGIN
        BEGIN TRY
            BEGIN TRAN;
            INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
            SELECT
                T.EMAIL_DESTINO AS EMAIL,
                @HTML_TOPO + CASE @H WHEN 1 THEN '#fca903' WHEN 2 THEN '#ff6347' ELSE '#ff0000' END
                + '"><h2>Notificação de Tempo no Cliente (' + CAST(@H AS VARCHAR(1)) + CASE WHEN @H = 1 THEN ' Hora' ELSE ' Horas' END + ').</td></tr></table>' +
                'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a ' + CASE WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END
                + ' há ' + CAST(@H AS VARCHAR(1)) + CASE WHEN @H = 1 THEN ' hora' ELSE ' horas' END + T.TEXTO_CLIENTE +
                '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
                '<br><b>Completou ' + CAST(@H AS VARCHAR(1)) + CASE WHEN @H = 1 THEN ' hora' ELSE ' horas' END + ' no cliente em:</b> '
                + CONVERT(VARCHAR(10), M.MOMENTO, 103) + ' às ' + CONVERT(VARCHAR(5), M.MOMENTO, 108) +
                T.TEXTO_CONTAGEM +
                ISNULL(T.ANOTACAO, '') +
                CASE WHEN @MODO_VALIDACAO = 1 AND L.TEXTO IS NOT NULL
                     THEN '<br><br><font color="#808080"><b>[Validação]</b> Pergunta pelo WhatsApp: ' + L.TEXTO + '.</font>' ELSE '' END +
                @HTML_RODAPE AS CONTEUDO,
                'Alerta ' + CAST(@H AS VARCHAR(1)) + CASE WHEN @H = 1 THEN ' Hora' ELSE ' Horas' END + ' (' + T.OPERACAO_TXT + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
                'ALERTA_RAIO_V2_' + CAST(@H AS VARCHAR(1)) + 'H' AS ORIGEM,
                'P' AS STATUS,
                GETDATE() AS DATA_INCLUSAO
            FROM #TEMP_VEICULOS_RAIO T
            INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                                  AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
            CROSS APPLY (SELECT CASE @H WHEN 1 THEN C.ALERTA_1H WHEN 2 THEN C.ALERTA_2H ELSE C.ALERTA_3H END AS FLAG) F
            LEFT JOIN #TEMP_LIBERADAS L ON L.ID = C.ID AND L.HORA = @H
            -- momento em que o tempo contado chegou a @H horas: início da contagem + @H h, pulando a pausa de domingo 00h
            -- a segunda 08h (o início nunca cai na pausa; em até 3 h cabe no máximo uma pausa)
            CROSS APPLY (SELECT CASE WHEN DATEADD(MINUTE, 60 * @H, T.INICIO_CONTAGEM) <= T.PROXIMA_PAUSA
                                     THEN DATEADD(MINUTE, 60 * @H, T.INICIO_CONTAGEM)
                                     ELSE DATEADD(MINUTE, 60 * @H - DATEDIFF(MINUTE, T.INICIO_CONTAGEM, T.PROXIMA_PAUSA),
                                                  DATEADD(HOUR, 32, T.PROXIMA_PAUSA)) END AS MOMENTO) M
            WHERE T.MINUTOS_CONTADOS >= 60 * @H
              AND ((ISNULL(F.FLAG, 'P') = 'P' AND @PERGUNTA_AO_MOTORISTA = 0) OR (F.FLAG = 'W' AND L.DESTINO = 'C'));
            SET @N = @@ROWCOUNT;

            -- P31: aviso só para a equipe interna quando a pergunta não chegou ao motorista (o cliente não recebe a hora)
            INSERT INTO FILA_EMAILS (EMAIL, CONTEUDO, ASSUNTO, ORIGEM, STATUS, DATA_INCLUSAO)
            SELECT
                @EMAIL_INTERNO AS EMAIL,
                @HTML_TOPO + '#808080"><h2>Pergunta ao Motorista não Enviada (' + CAST(@H AS VARCHAR(1)) + CASE WHEN @H = 1 THEN ' Hora' ELSE ' Horas' END + ') - aviso interno.</td></tr></table>' +
                'Veículo <b>' + T.COD_VEICULO + '</b> aguardando a ' + CASE WHEN T.TIPO_OPERACAO = 'DESCARGA' THEN 'descarga' ELSE 'coleta' END
                + ' há ' + CAST(@H AS VARCHAR(1)) + CASE WHEN @H = 1 THEN ' hora' ELSE ' horas' END + T.TEXTO_CLIENTE +
                '<br><b>Chegada registrada em:</b> ' + CONVERT(VARCHAR(10), T.DATA_CHEGADA, 103) + ' às ' + CONVERT(VARCHAR(5), T.DATA_CHEGADA, 108) +
                '<br><b>Completou ' + CAST(@H AS VARCHAR(1)) + CASE WHEN @H = 1 THEN ' hora' ELSE ' horas' END + ' no cliente em:</b> '
                + CONVERT(VARCHAR(10), M.MOMENTO, 103) + ' às ' + CONVERT(VARCHAR(5), M.MOMENTO, 108) +
                T.TEXTO_CONTAGEM +
                '<br><b>Motivo:</b> ' + ISNULL(L.TEXTO, 'motorista sem celular válido no cadastro (MOTORISTAS.CELULAR) ou erro ao criar a pergunta') +
                '<br>O alerta de ' + CAST(@H AS VARCHAR(1)) + CASE WHEN @H = 1 THEN ' hora' ELSE ' horas' END + ' não foi enviado ao cliente.' +
                '<br><br><font color="#808080">Aviso só para a equipe interna (não vai para o cliente).</font>' +
                @HTML_RODAPE AS CONTEUDO,
                'Pergunta não enviada - ' + CAST(@H AS VARCHAR(1)) + ' h (' + T.OPERACAO_TXT + ') - Veículo ' + T.COD_VEICULO AS ASSUNTO,
                'ALERTA_RAIO_V2_FALHA' AS ORIGEM,
                'P' AS STATUS,
                GETDATE() AS DATA_INCLUSAO
            FROM #TEMP_VEICULOS_RAIO T
            INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                                  AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
            CROSS APPLY (SELECT CASE @H WHEN 1 THEN C.ALERTA_1H WHEN 2 THEN C.ALERTA_2H ELSE C.ALERTA_3H END AS FLAG) F
            LEFT JOIN #TEMP_LIBERADAS L ON L.ID = C.ID AND L.HORA = @H
            CROSS APPLY (SELECT CASE WHEN DATEADD(MINUTE, 60 * @H, T.INICIO_CONTAGEM) <= T.PROXIMA_PAUSA
                                     THEN DATEADD(MINUTE, 60 * @H, T.INICIO_CONTAGEM)
                                     ELSE DATEADD(MINUTE, 60 * @H - DATEDIFF(MINUTE, T.INICIO_CONTAGEM, T.PROXIMA_PAUSA),
                                                  DATEADD(HOUR, 32, T.PROXIMA_PAUSA)) END AS MOMENTO) M
            WHERE T.MINUTOS_CONTADOS >= 60 * @H
              AND ((ISNULL(F.FLAG, 'P') = 'P' AND @PERGUNTA_AO_MOTORISTA = 1) OR (F.FLAG = 'W' AND L.DESTINO = 'I'));
            SET @N += @@ROWCOUNT;

            UPDATE C SET
                ALERTA_1H = CASE WHEN @H = 1 THEN X.NOVO ELSE C.ALERTA_1H END,
                ALERTA_2H = CASE WHEN @H = 2 THEN X.NOVO ELSE C.ALERTA_2H END,
                ALERTA_3H = CASE WHEN @H = 3 THEN X.NOVO ELSE C.ALERTA_3H END
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_VEICULOS_RAIO T ON C.MANIFESTO = T.MANIFESTO AND C.COD_VEICULO = T.COD_VEICULO AND C.TIPO_OPERACAO = T.TIPO_OPERACAO
                                            AND ISNULL(C.COD_PAGADOR, 0) = ISNULL(T.COD_PAGADOR, 0)
            CROSS APPLY (SELECT CASE @H WHEN 1 THEN C.ALERTA_1H WHEN 2 THEN C.ALERTA_2H ELSE C.ALERTA_3H END AS FLAG) F
            LEFT JOIN #TEMP_LIBERADAS L ON L.ID = C.ID AND L.HORA = @H
            -- P31: 'I' = aviso interno (pergunta não chegou ao motorista); 'E' = e-mail ao cliente
            CROSS APPLY (SELECT CASE WHEN (ISNULL(F.FLAG, 'P') = 'P' AND @PERGUNTA_AO_MOTORISTA = 1)
                                       OR (F.FLAG = 'W' AND L.DESTINO = 'I') THEN 'I' ELSE 'E' END AS NOVO) X
            WHERE T.MINUTOS_CONTADOS >= 60 * @H
              AND (ISNULL(F.FLAG, 'P') = 'P' OR (F.FLAG = 'W' AND L.DESTINO IN ('C', 'I')));

            -- P31: sem resposta de uma pergunta que foi ao próprio motorista → sem e-mail da hora ('S'), no raio ou fora
            UPDATE C SET
                ALERTA_1H = CASE WHEN @H = 1 THEN 'S' ELSE C.ALERTA_1H END,
                ALERTA_2H = CASE WHEN @H = 2 THEN 'S' ELSE C.ALERTA_2H END,
                ALERTA_3H = CASE WHEN @H = 3 THEN 'S' ELSE C.ALERTA_3H END
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_LIBERADAS L ON L.ID = C.ID AND L.HORA = @H AND L.DESTINO = 'S'
            WHERE CASE @H WHEN 1 THEN C.ALERTA_1H WHEN 2 THEN C.ALERTA_2H ELSE C.ALERTA_3H END = 'W';

            -- liberado para o e-mail mas o veículo já saiu do raio: sem e-mail da hora ('N'); a saída segue a regra normal
            UPDATE C SET
                ALERTA_1H = CASE WHEN @H = 1 THEN 'N' ELSE C.ALERTA_1H END,
                ALERTA_2H = CASE WHEN @H = 2 THEN 'N' ELSE C.ALERTA_2H END,
                ALERTA_3H = CASE WHEN @H = 3 THEN 'N' ELSE C.ALERTA_3H END
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_LIBERADAS L ON L.ID = C.ID AND L.HORA = @H
            WHERE CASE @H WHEN 1 THEN C.ALERTA_1H WHEN 2 THEN C.ALERTA_2H ELSE C.ALERTA_3H END = 'W'
              AND NOT EXISTS (SELECT 1 FROM #TEMP_VEICULOS_RAIO T
                              WHERE T.MANIFESTO = C.MANIFESTO AND T.COD_VEICULO = C.COD_VEICULO AND T.TIPO_OPERACAO = C.TIPO_OPERACAO
                                AND ISNULL(T.COD_PAGADOR, 0) = ISNULL(C.COD_PAGADOR, 0));
            COMMIT TRAN;
            SET @EMAILS += @N;
        END TRY
        BEGIN CATCH
            IF @@TRANCOUNT > 0 ROLLBACK TRAN;
            SELECT @ERROS += 1, @ERRO = LEFT(ISNULL(@ERRO + N' | ', N'') + CONCAT(@H, N'H: ', ERROR_NUMBER(), N' linha ', ERROR_LINE(), N' - ', ERROR_MESSAGE()), 2000);
        END CATCH;
        SET @H += 1;
    END
    DROP TABLE #TEMP_LIBERADAS;

    -- ALERTA DE SAÍDA DO CLIENTE
    -- parte do controle (chegada enviada, saída pendente) e só para grupos que já não estão no raio
    -- (evita avisar a saída de uma coleta onde o CT-e já tem SAIDA_COLETA enquanto o veículo ainda está lá).
    -- Confirmação: a saída precisa ter pelo menos @MINUTOS_CONFIRMA_SAIDA minutos e o veículo continuar
    -- fora do raio nesta execução. Se o GPS falhar e marcar saída com o veículo ainda no cliente, ele volta
    -- ao filtro da chegada na execução seguinte e o e-mail não sai. como o job roda a cada 5 min, o e-mail
    -- de saída chega entre 10 e 15 min depois da saída.

    SELECT C.ID, C.MANIFESTO, C.COD_VEICULO, C.TIPO_OPERACAO, C.COD_PAGADOR, C.COD_CLIENTE,
           C.FILIAL_MANIF, C.SERIE_MANIF, C.NUM_MANIF, C.DATA_CHEGADA, CAST(NULL AS DATETIME) AS DATA_SAIDA,
           CAST(NULL AS VARCHAR(10)) AS ORIGEM_SAIDA,
           CAST(NULL AS DATETIME) AS SAIDA_VIEW_DESCARTADA -- P34: saída da view desmentida pelo GPS
    INTO #TEMP_SAIDA
    FROM CONTROLE_AVISO_CHEGADA_V2 C
    WHERE C.ALERTA_CHEGADA = 'E'
      -- 'R' (motorista respondeu SIM): sem e-mail, mas a saída ainda é registrada (DATA_SAIDA/ORIGEM_SAIDA) para a auditoria
      AND (ISNULL(C.ALERTA_SAIDA, 'P') = 'P' OR (C.ALERTA_SAIDA = 'R' AND C.DATA_SAIDA IS NULL AND C.DATA_CHEGADA >= DATEADD(HOUR, -48, GETDATE())))
      AND C.DATA_CHEGADA IS NOT NULL
      AND ISNULL(C.ALERTA_3H, 'P') <> 'W' -- esperando a resposta da pergunta das 3 h: a saída espera (no máximo @MINUTOS_ESPERA_RESPOSTA_3H min desde o envio)
      AND NOT EXISTS (SELECT 1 FROM #TEMP_VEICULOS_RAIO T
                      WHERE T.MANIFESTO = C.MANIFESTO AND T.COD_VEICULO = C.COD_VEICULO AND T.TIPO_OPERACAO = C.TIPO_OPERACAO);

    IF EXISTS (SELECT 1 FROM #TEMP_SAIDA)
    BEGIN
        -- 7a. Saída pelos documentos do grupo: CT-e (CONHECIMENTOS) e OST (ORDENS_SERVICO), SAIDA_COLETA / SAIDA_ENTREGA
        UPDATE S SET DATA_SAIDA = R.DATA_SAIDA, ORIGEM_SAIDA = 'DOC'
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

            UPDATE S SET DATA_SAIDA = R.DATA_SAIDA, ORIGEM_SAIDA = 'VIEW'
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
            UPDATE S SET DATA_SAIDA = R.DATA_SAIDA, ORIGEM_SAIDA = 'VIEW'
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

        -- P23: depois que o veículo sai do filtro, a view pode deixar de mostrar a visita (manifesto em outro ciclo, placa do
        -- manifesto corrigida, manifesto reemitido) e, sem SAIDA_COLETA/SAIDA_ENTREGA, o grupo ficaria 'P' até a limpeza de 7
        -- dias. Nesta ordem:
        --   1) a mesma visita já encerrada em outro registro (outro manifesto ou chave provisória; mesmo veículo,
        --      operação, cliente e pagador, com a saída dele depois desta chegada) → 'X', sem e-mail (não manda a
        --      saída duas vezes). Vale também para quem achou saída acima;
        --   2) saída pelo GPS (POSICOES_RASTREADOR): primeira posição fora do cliente depois de uma posição dentro, sem voltar por
        --      @MINUTOS_CONFIRMA_SAIDA min; só vale com @MINUTOS_ESPERA_GPS min, para o CT-e/OST e a view terem a vez.
        --      Cliente = cercas (polígono da CERCA_VERTICES) + ponto/raio do cadastro (CLIENTES); dentro de qualquer um conta
        --      como dentro (a cerca sozinha pode deixar uma visita real sem nenhuma posição dentro e daria 'F' errado).
        --      Posições desde 30 min antes da chegada (a chegada da view vem minutos depois da 1ª posição dentro). O e-mail
        --      avisa que a saída veio do rastreador;
        --   3) nenhuma posição dentro do cliente nem entrada na cerca dele desde a chegada, com a chegada há
        --      @HORAS_SEM_POSICAO h ou mais → 'F' (o veículo não esteve no cliente), sem e-mail. Cliente sem ponto nem
        --      cerca fica como está (não dá para saber).
        --   P34: antes do 2), a saída da view com o veículo de volta dentro em até @MINUTOS_CONFIRMA_SAIDA min é
        --      descartada e passa pelo 2), só depois dela, com as posições até 24 h depois e sem a espera de @MINUTOS_ESPERA_GPS.
        -- Erro aqui não segura os e-mails de saída: vai para o log e o bloco segue com o que já tinha.
        BEGIN TRY
            UPDATE C SET ALERTA_SAIDA = 'X', DATA_SAIDA = O.DATA_SAIDA, ORIGEM_SAIDA = 'DUPLICADA'
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_SAIDA S ON S.ID = C.ID
            CROSS APPLY (SELECT TOP 1 C2.DATA_SAIDA
                         FROM CONTROLE_AVISO_CHEGADA_V2 C2
                         WHERE C2.ID <> C.ID AND C2.MANIFESTO <> C.MANIFESTO
                           AND C2.COD_VEICULO = C.COD_VEICULO AND C2.TIPO_OPERACAO = C.TIPO_OPERACAO AND C2.COD_CLIENTE = C.COD_CLIENTE
                           AND ISNULL(C2.COD_PAGADOR, 0) = ISNULL(C.COD_PAGADOR, 0)
                           AND C2.ALERTA_SAIDA IN ('E', 'N', 'R') AND C2.DATA_SAIDA > C.DATA_CHEGADA
                           AND C2.DATA_CHEGADA BETWEEN DATEADD(HOUR, -12, C.DATA_CHEGADA) AND DATEADD(HOUR, 12, C.DATA_CHEGADA)
                         ORDER BY C2.DATA_SAIDA) O
            WHERE ISNULL(C.ALERTA_SAIDA, 'P') = 'P';

            DELETE S FROM #TEMP_SAIDA S
            INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.ID = S.ID
            WHERE C.ALERTA_SAIDA = 'X';

            -- a cerca é um polígono (CERCA_VERTICES, em ORDEM); sem pontos, o círculo da CERCA
            SELECT P.CERCA_ID,
                   geometry::STGeomFromText('POLYGON((' + STRING_AGG(CAST(P.PT AS VARCHAR(MAX)), ', ') WITHIN GROUP (ORDER BY P.ORDEM)
                                            + ', ' + MIN(P.PRIMEIRO) + '))', 4326).MakeValid() AS G
            INTO #TEMP_POLIGONOS
            FROM (SELECT CP.CERCA_ID, CP.ORDEM, X.PT,
                         FIRST_VALUE(X.PT) OVER (PARTITION BY CP.CERCA_ID ORDER BY CP.ORDEM, CP.ID) AS PRIMEIRO
                  FROM CERCA_VERTICES CP (NOLOCK)
                  CROSS APPLY (SELECT CAST(CAST(CP.LONGITUDE AS DECIMAL(12, 8)) AS VARCHAR(20)) + ' '
                                    + CAST(CAST(CP.LATITUDE AS DECIMAL(12, 8)) AS VARCHAR(20)) AS PT) X
                  WHERE CP.CERCA_ID IN (SELECT CR.ID FROM CERCA CR (NOLOCK)
                                        WHERE CR.COD_PARCEIRO IN (SELECT COD_CLIENTE FROM #TEMP_SAIDA WHERE DATA_SAIDA IS NULL OR ORIGEM_SAIDA = 'VIEW'))
                    AND NOT (CP.LATITUDE = 0 AND CP.LONGITUDE = 0)) P
            GROUP BY P.CERCA_ID
            HAVING COUNT(*) >= 3;

            SELECT S.ID, PL.G, CAST(NULL AS FLOAT) AS LAT, CAST(NULL AS FLOAT) AS LON, CAST(NULL AS FLOAT) AS RAIO
            INTO #TEMP_ALVOS
            FROM #TEMP_SAIDA S
            INNER JOIN CERCA CR (NOLOCK) ON CR.COD_PARCEIRO = S.COD_CLIENTE
            INNER JOIN #TEMP_POLIGONOS PL ON PL.CERCA_ID = CR.ID
            WHERE (S.DATA_SAIDA IS NULL OR S.ORIGEM_SAIDA = 'VIEW')
            UNION ALL
            SELECT S.ID, NULL, CR.LATITUDE, CR.LONGITUDE, CAST(CR.RAIO AS FLOAT)
            FROM #TEMP_SAIDA S
            INNER JOIN CERCA CR (NOLOCK) ON CR.COD_PARCEIRO = S.COD_CLIENTE
            WHERE (S.DATA_SAIDA IS NULL OR S.ORIGEM_SAIDA = 'VIEW') AND CR.RAIO > 0 AND NOT (CR.LATITUDE = 0 AND CR.LONGITUDE = 0)
              AND NOT EXISTS (SELECT 1 FROM #TEMP_POLIGONOS PL WHERE PL.CERCA_ID = CR.ID)
            UNION ALL
            SELECT S.ID, NULL, CLI.LAT, CLI.LON, CAST(CLI.RAIO_METROS AS FLOAT)
            FROM #TEMP_SAIDA S
            INNER JOIN CLIENTES CLI (NOLOCK) ON CLI.COD_PARCEIRO = S.COD_CLIENTE
            WHERE (S.DATA_SAIDA IS NULL OR S.ORIGEM_SAIDA = 'VIEW') AND CLI.RAIO_METROS > 0 AND NOT (CLI.LAT = 0 AND CLI.LON = 0);

            -- posições do veículo (COD_VEICULO do rastreador = placa sem hífen; índice IX_POSICOES_VEICULO_DATA); 0/0 = sem sinal.
            -- DENTRO: dentro de algum polígono, ou a distância (haversine, metros) até o centro de algum círculo menor
            -- ou igual ao raio dele
            SELECT S.ID, V.DATA_HORA,
                   CASE WHEN EXISTS (SELECT 1
                                     FROM #TEMP_ALVOS A
                                     CROSS APPLY (SELECT SQUARE(SIN(RADIANS(V.LAT - A.LAT) / 2))
                                                       + COS(RADIANS(A.LAT)) * COS(RADIANS(V.LAT))
                                                       * SQUARE(SIN(RADIANS(V.LON - A.LON) / 2)) AS X) H
                                     WHERE A.ID = S.ID
                                       AND ((A.G IS NOT NULL AND A.G.STIntersects(geometry::Point(V.LON, V.LAT, 4326)) = 1)
                                            OR (A.G IS NULL
                                                AND 2 * 6371008.8 * ASIN(CASE WHEN H.X >= 1 THEN 1 ELSE SQRT(H.X) END) <= A.RAIO)))
                        THEN 1 ELSE 0 END AS DENTRO
            INTO #TEMP_GPS
            FROM #TEMP_SAIDA S
            -- P32: quem já tem saída (view) só precisa das posições em volta dela (3 h antes até 60 min depois), não
            -- da visita inteira (visita com a cerca aberta por horas é relida a cada execução)
            INNER JOIN POSICOES_RASTREADOR V (NOLOCK) ON V.COD_VEICULO = REPLACE(S.COD_VEICULO, '-', '')
                                        AND V.DATA_HORA >= CASE WHEN S.DATA_SAIDA IS NOT NULL
                                                              AND DATEADD(HOUR, -3, S.DATA_SAIDA) > DATEADD(MINUTE, -30, S.DATA_CHEGADA)
                                                             THEN DATEADD(HOUR, -3, S.DATA_SAIDA)
                                                             ELSE DATEADD(MINUTE, -30, S.DATA_CHEGADA) END
                                        AND V.DATA_HORA <= CASE WHEN S.DATA_SAIDA IS NOT NULL AND DATEADD(MINUTE, 60, S.DATA_SAIDA) < GETDATE()
                                                             THEN DATEADD(MINUTE, 60, S.DATA_SAIDA)
                                                             ELSE GETDATE() END
            WHERE (S.DATA_SAIDA IS NULL OR S.ORIGEM_SAIDA = 'VIEW') AND NOT (V.LAT = 0 AND V.LON = 0)
              AND EXISTS (SELECT 1 FROM #TEMP_ALVOS A WHERE A.ID = S.ID);

            CREATE CLUSTERED INDEX IX_TEMP_GPS ON #TEMP_GPS (ID, DATA_HORA);

            -- P34: saída da view com o veículo de volta DENTRO do cliente em até @MINUTOS_CONFIRMA_SAIDA min (posição
            -- isolada fora do raio, cerca que fecha e abre de novo) → descarta e a saída vem da regra do GPS abaixo.
            UPDATE S SET SAIDA_VIEW_DESCARTADA = S.DATA_SAIDA, DATA_SAIDA = NULL, ORIGEM_SAIDA = NULL
            FROM #TEMP_SAIDA S
            WHERE S.ORIGEM_SAIDA = 'VIEW'
              AND EXISTS (SELECT 1 FROM #TEMP_GPS G
                          WHERE G.ID = S.ID AND G.DENTRO = 1
                            AND G.DATA_HORA > S.DATA_SAIDA
                            AND G.DATA_HORA <= DATEADD(MINUTE, @MINUTOS_CONFIRMA_SAIDA, S.DATA_SAIDA));

            -- P34: sem nenhuma posição em ou depois de saída + @MINUTOS_CONFIRMA_SAIDA ainda não dá para confirmar (posição
            -- atrasada no rastreador, buraco curto): a saída da view espera a próxima execução. Depois de @MINUTOS_ESPERA_GPS
            -- min sem posição nenhuma (rastreador desligado/sem sinal), a da view fica.
            DELETE S FROM #TEMP_SAIDA S
            WHERE S.ORIGEM_SAIDA = 'VIEW'
              AND S.DATA_SAIDA > DATEADD(MINUTE, -@MINUTOS_ESPERA_GPS, GETDATE())
              AND EXISTS (SELECT 1 FROM #TEMP_ALVOS A WHERE A.ID = S.ID)
              AND NOT EXISTS (SELECT 1 FROM #TEMP_GPS G
                              WHERE G.ID = S.ID AND G.DATA_HORA >= DATEADD(MINUTE, @MINUTOS_CONFIRMA_SAIDA, S.DATA_SAIDA));

            -- P34: a janela da P32 para quem tinha saída da view vai só até 60 min depois dela; a saída real pode ser
            -- horas depois. Completa as posições até 24 h depois da saída da view (mesma
            -- regra de DENTRO); quem continua dentro depois disso fica pendente, sem reler mais que isso a cada execução.
            INSERT INTO #TEMP_GPS (ID, DATA_HORA, DENTRO)
            SELECT S.ID, V.DATA_HORA,
                   CASE WHEN EXISTS (SELECT 1
                                     FROM #TEMP_ALVOS A
                                     CROSS APPLY (SELECT SQUARE(SIN(RADIANS(V.LAT - A.LAT) / 2))
                                                       + COS(RADIANS(A.LAT)) * COS(RADIANS(V.LAT))
                                                       * SQUARE(SIN(RADIANS(V.LON - A.LON) / 2)) AS X) H
                                     WHERE A.ID = S.ID
                                       AND ((A.G IS NOT NULL AND A.G.STIntersects(geometry::Point(V.LON, V.LAT, 4326)) = 1)
                                            OR (A.G IS NULL
                                                AND 2 * 6371008.8 * ASIN(CASE WHEN H.X >= 1 THEN 1 ELSE SQRT(H.X) END) <= A.RAIO)))
                        THEN 1 ELSE 0 END
            FROM #TEMP_SAIDA S
            INNER JOIN POSICOES_RASTREADOR V (NOLOCK) ON V.COD_VEICULO = REPLACE(S.COD_VEICULO, '-', '')
                                        AND V.DATA_HORA > DATEADD(MINUTE, 60, S.SAIDA_VIEW_DESCARTADA)
                                        AND V.DATA_HORA <= CASE WHEN DATEADD(HOUR, 24, S.SAIDA_VIEW_DESCARTADA) < GETDATE()
                                                             THEN DATEADD(HOUR, 24, S.SAIDA_VIEW_DESCARTADA) ELSE GETDATE() END
            WHERE S.SAIDA_VIEW_DESCARTADA IS NOT NULL AND NOT (V.LAT = 0 AND V.LON = 0);

            UPDATE S SET DATA_SAIDA = R.DATA_SAIDA, ORIGEM_SAIDA = 'GPS'
            FROM #TEMP_SAIDA S
            CROSS APPLY (SELECT MIN(O.DATA_HORA) AS DATA_SAIDA
                         FROM #TEMP_GPS O
                         OUTER APPLY (SELECT TOP 1 I.DATA_HORA FROM #TEMP_GPS I
                                      WHERE I.ID = O.ID AND I.DENTRO = 1 AND I.DATA_HORA > O.DATA_HORA
                                      ORDER BY I.DATA_HORA) VOLTA
                         WHERE O.ID = S.ID AND O.DENTRO = 0 AND O.DATA_HORA > S.DATA_CHEGADA
                           -- P34: com a saída da view descartada, só depois dela (não uma parada fora antes, no meio da visita)
                           AND (S.SAIDA_VIEW_DESCARTADA IS NULL OR O.DATA_HORA > S.SAIDA_VIEW_DESCARTADA)
                           AND EXISTS (SELECT 1 FROM #TEMP_GPS I WHERE I.ID = O.ID AND I.DENTRO = 1 AND I.DATA_HORA < O.DATA_HORA)
                           AND (VOLTA.DATA_HORA IS NULL OR VOLTA.DATA_HORA > DATEADD(MINUTE, @MINUTOS_CONFIRMA_SAIDA, O.DATA_HORA))
                           AND EXISTS (SELECT 1 FROM #TEMP_GPS L
                                       WHERE L.ID = O.ID AND L.DATA_HORA >= DATEADD(MINUTE, @MINUTOS_CONFIRMA_SAIDA, O.DATA_HORA))) R
              -- P34: saída da view descartada não espera @MINUTOS_ESPERA_GPS (a view já teve a vez); a confirmação de
              -- @MINUTOS_CONFIRMA_SAIDA min fora vale para as duas
            WHERE S.DATA_SAIDA IS NULL
              AND R.DATA_SAIDA <= DATEADD(MINUTE, -CASE WHEN S.SAIDA_VIEW_DESCARTADA IS NULL THEN @MINUTOS_ESPERA_GPS
                                                        ELSE @MINUTOS_CONFIRMA_SAIDA END, GETDATE());

            -- P32: buraco de sinal logo antes da saída (view ou GPS). Cada posição com a seguinte (LEAD); o buraco é uma
            -- posição DENTRO seguida, depois de @MINUTOS_SEM_SINAL a @MINUTOS_SEM_SINAL_MAX min sem posição, de uma FORA,
            -- antes da saída encontrada e sem "volta de verdade" depois (duas posições seguidas dentro). Vale o último buraco
            -- assim; a saída passa a ser a posição dentro que o abre.
            SELECT G.ID, G.DATA_HORA, G.DENTRO,
                   LEAD(G.DATA_HORA) OVER (PARTITION BY G.ID ORDER BY G.DATA_HORA) AS PROX_DATA_HORA,
                   LEAD(G.DENTRO) OVER (PARTITION BY G.ID ORDER BY G.DATA_HORA) AS PROX_DENTRO
            INTO #TEMP_GPS_SEQ
            FROM #TEMP_GPS G;

            CREATE CLUSTERED INDEX IX_TEMP_GPS_SEQ ON #TEMP_GPS_SEQ (ID, DATA_HORA);

            UPDATE S SET DATA_SAIDA = B.INICIO, ORIGEM_SAIDA = 'SEM_SINAL'
            FROM #TEMP_SAIDA S
            CROSS APPLY (SELECT MAX(A.DATA_HORA) AS INICIO
                         FROM #TEMP_GPS_SEQ A
                         WHERE A.ID = S.ID AND A.DENTRO = 1 AND A.PROX_DENTRO = 0
                           AND DATEDIFF(MINUTE, A.DATA_HORA, A.PROX_DATA_HORA) BETWEEN @MINUTOS_SEM_SINAL AND @MINUTOS_SEM_SINAL_MAX
                           AND A.DATA_HORA > S.DATA_CHEGADA AND A.DATA_HORA < S.DATA_SAIDA
                           AND NOT EXISTS (SELECT 1 FROM #TEMP_GPS_SEQ I
                                           WHERE I.ID = A.ID AND I.DATA_HORA >= A.PROX_DATA_HORA AND I.DENTRO = 1 AND I.PROX_DENTRO = 1)) B
            WHERE S.DATA_SAIDA IS NOT NULL AND S.ORIGEM_SAIDA IN ('VIEW', 'GPS') AND B.INICIO IS NOT NULL;

            -- dois registros da mesma visita com saída nesta mesma execução: só o mais antigo (menor ID) segue para o e-mail
            UPDATE C SET ALERTA_SAIDA = 'X', DATA_SAIDA = S.DATA_SAIDA, ORIGEM_SAIDA = 'DUPLICADA'
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_SAIDA S ON S.ID = C.ID
            WHERE S.DATA_SAIDA IS NOT NULL AND ISNULL(C.ALERTA_SAIDA, 'P') = 'P' -- 'R' (SIM) fica 'R'
              AND EXISTS (SELECT 1
                          FROM #TEMP_SAIDA S2
                          INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C2 ON C2.ID = S2.ID
                          WHERE S2.DATA_SAIDA IS NOT NULL AND C2.ID < C.ID AND C2.MANIFESTO <> C.MANIFESTO
                            AND C2.COD_VEICULO = C.COD_VEICULO AND C2.TIPO_OPERACAO = C.TIPO_OPERACAO AND C2.COD_CLIENTE = C.COD_CLIENTE
                            AND ISNULL(C2.COD_PAGADOR, 0) = ISNULL(C.COD_PAGADOR, 0)
                            AND C2.DATA_CHEGADA BETWEEN DATEADD(HOUR, -12, C.DATA_CHEGADA) AND DATEADD(HOUR, 12, C.DATA_CHEGADA));

            DELETE S FROM #TEMP_SAIDA S
            INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.ID = S.ID
            WHERE C.ALERTA_SAIDA = 'X';

            UPDATE C SET ALERTA_SAIDA = 'F'
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_SAIDA S ON S.ID = C.ID
            WHERE S.DATA_SAIDA IS NULL AND ISNULL(C.ALERTA_SAIDA, 'P') = 'P'
              AND C.DATA_CHEGADA <= DATEADD(HOUR, -@HORAS_SEM_POSICAO, GETDATE())
              AND EXISTS (SELECT 1 FROM #TEMP_ALVOS A WHERE A.ID = S.ID)
              AND NOT EXISTS (SELECT 1 FROM #TEMP_GPS G WHERE G.ID = S.ID AND G.DENTRO = 1)
              AND NOT EXISTS (SELECT 1
                              FROM VEICULOS V (NOLOCK)
                              INNER JOIN CERCA_PASSAGENS H (NOLOCK) ON H.VEICULO = V.COD_VEICULO
                              INNER JOIN CERCA CR (NOLOCK) ON CR.ID = H.CERCA_ID
                              WHERE V.PLACA_VEICULO = S.COD_VEICULO AND CR.COD_PARCEIRO = S.COD_CLIENTE
                                AND H.DATA_ENTRADA >= DATEADD(HOUR, -12, S.DATA_CHEGADA));
        END TRY
        BEGIN CATCH
            SELECT @ERROS += 1, @ERRO = LEFT(ISNULL(@ERRO + N' | ', N'') + CONCAT(N'SAIDA_GPS: ', ERROR_NUMBER(), N' linha ', ERROR_LINE(), N' - ', ERROR_MESSAGE()), 2000);
        END CATCH;
        DROP TABLE IF EXISTS #TEMP_GPS_SEQ;
        DROP TABLE IF EXISTS #TEMP_GPS;
        DROP TABLE IF EXISTS #TEMP_ALVOS;
        DROP TABLE IF EXISTS #TEMP_POLIGONOS;

        -- veículo ainda dentro da cerca do cliente (CERCA_PASSAGENS sem DATA_SAIDA) → não saiu, mesmo com
        -- saída calculada. A view, quando a cerca não tem saída, calcula a saída pelo raio do cadastro de clientes, e os dois
        -- nem sempre batem: com o ponto do cadastro longe do pátio, a view pode marcar a saída com o veículo ainda parado
        -- dentro da cerca, e ele nunca volta ao filtro da chegada.
        -- Só conta a entrada desta visita (até 12 h antes da chegada), para não travar em registro antigo aberto.
        UPDATE S SET DATA_SAIDA = NULL, ORIGEM_SAIDA = NULL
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
                CASE S.ORIGEM_SAIDA WHEN 'GPS' THEN ' (pelo rastreador do veículo)'
                                    WHEN 'SEM_SINAL' THEN ' (pelo rastreador: última posição no cliente antes de uma falha de sinal)'
                                    ELSE '' END +
                '<br><b>Tempo cobrado (acima de 3 h):</b> ' + F.COBRADO +
                ISNULL(C.ANOTACAO, '') + @HTML_RODAPE AS CONTEUDO,
                'Saída (' + CASE WHEN C.TIPO_OPERACAO = 'CARGA' THEN 'Carga' ELSE 'Descarga' END + ') - Veículo ' + C.COD_VEICULO AS ASSUNTO,
                'ALERTA_RAIO_V2_SAIDA' AS ORIGEM,
                'P' AS STATUS,
                GETDATE() AS DATA_INCLUSAO
            FROM #TEMP_SAIDA S
            INNER JOIN CONTROLE_AVISO_CHEGADA_V2 C ON C.ID = S.ID
            CROSS APPLY dbo.FN_MINUTOS_CONTADOS_V2(C.DATA_CHEGADA, S.DATA_SAIDA, C.DATA_PROGRAMADA) J
            -- "2h05min": tempo cobrado (tempo contado - 3 h). P26: o tempo total no cliente saiu do e-mail
            CROSS APPLY (SELECT J.MINUTOS - @MINUTOS_MIN_SAIDA AS COBRADO) M
            CROSS APPLY (SELECT CAST(M.COBRADO / 60 AS VARCHAR(10)) + 'h' + RIGHT('0' + CAST(M.COBRADO % 60 AS VARCHAR(2)), 2) + 'min' AS COBRADO) F
            WHERE S.DATA_SAIDA IS NOT NULL AND ISNULL(C.ALERTA_SAIDA, 'P') = 'P'
              AND S.DATA_SAIDA <= DATEADD(MINUTE, -@MINUTOS_CONFIRMA_SAIDA, GETDATE())
              AND J.MINUTOS >= @MINUTOS_MIN_SAIDA;
            SET @N = @@ROWCOUNT;

            -- saída confirmada: 'E' = e-mail enviado; 'N' = menos de 3 h contadas, sem e-mail (só registra a saída);
            -- 'R' (motorista respondeu SIM) continua 'R', só registra a saída
            UPDATE C SET ALERTA_SAIDA = CASE WHEN C.ALERTA_SAIDA = 'R' THEN 'R'
                                             WHEN J.MINUTOS >= @MINUTOS_MIN_SAIDA THEN 'E' ELSE 'N' END,
                         DATA_SAIDA = S.DATA_SAIDA, ORIGEM_SAIDA = S.ORIGEM_SAIDA
            FROM CONTROLE_AVISO_CHEGADA_V2 C
            INNER JOIN #TEMP_SAIDA S ON S.ID = C.ID
            CROSS APPLY dbo.FN_MINUTOS_CONTADOS_V2(C.DATA_CHEGADA, S.DATA_SAIDA, C.DATA_PROGRAMADA) J
            WHERE S.DATA_SAIDA IS NOT NULL AND (ISNULL(C.ALERTA_SAIDA, 'P') = 'P' OR C.ALERTA_SAIDA = 'R')
              AND S.DATA_SAIDA <= DATEADD(MINUTE, -@MINUTOS_CONFIRMA_SAIDA, GETDATE());
            COMMIT TRAN;
            SET @EMAILS += @N;
        END TRY
        BEGIN CATCH
            IF @@TRANCOUNT > 0 ROLLBACK TRAN;
            SELECT @ERROS += 1, @ERRO = LEFT(ISNULL(@ERRO + N' | ', N'') + CONCAT(N'SAIDA: ', ERROR_NUMBER(), N' linha ', ERROR_LINE(), N' - ', ERROR_MESSAGE()), 2000);
        END CATCH;
    END

    -- limpeza de registros antigos da tabela de controle (viagens com mais de 7 dias)
    DELETE FROM CONTROLE_AVISO_CHEGADA_V2 WHERE DATA_CHEGADA < GETDATE() - 7;
    IF OBJECT_ID(N'dbo.PERGUNTA_MOTORISTA_V2', N'U') IS NOT NULL
        DELETE FROM PERGUNTA_MOTORISTA_V2 WHERE DATA_INCLUSAO < GETDATE() - @DIAS_HISTORICO_PERGUNTA;

    DROP TABLE #TEMP_SAIDA;
    DROP TABLE #TEMP_VEICULOS_RAIO;
    DROP TABLE #TEMP_GRUPOS;
    DROP TABLE #TEMP_NFS;
    DROP TABLE #TEMP_DOCS;
    DROP TABLE #TEMP_DOCS_BASE;
    DROP TABLE #TEMP_CHEGADAS;
    DROP TABLE #TEMP_VEICULOS_RAIO_BASICO;

    IF @ID_LOG IS NOT NULL
    BEGIN
        BEGIN TRY
            SET LOCK_TIMEOUT 5000;
            UPDATE dbo.LOG_EXECUCAO_AVISO_V2 SET FIM = GETDATE(), GRUPOS = @GRUPOS, EMAILS = @EMAILS, ERROS = @ERROS, ERRO = @ERRO
            WHERE ID = @ID_LOG;
            DELETE FROM dbo.LOG_EXECUCAO_AVISO_V2 WHERE INICIO < GETDATE() - 7;
        END TRY
        BEGIN CATCH
            SET @ID_LOG = NULL;
        END CATCH;
    END
    SET LOCK_TIMEOUT -1;
END
GO
