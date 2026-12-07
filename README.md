# Aviso de chegada e saída

[![testes](https://github.com/llousss/aviso-chegada/actions/workflows/testes.yml/badge.svg)](https://github.com/llousss/aviso-chegada/actions/workflows/testes.yml)

Rotina T-SQL que avisa por e-mail a chegada, cada hora de espera e a saída do caminhão no cliente, a partir da
posição do rastreador, e um painel web só de leitura que mostra o que essa rotina decidiu.

> Cópia anonimizada de um sistema em produção numa transportadora: nomes, dados e endereços foram trocados; a
> lógica é a original.

## O problema

A operação não sabia, na hora, quando um caminhão chegava ao cliente, e ninguém registrava de forma automática
quanto tempo ele ficava parado esperando carga ou descarga. Esse tempo é a base da cobrança de estadia. Além disso,
a primeira versão da rotina rodava dentro do banco sem nenhuma tela: quando um e-mail não saía, ou saía na hora
errada, não havia como ver o que ela tinha decidido.

## Como funciona

```mermaid
flowchart LR
    R[Rastreador<br/>posições e cercas] --> V[View de entregas do ERP<br/>status da viagem]
    V --> J[Job SQL Agent a cada 5 min<br/>SP_AVISO_CHEGADA_V2]
    J --> C[(Controle por visita<br/>CONTROLE_AVISO_CHEGADA_V2)]
    J --> F[(Fila de e-mails do ERP<br/>FILA_EMAILS)]
    F --> E[E-mail ao cliente<br/>chegada, 1 h, 2 h, 3 h, saída]
    C --> P[Painel de auditoria<br/>Flask, só leitura]
```

- O gatilho é o job do SQL Server Agent, a cada 5 minutos. A procedure lê os veículos que a view de entregas mostra
  como "chegada no remetente" (coleta) ou "chegada na descarga" e liga cada chegada aos documentos do manifesto
  (CT-e e OST) e ao pagador do frete.
- Um registro por visita na tabela de controle guarda o estado de cada aviso (`P` pendente, `E` enviado, `N` saída
  sem e-mail, `X` substituído), o que impede o mesmo aviso de sair duas vezes.
- O tempo de espera é contado pela função `FN_MINUTOS_JANELA_V2`: só das 08h às 18h, de segunda a sábado. Ao atingir
  1 h, 2 h e 3 h contadas, a procedure insere o e-mail correspondente na fila do ERP, que é quem envia.
- Com documentos de pagadores diferentes no mesmo manifesto, sai um e-mail por pagador, só com os documentos dele,
  para os contatos cadastrados como "alerta de carga/descarga".
- A saída só é avisada quando o veículo está há pelo menos 10 minutos fora do raio, a cerca do cliente está fechada
  no rastreador e a visita somou 3 h contadas.
- O painel lê o controle, a fila de e-mails e as posições, atualiza a tela a cada 60 s e chama a mesma função de
  contagem da procedure para mostrar o tempo.

## Decisões técnicas

- **Regra dentro do banco** — posições, cercas, viagens e a fila de e-mails já estão no banco do ERP; rodar a regra
  num job do próprio SQL Server evita um serviço externo copiando esse volume a cada 5 minutos.
- **O painel não refaz a conta** — as consultas do painel fazem `CROSS APPLY` na função de contagem da procedure
  (`FN_MINUTOS_JANELA_V2`, ou `FN_MINUTOS_CONTADOS_V2` quando existe), em vez de reimplementar a regra em Python;
  a tela mostra o que a rotina decidiu.
- **Só leitura garantida por teste** — toda consulta do painel é uma constante registrada em `painel/banco.py`, o
  método de leitura recusa qualquer SQL fora dessa lista e `tests/test_banco.py` falha se uma delas tiver comando de
  escrita. As leituras usam `WITH (NOLOCK)` para não segurar o job nem o envio de e-mails.
- **Versão nova ao lado da antiga** — a V2 tem procedure, tabela de controle, job e origem na fila próprios
  (`*_V2`, `ALERTA_RAIO_V2_*`), e o job começa 2 min 30 s depois do da V1 para as duas não lerem a view ao mesmo
  tempo. As duas rodam em paralelo com dados reais; a V1 está em `sql/v1/` para comparação.
- **Saída sem alarme falso** — falha de GPS e reentrada gravada com atraso pela cerca geravam saídas falsas; a
  saída exige 10 minutos fora do raio, cerca fechada e o veículo continuar fora na execução seguinte.
- **Painel tolerante a versões do banco** — colunas e tabelas acrescentadas em revisões posteriores do SQL são
  conferidas com `COL_LENGTH`/`OBJECT_ID`; sem elas, o painel usa as consultas anteriores e continua funcionando.

## Stack

- T-SQL (SQL Server): procedure, função com valor de tabela e job do SQL Server Agent
- Python 3.13, Flask, Waitress, pyodbc, openpyxl
- JavaScript sem framework; gráficos em SVG; Leaflet com OpenStreetMap na tela de posição do veículo
- pytest e GitHub Actions

## Como rodar

### SQL

Precisa de um SQL Server com as tabelas do ERP e do rastreador que a procedure lê (`VW_ENTREGAS`, `CONHECIMENTOS`,
`ORDENS_SERVICO`, `MANIFESTO_DOCS`, `CLIENTES`, `CLIENTE_CONTATOS`, `CERCA_PASSAGENS`, `FILA_EMAILS` e outras).
Essas tabelas não fazem parte desta cópia, então os scripts não rodam sem o ERP. Ordem da primeira instalação:
`sql/01` → `sql/02` → `sql/03`. Nas atualizações, normalmente só o `02`.

Esta pasta traz a V2 na revisão de outubro de 2026. Revisões posteriores (pergunta ao motorista por WhatsApp, log de
execução do job, origem da saída, contagem a partir da data programada) não estão incluídas; o painel já lê esses
objetos quando existem.

### Painel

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
Cobranças fica em modo validação (só para `COBRANCA_EMAIL_TESTE`) enquanto `COBRANCA_ENVIO_REAL` não for `sim`.

## Testes

```bash
cd painel
pip install pytest
python -m pytest -q
```

Rodam sem banco e sem rede (o ERP é substituído por objetos falsos). Cobrem: montagem das visitas e ligação de cada
e-mail da fila à visita certa; a lista "Precisa de atenção"; as consultas fixas e só de leitura do `banco.py`;
distância, polígono da cerca e passagens na tela de posição; cálculo, planilha e envio em modo validação da
cobrança de estadia; login, bloqueio por tentativas, sessões e cadastro de usuários.

## Estrutura

```
sql/
  01_controle_aviso_chegada_v2.sql   tabela de controle da V2
  02_sp_aviso_chegada_v2.sql         função de contagem + procedure da V2
  03_job_aviso_chegada_v2.sql        job a cada 5 min
  v1/                                procedure, controle e job da V1 (produção), para comparação
painel/
  app.py                             rotas Flask, login, cache de 30 s
  banco.py                           única conexão com o ERP; consultas fixas, só SELECT
  auditoria.py                       monta as visitas do dia e o que precisa de atenção
  posicoes.py                        trajeto do veículo em volta da cerca do cliente
  cobrancas.py, estadia/, envio.py   cobrança de estadia a partir das saídas cobradas
  static/, templates/                telas (JavaScript sem framework)
  tests/
```

---

Código publicado para avaliação técnica. Sem licença de uso.
Portfólio: https://matheusggl.pages.dev
