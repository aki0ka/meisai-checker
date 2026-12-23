# -*- coding: utf-8 -*-
"""M2b: 他のサブコンビネーションに関する記載の告知の単体テスト。

test_extract_combination_elements:  内部構成要素抽出
test_check_other_device_internals:  他装置内部構成記述（独立項）
test_check_purpose_only:            用途限定のみ（独立項）
"""
from __future__ import annotations

import pytest

from meisai_checker.patent.subcombination import (
    check_other_device_internals,
    check_purpose_only,
    extract_combination_elements,
    noun_matches,
)
from meisai_checker.parser import (
    KIND_INDEPENDENT,
    classify_claims,
    parse_dependencies,
)


# ══════════════════════════════════════════════════════════
# ユーティリティ
# ══════════════════════════════════════════════════════════

def _make_inputs(claims_text: str):
    """claims_text = {番号: 本文} 形式の辞書を受け取り (claims, dep_map, kinds) を返す。"""
    claims = {int(k): v for k, v in claims_text.items()}
    dep_map = {
        num: [d for d in parse_dependencies(body) if d != num]
        for num, body in claims.items()
    }
    kinds = classify_claims(claims, dep_map)
    return claims, dep_map, kinds


# ══════════════════════════════════════════════════════════
# extract_combination_elements のテスト
# ══════════════════════════════════════════════════════════

class TestExtractCombinationElements:
    """内部コンビネーション要素の抽出ロジックをテストする。"""

    def test_basic_to_conjunction(self):
        """「AとBとを有する」パターン → [A, B]"""
        text = '圧縮部と展開部とを有するデータ処理装置。'
        result = extract_combination_elements(text)
        assert '圧縮部' in result
        assert '展開部' in result
        assert len(result) == 2

    def test_and_conjunction(self):
        """「AおよびBを備える」パターン → [A, B]"""
        text = '第一センサおよび第二センサを備えたシステム。'
        result = extract_combination_elements(text)
        assert len(result) == 2

    def test_three_elements(self):
        """「AとBとCとを有する」パターン → [A, B, C]"""
        text = 'サンプリング管と、検煙部と、制御部とを備えた煙感知器。'
        result = extract_combination_elements(text)
        assert len(result) == 3

    def test_complex_element_phrases(self):
        """各要素が複雑な修飾句を持つ場合 → 主名詞のみ抽出"""
        text = (
            '監視空間に敷設されたサンプリング管と、'
            '該サンプリング管を介してサンプリングエアを導入する検煙部と、'
            '該検煙部の煙検出レベルを判別する制御部とを備えた煙感知器。'
        )
        result = extract_combination_elements(text)
        # 主名詞（末尾名詞）が抽出される
        assert any('管' in e or 'サンプリング管' in e for e in result)
        assert any('検煙部' in e for e in result)
        assert any('制御部' in e for e in result)

    def test_external_connector_excluded(self):
        """外部構成（外部装置と通信する）は除外される。"""
        text = '外部サーバーと通信する通信部と記憶部とを有する装置。'
        result = extract_combination_elements(text)
        # 「外部サーバー」は除外され、内部構成のみ残る
        assert '外部サーバー' not in result

    def test_external_connection_verb(self):
        """「と接続する」「と連携する」等は外部構成として除外。"""
        text = '外部装置と接続するインターフェースと処理部とを有する装置。'
        result = extract_combination_elements(text)
        assert '外部装置' not in result

    def test_no_combo_verb_returns_empty(self):
        """コンビネーション動詞がない場合は空リストを返す。"""
        text = '特許請求の範囲において、発明が記載された装置。'
        result = extract_combination_elements(text)
        assert result == []

    def test_single_element_returns_empty(self):
        """要素が1個以下の場合は空リストを返す（コンビネーションでない）。"""
        text = '処理部を有する装置。'
        result = extract_combination_elements(text)
        assert result == []

    def test_karanaoru_pattern(self):
        """「からなる」パターン。"""
        text = 'センサAとセンサBとからなるシステム。'
        result = extract_combination_elements(text)
        assert len(result) == 2

    def test_output_unit_not_external(self):
        """「出力部」は _EXTERNAL_VERB_BASES に含まれる「出力」を接頭形態素に持つが、
        直後に「部」が続く複合語なので内部構成要素として正しく扱われる。"""
        text = 'センサと処理部と出力部とを備えた制御システム。'
        result = extract_combination_elements(text)
        assert len(result) == 3, f'expected 3 elements, got {result}'
        assert any('センサ' in e for e in result)
        assert any('処理部' in e for e in result)
        assert any('出力部' in e for e in result)

    def test_input_output_units_internal(self):
        """入力部・出力部はサ変語幹「入力」「出力」を含むが内部構成として扱われる。"""
        text = '入力部と処理部と出力部とを有する情報処理装置。'
        result = extract_combination_elements(text)
        assert len(result) == 3, f'expected 3 elements, got {result}'


