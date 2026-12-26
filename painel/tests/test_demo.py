"""demo.py num processo separado (ele troca as variáveis de ambiente): telas e APIs respondem com os dados fictícios."""
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

ROTEIRO = """
import demo, envio
app = demo.preparar()
c = app.test_client()
c.get('/login')
with c.session_transaction() as s:
    csrf = s['csrf']
assert c.post('/login', data={'usuario': demo.USUARIO, 'senha': demo.SENHA, 'csrf': csrf}).status_code == 302
for rota in ('/', '/cobrancas', '/cobrancas/clientes', '/posicao', '/paradas', '/tendencias', '/api/tendencias', '/api/menu'):
    assert c.get(rota).status_code == 200, rota
dia = c.get('/api/dia').get_json()
assert len(dia['visitas']) >= 6
fim, ini = demo.AGORA.date(), (demo.AGORA - demo.timedelta(days=6)).date()
par = c.get(f'/api/paradas?placa=ABC-1D23&de={ini}&ate={fim}').get_json()
assert {p['categoria'] for p in par['paradas']} >= {'base', 'cliente', 'cadastro', 'fora'}
assert c.get('/api/cobrancas?status=pendente').status_code == 200
assert envio.situacao()['real'] is False and 'SMTP_HOST' in ' '.join(envio.situacao()['faltando'])
print('ok')
"""


def test_demo_responde_sem_banco_e_sem_email():
    r = subprocess.run([sys.executable, '-c', ROTEIRO], cwd=RAIZ, capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert r.returncode == 0 and r.stdout.strip().endswith('ok'), r.stderr[-2000:]
