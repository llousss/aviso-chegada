"""Envio da cobrança de estadia por e-mail (SMTP), com a planilha validada em anexo.

Configuração (.env ou config-comum.env):
  SMTP_HOST, SMTP_PORTA (587), SMTP_USUARIO, SMTP_SENHA, SMTP_REMETENTE (padrão: SMTP_USUARIO),
  SMTP_SEGURANCA          starttls | ssl | nenhuma (padrão starttls, ou ssl na porta 465)
  COBRANCA_REMETENTE_NOME nome no "De:" (padrão "Faturamento")
  COBRANCA_ENVIO_REAL     "sim" manda para os e-mails do pagador. Qualquer outro valor (padrão) = MODO VALIDAÇÃO:
                          tudo vai só para COBRANCA_EMAIL_TESTE, com os destinatários reais citados no corpo.
  COBRANCA_EMAIL_TESTE    destinatário(s) do modo validação (obrigatório nele). Nunca testar com cliente.
  COBRANCA_EMAIL_COPIA    cópia interna no envio real (opcional; ex.: faturamento@...).

O padrão é o do Ideias & Projetos (painel-ideias/avisos.py).
"""
import html
import logging
import os
import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import formataddr

import cobrancas

TIMEOUT = 30
MIME_XLSX = ('application', 'vnd.openxmlformats-officedocument.spreadsheetml.sheet')

log = logging.getLogger('auditoria.envio')
_enviando = set()              # ids com envio em andamento (o app é um processo só)
_enviando_lock = threading.Lock()


class ErroEnvio(Exception):
    pass


def envio_real():
    return (os.environ.get('COBRANCA_ENVIO_REAL') or '').strip().lower() in ('sim', 'yes', '1', 'true')


def _lista_env(chave):
    try:
        return cobrancas.emails_validos(os.environ.get(chave, ''))
    except cobrancas.Recusado:
        return None


def _smtp():
    host = os.environ.get('SMTP_HOST', '').strip()
    usuario = os.environ.get('SMTP_USUARIO', '').strip()
    try:
        porta = int(os.environ.get('SMTP_PORTA') or 587)
    except ValueError:
        porta = 0
    seguranca = (os.environ.get('SMTP_SEGURANCA') or ('ssl' if porta == 465 else 'starttls')).strip().lower()
    remetente = (os.environ.get('SMTP_REMETENTE') or usuario).strip()
    faltando = [n for n, v in (('SMTP_HOST', host), ('SMTP_REMETENTE', remetente), ('SMTP_PORTA', porta)) if not v]
    if usuario and not os.environ.get('SMTP_SENHA'):
        faltando.append('SMTP_SENHA')
    if seguranca not in ('starttls', 'ssl', 'nenhuma'):
        faltando.append('SMTP_SEGURANCA (starttls, ssl ou nenhuma)')
    return {'host': host, 'porta': porta, 'usuario': usuario, 'seguranca': seguranca, 'remetente': remetente,
            'faltando': faltando}


def situacao():
    """Para a tela: modo, para quem vai no modo validação e o que falta configurar (sem valores sensíveis)."""
    falta = list(_smtp()['faltando'])
    teste = _lista_env('COBRANCA_EMAIL_TESTE')
    if teste is None:
        falta.append('COBRANCA_EMAIL_TESTE (e-mail inválido)')
    elif not envio_real() and not teste:
        falta.append('COBRANCA_EMAIL_TESTE')
    if _lista_env('COBRANCA_EMAIL_COPIA') is None:
        falta.append('COBRANCA_EMAIL_COPIA (e-mail inválido)')
    return {'real': envio_real(), 'teste': teste or [], 'faltando': falta}


def destinatarios(cadastro):
    """(para quem vai de fato, destinatários reais do pagador)."""
    reais = cobrancas.emails_validos((cadastro or {}).get('emails'))
    if envio_real():
        return reais + [e for e in (_lista_env('COBRANCA_EMAIL_COPIA') or []) if e not in reais], reais
    return _lista_env('COBRANCA_EMAIL_TESTE') or [], reais


def _brl(v):
    return f'R$ {v:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def _data(texto):
    return f'{texto[8:10]}/{texto[5:7]}/{texto[0:4]} {texto[11:16]}' if texto else '—'


