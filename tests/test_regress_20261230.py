# -*- coding: utf-8 -*-
"""2026-12-30 の誤検知修正の回帰テスト。

1. 「前記搬送可能なトレイ数」：「搬送」でなく「トレイ数」を先行詞とする
2. 「明るさ指数」「長さ」等（形容詞語幹＋さ）を先行詞として登録する
3. 係り先の告知の書き換え例を「前記Xの、〜Y」の形にする
"""
import pytest

from meisai_checker import analyze
from meisai_checker.tokenizer import _tokenize


def _m3(claim):
    r = analyze(f"【書類名】特許請求の範囲\n【請求項１】\n　{claim}\n")
    return r['issues']['m3']


@pytest.mark.parametrize('noun', [
    '明るさ', '明るさ指数', '長さ', '大きさ', '高さ方向', '溝深さ', '複数の長さ',
])
def test_adj_nominal_is_registered_as_antecedent(noun):
    assert _m3(f"{noun}を取得する取得部と、前記{noun}を表示する表示部と、を備える装置。") == []


def test_adj_nominal_missing_antecedent_still_error():
    r = _m3("明るさを取得する取得部と、前記明るさ指数を表示する表示部と、を備える装置。")
    assert [(i['level'], i['noun']) for i in r] == [('error', '明るさ指数')]


def test_adj_nominal_token_offsets():
    text = '前記明るさ指数を'
    t = next(t for t in _tokenize(text) if t['surf'] == '明るさ')
    assert t['pos'] == '名詞' and text[t['start']:t['end']] == '明るさ'


def test_sahen_kanou_na_resolves_to_head_noun():
    r = _m3("搬送を受け付ける受付部と、搬送可能なトレイ数を算出する算出部と、"
            "前記搬送可能なトレイ数を表示する表示部と、を備える装置。")
    assert not [i for i in r if i['noun'] == '搬送']
    assert not [i for i in r if i['level'] in ('error', 'warning')]


@pytest.mark.parametrize('word', [
    '可能', '不可能', '不能', '容易', '困難', '必要', '不要', '不十分', '不適切', '未対応',
])
def test_sahen_predicate_words_including_negatives(word):
    r = _m3(f"搬送を受け付ける受付部と、搬送{word}なトレイ数を算出する算出部と、"
            f"前記搬送{word}なトレイ数を表示する表示部と、を備える装置。")
    assert [(i['level'], i['noun']) for i in r] == [('info', 'トレイ数')]


def test_sahen_kanou_na_without_head_noun_is_error():
    # 既知の限界：「［前記搬送］可能なトレイ数」（導入済みの搬送が可能なトレイの数を
    # ここで初めて導入する）と読むつもりで書いた場合も、このエラーになる。
    # 公開公報146件で該当する形が1か所しかないため、二通りの読みの告知は設けていない。
    r = _m3("搬送を受け付ける受付部と、前記搬送可能なトレイ数を表示する表示部と、を備える装置。")
    assert [(i['level'], i['noun']) for i in r] == [('error', 'トレイ数')]


def test_two_readings_suggestion_wording():
    r = _m3("発酵モデルを記憶する記憶部と、次の焼成時における"
            "前記発酵モデルの補正を行う補正部と、を備える装置。")
    assert len(r) == 1
    assert '「前記発酵モデルの、次の焼成時における補正」' in r[0]['msg']
    assert 'のうち' not in r[0]['msg']


def test_suggested_wording_is_not_flagged():
    assert _m3("発酵モデルを記憶する記憶部と、前記発酵モデルの、"
               "次の焼成時における補正を行う補正部と、を備える装置。") == []
