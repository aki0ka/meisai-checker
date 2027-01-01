# -*- coding: utf-8 -*-
"""2027-01-01 の誤検知修正の回帰テスト。

1. 「加工用に」「加工用の治具」は用途であり、先行詞重複の導入箇所に数えない
2. 係り先の告知で「中心位置」を「中心」に切らない
3. 「区画３」「別の区画３」「他の区画３」を同一符号の誤記として指摘しない（既存仕様の固定）
4. 「次回の前記加工」は矛盾の可能性をinfoで告知する
5. 先行詞重複の一方が別の回を指すときは「前記」でなく別名を勧める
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
    '加工向けの治具を用いて', '加工可能な治具を用いて', '加工不可能な治具を避けて',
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


_C2 = "前記判定部は、前記加工の後に判定する、請求項１に記載の装置。"


@pytest.mark.parametrize('word, alias', [
    ('次回', 'より後に行われる後続加工'), ('次回以降', 'より後に行われる後続加工'),
    ('前回', 'より前に行われる先行加工'), ('前々回', 'より前に行われる先行加工'),
])
def test_iteration_word_before_zenshou_is_noticed(word, alias):
    r = [i for i in _claims(_C1.format(f'{word}の前記加工のために')) if '矛盾する' in i['msg']]
    assert [(i['level'], i['noun']) for i in r] == [('info', '加工')]
    assert f'「前記加工{alias}」' in r[0]['msg']


@pytest.mark.parametrize('phrase', [
    '今回の前記加工のために', '前記加工のために', '次回に備えて前記加工の後に',
    '次回の加工のために記憶し、次回の前記加工の前に',
])
def test_iteration_notice_is_not_given(phrase):
    assert not [i for i in _claims(_C1.format(phrase)) if '矛盾する' in i['msg']]


@pytest.mark.parametrize('phrase, alias', [
    ('次回以降の加工のために', '後続加工'), ('前回の加工に基づいて', '先行加工'),
    ('前記加工より後に行われる加工のために', '後続加工'),
])
def test_duplicate_by_other_iteration_suggests_alias(phrase, alias):
    for r in (_claims(_C1.format(phrase), _C2),
              _claims(_C1.format(phrase).replace('と、を備える', 'と、前記加工の後に停止する停止部と、を備える'))):
        d = _dup(r)
        assert len(d) == 1 and d[0]['level'] == 'warning'
        assert alias in d[0]['msg'] and '改める' not in d[0]['msg']


def test_duplicate_by_other_iteration_across_claims():
    d = _dup(_claims("部材の加工を行う処理部を備える装置。",
                     "次回の加工を予約する予約部をさらに備える、請求項１に記載の装置。",
                     "前記処理部は、前記加工の後に停止する、請求項２に記載の装置。"))
    assert len(d) == 1 and '後続加工' in d[0]['msg']


@pytest.mark.parametrize('phrase', ['別の加工のために加工を', '次回の加工温度と加工に基づいて'])
def test_ordinary_duplicate_keeps_original_advice(phrase):
    d = _dup(_claims(_C1.format(phrase), _C2))
    assert len(d) == 1 and '改めるか' in d[0]['msg']


def test_iteration_notice_only_for_event_nouns():
    def n(x):
        return [i for i in _claims(f"部材の{x}を記憶する記憶部と、次回以降の前記{x}に備える準備部と、を備える装置。")
                if '矛盾する' in i['msg']]
    assert len(n('加工')) == len(n('加工工程')) == 1
    assert not n('生成手段') and not n('温度')


@pytest.mark.parametrize('phrase', ['加工後の治具を用いて', '加工中の治具を用いて', '加工のための治具を用いて'])
def test_actual_event_is_still_counted(phrase):
    assert len(_dup(_claims(_C1.format(phrase), _C2))) == 1


def _alias_info(issues):
    return [(i['claim'], i['level']) for i in issues if '別の回を指すとみられます' in i['msg']]


@pytest.mark.parametrize('phrase, alias', [
    ('次回以降の加工用に', '後続加工'), ('次回の加工向けに', '後続加工'), ('前回の加工用の治具で', '先行加工'),
])
def test_iteration_purpose_suggests_alias_once(phrase, alias):
    r = _claims(_C1.format(phrase), _C2, _C2.replace('判定部', '更新部'))
    assert _alias_info(r) == [(1, 'info')]
    assert alias in next(i['msg'] for i in r if '別の回を指すとみられます' in i['msg'])
    assert not _dup(r)


def test_iteration_purpose_is_silent_without_reference_or_event():
    assert not _alias_info(_claims(_C1.format('次回以降の加工用に')))
    assert not _alias_info(_claims(_C1.format('加工用に'), _C2))
    assert not _alias_info(_claims(_C1.format('次回の治具用に'), _C2 .replace('前記加工', '前記治具')))
