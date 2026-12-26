'use strict';
// Botões "?" da tela: passar o mouse mostra a explicação; clicar (ou tocar, no celular) fixa até clicar fora ou
// apertar Esc. Os textos ficam todos aqui. Uso: <button class="ajuda" data-ajuda="chave"> no HTML, ou
// Ajuda.botao('chave') no JS (painel lateral).
(function () {
  const AJUDA = {
    job: {
      titulo: 'Situação do job',
      texto: ['O job JOB_AVISO_CHEGADA_V2 roda a SP dos alertas a cada 5 minutos. Cada execução grava '
        + 'uma linha no log: início, fim, quantos e-mails gerou e os erros.'],
      itens: [
        ['Verde', 'a última execução foi há menos de 12 min e não houve erro nas últimas 24 h.'],
        ['Vermelho', 'o job parou, uma execução deu erro (um bloco de e-mails falhou e foi desfeito, então aqueles '
          + 'alertas não saíram) ou uma execução começou e não terminou.'],
        ['Cinza', 'o log de execução ainda não foi instalado no banco (chamado P22).'],
      ],
      rodape: 'Passe o mouse sobre o selo para ver os números das últimas 24 h.',
    },
    abertas: {
      titulo: 'No cliente agora',
      texto: ['Visitas ainda sem saída confirmada, de qualquer um dos últimos 7 dias. Inclui o veículo que continua '
        + 'no cliente (cerca aberta) e a saída que ainda está sendo confirmada (ela só vale depois de 10 min com o '
        + 'veículo fora do cliente, para não avisar uma saída falsa por falha de GPS).',
        '"Perto de 3 h" = 2h30 ou mais contadas: a cobrança começa em menos de 30 min. "Acima de 3 h" = já está '
        + 'contando tempo cobrado e só falta a saída.',
        'A lista vem na ordem de quem cobra primeiro: as que já passaram de 3 h e, depois, as que chegam lá antes.'],
    },
    encerradas: {
      titulo: 'Encerradas',
      texto: ['Visitas do dia com a saída confirmada (cobradas ou antes de 3 h), os registros substituídos (separação '
        + 'por pagador ou registro duplicado da mesma visita) e as chegadas em que o veículo não esteve no cliente. '
        + 'A mais recente fica no topo.',
        'A barra colorida resume como terminaram. "Ver lista" mostra uma linha por visita, mais compacta.'],
    },
    indicadores: {
      titulo: 'Indicadores do topo',
      texto: ['Os quatro números respondem o que importa no dia. Clicar num deles filtra a lista e a linha do dia.'],
      itens: [
        ['No cliente agora', 'visitas sem saída confirmada, de qualquer um dos últimos 7 dias, e quantas já passaram de 3 h.'],
        ['Começam a cobrar em até 1 h', 'visitas abertas que completam 3 h contadas na próxima hora, se o veículo continuar '
          + 'no cliente. A hora é uma projeção ("cobra às 15:22"), que pula a pausa de domingo 00h a segunda 08h.'],
        ['Acima de 3 h agora', 'soma do tempo acima de 3 h das visitas abertas: é o que vai virar cobrança quando saírem.'],
        ['Visitas hoje', 'veículos que chegaram a um cliente no dia, para coleta ou descarga (um manifesto com pagadores '
          + 'diferentes conta uma vez), os e-mails que a SP colocou na fila do ERP e as saídas cobradas.'],
      ],
      rodape: 'Num dia anterior, os dois do meio viram "Saídas cobradas" e "Saíram antes de 3 h".',
    },
    linhaDia: {
      titulo: 'O dia por horário',
      texto: ['Uma barra por visita, da chegada à saída (ou até agora), no relógio do dia. Serve para revisar o dia: '
        + 'horários de pico, veículos parados ao mesmo tempo no mesmo cliente e pernoites. Para saber quem está perto '
        + 'de cobrar, use a lista "No cliente agora", que tem todas as barras alinhadas no zero e a linha de 3 h.',
        'Clique numa barra para abrir a visita.'],
      itens: [
        ['Cinza', 'no cliente, mas o tempo ainda não conta (chegada entre 05h e 08h conta a partir das 08h; chegada num '
          + 'dia anterior ao da entrega/coleta programada conta das 08h do dia programado).'],
        ['Azul', 'contando, até 3 h.'],
        ['Roxo', 'acima de 3 h: o trecho que vira cobrança.'],
        ['Tracejado âmbar com bolinha', 'projeção: a hora em que a visita completa 3 h se o veículo continuar lá.'],
        ['Verde / verde claro', 'encerrada sem cobrança: saiu antes de 3 h / o motorista respondeu que já foi chamado.'],
        ['Âmbar cheio', 'saiu com 2h30 ou mais: perto de cobrar.'],
        ['◂ antes do nome', 'a visita começou antes do início do gráfico (pernoite).'],
        ['Linha vermelha', 'agora.'],
      ],
      rodape: 'Os trechos são desenhados a partir do tempo contado da V2; a regra continua sendo a da SP.',
    },
    atencao: {
      titulo: 'Precisa agir',
      texto: ['O que pede uma ação agora: alerta perdido, atrasado ou errado, motorista que ainda não respondeu a pergunta '
        + 'da hora e cobranças travadas por falta de cadastro. Cada item tem o botão para resolver. O mesmo aviso aparece '
        + 'na linha da visita, com o ícone de alerta.'],
      itens: [
        ['Job parado ou com erro', 'alertas deixaram de ser gerados ou um bloco falhou.'],
        ['E-mail parado na fila', 'o e-mail entrou na fila há mais de 10 min e o robô do ERP ainda não '
          + 'enviou.'],
        ['E-mail com erro no envio', 'o robô marcou o e-mail com status X.'],
        ['Em aberto há mais de 12 h', 'pode ser pernoite no cliente, cerca que não fechou a saída, coleta sem '
          + 'manifesto ou saída não encontrada. O motivo aparece no aviso.'],
        ['Descarga sem NF', 'o e-mail de chegada saiu sem número de nota fiscal.'],
        ['Pagador sem contato tipo 8', 'num manifesto com pagadores diferentes, esse pagador não tem contato '
          + '"ALERTA CARGA/DESCARGA" no cadastro de contatos do cliente. Depois da liberação, ele não receberia o e-mail: precisa cadastrar.'],
        ['Motorista sem resposta', 'a pergunta daquela hora foi enviada e o prazo ainda corre: sem resposta, segue a regra da P31.'],
        ['Cobranças travadas', 'saídas cobradas que não podem ser validadas (cliente sem taxa ou outra pendência). Abre a tela de Cobranças.'],
      ],
    },
    situacao: {
      titulo: 'Situação da visita',
      texto: ['Cada linha tem a faixa colorida à esquerda e, à direita, a situação em texto. No painel da visita, o ícone '
        + 'abaixo identifica a situação.'],
      itens: [
        ['Alfinete azul · No cliente', 'o rastreador registrou a entrada do veículo na cerca do cliente e ainda não '
          + 'registrou a saída. Para o sistema, ele continua lá dentro.'],
        ['Ampulheta cinza, faixa tracejada · Aguardando saída', 'ainda sem saída confirmada, mas a cerca não mostra o '
          + 'veículo no cliente. Pode estar nos 10 min de confirmação da saída, ou a saída ainda não foi encontrada.'],
        ['Moeda roxa · Saiu, cobrada', 'saída confirmada com 3 h ou mais contadas: o e-mail de saída foi para a fila, '
          + 'com o tempo cobrado.'],
        ['Check verde · Saiu antes de 3 h', 'saída confirmada com menos de 3 h contadas: fica registrada, sem e-mail e '
          + 'sem cobrança.'],
        ['Bifurcação cinza · Substituída', 'a coleta começou com um e-mail só (lista do grupo de operação) e depois, com os CT-es '
          + 'emitidos, passou a ter pagadores diferentes. O registro antigo parou de gerar alertas e cada pagador '
          + 'seguiu no seu. Também é o registro duplicado da mesma visita (manifesto trocado depois da chegada): a saída '
          + 'já foi tratada no outro registro e este fecha sem e-mail.'],
        ['Círculo cinza com "i" · Não esteve no cliente', 'a chegada foi registrada (ex.: placa errada no manifesto), '
          + 'mas o rastreador não tem nenhuma posição no cliente nem entrada na cerca desde então. Fecha sem e-mail de '
          + 'saída e sem cobrança.'],
        ['Balão verde · Motorista chamado', 'a cada hora contada (1 h, 2 h e 3 h) o sistema pergunta ao motorista pelo '
          + 'WhatsApp se ele já foi chamado para a carga/descarga, e ele respondeu SIM (ou o Operacional registrou pelo '
          + 'painel) antes do fim do prazo da pergunta das 3 h. A visita para: não saem os e-mails seguintes ao cliente nem o '
          + 'de saída, e o tempo não é cobrado. A equipe interna recebe um aviso e a saída continua registrada.'],
      ],
    },
    cerca: {
      titulo: 'Cerca aberta',
      texto: ['A cerca é a área do cliente desenhada no rastreador (um polígono); alguns clientes têm mais de uma. "Aberta" quer dizer que o veículo entrou nela e ainda '
        + 'não tem saída registrada: pelo rastreador, ele continua no cliente.',
        'Enquanto a cerca estiver aberta, a SP não manda o e-mail de saída, mesmo que o painel GR já tenha '
        + 'calculado uma saída pelo raio do cadastro. Isso evita avisar uma saída com o veículo parado dentro do '
        + 'cliente.',
        'Cerca aberta por muitas horas é pernoite no cliente ou uma cerca que não fechou a saída. No segundo caso, '
        + 'o registro preso segura o e-mail de saída até fechar.'],
    },
    cliente: {
      titulo: 'Cliente e documentos',
      texto: ['Cliente onde o veículo está: o destinatário na descarga, o remetente na coleta. Embaixo, as etiquetas, '
        + 'os documentos e, se houver, o problema da visita (o mesmo do "Precisa de atenção"). Com o relógio, a '
        + 'contagem adiada por ter chegado antes do dia da entrega/coleta programada.'],
      itens: [
        ['Etiqueta "Pagador"', 'só aparece quando o manifesto tem pagadores diferentes. Aí cada pagador vira uma '
          + 'linha e recebe só os documentos dele. Com um pagador só, o e-mail vai para a lista do grupo de operação da '
          + 'programação.'],
        ['Etiqueta "Sem manifesto"', 'coleta que chegou antes de o manifesto ser emitido. Ela entra com uma chave '
          + 'provisória e, quando o manifesto sai com o veículo ainda no cliente, a visita passa para ele.'],
        ['CT-e / OST', 'documentos do manifesto que são deste cliente.'],
        ['NF e OT', 'notas fiscais e ordens de transporte desses documentos. A NF só vai no e-mail de descarga.'],
      ],
    },
    tempo: {
      titulo: 'Tempo no cliente',
      texto: ['Em destaque, o tempo contado. Ao lado: na visita aberta, a hora em que completa 3 h ("cobra às", se o '
        + 'veículo continuar no cliente) ou há quanto tempo está lá; na encerrada, chegada → saída. Passe o mouse para '
        + 'ver o início da contagem.',
        'A chegada vem da cerca no rastreador ou, sem cerca, do raio do cadastro. A saída vem das datas do CT-e/OST '
        + 'ou, se estiverem vazias, da saída calculada no painel GR. Horários do servidor do banco.'],
      itens: [
        ['Contadas', 'tempo desde a chegada; se o veículo chegou entre 05h e 08h, conta a partir das 08h (no '
          + 'domingo ou na segunda antes das 08h, a partir de segunda 08h). Se chegou num dia anterior ao da entrega '
          + '(descarga) ou da coleta (carga) programada no ERP, a qualquer hora, conta só a partir das 08h do dia '
          + 'programado (P33); sem programação, ou programada para o mesmo dia, vale a regra anterior. Depois disso conta corrido, inclusive à '
          + 'noite, menos de domingo 00h a segunda 08h. É esse tempo que dispara os alertas de 1 h, 2 h, 3 h e a cobrança. Fica âmbar a '
          + 'partir de 2h30 e roxo a partir de 3 h.'],
        ['Total', 'tempo corrido desde a chegada. Em visita aberta, conta até agora.'],
        ['Cobradas', 'tempo contado − 3 h, só nas saídas com e-mail.'],
        ['Relógio "chegou antes da entrega/coleta programada"', 'a contagem foi adiada para as 08h do dia programado. '
          + 'A data programada aparece em "Carga e documentos", no painel da visita.'],
      ],
      rodape: 'Exemplos: chegou às 07h30 e saiu às 08h40 do dia seguinte: 25h10 no total e 24h40 contadas (a contagem '
        + 'começou às 08h do dia da chegada). Chegou às 19h38 para dormir no cliente, com a entrega programada para as '
        + '09h do dia seguinte: a contagem começa às 08h do dia da entrega.',
    },
    alertas: {
      titulo: 'Barra e e-mails',
      texto: ['Na lista, a barra tem a mesma escala (0 a 8 h) em todas as linhas e a linha de 3 h atravessa a lista: '
        + 'quem passou dela está cobrando, e o trecho lilás é o excedente (o tempo cobrado). Embaixo, uma bolinha por e-mail (chegada, 1 h, 2 h, 3 h e saída) em cinco formas: enviado, '
        + 'esperando (na fila ou aguardando o motorista), erro, ainda não e não se aplica. Passe o mouse para o detalhe.',
        'No painel da visita, a barra mostra cada estado em separado. Cada bolinha é um e-mail: chegada (só para a equipe '
        + 'interna), 1 h, 2 h, 3 h e saída (só com o tempo cobrado). Passe o mouse numa bolinha para ver a hora em que '
        + 'ele entrou na fila e a pergunta ao motorista daquela hora.',
        'Pergunta ao motorista: a cada hora contada ele recebe no WhatsApp "já foi chamado para a carga/descarga?". O e-mail '
        + 'daquela hora espera a resposta: 15 min (P27; antes, 30 min nas de 1 h e 2 h). NÃO: o e-mail sai. Sem resposta: na validação o e-mail sai; com os motoristas respondendo (P31), não sai. '
        + 'SIM: a visita para, sem e-mail ao cliente e sem cobrança. Depois do prazo da pergunta das 3 h, nenhuma resposta '
        + 'vale e a cobrança segue. O gateway do WhatsApp manda um lembrete (na de 2 h aos 10 min; na de 3 h 5 min antes do fim).',
        'Embaixo da barra: quanto falta para 3 h, "cobra em …" (âmbar, a menos de 30 min), quanto passou de 3 h, '
        + 'quanto foi cobrado ou "sem cobrança".'],
      itens: [
        ['Cheia verde', 'e-mail enviado.'],
        ['Âmbar com relógio', 'o e-mail está na fila, mas o robô do ERP ainda não enviou.'],
        ['Vermelha com "!"', 'erro no envio (status X na fila).'],
        ['Vazada', 'ainda não, porque não atingiu o tempo.'],
        ['Pontilhada', 'não atingido: o veículo saiu antes.'],
        ['Tracejada (saída)', 'saída com menos de 3 h contadas, sem e-mail.'],
        ['Cinza', 'substituído pela separação por pagador ou por outro registro da mesma visita.'],
        ['Âmbar tracejada (1 h, 2 h ou 3 h)', 'o motorista recebeu a pergunta daquela hora e o e-mail espera a resposta.'],
        ['Verde clara', 'o motorista respondeu que já foi chamado: sem e-mail daquela hora ao cliente e sem cobrança.'],
        ['Tracejada (1 h, 2 h ou 3 h)', 'NÃO ou sem resposta, mas o veículo já tinha saído: sem e-mail.'],
        ['Cinza (1 h ou 2 h)', 'hora pulada: a visita só foi vista já na hora seguinte, e vale a pergunta dela.'],
        ['Tracejada cinza (P31)', 'o motorista não respondeu no prazo: sem e-mail daquela hora ao cliente. Vale quando as '
          + 'perguntas vão ao celular do próprio motorista; na validação, sem resposta conta como NÃO.'],
        ['Âmbar cheia (P31)', 'a pergunta não chegou ao motorista (sem celular no cadastro ou falha no WhatsApp): o cliente '
          + 'não recebe a hora e a equipe interna recebe um aviso.'],
        ['Bolinha no canto', 'a pergunta daquela hora: verde = SIM, cinza escuro = NÃO, cinza = sem resposta, âmbar = '
          + 'aguardando, vazada = não enviada.'],
      ],
    },
    linhaTempo: {
      titulo: 'Linha do tempo',
      texto: ['Tudo o que aconteceu na visita, em ordem: a chegada, o início da contagem (quando a chegada é entre '
        + '05h e 08h, no domingo ou na segunda antes das 08h, ou num dia anterior ao da entrega/coleta programada), a pergunta ao motorista de cada hora (envio, prazo e '
        + 'resposta), cada alerta com a hora em que entrou na fila e se o robô já enviou, e a saída.'],
      itens: [
        ['Pergunta de N h ao motorista', 'quando saiu no WhatsApp e a resposta: pelo botão, por mensagem de texto ou '
          + 'registrada pelo Operacional no painel. "Sem resposta" conta como NÃO.'],
        ['Aviso interno: motorista chamado', 'e-mail só para a equipe interna quando o motorista responde SIM.'],
        ['Aguardando: a cerca do cliente continua aberta', 'a SP está segurando o e-mail de saída até a cerca '
          + 'registrar a saída do veículo.'],
        ['E-mail não encontrado na fila', 'o alerta foi enviado, mas a fila do ERP já foi limpa (ela guarda uns '
          + '15 dias).'],
        ['Ver e-mail', 'abre o e-mail exatamente como entrou na fila.'],
      ],
    },
    tempos: {
      titulo: 'Total, contado e cobrado',
      itens: [
        ['Total', 'da chegada até a saída (ou até agora), corrido.'],
        ['Contado', 'desde a chegada; quem chega entre 05h e 08h conta a partir das 08h; quem chega num dia anterior '
          + 'ao da entrega/coleta programada conta das 08h do dia programado; de domingo 00h a '
          + 'segunda 08h não conta. É o que vale para os alertas e para a cobrança.'],
        ['Cobrado', 'contado − 3 h, só quando o e-mail de saída foi enviado.'],
      ],
    },
    documentos: {
      titulo: 'Carga e documentos',
      itens: [
        ['Pagador', '"Um pagador só" = o e-mail vai para a lista do grupo de operação da programação, sem separar.'],
        ['Manifesto', '"Sem manifesto" = coleta registrada antes da emissão do manifesto (chave provisória).'],
        ['Entrega / coleta programada', 'a mais cedo dos documentos da visita (programação de carga no ERP: entrega '
          + 'na descarga, coleta na carga), gravada pela V2 enquanto o veículo está no cliente. Chegou num dia anterior '
          + 'a ela: a contagem começa às 08h do dia programado.'],
        ['Controle', 'número do registro na tabela de controle da V2 (CONTROLE_AVISO_CHEGADA_V2), útil para '
          + 'consultar no banco. Ela guarda 7 dias.'],
      ],
    },
    destinatarios: {
      titulo: 'Destinatários',
      texto: ['Para quem os e-mails de 1 h, 2 h, 3 h e saída desta visita vão. A chegada e o aviso de motorista chamado '
        + 'vão só para a equipe interna.',
        'Durante a validação: a equipe interna mais endereços fictícios terminados em @m.m, que só identificam o '
        + 'grupo, como grupo-a@m.m (lista do grupo de operação) ou pagador30001@m.m (e-mail separado do pagador 30001). Depois da '
        + 'liberação, entram os contatos reais.'],
    },
    anotacao: {
      titulo: 'Anotação no e-mail',
      texto: ['Texto que a SP acrescenta ao final do e-mail. Na validação, mostra os contatos tipo 8 do pagador que '
        + 'receberiam o e-mail separado. Se o pagador não tiver contato tipo 8, mostra o aviso para cadastrar.'],
    },
    previa: {
      titulo: 'Prévia do e-mail',
      texto: ['O e-mail exatamente como entrou na fila de envio. Ele abre isolado: nada nele é executado e os links '
        + 'não funcionam.'],
    },
    trajeto: {
      titulo: 'Trajeto no cliente',
      texto: ['As posições que o rastreador gravou (uma a cada 1 a 2 min), mostradas como a distância do veículo até o '
        + 'centro da cerca do cliente ao longo do tempo. A faixa verde é a área da cerca: ponto dentro dela = veículo '
        + 'dentro do cliente pelo GPS.',
        'Passe o mouse ou toque no gráfico para ver a posição de cada minuto: distância, se estava parado, ignição, '
        + 'a referência do rastreador e o link para o mapa. "Ir para" leva a um horário exato.'],
      itens: [
        ['Ponto verde / cinza', 'dentro / fora da cerca, pelo GPS. Ponto vazado = ignição desligada.'],
        ['Barra laranja no rodapé', 'entrada e saída registradas pela cerca (as oficiais, que a SP usa). Quando GPS e cerca '
          + 'discordam, é aqui que aparece.'],
        ['Linhas azuis', 'chegada e saída da visita. Tracinhos verdes embaixo = e-mails enviados.'],
        ['Faixa cinza no fundo', 'mais de 10 min sem posição do rastreador (sem sinal).'],
        ['Visita / ± 2 h', 'da chegada até a saída (ou até agora), com uma folga de 10 a 30 min; ou 2 h antes e depois, para ver como o veículo '
          + 'chegou e para onde foi. Cada consulta mostra no máximo 24 h.'],
      ],
      rodape: 'A distância é calculada pelo GPS, só para conferência. Quem decide chegada e saída é o registro da cerca.',
    },
    planta: {
      titulo: 'Mapa e planta',
      texto: ['O mapa de ruas (OpenStreetMap) com a cerca do cliente, o trajeto do período colorido pelo que o veículo '
        + 'estava fazendo e as paradas. Clique num ponto para escolher a posição; o cartão ao lado mostra os detalhes.',
        'Sem internet, ou se o mapa não carregar, a tela mostra sozinha a planta: o mesmo desenho, sem as ruas, em metros. '
        + 'Ela também fica sempre disponível no botão "Planta".'],
      itens: [
        ['Área verde', 'a cerca do rastreador (polígono, o mesmo que a SP usa para a saída pelo GPS). Sem polígono, é um círculo; '
          + 'cliente sem cerca mostra o raio do cadastro, tracejado.'],
        ['Linha azul / cinza / verde', 'andando / parado fora do cliente / dentro do cliente. Pontilhado = sem sinal.'],
        ['Círculo laranja', 'parada de 5 min ou mais (verde quando dentro do cliente). Ponto azul grande = posição selecionada.'],
        ['Perto do cliente / Trajeto todo', 'aproxima na cerca ou mostra todas as posições do período.'],
      ],
      rodape: 'Para o mapa, só a região visualizada é pedida ao servidor do OpenStreetMap; placa e horário não saem do app. '
        + 'A roda do mouse aproxima depois de clicar no mapa.',
    },
    tendencias: {
      titulo: 'Tendências',
      texto: ['Os últimos 7 dias e hoje, que é o que o controle da V2 guarda. Cada visita conta uma vez, no dia da '
        + 'chegada; registros substituídos (separação por pagador ou duplicado) e "não esteve no cliente" ficam de fora.',
        'As cobranças por mês vêm do histórico local da tela de Cobranças, que não tem esse limite de 7 dias.'],
      itens: [
        ['Passaram de 3 h', 'visitas com 3 h ou mais contadas, sem contar as que o motorista respondeu que já foi chamado.'],
        ['Clientes que mais seguram', 'soma das horas contadas por cliente no período. A barra mostra o tamanho em relação '
          + 'ao primeiro da lista.'],
        ['Chegadas por hora', 'quantos veículos chegaram em cada hora de cada dia: mostra quando a operação se acumula.'],
      ],
    },
    fontes: {
      titulo: 'Chegada e saída por fonte',
      texto: ['As três fontes lado a lado, com a diferença de cada uma em relação ao GPS. Diferença acima de 15 min fica '
        + 'destacada em amarelo.'],
      itens: [
        ['GPS', 'calculado aqui, a partir das posições do rastreador: primeira posição dentro do cliente e primeira fora depois. '
          + 'Só conferência.'],
        ['Cerca', 'entrada e saída registradas pelo rastreador na cerca do cliente (CERCA_PASSAGENS). Cliente sem cerca não tem esse registro.'],
        ['V2', 'o que a SP registrou: chegada, saída (e por onde ela foi decidida), situação, e-mails e o link para a cobrança, se houver. '
          + 'A V2 guarda só os últimos 7 dias.'],
      ],
      rodape: 'O app mostra o que a SP decidiu; o GPS serve para conferir. A regra de cobrança não é recalculada aqui.',
    },
    linhaTempo: {
      titulo: 'Linha do tempo',
      texto: ['O período inteiro numa faixa: o que o veículo estava fazendo em cada momento e, embaixo, o registro da cerca '
        + 'e a visita da V2. Clique (ou arraste) para escolher a posição; com a faixa em foco, use ← → (PgUp/PgDn pula 10). '
        + 'O mesmo cursor aparece na planta, no gráfico e nas paradas.'],
      itens: [
        ['Azul / cinza / verde', 'andando / parado fora do cliente / dentro do cliente, pelo GPS.'],
        ['Hachurado', 'mais de 10 min sem posição do rastreador (sem sinal).'],
        ['Laranja / roxo', 'entrada e saída da cerca do rastreador / visita da V2 (mais forte = a que está sendo comparada). Tracinhos = e-mails.'],
        ['Tracejado azul', 'o horário que você pediu.'],
        ['Visita / ± 2 h / ± 6 h', 'no modo visita (vindo da tela Hoje ou do recibo), da chegada −30 min à saída +30 min, ou com mais folga. '
          + 'O período nunca passa de agora e cada consulta mostra no máximo 24 h.'],
      ],
    },
    paradas: {
      titulo: 'Paradas do período',
      texto: ['Cada vez que o veículo ficou com velocidade 0 por 5 min ou mais: fila na rua, pátio ao lado, posto ou o próprio '
        + 'cliente. Clique numa linha para levar o cursor até ela.',
        'Se o sinal cair no meio de uma parada e o veículo voltar parado no mesmo lugar (menos de 150 m), a parada continua '
        + 'a mesma e o tempo sem sinal aparece ao lado.'],
    },
    posicaoVeiculo: {
      titulo: 'Posição do veículo',
      texto: ['Responde se o veículo esteve no cliente, de que horas a que horas e quanto tempo ficou, pelo GPS do '
        + 'rastreador. Digite a placa, a data e hora e escolha o cliente (os que a placa visitou no dia aparecem na lista).',
        'A frase grande resume o período; os quadros mostram a chegada, a saída (ou "ainda lá"), a permanência e o sinal. '
        + 'Quando não há posição exatamente no horário pedido, a tela avisa qual é a mais próxima e quanto antes ou depois ela está.',
        'O GPS é conferência: quem decide chegada, saída e cobrança é a V2 (SP), com o registro da cerca.',
        'O rastreador guarda cerca de 2 meses de posições. Toda consulta fica registrada (quem consultou qual placa e '
        + 'período), porque a posição do veículo é um dado pessoal do motorista.'],
      itens: [
        ['Cliente', 'os que a placa visitou no dia aparecem primeiro; para outro, digite parte do nome (ou o código) e escolha na lista. Vazio = sem cliente (a tela mostra a velocidade).'],
        ['Agora / −1 h / +1 h', 'atalhos do horário; com uma consulta na tela, já mostram o novo horário.'],
        ['Cliente sem cerca no rastreador', 'a distância é medida até o endereço do cadastro do cliente, com o raio do cadastro (o mesmo que a SP usa nesse caso).'],
        ['Copiar link / Copiar resumo', 'o link abre esta mesma consulta; o resumo é um texto pronto para colar. Nada é enviado para fora.'],
        ['2 h / 6 h / 12 h / 24 h', 'tamanho do período em volta do horário pedido. O período nunca passa de agora.'],
        ['Vindo da tela Hoje ou do recibo', 'a tela abre no modo visita: da chegada −30 min à saída +30 min (ou até agora), e a frase fala da visita inteira.'],
      ],
    },
    paradasVeiculo: {
      titulo: 'Paradas do veículo',
      texto: ['Histórico de onde o veículo ficou parado e por quanto tempo, pelo GPS do rastreador: até 31 dias de cada vez, '
        + 'dos últimos 90. Parada = velocidade 0 por 5 min ou mais (a mesma regra da tela Posição).',
        'Cada parada recebe um local. O que a tela usa, nesta ordem:'],
      itens: [
        ['Cliente', 'o veículo estava dentro da cerca de um cliente (o polígono do rastreador), ou a V2 tem uma visita dele '
          + 'nesse horário. A etiqueta azul mostra a visita: operação, cliente e documento (a V2 guarda 7 dias).'],
        ['Base', 'cerca ou endereço da própria transportadora.'],
        ['Endereço cadastrado', 'fora de cerca, mas dentro do raio do endereço de alguém no cadastro de clientes. Pode ser '
          + 'cliente sem cerca, fornecedor, posto ou a casa de um agregado: por isso fica em "Fora de cliente".'],
        ['Fora', 'nenhum dos anteriores. O nome vem da referência do rastreador (o ponto conhecido mais perto, ou a rua e a '
          + 'cidade) e, quando há, o cliente cadastrado mais perto (até 1,5 km) aparece como pista.'],
        ['Motor ligado', 'nenhuma posição da parada estava com a ignição desligada.'],
        ['Ver no mapa', 'abre a tela Posição com o trajeto desse horário.'],
        ['Exportar Excel', 'planilha .xlsx com as paradas que estão na tela (respeita a parada mínima, a categoria, o local e a busca), em 3 abas: Paradas (uma linha por parada, com link para o mapa), Por local e Por dia. Durações em horas (somam no Excel).'],
      ],
      rodape: 'Toda consulta fica registrada (quem consultou qual placa e período): a posição do veículo é dado pessoal do motorista.',
    },
    paradasDias: {
      titulo: 'Dia a dia',
      texto: ['Cada linha é um dia, da meia-noite à meia-noite. Cada bloco é uma parada (do tamanho mínimo escolhido), com '
        + 'a cor do local. Listrado = o rastreador ficou mais de 10 min sem mandar posição.',
        'À direita, o tempo parado no dia. Passe o mouse para ver também quanto tempo rodou e ficou sem sinal; clique num '
        + 'bloco para ir até a parada na lista.'],
    },
    paradasLocal: {
      titulo: 'Onde ficou mais tempo',
      texto: ['Soma das paradas por local (cerca, cliente, base ou referência do rastreador), da maior para a menor. Clique '
        + 'num local para ver só as paradas dele; clique de novo para voltar a todas.'],
    },
  };

  let pop = null;
  let alvo = null;      // botão cuja ajuda está aberta
  let fixada = false;   // aberta por clique (fica até clicar fora); por hover, fecha ao sair

  function criarPop() {
    pop = document.createElement('div');
    pop.id = 'ajuda-pop';
    pop.className = 'ajuda-pop';
    pop.setAttribute('role', 'tooltip');
    pop.hidden = true;
    pop.addEventListener('mouseenter', () => { if (alvo) clearTimeout(alvo._fechar); });
    pop.addEventListener('mouseleave', () => { if (!fixada) fechar(); });
    document.body.append(pop);
  }

  function conteudo(c) {
    const frag = document.createDocumentFragment();
    const h = document.createElement('strong');
    h.className = 'ajuda-titulo';
    h.textContent = c.titulo;
    frag.append(h);
    for (const t of c.texto || []) {
      const p = document.createElement('p');
      p.textContent = t;
      frag.append(p);
    }
    if (c.itens) {
      const dl = document.createElement('dl');
      for (const [termo, def] of c.itens) {
        const dt = document.createElement('dt');
        dt.textContent = termo;
        const dd = document.createElement('dd');
        dd.textContent = def;
        dl.append(dt, dd);
      }
      frag.append(dl);
    }
    if (c.rodape) {
      const p = document.createElement('p');
      p.className = 'ajuda-rodape';
      p.textContent = c.rodape;
      frag.append(p);
    }
    return frag;
  }

  function posicionar(botao) {
    const b = botao.getBoundingClientRect();
    const margem = 8;
    // mede na origem: na posição anterior, perto da borda, o balão encolheria
    pop.style.left = '0px';
    pop.style.top = '0px';
    pop.style.maxWidth = `${Math.min(360, window.innerWidth - 2 * margem)}px`;
    const p = pop.getBoundingClientRect();
    let left = b.left + b.width / 2 - p.width / 2;
    left = Math.max(margem, Math.min(left, window.innerWidth - p.width - margem));
    let top = b.bottom + 6;
    if (top + p.height > window.innerHeight - margem) {
      // embaixo não cabe: em cima do botão; se também não couber, encosta na borda de baixo da tela
      top = b.top - p.height - 6 > margem ? b.top - p.height - 6 : window.innerHeight - p.height - margem;
    }
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(Math.max(margem, top))}px`;
  }

  function abrir(botao, porClique) {
    const c = AJUDA[botao.dataset.ajuda];
    if (!c) return;
    if (!pop) criarPop();
    if (alvo && alvo !== botao) alvo.setAttribute('aria-expanded', 'false');
    alvo = botao;
    fixada = porClique;
    pop.replaceChildren(conteudo(c));
    pop.hidden = false;
    botao.setAttribute('aria-expanded', 'true');
    botao.setAttribute('aria-describedby', 'ajuda-pop');
    posicionar(botao);
  }

  function fechar() {
    if (!pop || pop.hidden) return;
    pop.hidden = true;
    if (alvo) {
      alvo.setAttribute('aria-expanded', 'false');
      alvo.removeAttribute('aria-describedby');
    }
    alvo = null;
    fixada = false;
  }

  const temHover = window.matchMedia('(hover: hover)').matches;

  document.addEventListener('click', (e) => {
    const botao = e.target.closest('.ajuda');
    if (botao) {
      e.preventDefault();
      e.stopPropagation();   // não abre a linha/visita por baixo
      if (alvo === botao && fixada) fechar(); else abrir(botao, true);
      return;
    }
    if (pop && !pop.hidden && !pop.contains(e.target)) fechar();
  }, true);
  if (temHover) {
    document.addEventListener('mouseover', (e) => {
      const botao = e.target.closest('.ajuda');
      if (botao && !fixada) { clearTimeout(botao._fechar); abrir(botao, false); }
    });
    document.addEventListener('mouseout', (e) => {
      const botao = e.target.closest('.ajuda');
      if (botao && botao === alvo && !fixada) botao._fechar = setTimeout(fechar, 150);
    });
  }
  // Esc fecha só a ajuda, se ela estiver aberta (o painel da visita continua)
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && pop && !pop.hidden) { fechar(); e.stopImmediatePropagation(); }
  }, true);
  window.addEventListener('resize', fechar);
  document.addEventListener('scroll', () => { if (!fixada) fechar(); else if (alvo) posicionar(alvo); }, true);

  window.Ajuda = {
    botao(chave, rotulo) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'ajuda';
      b.dataset.ajuda = chave;
      b.setAttribute('aria-label', `O que é: ${rotulo || (AJUDA[chave] && AJUDA[chave].titulo) || chave}`);
      b.setAttribute('aria-expanded', 'false');
      b.textContent = '?';
      return b;
    },
    fechar,
    conteudo(chave) { return AJUDA[chave] ? conteudo(AJUDA[chave]) : document.createDocumentFragment(); },
  };

  // botões escritos no HTML: rótulo acessível a partir do título
  document.querySelectorAll('.ajuda').forEach((b) => {
    if (!b.hasAttribute('aria-label') && AJUDA[b.dataset.ajuda]) b.setAttribute('aria-label', `O que é: ${AJUDA[b.dataset.ajuda].titulo}`);
    b.setAttribute('aria-expanded', 'false');
    b.type = 'button';
  });
}());
