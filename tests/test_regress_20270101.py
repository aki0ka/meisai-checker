# -*- coding: utf-8 -*-
"""2027-01-01 の誤検知修正の回帰テスト。

1. 「加工用に」「加工用の治具」は用途であり、先行詞重複の導入箇所に数えない
2. 係り先の告知で「中心位置」を「中心」に切らない
3. 「区画３」「別の区画３」「他の区画３」を同一符号の誤記として指摘しない（既存仕様の固定）
"""
import pytest

from meisai_checker import analyze

_C1 = ("部材の加工における温度を取得する取得部と、前記温度に基づいて状態を判定する判定部と、"
       "制御値を{}更新する更新部と、を備える装置。")


def _claims(*bodies):
    text = "【書類名】特許請求の範囲\n"
    for n, b in zip("１２３", bodies):
        text += f"【請求項{n}】\n　{b}\n"
    return analyze(text)['issues']['m3']


def _dup(issues):
    return [i for i in issues if '先行詞重複' in i['msg']]


@pytest.mark.parametrize('phrase', [
    '加工用に', '次回の加工用に', '次回以降の加工用に', '加工用の治具を用いて',
])
def test_purpose_is_not_counted_as_introduction(phrase):
    r = _claims(_C1.format(phrase), "前記判定部は、前記加工の後に判定する、請求項１に記載の装置。")
    assert not _dup(r)
    assert not [i for i in r if i['level'] == 'error']


def test_other_event_is_still_duplicate():
    r = _claims(_C1.format('次回以降の加工のために'),
                "前記判定部は、前記加工の後に判定する、請求項１に記載の装置。")
    assert [i['noun'] for i in _dup(r)] == ['加工']


def test_purpose_in_same_claim_and_dependent_claim():
    assert not _dup(_claims(
        "部材の加工を行う加工部と、加工用の治具と、前記加工の後に判定する判定部と、を備える装置。"))
    assert not _dup(_claims(
        "部材の加工を行う処理部を備える装置。",
        "加工用の治具をさらに備え、前記処理部は、前記加工の後に停止する、請求項１に記載の装置。"))


def test_purpose_only_antecedent_does_not_become_error():
    r = _claims("加工用の治具と、前記加工の後に判定する判定部と、を備える装置。")
    assert not [i for i in r if i['level'] == 'error']


def test_head_of_ambiguous_modifier_is_whole_compound():
    r = _claims("部材を取得する取得部と、状態を判定する判定部と、を備える装置。",
                "前記判定部は、切断の後に分離された前記部材の中心位置を基準として補正する、"
                "請求項１に記載の装置。")
    msg = next(i['msg'] for i in r if '読めます' in i['msg'])
    assert '「中心位置」にかかるとも' in msg
    assert '「前記部材の、切断の後に分離された中心位置」' in msg


def _fugo(body):
    r = analyze("【書類名】明細書\n【発明を実施するための形態】\n【０００１】\n　" + body + "\n")
    return ([i for i in r['issues']['m4'] if '複数の要素名' in i['msg']],
            {row['fugo']: row['is_dup'] for row in r['fugo_table']})


def test_other_variant_is_not_reported():
    issues, dup = _fugo("部材は区画３に置かれる。部材は別の区画３に移る。部材は他の区画３に移る。")
    assert issues == []
    assert dup['３'] is False


def test_real_name_mismatch_is_still_error():
    issues, dup = _fugo("部材は区画３に置かれる。部材は別の区画３に移る。部材は搬送台３に移る。")
    assert [i['level'] for i in issues] == ['error']
    assert dup['３'] is True
