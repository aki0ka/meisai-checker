# -*- coding: utf-8 -*-
"""2026-12-20 補正で並列従属項の構成要素を独立項に取り込んだ際の同名構成要素の重複定義。

請求項１が「二次生地を得る発酵工程」を導入済みなのに、請求項３が再び裸で導入している。
"""
from __future__ import annotations

from meisai_checker.patent.redefinition import check_redefinition

C1 = ('小麦粉に酵母と水を加えて生地を捏ね、一次生地を得る一次捏ね工程と、'
      '前記一次生地を発酵させて二次生地を得る発酵工程と、'
      '前記二次生地を再び捏ね、三次生地を得る仕上げ捏ね工程と、を含む、パンの製造方法。')


def _redef(c3):
    iss = check_redefinition({1: C1, 3: c3}, {1: [], 3: [1]})
    return {i['noun'] for i in iss if '重複定義' in i['msg']}


def test_redefinition_in_dependent_claim_detected():
    c3 = '２８〜３５℃で前記一次生地を発酵させて二次生地を得る発酵工程を含む、請求項１に記載の、パンの製造方法。'
    # 構成要素（を含む／と、で列挙）のみ対象。工程の産物「二次生地を得る」は対象外
    assert _redef(c3) == {'発酵工程'}


def test_correct_dependent_claim_not_flagged():
    c3 = '前記発酵工程は、２８〜３５℃で行われる、請求項１に記載の、パンの製造方法。'
    assert _redef(c3) == set()
