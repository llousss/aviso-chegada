-- Job da V2 — roda a SP_AVISO_CHEGADA_V2 a cada 5 minutos (igual ao job da V1)
--
-- Não altera o job da V1 (JOB_AVISO_CHEGADA): as duas versões podem rodar lado a lado enquanto a V2 é validada.
-- Nesta cópia a procedure vem com @MODO_VALIDACAO = 1: os e-mails vão só para a equipe interna (+ endereços
-- fictícios @m.m).

USE msdb;
GO

DECLARE @jobId BINARY(16);
EXEC msdb.dbo.sp_add_job
    @job_name = N'JOB_AVISO_CHEGADA_V2',
    @enabled = 1,
    @description = N'Processa os veículos no raio (SP_AVISO_CHEGADA_V2) e insere alertas na FILA_EMAILS a cada 5 minutos.',
    @category_name = N'[Uncategorized (Local)]',
    @job_id = @jobId OUTPUT;

EXEC msdb.dbo.sp_add_jobstep
    @job_id = @jobId,
    @step_name = N'Executa_SP_Raio_V2',
    @step_id = 1,
    @subsystem = N'TSQL',
    @command = N'EXEC [dbo].[SP_AVISO_CHEGADA_V2];',
    @database_name = N'ERP',
    @on_success_action = 1,
    @on_fail_action = 2;

EXEC msdb.dbo.sp_add_jobschedule
    @job_id = @jobId,
    @name = N'A_Cada_5_Minutos_V2',
    @enabled = 1,
    @freq_type = 4,
    @freq_interval = 1,
    @freq_subday_type = 4,
    @freq_subday_interval = 5,
    -- 00:02:30: roda 2min30 depois da produção (que começa em 00:00:00) para as duas SPs não lerem
    -- a VW_ENTREGAS (consulta pesada) ao mesmo tempo. Fica :02:30, :07:30, :12:30...
    @active_start_time = 230,
    @active_end_time = 235959;

EXEC msdb.dbo.sp_add_jobserver
    @job_id = @jobId,
    @server_name = N'(local)';
GO
