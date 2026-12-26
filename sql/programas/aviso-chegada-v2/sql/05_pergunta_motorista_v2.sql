-- PERGUNTA AO MOTORISTA — tabela e procedures usadas pelo gateway de WhatsApp.
--
-- A cada hora contada no cliente (1 h, 2 h e 3 h), a SP_AVISO_CHEGADA_V2 grava aqui uma pergunta (HORA 1/2/3) e o
-- serviço manda WhatsApp ao motorista: "já foi chamado para a carga/descarga?". As perguntas da mesma visita (manifesto +
-- veículo + operação) têm o mesmo ID_VISITA (= ID da primeira pergunta da visita).
-- SIM (em qualquer pergunta da visita, até o fim do prazo da pergunta das 3 h) → a visita para: sem e-mail de 1h/2h/3h
-- ao cliente e sem cobrança (sem e-mail de saída). NÃO → e-mail daquela hora ao cliente (sem resposta: ver a P31 no 02).
-- Prazo de resposta (MINUTOS_PRAZO, contado do envio): 15 min nas três perguntas. Depois do
-- prazo da pergunta das 3 h, nenhuma resposta da visita é aceita (resultado 'PRAZO_ENCERRADO') e a cobrança segue pelo raio.
--
-- O serviço só usa as quatro procedures abaixo (login com EXECUTE nelas, sem leitura/escrita direta nas tabelas):
--   SP_AVISO_V2_PERGUNTAS_PENDENTES → o que mandar;
--   SP_AVISO_V2_PERGUNTA_ENVIADA    → resultado do envio (WAMID da Meta ou erro);
--   SP_AVISO_V2_PERGUNTA_RESPOSTA   → resposta do motorista (botão do WhatsApp, texto livre ou manual pelo painel);
--   SP_AVISO_V2_PERGUNTAS_ABERTAS   → só leitura: perguntas das últimas 24 h e o que aconteceu com cada visita (painel).
--
-- STATUS: 'P' a enviar · 'E' enviada · 'F' falhou 3 vezes · 'C' não enviada a tempo (serviço parado, prazo vencido ou
-- substituída pela pergunta da hora seguinte).
-- RESPOSTA: 'SIM' / 'NAO' / NULL. TELEFONE = MOTORISTAS.CELULAR como está no cadastro; TELEFONE_ENVIO = número usado
-- no envio (na validação, o da equipe interna); TELEFONE_CHAVE = DDD + 8 últimos dígitos do TELEFONE_ENVIO, para achar a
-- pergunta quando o motorista responde por texto (o WhatsApp manda o número às vezes sem o 9).
-- HORA / MINUTOS_PRAZO / ID_VISITA: P26. Nas perguntas de antes (só às 3 h) ficam HORA = 3, MINUTOS_PRAZO = 30 e
-- ID_VISITA = ID.
--
-- Rodar ANTES do 02 (a SP V2 lê esta tabela). Só cria o que não existe; as procedures são CREATE OR ALTER.

