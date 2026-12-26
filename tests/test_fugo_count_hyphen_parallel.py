"""人数の「名」・型番のハイフン・並列する条件節の誤検知の回帰テスト。"""
from meisai_checker.patent.fugo import _extract_elements_tokens
from meisai_checker.textcheck.sentence_split import _count_nested_conditions


def _pairs(text):
    return [(p[0], p[1]) for p in _extract_elements_tokens(text)[0]]


def test_person_counter_is_not_fugo():
    assert _pairs('試験員１名が点検する。作業者２名が操作する。') == []


def test_model_number_after_hyphen_is_not_fugo():
    assert _pairs('型番はＨＢ－３である。') == []


def test_branch_suffix_fugo_is_kept():
    assert _pairs('枝番１００１－Ａを備える。') == [('枝番', '１００１－Ａ')]


def test_parallel_conditions_are_not_nested():
    sent = ('対応すると判定された場合に正規処理を実行し、'
            '対応しないと判定された場合にエラー処理を実行する')
    assert _count_nested_conditions(sent) == 1


def test_condition_followed_by_comma_stays_nested():
    sent = '接続した場合に、利用者が項目を選択し、確認ボタンを押下した場合に処理を実行する'
    assert _count_nested_conditions(sent) == 2
