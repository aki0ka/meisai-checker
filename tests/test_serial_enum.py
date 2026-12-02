# -*- coding: utf-8 -*-
"""TC12: 序数の列挙形「第N、第Mの○○」の検知。"""
from __future__ import annotations

from meisai_checker.textcheck.serial_enum import check_serial_enum


def _run(claims='', description=''):
    return check_serial_enum({'claims': claims, 'description': description})


def test_introduction_form_detected():
    iss = _run('【請求項1】第１、第２の電極を備える装置。')
    assert len(iss) == 1
    assert iss[0]['level'] == 'warning' and iss[0]['claim'] == 1
    assert '第１の電極及び第２の電極' in iss[0]['msg']


def test_reference_form_reversed_order():
    t = '【請求項1】第1、第2の電極を備え、前記第2、第1の電極は離間している装置。'
    iss = _run(t)
    assert len(iss) == 2
    ref = [i for i in iss if '前記第2、第1の電極' in i['msg']][0]
    assert '前記第2の電極及び前記第1の電極' in ref['msg']
    assert '順序の逆転' in ref['msg']


def test_three_items():
    iss = _run('【請求項1】第１、第２、第３の電極を備える装置。')
    assert '第１の電極、第２の電極及び第３の電極' in iss[0]['msg']


def test_and_form_not_detected():
    assert _run('【請求項1】第１の電極及び第２の電極を備える装置。') == []
    assert _run('【請求項1】第１及び第２の電極を備える装置。') == []


def test_figure_reference_not_detected():
    assert _run(description='【0001】第1図、第2図の構成を示す。') == []


def test_duplicate_in_same_claim_reported_once():
    t = '【請求項1】第1、第2の電極を備え、第1、第2の電極は離間している装置。'
    assert len(_run(t)) == 1


def test_description_detected_with_para_id():
    iss = _run(description='【0010】第１、第２の電極を設ける。')
    assert iss[0]['para_id'] == 'p-0010'


def test_wired_into_analyze():
    from meisai_checker.analyzer import analyze
    raw = '【特許請求の範囲】\n【請求項1】第1、第2の電極を備え、前記第2、第1の電極は離間している装置。'
    r = analyze(raw, raw_text=raw)
    assert [i['milestone'] for i in r['issues']['tc']].count('TC12') == 2


def test_m3_enum_reference_is_info_not_error():
    from meisai_checker.patent.anaphora import check_zenshou
    t = '第1、第2の電極を備え、前記第2、第1の電極は離間している装置。'
    iss = [i for i in check_zenshou({1: t}, {1: []}) if '第' in i['msg']]
    assert [i['level'] for i in iss] == ['info']
    assert 'TC12' in iss[0]['msg']


def test_m3_normal_zenshou_still_errors():
    from meisai_checker.patent.anaphora import check_zenshou
    t = '電極を備え、前記基板は離間している装置。'
    assert [i['level'] for i in check_zenshou({1: t}, {1: []})] == ['error']
