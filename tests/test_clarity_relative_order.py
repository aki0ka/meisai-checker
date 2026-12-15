# -*- coding: utf-8 -*-
"""M7: 並べ替え（〜から順に）・極値（最も〜）は同じ集合内の相対比較なので、
相対形容詞の「比較基準がありません」を出さない。"""
import pytest

from meisai_checker.analyzer import analyze


def _m7(body):
    r = analyze("【書類名】特許請求の範囲\n【請求項１】\n" + body + "\n")
    return [i for i in r["issues"]["m7"] if "相対形容詞" in i["msg"]]


@pytest.mark.parametrize("body", [
    "部品の候補を取得し、大きいものから順に除外し、残りを出力する、方法。",
    "部品の候補を取得し、小さいものから順番に選択する、方法。",
    "複数の値を取得し、前記複数の値のうち最も長い値を記録する、方法。",
])
def test_ordering_and_superlative_not_flagged(body):
    assert _m7(body) == []


def test_bare_relative_adjective_still_flagged():
    assert [i["level"] for i in _m7("大きい部品を取得する、方法。")] == ["warning"]
