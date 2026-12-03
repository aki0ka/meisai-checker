"""M4: 章立て見出し行の枝番「（１）」を符号として拾わない"""
from meisai_checker.patent.fugo import _extract_elements_tokens


def _fugos(text):
    d, _ = _extract_elements_tokens(text)
    return {f for _, f, *_ in d}


def test_heading_branch_not_fugo():
    t = "ケーシング１０を備える。\n２．動作（１）基本動作（２）応用動作\nモータ２０が回転する。\n"
    assert _fugos(t) == {'１０', '２０'}


def test_sentence_with_paren_fugo_kept():
    assert _fugos("ケーシング（１）とモータ（２）を備える。") == {'１', '２'}
    # 行頭が章番号でも、句点のある文は対象外（符号として扱う）
    assert '１' in _fugos("２．ケーシング（１）は筐体である。")
