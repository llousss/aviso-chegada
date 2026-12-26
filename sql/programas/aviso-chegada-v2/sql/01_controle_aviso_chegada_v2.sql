-- CONTROLE_AVISO_CHEGADA_V2 — tabela de controle da SP_AVISO_CHEGADA_V2
--
-- COD_PAGADOR: um controle por pagador. NULL = grupo sem separação (um pagador só / sem CT-e).
-- ALERTA_SAIDA / DATA_SAIDA: alerta de saída do cliente.
-- FILIAL_MANIF/SERIE_MANIF/NUM_MANIF/COD_CLIENTE + EMAIL_DESTINO/NOME_CLIENTE/NOTAS_FISCAIS/NUM_OT/NOME_PAGADOR/
-- ANOTACAO: guardam o grupo da chegada, porque na saída o veículo já saiu do filtro da view e o
-- e-mail de saída precisa ir para os mesmos destinatários, com as mesmas NFs.
-- DOCUMENTOS (rev. F1/F2): número dos CT-es/OSTs do grupo ("CT-e: 100001 - OST: 20001") para o e-mail
-- de saída. Se a tabela já existir, só acrescenta a coluna. Rodar ANTES do 02.


IF OBJECT_ID(N'[dbo].[CONTROLE_AVISO_CHEGADA_V2]', N'U') IS NULL
BEGIN
    CREATE TABLE [dbo].[CONTROLE_AVISO_CHEGADA_V2] (
        [ID]             INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_CONTROLE_AVISO_CHEGADA_V2 PRIMARY KEY,
        [MANIFESTO]      VARCHAR(100),
        [COD_VEICULO]         VARCHAR(20),
        [TIPO_OPERACAO]  VARCHAR(50),   -- 'CARGA' ou 'DESCARGA'
        [COD_PAGADOR]         INT NULL,      -- etapa 2: pagador (CONHECIMENTOS.COD_PAGADOR); NULL = sem separação
        [DATA_CHEGADA]   DATETIME,
        [ALERTA_CHEGADA] CHAR(1) CONSTRAINT DF_CNR_V2_CHEGADA DEFAULT 'P',
        [ALERTA_1H]      CHAR(1) CONSTRAINT DF_CNR_V2_1H DEFAULT 'P',
        [ALERTA_2H]      CHAR(1) CONSTRAINT DF_CNR_V2_2H DEFAULT 'P',
        [ALERTA_3H]      CHAR(1) CONSTRAINT DF_CNR_V2_3H DEFAULT 'P',
        [ALERTA_SAIDA]   CHAR(1) CONSTRAINT DF_CNR_V2_SAIDA DEFAULT 'P',  -- novo: e-mail de saída do cliente
        [DATA_SAIDA]     DATETIME NULL,                                  -- saída registrada (SAIDA_COLETA/SAIDA_ENTREGA ou view)
        [FILIAL_MANIF]         SMALLINT NULL,       -- manifesto (MANIFESTO_DOCS) para buscar os CT-es na saída
        [SERIE_MANIF]         VARCHAR(3) NULL,
        [NUM_MANIF]         INT NULL,
        [COD_CLIENTE]         INT NULL,            -- cliente onde o veículo está (destino na descarga, remetente na coleta)
        [EMAIL_DESTINO]  VARCHAR(MAX) NULL,   -- destinatários usados na chegada
        [NOME_CLIENTE] VARCHAR(200) NULL,
        [DOCUMENTOS]     VARCHAR(MAX) NULL,   -- CT-es/OSTs do grupo
        [NOTAS_FISCAIS]  VARCHAR(MAX) NULL,
        [NUM_OT]         VARCHAR(MAX) NULL,
        [NOME_PAGADOR]   VARCHAR(200) NULL,
        [ANOTACAO]       VARCHAR(MAX) NULL,   -- trecho HTML de validação/aviso (contatos que receberiam)
        [DATA_INCLUSAO]         DATETIME CONSTRAINT DF_CNR_V2_DATA_INCLUSAO DEFAULT GETDATE()
    );

    -- indice de flags produção (IX_CONTROLE_RAIO_STATUS)
    CREATE NONCLUSTERED INDEX IX_CONTROLE_RAIO_V2_STATUS
        ON [dbo].[CONTROLE_AVISO_CHEGADA_V2] (ALERTA_CHEGADA, ALERTA_1H, ALERTA_2H, ALERTA_3H, DATA_CHEGADA);
END
GO