IF OBJECT_ID(N'[dbo].[PERGUNTA_MOTORISTA_V2]', N'U') IS NULL
BEGIN
    CREATE TABLE [dbo].[PERGUNTA_MOTORISTA_V2] (
        [ID]              INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_PERGUNTA_MOTORISTA_V2 PRIMARY KEY,
        [MANIFESTO]       VARCHAR(100) NULL,   -- chave da visita no controle quando a pergunta foi criada
        [COD_VEICULO]          VARCHAR(20)  NULL,
        [TIPO_OPERACAO]   VARCHAR(50)  NULL,   -- 'CARGA' ou 'DESCARGA'
        [COD_CLIENTE]          INT          NULL,
        [NOME_CLIENTE]  VARCHAR(200) NULL,
        [DATA_CHEGADA]    DATETIME     NULL,
        [COD_MOTORISTA]          INT          NULL,
        [NOME_MOTORISTA]  VARCHAR(60)  NULL,
        [TELEFONE]        VARCHAR(20)  NULL,
        [TELEFONE_ENVIO]  VARCHAR(20)  NULL,
        [TELEFONE_CHAVE]  VARCHAR(10)  NULL,
        [STATUS]          CHAR(1)      NOT NULL CONSTRAINT DF_PMR_V2_STATUS DEFAULT 'P',
        [TENTATIVAS]      TINYINT      NOT NULL CONSTRAINT DF_PMR_V2_TENTATIVAS DEFAULT 0,
        [WAMID]           VARCHAR(100) NULL,   -- id da mensagem na Meta
        [DATA_ENVIO]      DATETIME     NULL,
        [ERRO_ENVIO]      NVARCHAR(500) NULL,
        [RESPOSTA]        VARCHAR(3)   NULL,
        [ORIGEM_RESPOSTA] VARCHAR(10)  NULL,   -- 'BOTAO', 'TEXTO' ou 'PAINEL'
        [TEXTO_RESPOSTA]  NVARCHAR(200) NULL,
        [DATA_RESPOSTA]   DATETIME     NULL,
        [DATA_INCLUSAO]          DATETIME     NOT NULL CONSTRAINT DF_PMR_V2_DATA_INCLUSAO DEFAULT GETDATE(),
        [HORA]            TINYINT      NULL,   -- P26: 1, 2 ou 3 (hora contada no cliente)
        [MINUTOS_PRAZO]   SMALLINT     NULL,   -- P26: prazo da resposta, em minutos, contado do envio
        [ID_VISITA]       INT          NULL    -- P26: ID da primeira pergunta da visita
    );

    CREATE NONCLUSTERED INDEX IX_PERGUNTA_MOTORISTA_V2_STATUS
        ON [dbo].[PERGUNTA_MOTORISTA_V2] (STATUS, TELEFONE_CHAVE) INCLUDE (RESPOSTA, DATA_ENVIO);
END
GO

-- P26: colunas da pergunta a cada hora (tabela criada pela P24 sem elas)
IF COL_LENGTH('dbo.PERGUNTA_MOTORISTA_V2', 'HORA') IS NULL
    ALTER TABLE [dbo].[PERGUNTA_MOTORISTA_V2] ADD [HORA] TINYINT NULL, [MINUTOS_PRAZO] SMALLINT NULL, [ID_VISITA] INT NULL;
GO

-- perguntas de antes da P26 (uma por visita, às 3 h, prazo de 30 min)
UPDATE [dbo].[PERGUNTA_MOTORISTA_V2]
SET HORA = ISNULL(HORA, 3), MINUTOS_PRAZO = ISNULL(MINUTOS_PRAZO, 30), ID_VISITA = ISNULL(ID_VISITA, ID)
WHERE HORA IS NULL OR MINUTOS_PRAZO IS NULL OR ID_VISITA IS NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_PERGUNTA_MOTORISTA_V2_VISITA'
               AND object_id = OBJECT_ID(N'[dbo].[PERGUNTA_MOTORISTA_V2]'))
    CREATE NONCLUSTERED INDEX IX_PERGUNTA_MOTORISTA_V2_VISITA
        ON [dbo].[PERGUNTA_MOTORISTA_V2] (ID_VISITA, HORA)
        INCLUDE (STATUS, RESPOSTA, DATA_RESPOSTA, DATA_ENVIO, MINUTOS_PRAZO, DATA_INCLUSAO);
GO

