# Estadia: da chegada à cobrança

[![testes](https://github.com/llousss/aviso-chegada/actions/workflows/testes.yml/badge.svg)](https://github.com/llousss/aviso-chegada/actions/workflows/testes.yml)

Sistema que cobre o processo de estadia do início ao fim. O GPS marca a chegada do caminhão no cliente, uma rotina T-SQL
conta a espera e confirma com o motorista pelo WhatsApp. Os alertas saem por e-mail e, na saída, um painel web calcula a
cobrança, preenche a planilha e a envia depois que uma pessoa confere.

**Estudo de caso, com demonstração:** [matheusggl.pages.dev/projetos/alerta-chegada](https://matheusggl.pages.dev/projetos/alerta-chegada/)

> Cópia anonimizada de um sistema em produção numa transportadora: nomes, dados e endereços foram trocados; a
> lógica é a original.

## O problema

Estadia é o valor cobrado quando o caminhão espera no cliente além do combinado. Para cobrar, é preciso saber a que horas
ele chegou, quanto esperou e quando saiu, e nada disso tinha registro automático. Depois vinha a conta, feita à mão no
Excel: horas, carência, pernoite, imposto e a planilha no layout de cada cliente.

| Etapa | Problema | Solução |
| --- | --- | --- |
| Chegada | A operação não sabia, na hora, que o caminhão tinha chegado | Uma rotina no banco cruza o GPS com a cerca do cliente a cada 5 minutos e avisa a equipe interna |
| Contagem | Ninguém registrava quanto tempo ele ficava parado | Uma função conta a espera, com as exceções de horário, domingo e chegada na véspera |
| Confirmação | O GPS não sabe se o motorista já foi chamado | Com 1 h, 2 h e 3 h contadas, ele responde pelo WhatsApp; "sim" encerra a visita sem cobrança |
| Alertas | Um aviso errado acusa um cliente que já estava atendendo | O e-mail da hora só vai ao pagador do frete quando o motorista responde "não" |
| Planilha | Carência, pernoite, imposto e layout eram calculados à mão | A saída com 3 h ou mais vira uma cobrança calculada, com os dados do CT-e e a taxa do cliente |
| Envio | Cobrança errada ou repetida desgasta a relação com o cliente | Só sai a cobrança validada por uma pessoa, com a planilha congelada em anexo e histórico de quem fez o quê |

A primeira versão da rotina também rodava sem nenhuma tela: quando um e-mail não saía, ou saía na hora errada, não havia
como ver o que ela tinha decidido. O painel de auditoria resolve isso.

## Como funciona

```mermaid
flowchart LR
    R[Rastreador<br/>posições e cercas] --> V[View de entregas do ERP<br/>status da viagem]
    V --> J[Job SQL Agent a cada 5 min<br/>SP_AVISO_CHEGADA_V2]
    J --> C[(Controle por visita<br/>CONTROLE_AVISO_CHEGADA_V2)]
    J <--> M[Motorista no WhatsApp<br/>já foi chamado?]
    J --> F[(Fila de e-mails do ERP<br/>FILA_EMAILS)]
    F --> E[Alertas por e-mail<br/>chegada, 1 h, 2 h, 3 h, saída]
    C --> P[Painel de auditoria<br/>Flask, só leitura no ERP]
    P --> K[Cobrança calculada<br/>carência, horas, pernoite, imposto]
    K --> H{Uma pessoa<br/>confere e valida}
    H --> S[E-mail de cobrança<br/>com a planilha em anexo]
```

- O gatilho é o job do SQL Server Agent, a cada 5 minutos. A procedure lê os veículos que a view de entregas mostra
  como "chegada no remetente" (coleta) ou "chegada na descarga" e liga cada chegada aos documentos do manifesto
  (CT-e e OST) e ao pagador do frete.
- Um registro por visita e pagador na tabela de controle guarda o estado de cada aviso, o que impede o mesmo aviso de sair
  duas vezes: `P` pendente, `W` esperando a resposta do motorista, `E` enviado, `R` motorista já chamado, `S` sem
  resposta, `I` pergunta que não chegou (aviso interno), `N` saída sem e-mail, `X` substituído, `F` não esteve no cliente.
- O tempo é contado pela função `FN_MINUTOS_CONTADOS_V2`: corrido desde a chegada, com pausa de domingo 00h a segunda
  08h. Chegada entre 05h e 08h conta das 08h; chegada em dia anterior ao programado conta das 08h do dia programado.
- Ao completar 1 h, 2 h e 3 h contadas, a rotina grava uma pergunta ao motorista ("já foi chamado para a
  carga/descarga?"), que um gateway de WhatsApp envia. Com "sim", os avisos seguintes e a cobrança param; com "não", sai o
  e-mail daquela hora pela fila do ERP. O gateway só usa quatro procedures e fica em outro repositório:
  [gateway-whatsapp](https://github.com/llousss/gateway-whatsapp).
- Com documentos de pagadores diferentes no mesmo manifesto, sai um e-mail por pagador, só com os documentos dele,
  para os contatos cadastrados como "alerta de carga/descarga".
- A saída vem, nesta ordem, do documento, da view de entregas ou do GPS; numa falha de sinal, vale a última posição dentro
  do cliente. A origem fica gravada (`DOC`, `VIEW`, `GPS`, `SEM_SINAL`). O e-mail de saída só existe quando a visita
  somou 3 h contadas.
- O painel lê o controle, a fila de e-mails, as perguntas, o log do job e as posições. A tela **Hoje** se atualiza a cada
  60 s; **Paradas** mostra onde e por quanto tempo um veículo ficou parado em até 31 dias (cliente, base, endereço
  cadastrado ou fora) e exporta para Excel.

### A cobrança

1. **Captura.** A cada 10 minutos, o painel copia as saídas com 3 h ou mais contadas para um banco próprio (SQLite) e lê no
   ERP os documentos, o frete e o veículo de cada uma.
2. **Cálculo.** A espera é dividida em blocos de horas e de pernoite (22h às 06h). A carência de 3 h sai uma vez só; as
   horas usam a taxa do pagador, e o pernoite, um percentual do frete peso.
3. **Conferência.** A tela **Cobranças** mostra de onde veio cada valor. Sem a taxa do cliente ou um dado do documento, a
   cobrança fica com pendência e não pode ser validada.
4. **Validação.** Validar grava a planilha no layout do cliente e congela o arquivo. Corrigir exige desfazer a validação,
   e isso fica no histórico.
5. **Envio.** O e-mail sai por SMTP com a planilha validada em anexo.

O cálculo nasceu num sistema separado, a [calculadora-estadia](https://github.com/llousss/calculadora-estadia).

## Telas

Capturas do modo demonstração (`painel/demo.py`): placas, clientes, documentos, valores e locais são fictícios.

![Hoje](docs/telas/hoje.png)
*Hoje: quem está no cliente, quanto já contou, quais avisos saíram e quando começa a cobrar.*

![Cobranças de estadia](docs/telas/cobrancas.png)
*Cobranças: saídas com mais de 3 h agrupadas por pagador, com o que falta para validar.*

![Paradas do veículo](docs/telas/paradas.png)
*Paradas: o período dia a dia, onde o veículo ficou mais tempo e cada parada com o local identificado.*

![Tendências](docs/telas/tendencias.png)
*Tendências: visitas por dia, clientes que mais seguram os veículos e horário das chegadas.*

## Decisões técnicas

- **Regra dentro do banco** — posições, cercas, viagens e a fila de e-mails já estão no banco do ERP; rodar a regra
  num job do próprio SQL Server evita um serviço externo copiando esse volume a cada 5 minutos.
- **O painel não refaz a conta** — as consultas do painel fazem `CROSS APPLY` na função de contagem da procedure
  (`FN_MINUTOS_CONTADOS_V2`, ou `FN_MINUTOS_JANELA_V2` em bancos mais antigos), em vez de reimplementar a regra em Python;
  a tela mostra o que a rotina decidiu.
- **Só leitura garantida por teste** — toda consulta do painel é uma constante registrada em `painel/banco.py`, o
  método de leitura recusa qualquer SQL fora dessa lista e `tests/test_banco.py` falha se uma delas tiver comando de
  escrita. As leituras usam `WITH (NOLOCK)` para não segurar o job nem o envio de e-mails.
- **Versão nova ao lado da antiga** — a V2 tem procedure, tabela de controle, job e origem na fila próprios
  (`*_V2`, `ALERTA_RAIO_V2_*`), e o job começa 2 min 30 s depois do da V1 para as duas não lerem a view ao mesmo
  tempo. As duas rodaram em paralelo, com dados reais, durante a validação da V2; a V1 está em
  `sql/programas/aviso-chegada-v1/` para comparação.
- **Saída sem alarme falso** — falha de GPS e reentrada gravada com atraso pela cerca geravam saídas falsas; a rotina
  espera 10 minutos fora do cliente e a cerca fechada, e descarta a saída da view quando o rastreador mostra o veículo de
  volta.
- **Perguntar antes de cobrar** — o GPS diz que o veículo está no cliente, mas não se ele já está sendo atendido. A
  resposta do motorista decide o e-mail; sem resposta ou com falha no envio, a rotina não acusa espera ao cliente.
- **O sistema calcula, uma pessoa cobra** — a planilha sai pronta, mas só é enviada depois de validada. O que foi
  conferido é exatamente o arquivo que vai em anexo, mesmo que a taxa do cliente mude depois.
- **Paradas com o local explicado** — cada parada é comparada com as cercas (polígono ou círculo), depois com o
  cadastro de clientes e só então com a referência do rastreador; a tela diz de onde veio o nome.
- **Scripts conferidos sem banco** — quem aplica o SQL é outra equipe, então um erro só apareceria na entrega.
  `sql/ferramentas/validar.py` confere no CI se cada objeto do `programa.json` tem o `CREATE` correspondente, se os jobs
  estão completos e se não há segredo nos arquivos.
- **Painel tolerante a versões do banco** — colunas e tabelas acrescentadas em revisões posteriores do SQL são
  conferidas com `COL_LENGTH`/`OBJECT_ID`; sem elas, o painel usa as consultas anteriores e continua funcionando.

## Stack

- T-SQL (SQL Server): procedure, função com valor de tabela e job do SQL Server Agent
- Python 3.13, Flask, Waitress, pyodbc, openpyxl
- JavaScript sem framework; gráficos em SVG; Leaflet com OpenStreetMap na tela de posição do veículo
- pytest e GitHub Actions

## Como rodar

### SQL

Precisa de um SQL Server 2022 com as tabelas do ERP e do rastreador que a procedure lê (`VW_ENTREGAS`, `CONHECIMENTOS`,
`ORDENS_SERVICO`, `MANIFESTOS`, `MANIFESTO_DOCS`, `CLIENTES`, `CLIENTE_CONTATOS`, `MOTORISTAS`, `CERCA_PASSAGENS`,
`CERCA_VERTICES`, `POSICOES_RASTREADOR`, `FILA_EMAILS` e outras). Essas tabelas não fazem parte desta cópia, então os
scripts não rodam sem o ERP.

Ordem da primeira instalação, em `sql/programas/aviso-chegada-v2/sql/`: `01` → `04` → `05` → `02` → `03`. O `02` vem depois
do `04` e do `05` porque a procedure usa as tabelas deles. Nas atualizações, normalmente só o `02`. A V2 está na revisão de
novembro de 2026.

Para conferir o catálogo e os scripts, sem banco e sem instalar nada:

```bash
cd sql
python ferramentas/validar.py
```

### Painel em modo demonstração

Dados fictícios, sem banco e sem envio de e-mail; atende só em 127.0.0.1.

```bash
cd painel
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python demo.py                    # http://127.0.0.1:8000, usuário demo, senha demonstracao
```

### Painel com o banco

```bash
cd painel
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # Linux/macOS: cp .env.example .env
python app.py definir-senha ana   # cria o usuário e grava o SECRET_KEY no .env
python app.py                     # http://localhost:8000
```

Sem o banco do ERP, o login e as telas abrem, mas as leituras respondem com a mensagem de erro do banco. Nesse caso,
use `COBRANCA_CAPTURA_MIN=0` no `.env` para desligar a captura periódica das cobranças. O envio de e-mail da aba
Cobranças fica em modo validação (só para `COBRANCA_EMAIL_TESTE`) enquanto `COBRANCA_ENVIO_REAL` não for `sim`. Em
produção, os alertas e as cobranças vão aos clientes; esta cópia vem com a validação ligada no SQL e no painel.

## Testes

```bash
cd painel
pip install pytest
python -m pytest -q

cd ../sql
python -m unittest discover -s tests -v   # validador dos scripts, só biblioteca padrão
```

Rodam sem banco e sem rede (o ERP é substituído por objetos falsos). Cobrem: montagem das visitas e ligação de cada
e-mail da fila à visita certa; a lista "Precisa de atenção"; as consultas fixas e só de leitura do `banco.py`;
distância, polígono da cerca e passagens na tela de posição; local, total por dia e planilha das paradas; cálculo, planilha e envio em modo validação da
cobrança de estadia; login, bloqueio por tentativas, sessões e cadastro de usuários; o modo
demonstração; e cada regra do validador de scripts.

## Estrutura

```
sql/
  programas/aviso-chegada-v2/
    programa.json                    objetos do programa e o script de cada um
    sql/01_controle_...              tabela de controle
    sql/02_sp_aviso_chegada_v2.sql   funções de contagem + procedure
    sql/03_job_...                   job a cada 5 min
    sql/04_log_execucao_...          log de execução do job
    sql/05_pergunta_motorista_v2.sql tabela e procedures da pergunta por WhatsApp
  programas/aviso-chegada-v1/        controle, procedure e job da V1, para comparação
  ferramentas/validar.py             validação do catálogo e dos scripts (roda no CI)
  tests/                             testes do validador
painel/
  app.py                             rotas Flask, login, cache de 30 s
  banco.py                           única conexão com o ERP; consultas fixas, só SELECT
  auditoria.py                       monta as visitas do dia e o que precisa de atenção
  posicoes.py                        trajeto do veículo em volta da cerca do cliente
  paradas.py                         histórico de paradas do veículo e planilha
  demo.py                            modo demonstração com dados fictícios
  cobrancas.py, estadia/, envio.py   cobrança de estadia a partir das saídas cobradas
  static/, templates/                telas (JavaScript sem framework)
  tests/
docs/telas/                          capturas do modo demonstração
```

---

Código publicado para avaliação técnica. Sem licença de uso.
Portfólio: https://matheusggl.pages.dev
