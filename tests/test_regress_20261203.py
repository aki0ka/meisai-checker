# -*- coding: utf-8 -*-
"""2026-12-03 kijun_ledger 報告の回帰テスト。

1. 「前記回路基板並びに前記筐体」が「回路基板並び」に誤結合される。
2. 「一対の補強脚」→「前記補強脚」は「複数の」と同様に群先行 warning（error ではない）。
"""
from __future__ import annotations

from meisai_checker.patent.anaphora import check_zenshou


def _m3(t):
    return [i for i in check_zenshou({1: t}, {1: []}) if i['level'] in ('error', 'warning')]


def test_narabini_is_coordination():
    t = '回路基板と、筐体と、を備え、前記回路基板並びに前記筐体は金属製である装置。'
    assert _m3(t) == []


def test_ittsui_bare_zenshou_is_warning_not_error():
    t = '一対の補強脚を備え、前記補強脚は金属製である装置。'
    levels = [i['level'] for i in _m3(t)]
    assert levels == ['warning']


def test_ittsui_exact_match_ok():
    t = '一対の脚体を備え、前記一対の脚体は互いに平行である装置。'
    assert _m3(t) == []


def test_ittsui_warning_message_uses_ittsui():
    t = '一対の補強脚を備え、前記補強脚は金属製である装置。'
    msg = _m3(t)[0]['msg']
    assert '「一対の補強脚」（群）' in msg
    assert '前記一対の補強脚' in msg
    assert '複数の' not in msg


def test_fukusu_warning_message_unchanged():
    t = '複数の脚体を備え、前記脚体は金属製である装置。'
    assert '「複数の脚体」（群）' in _m3(t)[0]['msg']


def test_kei_suffix_kept_in_reference():
    """「照明光学系内」で導入し「該照明光学系の」で受けても語尾「系」が欠けない。"""
    t = '照明光学系内の位置に配置された変調器を備え、該照明光学系の光束を透過する装置。'
    assert _m3(t) == []