-- perguntas a enviar. Pergunta que o serviço não mandou dentro do prazo de resposta dela (MINUTOS_PRAZO,
-- nunca mais que @MINUTOS_LIMITE) não sai mais: 'C' (a SP V2 já seguiu como "sem resposta").
-- Chamada a cada 20 s pelo serviço: no caso comum (nada vencido) só lê, pelo índice de STATUS (poucas páginas).
-- HORA e MINUTOS_PRAZO (P26): o serviço escolhe o template (1h/2h ou 3 h) e mostra o prazo na de 3 h.
CREATE OR ALTER PROCEDURE [dbo].[SP_AVISO_V2_PERGUNTAS_PENDENTES]
    @MINUTOS_LIMITE INT = 60
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (SELECT 1 FROM dbo.PERGUNTA_MOTORISTA_V2
               WHERE STATUS = 'P'
                 AND DATA_INCLUSAO < DATEADD(MINUTE, -LEAST(ISNULL(MINUTOS_PRAZO, @MINUTOS_LIMITE), @MINUTOS_LIMITE), GETDATE()))
        UPDATE dbo.PERGUNTA_MOTORISTA_V2
        SET STATUS = 'C', ERRO_ENVIO = LEFT(ISNULL(ERRO_ENVIO + N' | ', N'') + N'não enviada no prazo ('
                                            + CAST(LEAST(ISNULL(MINUTOS_PRAZO, @MINUTOS_LIMITE), @MINUTOS_LIMITE) AS NVARCHAR(10))
                                            + N' min)', 500)
        WHERE STATUS = 'P'
          AND DATA_INCLUSAO < DATEADD(MINUTE, -LEAST(ISNULL(MINUTOS_PRAZO, @MINUTOS_LIMITE), @MINUTOS_LIMITE), GETDATE());

    SELECT ID, COD_VEICULO, TIPO_OPERACAO, NOME_CLIENTE, DATA_CHEGADA, COD_MOTORISTA, NOME_MOTORISTA, TELEFONE, TENTATIVAS,
           ISNULL(HORA, 3) AS HORA, ISNULL(MINUTOS_PRAZO, 30) AS MINUTOS_PRAZO
    FROM dbo.PERGUNTA_MOTORISTA_V2
    WHERE STATUS = 'P'
    ORDER BY ID;
END
GO

-- resultado do envio. Sucesso → 'E' com o WAMID; erro → continua 'P' (o serviço tenta de novo) até a 3ª tentativa → 'F'.
-- Se o painel respondeu enquanto o serviço enviava ('P' → 'C' com ORIGEM_RESPOSTA 'PAINEL'), o envio que deu certo ainda é
-- gravado ('E' + WAMID): a resposta do motorista pelo WhatsApp volta 'JA_RESPONDIDA' e ele recebe a confirmação.
CREATE OR ALTER PROCEDURE [dbo].[SP_AVISO_V2_PERGUNTA_ENVIADA]
    @ID             INT,
    @SUCESSO        BIT,
    @WAMID          VARCHAR(100)  = NULL,
    @TELEFONE_ENVIO VARCHAR(20)   = NULL,
    @TELEFONE_CHAVE VARCHAR(10)   = NULL,
    @ERRO           NVARCHAR(500) = NULL
AS
BEGIN
    SET NOCOUNT ON;

    UPDATE dbo.PERGUNTA_MOTORISTA_V2
    SET STATUS = CASE WHEN @SUCESSO = 1 THEN 'E' WHEN TENTATIVAS + 1 >= 3 THEN 'F' ELSE 'P' END,
        TENTATIVAS = TENTATIVAS + 1,
        WAMID = CASE WHEN @SUCESSO = 1 THEN @WAMID ELSE WAMID END,
        DATA_ENVIO = CASE WHEN @SUCESSO = 1 THEN GETDATE() ELSE DATA_ENVIO END,
        TELEFONE_ENVIO = ISNULL(@TELEFONE_ENVIO, TELEFONE_ENVIO),
        TELEFONE_CHAVE = ISNULL(@TELEFONE_CHAVE, TELEFONE_CHAVE),
        ERRO_ENVIO = CASE WHEN @SUCESSO = 1 THEN ERRO_ENVIO ELSE LEFT(@ERRO, 500) END
    WHERE ID = @ID AND (STATUS = 'P' OR (@SUCESSO = 1 AND STATUS = 'C' AND ORIGEM_RESPOSTA = 'PAINEL' AND WAMID IS NULL));

    SELECT @@ROWCOUNT AS ATUALIZADAS;