IF COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'FILIAL_MANIF') IS NULL
    ALTER TABLE [dbo].[CONTROLE_AVISO_CHEGADA_V2] ADD
        [FILIAL_MANIF] SMALLINT NULL, [SERIE_MANIF] VARCHAR(3) NULL, [NUM_MANIF] INT NULL, [COD_CLIENTE] INT NULL,
        [EMAIL_DESTINO] VARCHAR(MAX) NULL, [NOME_CLIENTE] VARCHAR(200) NULL,
        [NOTAS_FISCAIS] VARCHAR(MAX) NULL, [NUM_OT] VARCHAR(MAX) NULL,
        [NOME_PAGADOR] VARCHAR(200) NULL, [ANOTACAO] VARCHAR(MAX) NULL;
GO

IF COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'DOCUMENTOS') IS NULL
    ALTER TABLE [dbo].[CONTROLE_AVISO_CHEGADA_V2] ADD [DOCUMENTOS] VARCHAR(MAX) NULL;
GO

-- ORIGEM_SAIDA (P23): de onde veio a DATA_SAIDA — 'DOC' (SAIDA_COLETA/SAIDA_ENTREGA do CT-e/OST), 'VIEW', 'GPS'
-- (rastreador, POSICOES_RASTREADOR), 'SEM_SINAL' (P32: última posição dentro antes de um buraco de sinal do rastreador) ou
-- 'DUPLICADA' (mesma visita encerrada em outro registro). Só para auditoria.
IF COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'ORIGEM_SAIDA') IS NULL
    ALTER TABLE [dbo].[CONTROLE_AVISO_CHEGADA_V2] ADD [ORIGEM_SAIDA] VARCHAR(10) NULL;
GO

-- ID_PERGUNTA (P24): pergunta ao motorista pelo WhatsApp às 3 h (PERGUNTA_MOTORISTA_V2, sql/05). Os grupos da mesma
-- visita apontam para a mesma pergunta. ALERTA_3H ganha 'W' (esperando a resposta), 'R' (motorista respondeu SIM: sem e-mail
-- de 3 h) e 'N' (liberado mas o veículo já tinha saído); ALERTA_SAIDA ganha 'R' (SIM: sem e-mail de saída/cobrança).
IF COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'ID_PERGUNTA') IS NULL
    ALTER TABLE [dbo].[CONTROLE_AVISO_CHEGADA_V2] ADD [ID_PERGUNTA] INT NULL;
GO

-- DATA_PROGRAMADA (P33): entrega (descarga, PROGRAMACOES_CARGA.DATA_ENTREGA_PROG) ou coleta (carga, PROGRAMACOES_CARGA.DATA_COLETA_PROG) programada mais cedo
-- dos documentos da visita, pela VW_ENTREGAS. A SP grava enquanto o veículo está no cliente e usa na contagem:
-- chegada num dia anterior ao programado só conta a partir das 08:00 do dia programado (FN_MINUTOS_CONTADOS_V2).
-- NULL = sem programação (regra de antes).
IF COL_LENGTH('dbo.CONTROLE_AVISO_CHEGADA_V2', 'DATA_PROGRAMADA') IS NULL
    ALTER TABLE [dbo].[CONTROLE_AVISO_CHEGADA_V2] ADD [DATA_PROGRAMADA] DATETIME NULL;
GO

-- índice da pergunta: a SP V2 e a SP_AVISO_V2_PERGUNTAS_ABERTAS ligam controle × pergunta por esta
-- coluna a cada execução. Índice comum (não filtrado: filtrado exigiria SET options certos em toda sessão que grava).
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_CONTROLE_RAIO_V2_PERGUNTA'
               AND object_id = OBJECT_ID(N'[dbo].[CONTROLE_AVISO_CHEGADA_V2]'))
    CREATE NONCLUSTERED INDEX IX_CONTROLE_RAIO_V2_PERGUNTA
        ON [dbo].[CONTROLE_AVISO_CHEGADA_V2] (ID_PERGUNTA) INCLUDE (ALERTA_3H, ALERTA_SAIDA);
GO

-- saída: só quem já teve chegada e ainda não teve saída
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_CONTROLE_RAIO_V2_SAIDA'
               AND object_id = OBJECT_ID(N'[dbo].[CONTROLE_AVISO_CHEGADA_V2]'))
    CREATE NONCLUSTERED INDEX IX_CONTROLE_RAIO_V2_SAIDA
        ON [dbo].[CONTROLE_AVISO_CHEGADA_V2] (ALERTA_SAIDA, ALERTA_CHEGADA) INCLUDE (MANIFESTO, COD_VEICULO, TIPO_OPERACAO, COD_PAGADOR);
GO
