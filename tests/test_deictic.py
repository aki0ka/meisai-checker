# -*- coding: utf-8 -*-
import pytest

from meisai_checker.textcheck.deictic import check_deictic


@pytest.mark.parametrize("phrase", ["これにより", "これによって"])
def test_effect_phrase_is_excluded(phrase):
    text = f"【０００１】\n弁を閉じる。{phrase}、流入が止まる。"
    assert check_deictic({"description": text}) == []


@pytest.mark.parametrize("phrase", ["これによれば", "これを"])
def test_other_deictic_is_detected(phrase):
    text = f"【０００１】\n弁を閉じる。{phrase}、流入が止まる。"
    assert len(check_deictic({"description": text})) == 1


@pytest.mark.parametrize("phrase", ["これにより", "これによって"])
def test_snippet_position_after_excluded_phrase(phrase):
    body = f"弁を閉じ、{phrase}流入を止め、その後の状態を記録してこれを送信する装置。"
    issues = check_deictic({"claims": f"【請求項1】\n{body}"})
    start = body.index("これを")
    assert [i["detail"] for i in issues] == [body[start - 10:]]
