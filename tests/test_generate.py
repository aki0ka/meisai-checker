"""generate.py（図面の簡単な説明・手段・計数）のテスト。"""
from meisai_checker.generate import count_stats, drawing_list, solution_means

DOC = """【書類名】明細書
【発明を実施するための形態】
【００１０】
　図２は、制御装置の構成を示すブロック図である。図１は全体図である。
　図１は、全体を示す図である。図３に示すように処理する。
【書類名】特許請求の範囲
【請求項１】
　制御部を備える、
　装置。
"""


def test_drawing_list_takes_first_sentence_and_reports_missing():
    r = drawing_list(DOC)
    assert r['text'].splitlines()[2:] == [
        '　　【図１】全体図。',
        '　　【図２】制御装置の構成を示すブロック図。',
    ]
    assert r['note'].endswith('図３')


def test_count_stats():
    text = count_stats(DOC)['text']
    assert '特許請求の範囲：4行' in text
    assert '総図数：2' in text
    assert '請求項１' not in text and '請求項1：11文字' in text


def test_count_stats_without_document_headings():
    r = count_stats('【請求項１】\n装置。')
    assert r['note'].endswith('：明細書')
    assert '特許請求の範囲：2行' in r['text']


def test_count_stats_with_section_headings_only():
    text = count_stats('【発明の名称】装置\n【技術分野】\n　本文。\n'
                       '【特許請求の範囲】\n【請求項１】\n　装置。\n【要約】\n　要約。')['text']
    assert '明細書：3行' in text
    assert '特許請求の範囲：3行' in text


def test_solution_means():
    r = solution_means('''【請求項１】
制御部を備える装置。
【請求項２】
前記制御部はＣＰＵである、請求項１に記載の装置。
【請求項３】
請求項１又は２に記載の装置であって、表示部をさらに備える、装置。
【請求項４】
請求項１に記載の装置と通信する端末。
''')
    paragraphs = [l for l in r['text'].splitlines()[1:] if l != '　【００００】']
    assert paragraphs == [
        '　本発明は、一の態様において、制御部を備える装置を提供する。',
        '　好ましい態様において、前記制御部はＣＰＵである。',
        '　好ましい態様において、表示部をさらに備える。',
        '　本発明は、一の態様において、請求項１に記載の装置と通信する端末を提供する。',
    ]
    assert r['note'].endswith('請求項4')