END
GO

-- resposta do motorista. Pelo botão vem o @ID (o telefone, se informado, tem que ser o do envio); por texto vem só o
-- telefone e vale a última pergunta enviada para ele ainda sem resposta — se o texto foi "resposta" a uma mensagem
-- (@WAMID_CONTEXTO), só vale se essa mensagem for a própria pergunta (texto respondendo outro bot não conta).
-- Pelo WhatsApp aceita até 24 h depois do envio, só pergunta enviada ('E').
-- Pelo painel (@ORIGEM 'PAINEL', plano B: o motorista avisou o Operacional por telefone) exige o @ID e aceita também a
-- pergunta que falhou ('F'), não saiu a tempo ('C') ou ainda não saiu ('P'; vira 'C' para o serviço não mandar mais),
-- até 24 h depois de criada. A primeira resposta de cada pergunta vale (as seguintes voltam 'JA_RESPONDIDA').
-- P26: a resposta vale para a visita inteira (todas as perguntas de 1h/2h/3h dela):
--   - a visita já tem um SIM → 'JA_RESPONDIDA';
--   - passou o prazo da pergunta das 3 h da visita (MINUTOS_PRAZO desde o envio, ou desde a criação se não saiu), ou o
--     e-mail de 3 h já foi liberado (ALERTA_3H 'E'/'N', e desde a P31 'S'/'I', no controle) → 'PRAZO_ENCERRADO' (vale também para o painel).
-- O efeito (cobrar ou não) é decidido pela SP V2.
-- Devolve uma linha: RESULTADO ('REGISTRADA', 'JA_RESPONDIDA', 'PRAZO_ENCERRADO', 'EXPIRADA', 'NAO_ENCONTRADA', 'INVALIDA')
-- + dados da visita, HORA da pergunta e PRAZO_RESPOSTA (fim do prazo da visita; NULL enquanto não há pergunta das 3 h).
CREATE OR ALTER PROCEDURE [dbo].[SP_AVISO_V2_PERGUNTA_RESPOSTA]
    @ID             INT           = NULL,
    @TELEFONE_CHAVE VARCHAR(10)   = NULL,
    @RESPOSTA       VARCHAR(3),
    @ORIGEM         VARCHAR(10),
    @TEXTO          NVARCHAR(200) = NULL,
    @WAMID_CONTEXTO VARCHAR(100)  = NULL
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @HORAS_LIMITE INT = 24;
    DECLARE @RESULTADO VARCHAR(20), @BLOQUEIO VARCHAR(20), @VISITA INT, @FIM_PRAZO DATETIME;
    DECLARE @PAINEL BIT = CASE WHEN @ORIGEM = 'PAINEL' THEN 1 ELSE 0 END;

    IF @RESPOSTA NOT IN ('SIM', 'NAO') OR @ORIGEM NOT IN ('BOTAO', 'TEXTO', 'PAINEL')
       OR (@ID IS NULL AND @TELEFONE_CHAVE IS NULL) OR (@PAINEL = 1 AND @ID IS NULL)
    BEGIN
        SELECT 'INVALIDA' AS RESULTADO, CAST(NULL AS INT) AS ID, CAST(NULL AS VARCHAR(20)) AS COD_VEICULO,
               CAST(NULL AS VARCHAR(50)) AS TIPO_OPERACAO, CAST(NULL AS VARCHAR(200)) AS NOME_CLIENTE,
               CAST(NULL AS VARCHAR(3)) AS RESPOSTA, CAST(NULL AS TINYINT) AS HORA, CAST(NULL AS DATETIME) AS PRAZO_RESPOSTA;
        RETURN;
    END

    IF @ID IS NULL
        SELECT TOP 1 @ID = P0.ID
        FROM dbo.PERGUNTA_MOTORISTA_V2 P0
        WHERE P0.STATUS = 'E' AND P0.RESPOSTA IS NULL AND P0.TELEFONE_CHAVE = @TELEFONE_CHAVE
          AND P0.DATA_ENVIO >= DATEADD(HOUR, -@HORAS_LIMITE, GETDATE())
          AND (@WAMID_CONTEXTO IS NULL OR P0.WAMID = @WAMID_CONTEXTO)
          -- P26: texto não vai para visita já encerrada (com SIM, ou prazo das 3 h vencido há mais de 60 min): vira
          -- NAO_ENCONTRADA e a mensagem fica na caixa de entrada, em vez de "prazo encerrado" para qualquer "sim"/"não"
          AND NOT EXISTS (SELECT 1 FROM dbo.PERGUNTA_MOTORISTA_V2 V
                          WHERE V.ID_VISITA = ISNULL(P0.ID_VISITA, P0.ID)
                            AND (V.RESPOSTA = 'SIM'
                                 OR (ISNULL(V.HORA, 3) = 3
                                     AND DATEADD(MINUTE, ISNULL(V.MINUTOS_PRAZO, 30) + 60, ISNULL(V.DATA_ENVIO, V.DATA_INCLUSAO)) < GETDATE())))
        ORDER BY P0.DATA_ENVIO DESC;

    -- visita da pergunta (só se a pergunta é desta origem/telefone; senão o resultado é o de antes: NAO_ENCONTRADA...)
    SELECT @VISITA = ISNULL(P.ID_VISITA, P.ID)
    FROM dbo.PERGUNTA_MOTORISTA_V2 P
    WHERE P.ID = @ID AND P.RESPOSTA IS NULL
      AND (@PAINEL = 1 OR (P.STATUS = 'E' AND (@TELEFONE_CHAVE IS NULL OR P.TELEFONE_CHAVE = @TELEFONE_CHAVE)));

    IF @VISITA IS NOT NULL
    BEGIN
        SELECT @FIM_PRAZO = MIN(DATEADD(MINUTE, ISNULL(Q.MINUTOS_PRAZO, 30), ISNULL(Q.DATA_ENVIO, Q.DATA_INCLUSAO)))
        FROM dbo.PERGUNTA_MOTORISTA_V2 Q
        WHERE (Q.ID_VISITA = @VISITA OR Q.ID = @VISITA) AND ISNULL(Q.HORA, 3) = 3;

        IF EXISTS (SELECT 1 FROM dbo.PERGUNTA_MOTORISTA_V2 Q
                   WHERE (Q.ID_VISITA = @VISITA OR Q.ID = @VISITA) AND Q.RESPOSTA = 'SIM')
            SET @BLOQUEIO = 'JA_RESPONDIDA';
        ELSE IF GETDATE() > @FIM_PRAZO
             OR EXISTS (SELECT 1
                        FROM dbo.CONTROLE_AVISO_CHEGADA_V2 X
                        INNER JOIN dbo.PERGUNTA_MOTORISTA_V2 Q ON Q.ID = X.ID_PERGUNTA
                        WHERE (Q.ID_VISITA = @VISITA OR Q.ID = @VISITA) AND X.ALERTA_3H IN ('E', 'N', 'S', 'I'))
            SET @BLOQUEIO = 'PRAZO_ENCERRADO';
    END

    UPDATE dbo.PERGUNTA_MOTORISTA_V2
    SET RESPOSTA = @RESPOSTA, ORIGEM_RESPOSTA = @ORIGEM, TEXTO_RESPOSTA = LEFT(@TEXTO, 200), DATA_RESPOSTA = GETDATE(),
        STATUS = CASE WHEN STATUS = 'P' THEN 'C' ELSE STATUS END,
        ERRO_ENVIO = CASE WHEN STATUS = 'P' THEN LEFT(ISNULL(ERRO_ENVIO + N' | ', N'') + N'respondida pelo painel antes do envio', 500)
                          ELSE ERRO_ENVIO END
    WHERE ID = @ID AND RESPOSTA IS NULL AND @BLOQUEIO IS NULL
      AND ((@PAINEL = 0 AND STATUS = 'E' AND DATA_ENVIO >= DATEADD(HOUR, -@HORAS_LIMITE, GETDATE())
                        AND (@TELEFONE_CHAVE IS NULL OR TELEFONE_CHAVE = @TELEFONE_CHAVE))
           OR (@PAINEL = 1 AND STATUS IN ('P', 'E', 'F', 'C') AND DATA_INCLUSAO >= DATEADD(HOUR, -@HORAS_LIMITE, GETDATE())));

    IF @@ROWCOUNT = 1
        SET @RESULTADO = 'REGISTRADA';
    ELSE IF @BLOQUEIO IS NOT NULL
        SET @RESULTADO = @BLOQUEIO;
    ELSE
        SELECT @RESULTADO = CASE WHEN P.ID IS NULL THEN 'NAO_ENCONTRADA'
                                 WHEN @PAINEL = 0 AND ((@TELEFONE_CHAVE IS NOT NULL AND P.TELEFONE_CHAVE <> @TELEFONE_CHAVE)
                                                       OR P.STATUS <> 'E') THEN 'NAO_ENCONTRADA'
                                 WHEN P.RESPOSTA IS NOT NULL THEN 'JA_RESPONDIDA'
                                 ELSE 'EXPIRADA' END
        FROM (SELECT 1 AS X) U
        LEFT JOIN dbo.PERGUNTA_MOTORISTA_V2 P ON P.ID = @ID;

    SELECT @RESULTADO AS RESULTADO, P.ID, P.COD_VEICULO, P.TIPO_OPERACAO, P.NOME_CLIENTE, P.RESPOSTA,
           ISNULL(P.HORA, 3) AS HORA, @FIM_PRAZO AS PRAZO_RESPOSTA
    FROM (SELECT 1 AS X) U
    LEFT JOIN dbo.PERGUNTA_MOTORISTA_V2 P ON P.ID = @ID AND @RESULTADO <> 'NAO_ENCONTRADA';
