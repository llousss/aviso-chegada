"""Todo botão "?" da tela tem texto em static/ajuda.js, e todo texto de ajuda é usado."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _ler(caminho):
    return (RAIZ / caminho).read_text(encoding='utf-8')


def test_chaves_de_ajuda_batem():
    chaves = set(re.findall(r'^    (\w+): \{', _ler('static/ajuda.js'), re.M))
    usadas = set()
    for html in (RAIZ / 'templates').glob('*.html'):
        usadas |= set(re.findall(r'data-ajuda="(\w+)"', html.read_text(encoding='utf-8')))
    usadas |= set(re.findall(r"titulo\('[^']+', '(\w+)'\)", _ler('static/app.js')))
    assert chaves and usadas
    assert usadas - chaves == set(), 'botão "?" sem texto de ajuda'
    assert chaves - usadas == set(), 'texto de ajuda sem botão'


def test_ajuda_carrega_antes_do_app():
    html = _ler('templates/index.html')
    assert html.index("filename='ajuda.js'") < html.index("filename='app.js'")
    html = _ler('templates/posicao.html')
    assert html.index("filename='ajuda.js'") < html.index("filename='posicao.js'")
