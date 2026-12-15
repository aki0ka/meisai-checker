"""請求項の改行・字下げ・空白は意味を持たない（連結した文として解釈される）。

どの位置に空白・改行が入っても、請求項由来の検出結果は変わらないこと。
"""
import re
import pytest

from meisai_checker.analyzer import analyze
from meisai_checker.parser import collapse_claim_whitespace, parse_claims

_DOC = """【書類名】明細書
【発明の名称】搬送装置
【技術分野】
【０００１】
　本発明は、搬送装置に関する。
【発明の詳細な説明】
【０００２】
　搬送装置１は、ベルト２と、モータ３と、制御部４と、センサ５と、容器６とを備える。
【特許請求の範囲】
【請求項１】
{c1}
【請求項２】
{c2}
【請求項３】
{c3}
【要約書】
【要約】
【課題】搬送装置を提供する。
【解決手段】ベルトとモータを備える。
"""

_C1 = "容器を搬送するベルトと、前記ベルトを駆動するモータと、前記容器の位置を検出するセンサと、前記センサの出力に基づいて前記モータを制御する制御部と、を備える搬送装置。"
_C2 = "前記制御部は、前記センサが前記容器を検出した場合に、前記モータを停止する、請求項１に記載の搬送装置。"
_C3 = "複数の容器を搬送するベルトと、前記容器のそれぞれの位置を検出するセンサと、を備える搬送装置。"


def _doc(f):
    return _DOC.format(c1=f(_C1), c2=f(_C2), c3=f(_C3))


def _issues(text):
    r = analyze(text, _skip_blocks=True)
    out = set()
    for k in ('m2', 'm2b', 'm3', 'm6', 'm7'):
        for i in r['issues'].get(k, []):
            msg = re.sub(r'（用例：.*?）', '', i.get('msg', ''))
            out.add((k, i.get('claim'), i.get('level'), re.sub(r'\s+', '', msg)))
    return out


def _break_every(n, ins):
    def f(s):
        return ins.join(s[i:i + n] for i in range(0, len(s), n))
    return f


_FLAT = lambda s: s


@pytest.mark.parametrize("name,f", [
    ("読点で改行＋全角字下げ", lambda s: re.sub('、', '、\n　', s)),
    ("読点で改行＋半角字下げ", lambda s: re.sub('、', '、\n  ', s)),
    ("読点で改行＋タブ", lambda s: re.sub('、', '、\n\t', s)),
    ("固定幅7文字で折返し", _break_every(7, '\n')),
    ("固定幅5文字で折返し＋全角字下げ", _break_every(5, '\n　')),
    ("固定幅4文字で折返し＋全角字下げ", _break_every(4, '\n　')),
    ("全角空白だけ挿入", _break_every(3, '　')),
])
def test_claim_issues_invariant_under_whitespace(name, f):
    assert _issues(_doc(f)) == _issues(_doc(_FLAT)), name


def test_baseline_has_detections():
    # 空白不変性の検証が空集合同士の比較にならないための番犬
    assert any(k[0] == 'm3' for k in _issues(_doc(_FLAT)))


def test_collapse_japanese_whitespace_removed():
    assert collapse_claim_whitespace("Aと、\n　Bと、\n　　Cを備える") == "Aと、Bと、Cを備える"


def test_collapse_keeps_ascii_word_boundary():
    assert collapse_claim_whitespace("USB\n memory を備える") == "USB memory を備える".replace(" を", "を")


def test_parse_claims_collapses_body():
    c = parse_claims("【請求項１】\n　Aと、\n　Bを備える装置。\n")
    assert c[1] == "Aと、Bを備える装置。"


def test_viewer_markers_align_with_body():
    r = analyze(_doc(lambda s: re.sub('、', '、\n　', s)))
    for h in r['ref_hits']:
        body = next(b for b in r['blocks'] if b['id'] == f"c-{h['claim']}")['text']
        assert body[h['pos']:h['pos'] + len(h['word'])] == h['word']
