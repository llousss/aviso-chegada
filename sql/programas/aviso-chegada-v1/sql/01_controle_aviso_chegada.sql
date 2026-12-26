-- V1 (produção): tabela de controle da SP_AVISO_CHEGADA.

CREATE TABLE [dbo].[CONTROLE_AVISO_CHEGADA] (
    [ID] INT IDENTITY(1,1) PRIMARY KEY,
    [MANIFESTO] VARCHAR(100),
    [COD_VEICULO] VARCHAR(20),
    [TIPO_OPERACAO] VARCHAR(50), -- 'CARGA' ou 'DESCARGA'
    [DATA_CHEGADA] DATETIME,
    [ALERTA_CHEGADA] CHAR(1) DEFAULT 'P',
    [ALERTA_1H] CHAR(1) DEFAULT 'P',
    [ALERTA_2H] CHAR(1) DEFAULT 'P',
    [ALERTA_3H] CHAR(1) DEFAULT 'P',
    [DATA_INCLUSAO] DATETIME DEFAULT GETDATE()
);


-- ÍNDICES (conferido em produção com sp_helpindex em 2026-09-28)
-- Existem hoje: PK clustered em ID e o IX_CONTROLE_RAIO_STATUS abaixo.

-- Índice para busca rápida de alertas pendentes (CRIADO em produção)
CREATE NONCLUSTERED INDEX IX_CONTROLE_RAIO_STATUS ON [dbo].[CONTROLE_AVISO_CHEGADA] (ALERTA_CHEGADA, ALERTA_1H, ALERTA_2H, ALERTA_3H, DATA_CHEGADA);

-- Índice para busca rápida nos relacionamentos (evitar table scan nos JOINs)
-- NÃO CRIADO em produção — opcional, avaliar com a equipe de banco antes de rodar.
-- CREATE NONCLUSTERED INDEX IX_CONTROLE_RAIO_BUSCA ON [dbo].[CONTROLE_AVISO_CHEGADA] (MANIFESTO, COD_VEICULO, TIPO_OPERACAO);
