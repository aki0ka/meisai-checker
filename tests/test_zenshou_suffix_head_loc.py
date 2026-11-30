"""「前記車内」を MeCab が 車(接尾辞)+内 と切っても、先行詞「車内」と照合できること。"""
from meisai_checker.analyzer import analyze


def _m3(claims):
    text = "【書類名】特許請求の範囲\n" + "\n".join(
        f"【請求項{i + 1}】\n{c}" for i, c in enumerate(claims)) + "\n"
    return analyze(text)["issues"]["m3"]


def test_maeki_shanai_matches_antecedent_shanai():
    issues = _m3([
        "車両の車内に設けられた装置であって、前記車両の車内に存在する乗員を検出する検出部を備える装置。",
        "前記車内に存在する乗員を撮影する、請求項1に記載の装置。",
    ])
    assert not [i for i in issues if i.get("level") == "error"]


def test_maeki_shanai_without_shanai_antecedent_still_errors():
    # 先行詞が「車両」だけなら「車内」は未導入（逆方向は許容しない設計）
    issues = _m3([
        "車両に設けられた装置であって、乗員を検出する検出部を備える装置。",
        "前記車内に存在する乗員を撮影する、請求項1に記載の装置。",
    ])
    assert [i for i in issues if i.get("level") == "error"]


def test_maeki_sharyonai_passes_with_sharyo_antecedent():
    issues = _m3([
        "車両に設けられた装置であって、乗員を検出する検出部を備える装置。",
        "前記車両内に存在する乗員を撮影する、請求項1に記載の装置。",
    ])
    assert not [i for i in issues if i.get("level") == "error"]


def test_other_lexical_compound_shitsunai():
    # 「室内」「機内」等も同じ規則（単独で1語の名詞）で救われる
    issues = _m3([
        "室内に設けられた装置であって、前記室内の温度を検出する検出部を備える装置。",
        "前記室内に存在する人を撮影する、請求項1に記載の装置。",
    ])
    assert not [i for i in issues if i.get("level") == "error"]


def test_positional_suffix_after_compound_still_stripped():
    # 「容器内」は単独でも 容器＋内 に割れる＝位置修飾。基底名詞「容器」で照合する
    issues = _m3([
        "容器を備える装置であって、前記容器内に液体を収容する、装置。",
    ])
    assert not [i for i in issues if i.get("level") == "error"]


def test_ambiguous_one_char_base_accepts_either_reading():
    # 「車内」「缶内」「筒内」は辞書上1語にも「基底＋位置語」にも読める。
    # 先行詞が複合語（車内）でも基底（車）でも通す。どちらも無ければエラー。
    for base, word in [("車", "車内"), ("缶", "缶内"), ("筒", "筒内"), ("社", "社内")]:
        for antecedent in (base, word):
            issues = _m3([
                f"{antecedent}を備える装置であって、検出部を備える装置。",
                f"前記{word}に液体を収容する、請求項1に記載の装置。",
            ])
            assert not [i for i in issues if i.get("level") == "error"], (word, antecedent)


def test_one_char_base_neither_reading_errors():
    issues = _m3([
        "容器を備える装置であって、検出部を備える装置。",
        "前記車内に液体を収容する、請求項1に記載の装置。",
    ])
    assert [i for i in issues if i.get("level") == "error"]