# ══════════════════════════════════════════════════════════
# noun_matches のテスト
# ══════════════════════════════════════════════════════════

class TestNounMatches:
    def test_exact_match(self):
        assert noun_matches('圧縮部', '圧縮部') is True

    def test_suffix_match(self):
        """ref_noun が combo_elem を末尾に含む（修飾語付き参照）。"""
        assert noun_matches('圧縮部', '高性能圧縮部') is True

    def test_prefix_match(self):
        """combo_elem が ref_noun を末尾に含む（略称参照）。"""
        assert noun_matches('高性能圧縮部', '圧縮部') is True

    def test_no_match(self):
        assert noun_matches('圧縮部', '展開部') is False

    def test_short_ref_no_false_positive(self):
        """2文字未満のref_nounでは末尾マッチを行わない。"""
        assert noun_matches('圧縮部', '部') is False


# ══════════════════════════════════════════════════════════
# check_other_device_internals のテスト（M2c-A）
# ══════════════════════════════════════════════════════════

class TestCheckOtherDeviceInternals:
    """M2c-A: 独立項において他装置の内部構成が記述されているケース。"""

    def _kinds_independent(self, nums):
        from meisai_checker.parser import KIND_INDEPENDENT
        return {n: KIND_INDEPENDENT for n in nums}

    # ── 検出すべきケース ──

    def test_server_internals_in_device_claim(self):
        """パターンA: サーバBの内部構成を情報処理装置Aのクレームに記述。"""
        body = (
            'サーバ装置Bと通信可能な情報処理装置Aであって、'
            '前記サーバ装置Bは、データベースとクエリ処理部とを有し、'
            '前記情報処理装置Aは、送信部を備える、'
            '情報処理装置A。'
        )
        claims = {1: body}
        kinds = self._kinds_independent([1])
        issues = check_other_device_internals(claims, kinds)
        assert len(issues) == 1
        assert issues[0]['check'] == 'subcombination_other_internals'
        assert issues[0]['level'] == 'info'
        assert '4.1.2' in issues[0]['msg']
        assert 'サーバ装置B' in issues[0]['msg'] or 'サーバ' in issues[0]['msg']

    def test_cloud_server_internals_in_program_claim(self):
        """パターンD: クラウドサーバの機械学習モデル記述をプログラムクレームに記述。"""
        body = (
            'クラウドサーバHに接続されるスマートフォン用アプリケーションプログラムであって、'
            '前記クラウドサーバHは、機械学習モデルを保有し、'
            'コンピュータに、前記クラウドサーバHへユーザ入力を送信するステップを実行させるプログラム。'
        )
        claims = {1: body}
        kinds = self._kinds_independent([1])
        issues = check_other_device_internals(claims, kinds)
        assert len(issues) == 1

    # ── 検出しないケース ──

    def test_main_subject_self_reference_not_flagged(self):
        """発明主体自身への「は〜を備える」は検出しない。"""
        body = (
            '処理部と記憶部とを有する情報処理装置Aであって、'
            '前記情報処理装置Aは、表示部をさらに備える、'
            '情報処理装置A。'
        )
        claims = {1: body}
        kinds = self._kinds_independent([1])
        issues = check_other_device_internals(claims, kinds)
        assert issues == []

    def test_internal_component_not_flagged(self):
        """内部構成要素（処理部）への記述は検出しない。"""
        body = (
            '処理部と記憶部とを有するデータ処理装置であって、'
            '前記処理部は、演算ユニットとレジスタとを備える、'
            'データ処理装置。'
        )
        claims = {1: body}
        kinds = self._kinds_independent([1])
        issues = check_other_device_internals(claims, kinds)
        assert issues == []

    def test_dependent_claim_not_checked(self):
        """従属項は対象外。"""
        from meisai_checker.parser import KIND_SINGLE_DEP
        body = (
            '請求項１に記載の装置において、'
            '前記サーバBは、追加モジュールを有する装置。'
        )
        claims = {2: body}
        kinds = {2: KIND_SINGLE_DEP}
        issues = check_other_device_internals(claims, kinds)
        assert issues == []