def montar(det, para, reais, nome_arquivo, conteudo):
    c = det['cobranca']
    total = c['total'] or 0
    operacao = 'carregamento' if c['operacao'] == 'CARGA' else 'descarga'
    assunto = f"Cobrança de estadia - {c['pagador'] or c['cliente']} - {c['documentos'] or 'veículo ' + c['placa']}"
    linhas = [
        'Prezados,',
        f'Segue em anexo a planilha de estadia do veículo {c["placa"]} na {operacao} em {c["cliente"]}.',
        f'Documentos: {c["documentos"] or "—"}' + (f' · NF: {c["notas"]}' if c['notas'] else ''),
        f'Chegada: {_data(c["chegada"])} · Saída: {_data(c["saida"])}',
        f'Valor total (com ICMS): {_brl(total)}',
        'Qualquer dúvida, estamos à disposição.',
    ]
    validacao = not envio_real()
    msg = EmailMessage()
    msg['Subject'] = ('[VALIDAÇÃO] ' if validacao else '') + assunto
    msg['To'] = ', '.join(para)
    aviso = ([f'[Modo validação] Este e-mail iria para: {"; ".join(reais) or "(pagador sem e-mail cadastrado)"}.']
             if validacao else [])
    msg.set_content('\n\n'.join(aviso + linhas) + '\n\n— Faturamento')
    paragrafos = ''.join(f'<p style="margin:0 0 12px">{html.escape(p)}</p>' for p in linhas)
    if aviso:
        paragrafos = (f'<p style="margin:0 0 16px;padding:8px 12px;background:#faeeda;color:#854f0b;border-radius:6px">'
                      f'{html.escape(aviso[0])}</p>') + paragrafos
    msg.add_alternative('<div style="font:14px/1.5 Segoe UI,Arial,sans-serif;color:#1d1d1b;max-width:600px">'
                        f'{paragrafos}<p style="color:#767570;font-size:12px;margin-top:20px">Faturamento</p>'
                        '</div>', subtype='html')
    msg.add_attachment(conteudo, maintype=MIME_XLSX[0], subtype=MIME_XLSX[1], filename=nome_arquivo)
    return msg


def enviar(id_, usuario):
    """Envia a planilha validada. Devolve (destinatários, real). Um envio por cobrança de cada vez: dois cliques
    (ou duas pessoas) não mandam a cobrança duas vezes ao cliente."""
    with _enviando_lock:
        if id_ in _enviando:
            raise cobrancas.Recusado('Esta cobrança já está sendo enviada.')
        _enviando.add(id_)
    try:
        return _enviar(id_, usuario)
    finally:
        with _enviando_lock:
            _enviando.discard(id_)


def _enviar(id_, usuario):
    det = cobrancas.detalhe(id_)
    if det['cobranca']['status'] != 'validada':
        raise cobrancas.Recusado('Só uma cobrança validada pode ser enviada.')
    sit = situacao()
    if sit['faltando']:
        raise ErroEnvio('Envio não configurado. Falta no .env: ' + ', '.join(sit['faltando']) + '.')
    para, reais = destinatarios(det['pagador_cadastro'])
    if envio_real() and not reais:
        raise cobrancas.Recusado('O pagador não tem e-mail de cobrança cadastrado (Clientes e taxas).')
    if not para:
        raise ErroEnvio('Sem destinatário para o envio.')
    nome, conteudo, rascunho = cobrancas.arquivo_planilha(id_)
    if rascunho:
        raise ErroEnvio('A planilha validada não foi encontrada em dados/planilhas: desfaça e valide de novo.')
    msg = montar(det, para, reais, nome, conteudo)
    c = _smtp()
    msg['From'] = formataddr((os.environ.get('COBRANCA_REMETENTE_NOME') or 'Faturamento', c['remetente']))
    contexto = ssl.create_default_context()
    try:
        if c['seguranca'] == 'ssl':
            smtp = smtplib.SMTP_SSL(c['host'], c['porta'], timeout=TIMEOUT, context=contexto)
        else:
            smtp = smtplib.SMTP(c['host'], c['porta'], timeout=TIMEOUT)
        with smtp:
            if c['seguranca'] == 'starttls':
                smtp.starttls(context=contexto)
            if c['usuario']:
                smtp.login(c['usuario'], os.environ.get('SMTP_SENHA', ''))
            smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise ErroEnvio('O servidor de e-mail recusou usuário/senha (SMTP_USUARIO/SMTP_SENHA).') from None
    except (smtplib.SMTPException, OSError, ssl.SSLError) as e:
        raise ErroEnvio(f'Não consegui enviar o e-mail: {e}') from None
    real = envio_real()
    cobrancas.registrar_envio(id_, usuario, para, real)
    log.info('Cobranças: %s enviou a cobrança %s (%s) para %s', usuario, id_, 'real' if real else 'validação',
             '; '.join(para))
    return para, real
