"""人数の「名」・型番のハイフン・並列する条件節の誤検知の回帰テスト。"""
from meisai_checker.patent.fugo import _extract_elements_tokens
from meisai_checker.textcheck.sentence_split import _count_nested_conditions


def _pairs(text):
    return [(p[0], p[1]) for p in _extract_elements_tokens(text)[0]]


def test_person_counter_is_not_fugo():
    assert _pairs('試験員１名が点検する。作業者２名が操作する。') == []


def test_person_counter_nin_is_not_fugo():
    assert _pairs('人数３００人の会場に入る。') == []
    assert _pairs('作業員３人が操作する。') == []
    assert _pairs('収容人数３００人以上の場合') == []


def test_fugo_around_nin_is_kept():
    assert _pairs('管理人５０が操作する。') == [('管理人', '５０')]
    assert ('管理サーバ', '５００') in _pairs('管理サーバ５００人感センサ６００を備える。')


def test_kanji_counter_is_not_fugo():
    assert _pairs('台数３００台の端末') == []
    assert _pairs('回数５回の試行') == []
    assert _pairs('加圧時間６０秒とする。') == []


def test_shu_shurui_shubetsu_are_not_fugo():
    assert _pairs('制約条件３種の設定') == []
    assert _pairs('制約条件３種類の設定') == []
    assert _pairs('データ１０種別を示す。') == []


def test_counters_not_in_dict_are_not_fugo():
    from meisai_checker.patent.fugo import _COUNTER_NOT_IN_DICT
    for w in _COUNTER_NOT_IN_DICT:
        assert _pairs('対象３' + w + 'の設定') == [], w


def test_time_units_are_not_fugo():
    for w in ('秒', '分', '時間', '日', '週間', 'ヶ月', 'か月', 'カ月', '年', '年度'):
        for tail in ('とする。', 'の処理'):
            assert _pairs('加熱時間３０' + w + tail) == [], w + tail


def test_counters_in_dict_are_not_fugo():
    for w in '杯通尾行頁':
        assert _pairs('対象３' + w + 'の設定') == [], w


def test_gun_after_fugo_is_kept():
    assert _pairs('装置７群は複数ある。') == [('装置', '７')]


def test_weight_percent_is_not_fugo():
    assert _pairs('配合量４１重量％とする。') == []
    assert _pairs('装置１０重量を測る。') == [('装置', '１０')]


def test_kanji_after_fugo_is_kept():
    for tail in ('及び筐体', '内の空気', '上に置く', '側の面', '等を備える',
                 '間の距離', '寄りに置く', '又は筐体', '全体を覆う'):
        assert _pairs('基板１０' + tail)[:1] == [('基板', '１０')], tail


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