# ══════════════════════════════════════════════════════════
# check_purpose_only のテスト（M2c-C）
# ══════════════════════════════════════════════════════════

class TestCheckPurposeOnly:
    """M2c-C: 独立項において用途限定のみの他システム参照があるケース。"""

    def _kinds_independent(self, nums):
        from meisai_checker.parser import KIND_INDEPENDENT
        return {n: KIND_INDEPENDENT for n in nums}

    # ── 検出すべきケース ──

    def test_karanaoru_system_youto(self):
        """「〜からなるシステムに用いられる」→ 検出。"""
        body = (
            'スマートフォンEおよびクラウドサーバFからなるシステムに用いられる'
            'エッジコンピューティング装置Gであって、'
            '演算処理部と通信インターフェースとを備えるエッジコンピューティング装置G。'
        )
        claims = {1: body}
        kinds = self._kinds_independent([1])
        issues = check_purpose_only(claims, kinds)
        assert len(issues) == 1
        assert issues[0]['check'] == 'subcombination_purpose_only'
        assert issues[0]['level'] == 'info'
        assert 'エッジコンピューティング装置G' in issues[0]['msg']

    def test_kousei_system_notameno(self):
        """「〜で構成されるシステムのための」→ 検出。"""
        body = (
            'サーバとクライアントとで構成されるシステムのための'
            '情報処理方法であって、データを送信するステップを含む情報処理方法。'
        )
        claims = {1: body}
        kinds = self._kinds_independent([1])
        issues = check_purpose_only(claims, kinds)
        assert len(issues) == 1

    # ── 検出しないケース ──

    def test_no_system_reference(self):
        """システム参照がない通常の装置クレーム → 検出しない。"""
        body = '処理部と記憶部とを有するデータ処理装置。'
        claims = {1: body}
        kinds = self._kinds_independent([1])
        issues = check_purpose_only(claims, kinds)
        assert issues == []

    def test_dependent_claim_not_checked(self):
        """従属項は対象外。"""
        from meisai_checker.parser import KIND_SINGLE_DEP
        body = (
            '請求項１に記載の装置において、'
            '前記からなるシステムに用いられる装置。'
        )
        claims = {2: body}
        kinds = {2: KIND_SINGLE_DEP}
        issues = check_purpose_only(claims, kinds)
        assert issues == []


# ── 改行後の字下げ（全角空白）が「と、」直後の名詞判定を妨げる誤検知 ──

_INDENT_CLAIM = (
    "携帯型のトレイと、\n"
    "　発酵槽及び前記トレイと{w}可能に接続された焼成炉と、を備え、\n"
    "　前記焼成炉は、発酵情報を送信する焼成制御部を備え、\n"
    "　前記トレイは、前記発酵情報を表示する状態表示部を備える、\n"
    "　パン製造システム。"
)


@pytest.mark.parametrize("w", ["通信", "連携", "搬送"])
def test_indent_after_to_comma_keeps_element(w):
    """「トレイと、」の次行が全角空白で始まっても「トレイ」を構成要素に含める。"""
    from meisai_checker.patent.subcombination import (
        check_other_device_internals, extract_combination_elements)
    body = _INDENT_CLAIM.format(w=w)
    assert "トレイ" in extract_combination_elements(body)
    assert check_other_device_internals({1: body}, {1: KIND_INDEPENDENT}) == []


def test_system_preamble_is_not_internal_component():
    """「…システムに用いられる」前置きのサーバは相手側。内部構成とみなさない。"""
    body = (
        'スマートフォンおよびサーバからなるシステムに用いられる端末装置であって、'
        '前記サーバに接続される通信部を備え、'
        '前記サーバは、データベースを有する、端末装置。'
    )
    issues = check_other_device_internals({1: body}, {1: KIND_INDEPENDENT})
    assert any('「サーバ」' in i['msg'] for i in issues)


@pytest.mark.parametrize('body', [
    # 相手として現れない語（データ・部品）
    '画像データを記憶する記憶部を備え、前記画像データは、ヘッダ部を有する、情報処理装置。',
    # システムの請求項では通信相手も構成要素
    '情報端末と、前記情報端末へ送信する管理装置と、を備え、前記情報端末は、表示部を有する、管理システム。',
])
def test_non_counterpart_internals_not_notified(body):
    assert check_other_device_internals({1: body}, {1: KIND_INDEPENDENT}) == []