END
GO

-- só leitura, para o painel (via serviço): perguntas criadas nas últimas @HORAS h, com o envio, a resposta e o que a
-- SP V2 fez com a visita (ALERTA_3H / ALERTA_SAIDA dos grupos da visita; ALERTA_HORA = o alerta da hora da pergunta;
-- com mais de um grupo, mostra o maior código e GRUPOS diz quantos). Telefone só com os 4 últimos dígitos.
-- PRAZO_RESPOSTA = fim do prazo desta pergunta. PODE_RESPONDER_PAINEL = a SP_AVISO_V2_PERGUNTA_RESPOSTA aceitaria uma
-- resposta 'PAINEL' agora (sem resposta, até 24 h depois de criada, visita sem SIM e antes do fim do prazo das 3 h).
CREATE OR ALTER PROCEDURE [dbo].[SP_AVISO_V2_PERGUNTAS_ABERTAS]
    @HORAS INT = 24
AS
BEGIN
    SET NOCOUNT ON;
    IF @HORAS IS NULL OR @HORAS < 1 SET @HORAS = 24;
    IF @HORAS > 720 SET @HORAS = 720; -- a tabela guarda 30 dias

    SELECT P.ID, P.COD_VEICULO, P.TIPO_OPERACAO, P.COD_CLIENTE, P.NOME_CLIENTE, P.DATA_CHEGADA, P.COD_MOTORISTA, P.NOME_MOTORISTA,
           RIGHT(REPLACE(TRANSLATE(ISNULL(P.TELEFONE_ENVIO, ISNULL(P.TELEFONE, '')), '()-./+', '      '), ' ', ''), 4) AS TELEFONE_FINAL,
           P.STATUS, P.TENTATIVAS, P.DATA_ENVIO, P.ERRO_ENVIO,
           P.RESPOSTA, P.ORIGEM_RESPOSTA, P.TEXTO_RESPOSTA, P.DATA_RESPOSTA, P.DATA_INCLUSAO,
           C.ALERTA_3H, C.ALERTA_SAIDA, ISNULL(C.GRUPOS, 0) AS GRUPOS,
           ISNULL(P.HORA, 3) AS HORA, ISNULL(P.ID_VISITA, P.ID) AS ID_VISITA,
           DATEADD(MINUTE, ISNULL(P.MINUTOS_PRAZO, 30), ISNULL(P.DATA_ENVIO, P.DATA_INCLUSAO)) AS PRAZO_RESPOSTA,
           CASE ISNULL(P.HORA, 3) WHEN 1 THEN C.ALERTA_1H WHEN 2 THEN C.ALERTA_2H ELSE C.ALERTA_3H END AS ALERTA_HORA,
           CAST(CASE WHEN P.RESPOSTA IS NULL AND P.STATUS IN ('P', 'E', 'F', 'C') AND P.DATA_INCLUSAO >= DATEADD(HOUR, -24, GETDATE())
                      AND V.TEM_SIM = 0 AND (V.FIM_PRAZO IS NULL OR V.FIM_PRAZO >= GETDATE())
                      AND ISNULL(C.LIBERADO_3H, 0) = 0
                     THEN 1 ELSE 0 END AS BIT) AS PODE_RESPONDER_PAINEL
    FROM dbo.PERGUNTA_MOTORISTA_V2 P
    OUTER APPLY (SELECT MAX(X.ALERTA_1H) AS ALERTA_1H, MAX(X.ALERTA_2H) AS ALERTA_2H, MAX(X.ALERTA_3H) AS ALERTA_3H,
                        MAX(X.ALERTA_SAIDA) AS ALERTA_SAIDA, COUNT(*) AS GRUPOS,
                        MAX(CASE WHEN X.ALERTA_3H IN ('E', 'N', 'S', 'I') THEN 1 ELSE 0 END) AS LIBERADO_3H
                 FROM dbo.CONTROLE_AVISO_CHEGADA_V2 X
                 INNER JOIN dbo.PERGUNTA_MOTORISTA_V2 Q ON Q.ID = X.ID_PERGUNTA
                 WHERE Q.ID_VISITA = ISNULL(P.ID_VISITA, P.ID)) C
    OUTER APPLY (SELECT MAX(CASE WHEN Q.RESPOSTA = 'SIM' THEN 1 ELSE 0 END) AS TEM_SIM,
                        MIN(CASE WHEN ISNULL(Q.HORA, 3) = 3
                                 THEN DATEADD(MINUTE, ISNULL(Q.MINUTOS_PRAZO, 30), ISNULL(Q.DATA_ENVIO, Q.DATA_INCLUSAO)) END) AS FIM_PRAZO
                 FROM dbo.PERGUNTA_MOTORISTA_V2 Q
                 WHERE Q.ID_VISITA = ISNULL(P.ID_VISITA, P.ID)) V
    WHERE P.DATA_INCLUSAO >= DATEADD(HOUR, -@HORAS, GETDATE())
    ORDER BY P.DATA_INCLUSAO DESC;
END
GO

-- Permissão do serviço (preencher o login que a equipe de banco criar/indicar para o gateway de WhatsApp):
-- GRANT EXECUTE ON [dbo].[SP_AVISO_V2_PERGUNTAS_PENDENTES] TO [LOGIN_DO_SERVICO];
-- GRANT EXECUTE ON [dbo].[SP_AVISO_V2_PERGUNTA_ENVIADA]    TO [LOGIN_DO_SERVICO];
-- GRANT EXECUTE ON [dbo].[SP_AVISO_V2_PERGUNTA_RESPOSTA]   TO [LOGIN_DO_SERVICO];
-- GRANT EXECUTE ON [dbo].[SP_AVISO_V2_PERGUNTAS_ABERTAS]   TO [LOGIN_DO_SERVICO];
