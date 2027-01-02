# -*- coding: utf-8 -*-
"""「〜である、前記Xを」：読点を挟んでも修飾の告知を出す（2027-01-02）。

読点があると後ろの語にもかかりうるので、余剰と断定せず二通りの読みとして告げる。"""
import pytest

from meisai_checker import analyze


def _mod(part):
    r = analyze("【書類名】特許請求の範囲\n【請求項１】\n"
                f"生地玉を載置するトレイと、\n{part}記録装置と、を有するパン製造管理装置。\n")
    return [i for i in r['issues']['m3'] if '絞り込みとして機能' in i['msg']]


@pytest.mark.parametrize('mod', [
    '含水量が許容範囲である', '載置された', '発酵する', '温度が高い',
])
@pytest.mark.parametrize('comma', ['', '、'])
def test_redundant_modifier_with_and_without_comma(mod, comma):
    r = _mod(f"{mod}{comma}前記生地玉を記録する")
    assert [(i['level'], i['noun']) for i in r] == [('info', '生地玉')]
    assert f"「{mod}{comma}前記生地玉」" in r[0]['msg']
    assert f"修飾「{mod}」は" in r[0]['msg']
    assert ('後ろの語にかかるとも' in r[0]['msg']) is bool(comma)


@pytest.mark.parametrize('part', [
    '温度を測定し、前記生地玉を記録する',
    '含水量が許容範囲である場合、前記生地玉を記録する',
    '含水量が許容範囲であって、前記生地玉を記録する',
    '温度を測定すると、前記生地玉を記録する',
])
def test_non_adnominal_clause_before_comma_is_ignored(part):
    assert _mod(part) == []


@pytest.mark.parametrize('part', [
    '操作の種類に対応する、前記生地玉に設定された閾値を記録する',
    '測定部によって測定された、前記生地玉の重量を記録する',
])
def test_comma_pointing_to_later_noun_is_ignored(part):
    assert _mod(part) == []


def test_list_element_after_comma():
    r = _mod("含水量が許容範囲である、前記生地玉と、")
    assert [(i['level'], i['noun']) for i in r] == [('info', '生地玉')]
