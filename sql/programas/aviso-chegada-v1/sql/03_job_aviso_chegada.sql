-- V1 (produção): job que roda a SP_AVISO_CHEGADA a cada 5 minutos.

USE msdb ;
GO

-- 1. Criação do Job
DECLARE @jobId BINARY(16)
EXEC msdb.dbo.sp_add_job
    @job_name = N'JOB_AVISO_CHEGADA',
    @enabled = 1,
    @description = N'Processa os veículos no raio logístico e insere alertas na fila FILA_EMAILS a cada 5 minutos.',
    @category_name = N'[Uncategorized (Local)]',
    @job_id = @jobId OUTPUT;

-- 2. Criação do Passo (Step) que vai rodar a Stored Procedure
EXEC msdb.dbo.sp_add_jobstep
    @job_id = @jobId,
    @step_name = N'Executa_SP_Raio',
    @step_id = 1,
    @subsystem = N'TSQL',
    @command = N'EXEC [dbo].[SP_AVISO_CHEGADA];',
    @database_name = N'ERP',
    @on_success_action = 1, -- Sair com sucesso
    @on_fail_action = 2;    -- Sair com falha

-- 3. Criação do Agendamento (Schedule) para rodar a cada 5 minutos
EXEC msdb.dbo.sp_add_jobschedule
    @job_id = @jobId,
    @name = N'A_Cada_5_Minutos',
    @enabled = 1,
    @freq_type = 4,             -- Diariamente
    @freq_interval = 1,         -- A cada 1 dia
    @freq_subday_type = 4,      -- Frequência por Minutos
    @freq_subday_interval = 5,  -- Intervalo de 5 minutos
    @active_start_time = 0,     -- A partir da meia-noite
    @active_end_time = 235959;  -- Até as 23:59:59

-- 4. Anexar o Job ao servidor local
EXEC msdb.dbo.sp_add_jobserver
    @job_id = @jobId,
    @server_name = N'(local)';
GO
