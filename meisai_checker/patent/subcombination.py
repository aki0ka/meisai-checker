# -*- coding: utf-8 -*-
"""M2b: 他のサブコンビネーションに関する記載の告知（info）

サブコンビネーション（組み合わされる装置・工程の発明）の請求項に、
相手側（他のサブコンビネーション）の事項が書かれている箇所を知らせる。

その事項が本体の構造・機能等を特定しなければ、発明の認定上は意味を持たない
ものと扱われる（審査基準第III部第2章第4節4.1.2）。特定するかどうかは技術常識で
決まり形式からは判定できないため、断定せず info にとどめる。

なお、親請求項の内部構成要素の一部だけを限定する従属項は、この問題ではないので
対象にしない。
"""
from __future__ import annotations

import re
from typing import Any

from ..parser import KIND_INDEPENDENT
from ..tokenizer import (
    _is_formal_noun_tok,
    _is_noun_tok,
    _noun_after_zenshou,
    _noun_span,
    _span_to_str,
    _tokenize,
)

# ══════════════════════════════════════════════════════════
# 定数
# ══════════════════════════════════════════════════════════

# コンビネーション動詞の基本形（内部構成要素列の末尾に来る動詞）
# surf が活用形になることがあるため base フィールドでマッチングする
_COMBO_VERB_BASES = frozenset({
    '有する', '備える', '含む', '具備する', '具える',
})

# 外部構成を示す動詞語幹（これらのサ変動詞の直前の「と」は外部構成接続子）
_EXTERNAL_VERB_BASES = frozenset({
    '通信', '接続', '連携', '連動', '協調', '相互作用',
    '送信', '受信', '入力', '出力', '取得', '提供',
    '接触', '連結', '結合', '統合', '送受信', '交換',
    '接合', '嵌合', '係合', '当接', '係止',
})

# 他装置の内部構成を示すサ変動詞語幹（「を保有し」「を搭載し」等）
# 「を[語幹]し/する」パターンでも内部構成記述として検出する
_SAHEN_INTERNAL_NOUNS = frozenset({
    '保有', '搭載', '内蔵', '格納', '収容', '収納', '実装', '内包',
})

# ══════════════════════════════════════════════════════════
# 内部ヘルパー
# ══════════════════════════════════════════════════════════

def _get_segment_head_noun(toks: list[dict]) -> str:
    """トークン列から末尾の主名詞（ヘッド名詞）を抽出する。

    日本語は主要部が末尾に来る（head-final）ため、
    セグメント末尾の連続名詞ブロックがその要素の主名詞となる。

    例:
      「監視空間に敷設されたサンプリング管」→ 「サンプリング管」
      「検煙部」（分解トークン: 検・煙・部）→ 「検煙部」
      「第一センサ」→ 「第一センサ」（接頭辞も含む）

    アルゴリズム:
      1. 後ろから走査して最初の名詞トークンを見つける（1文字でも対象）
      2. そのトークンの前に連続する名詞トークンがあれば先頭まで遡る
      3. 先頭位置から _noun_span で前方に名詞句を収集して返す
      4. _noun_span が2文字未満しか返せない場合はフォールバックで結合
    """
    n = len(toks)
    for i in range(n - 1, -1, -1):
        t = toks[i]
        if not (_is_noun_tok(t) and not _is_formal_noun_tok(t)):
            continue

        # 名詞ブロックの先頭まで遡る（接頭辞・接尾辞・名詞を含む連続ブロック）
        span_start = i
        while span_start > 0:
            prev = toks[span_start - 1]
            if _is_noun_tok(prev) and not _is_formal_noun_tok(prev):
                span_start -= 1
            else:
                break

        # span_start から前方に名詞句を取得
        span = _noun_span(toks, span_start)
        s = _span_to_str(span)
        if len(s) >= 2:
            return s

        # _noun_span が取れない場合のフォールバック: span_start から i までを結合
        raw = ''.join(tok['surf'] for tok in toks[span_start:i + 1])
        if len(raw) >= 2:
            return raw

    return ''


def _is_external_connector(toks: list[dict], to_idx: int) -> bool:
    """「と」トークン（to_idx）が外部構成の接続子かどうかを判定する。

    外部構成の「と」は装置の内部構成要素どうしを列挙するのではなく、
    装置が外部エンティティと連携・通信等する関係を示す。

    判定条件（いずれかを満たすと外部構成と判断）:
      (A) 「と」の直後（読点スキップ後）が動詞 → 「外部装置と通信する」
      (B) 「と」の直後がサ変動詞語幹（外部動詞リスト内）
          → 「外部装置と通信」のような名詞止め
      (C) 「と」の直前がサ変動詞語幹（外部動詞リスト内）
          → 「通信と接続」のような外部動詞の列挙
      (D) 「と」の直後が「の」+名詞 で、その名詞が外部動詞語幹
          → 「外部サーバーとの接続」
    """
    n = len(toks)
    j = to_idx + 1

    # 読点スキップ
    while j < n and toks[j]['surf'] in ('、', ',', '，'):
        j += 1

    if j >= n:
        return False

    next_t = toks[j]

    # (A) 直後が動詞
    if next_t['pos'] == '動詞':
        return True

    # (B) 直後が外部動詞語幹（サ変可能名詞）
    # ただし「と出力部と」のように後続に名詞・接尾辞が続く複合語の場合は除外
    # 例: 「出力部」→ 出力(サ変可能)+部(名詞) → 複合語 → 内部構成要素
    if (next_t['pos'] == '名詞'
            and next_t.get('pos2') == 'サ変可能'
            and next_t['surf'] in _EXTERNAL_VERB_BASES):
        k = j + 1
        if k < n and toks[k]['pos'] in ('名詞', '接尾辞'):
            pass  # 複合語（出力部・通信手段等）→ 外部ではない
        else:
            return True

    # (C) 直前が外部動詞語幹
    if to_idx > 0:
        prev_t = toks[to_idx - 1]
        if (prev_t['pos'] == '名詞'
                and prev_t.get('pos2') == 'サ変可能'
                and prev_t['surf'] in _EXTERNAL_VERB_BASES):
            return True

    # (D) 直後が「の」で、「の」の次が外部動詞語幹
    if next_t['surf'] == 'の' and j + 1 < n:
        after_no = toks[j + 1]
        if (after_no['pos'] == '名詞'
                and after_no.get('pos2') == 'サ変可能'
                and after_no['surf'] in _EXTERNAL_VERB_BASES):
            return True

    return False


def _find_combo_pos(toks: list[dict]) -> int:
    """コンビネーション動詞「を有する/備える/含む」の「を」の位置を返す。

    活用形（備えた・含んだ等）も検出するため surf ではなく base フィールドでマッチする。
    「からなる」は「から」の位置を返す。見つからない場合は -1。
    """
    positions = _find_all_combo_positions(toks)
    return positions[0] if positions else -1


def _find_all_combo_positions(toks: list[dict]) -> list[int]:
    """すべてのコンビネーション動詞「を有する/備える/含む」の「を」位置を返す。

    複数の「を備え」に対応。例：
      「AとBを備え、CとDを備え」→ [最初の「を」の位置, 次の「を」の位置]
    """
    positions: list[int] = []
    n = len(toks)
    for i in range(n - 1):
        if toks[i]['surf'] == 'を':
            # base フィールドでコンビネーション動詞を確認（活用形に対応）
            next_base = toks[i + 1].get('base', toks[i + 1]['surf'])
            if next_base in _COMBO_VERB_BASES:
                positions.append(i)
        if toks[i]['surf'] == 'から' and toks[i + 1]['surf'] in ('なる', 'なっ', 'なり'):
            positions.append(i)
    return positions



# ══════════════════════════════════════════════════════════
# 公開 API
# ══════════════════════════════════════════════════════════

# 「と」の直後で読み飛ばすトークン（読点・改行後の字下げ等の空白）
_SKIP_AFTER_TO = frozenset({'、', ',', '，', '\u3000', ' ', '\n', '\t'})


def extract_combination_elements(parent_text: str) -> list[str]:
    """親クレームから「内部構成」のコンビネーション要素（主名詞）を抽出する。

    対象パターン:
      「[A]と（、）[B]と（、）...（を有する）」
      「[A]および[B]を備える」
      「[A]ならびに[B]を含む」

    複数の「を備え/有し/含む」に対応（例：「AとBを備え、CとDを備え」）
    外部構成（「外部装置と通信する」等）は除外する。

    Returns:
        内部構成要素の主名詞リスト。2個未満の場合は空リストを返す。
    """
    toks = _tokenize(parent_text)
    n = len(toks)

    # すべてのコンビネーション動詞位置を取得
    combo_positions = _find_all_combo_positions(toks)
    if not combo_positions:
        return []

    # 各セグメント（各「を備え」の前まで）で要素を抽出
    elements: list[str] = []
    seg_start = 0

    for combo_pos in combo_positions:
        preamble_end = combo_pos
        i = seg_start

        while i < preamble_end:
            t = toks[i]

            # ── 「および」「及び」「ならびに」「並びに」「又は」「または」「若しくは」「もしくは」→ 内部構成の接続詞（確実） ──
            if t['surf'] in ('および', '及び', 'ならびに', '並びに', '又は', 'または', '若しくは', 'もしくは'):
                seg_toks = toks[seg_start:i]
                head = _get_segment_head_noun(seg_toks)
                if head and len(head) >= 2:
                    elements.append(head)
                seg_start = i + 1

            # ── 「と」（助詞）→ 内部/外部を判定 ──
            elif t['surf'] == 'と' and t['pos'] == '助詞':

                # 外部構成の「と」はスキップ
                if _is_external_connector(toks, i):
                    seg_start = i + 1
                    while seg_start < preamble_end and toks[seg_start]['surf'] in _SKIP_AFTER_TO:
                        seg_start += 1
                    i = seg_start
                    continue

                # 「と」の直後（読点スキップ後）を確認
                j = i + 1
                while j < preamble_end and toks[j]['surf'] in _SKIP_AFTER_TO:
                    j += 1

                if j < preamble_end:
                    next_t = toks[j]

                    # 直後が名詞 → 内部構成の列挙「と」
                    if _is_noun_tok(next_t) and not _is_formal_noun_tok(next_t):
                        seg_toks = toks[seg_start:i]
                        head = _get_segment_head_noun(seg_toks)
                        if head and len(head) >= 2:
                            elements.append(head)
                        seg_start = j
                        i = j
                        continue

                    # 直後が「を」→「とを有する」パターン（最後の要素の区切り）
                    elif next_t['surf'] == 'を':
                        seg_toks = toks[seg_start:i]
                        head = _get_segment_head_noun(seg_toks)
                        if head and len(head) >= 2:
                            elements.append(head)
                        seg_start = i + 1

            i += 1

        # 最後のセグメント（combo_pos の直前まで）
        last_seg = toks[seg_start:preamble_end]
        last_head = _get_segment_head_noun(last_seg)
        if last_head and len(last_head) >= 2:
            elements.append(last_head)

        # 次のセグメント開始位置を設定（「を動詞」の直後）
        seg_start = combo_pos + 2  # 「を」と動詞をスキップ

    # 重複除去（順序保持）
    seen: set[str] = set()
    unique: list[str] = []
    for e in elements:
        if e not in seen:
            seen.add(e)
            unique.append(e)

    return unique if len(unique) >= 2 else []


def noun_matches(combo_elem: str, ref_noun: str) -> bool:
    """コンビネーション要素名と参照名詞が一致するか判定する。

    - 完全一致
    - ref_noun の末尾が combo_elem と一致（修飾語付き参照の場合）
      例: combo_elem=「サンプリング管」, ref=「高感度サンプリング管」→ 一致
    - combo_elem の末尾が ref_noun と一致（略称の場合）
      例: combo_elem=「高感度サンプリング管」, ref=「サンプリング管」→ 一致
    """
    if combo_elem == ref_noun:
        return True
    if len(combo_elem) >= 3 and ref_noun.endswith(combo_elem):
        return True
    if len(ref_noun) >= 3 and combo_elem.endswith(ref_noun):
        return True
    return False


# ══════════════════════════════════════════════════════════
# M2c: 独立項における他装置記述（パターンA/D・C）
# ══════════════════════════════════════════════════════════

def _extract_main_subject(body: str) -> str:
    """請求項末尾の発明主体（名詞句）を抽出する。

    日本語特許独立項は末尾に発明主体の名詞句が来る（head-final）ため、
    _get_segment_head_noun でトークン列末尾の名詞群を取得する。
    """
    toks = _tokenize(body)
    return _get_segment_head_noun(toks)


def _extract_passive_agent_elements(toks: list[dict]) -> list[str]:
    """「ＮによりＭが被覆された」等、受動態の動作主導入パターンを検出し、
    動作主Ｎ（内部構成要素の候補）のリストを返す。

    extract_combination_elements が対象とする列挙構文（Ａと、Ｂと、を備える）
    には現れない構成要素の導入パターンを補足するための補助関数。
    M2c-Aの内部構成要素除外リストの補強にのみ用いる。
    """
    elements: list[str] = []
    n = len(toks)
    for i, t in enumerate(toks):
        # 「に」＋「より」（base: 因る）＝「により」
        if not (t['pos'] == '助詞' and t['surf'] == 'に'
                and i + 1 < n and toks[i + 1].get('base') == '因る'):
            continue

        # 動作主 NP1：「に」の直前まで名詞句を遡って取得
        j = i - 1
        while j >= 0 and _is_noun_tok(toks[j]) and not _is_formal_noun_tok(toks[j]):
            j -= 1
        span_start = j + 1
        if span_start >= i:
            continue
        np1 = _span_to_str(toks[span_start:i])
        if len(np1) < 2:
            continue

        # 「により」以降、次の読点/句点までに「が＋受身助動詞（れる）」があるか確認
        k = i + 2
        found_passive = False
        while k < n and toks[k]['surf'] not in ('。', '、', '，'):
            if toks[k]['pos'] == '助詞' and toks[k]['surf'] == 'が':
                m = k + 1
                while m < n and toks[m]['surf'] not in ('。', '、', '，'):
                    if toks[m]['pos'] == '助動詞' and toks[m].get('base') == 'れる':
                        found_passive = True
                        break
                    m += 1
                break
            k += 1
        if found_passive:
            elements.append(np1)
    return elements


def _find_other_device_internals(
    body: str,
    main_subj: str,
    internal_components: list[str],
) -> list[str]:
    """「前記X（は|が）〜を有し/備え」パターンで X が発明主体・内部構成要素でない箇所を返す。

    内部構成要素（extract_combination_elements で抽出済み）に含まれる要素は
    誤検知防止のため除外する。
    """
    toks = _tokenize(body)
    n = len(toks)
    hits: list[str] = []

    for i, t in enumerate(toks):
        if t['surf'] not in ('前記', '上記'):
            continue

        noun, _, noun_end_char = _noun_after_zenshou(toks, i)
        if not noun or len(noun) < 2:
            continue

        # 発明主体 → スキップ
        if noun_matches(main_subj, noun):
            continue

        # 内部構成要素 → スキップ
        if any(noun_matches(comp, noun) for comp in internal_components):
            continue

        # 名詞句終端後のトークンへ進む
        j = i + 1
        while j < n and toks[j]['end'] <= noun_end_char:
            j += 1
        while j < n and toks[j]['pos'] in ('接尾辞', '接頭辞'):
            j += 1

        if j >= n or toks[j]['surf'] not in ('は', 'が'):
            continue

        particle = toks[j]['surf']

        # 「が」は関係節・条件節でも使われるため係り受けなしには役割を確定できない。
        # 「は」は主節の主語マーカーとして使われることがほとんどのため文末まで走査する。
        # 「が」の場合は読点（、）または条件節マーカーで走査を打ち切る（短距離限定）。
        # ただし「前記Xが、〜を有する」のように「が」直後の読点はスタイル上の句読点のため
        # スキップして走査を継続する。
        _CONDITIONAL_MARKERS = frozenset({'場合', 'とき', 'であれば', 'ならば', 'なら', '際'})

        k = j + 1
        # 「が」直後の読点はスタイル上のものとしてスキップ
        if particle == 'が' and k < n and toks[k]['surf'] in ('、', '，'):
            k += 1
        found = False
        while k < n and toks[k]['surf'] not in ('。', '．'):
            surf = toks[k]['surf']
            if particle == 'が' and (surf in ('、', '，') or surf in _CONDITIONAL_MARKERS):
                break
            if surf == 'を' and k + 1 < n:
                next_tok = toks[k + 1]
                next_base = next_tok.get('base', next_tok['surf'])
                matched = next_base in _COMBO_VERB_BASES
                if not matched and next_tok['surf'] in _SAHEN_INTERNAL_NOUNS:
                    matched = True
                if matched:
                    found = True
                    break
            k += 1
        if found and noun not in hits:
            hits.append(noun)

    return hits


def _ignored_notice(main_subj: str) -> str:
    """本体を特定しない記載が認定上どう扱われるかの説明文。"""
    return (
        f'「{main_subj}」の構造・機能を特定しない場合、'
        f'発明の認定上は意味を持たないものと扱われます'
        f'（審査基準第III部第2章第4節4.1.2）。'
        f'限定を意図するなら、本体側の構成や動作として書いてください。'
    )


def _internal_components(body: str) -> list[str]:
    """請求項の内部構成要素。「…システムに用いられる」までの前置きは除く。

    前置きの「サーバからなるシステム」は相手側の列挙であり、本体の構成ではない。
    """
    m = _PURPOSE_ONLY_PAT.search(body)
    if m:
        body = body[m.end():]
    elements = extract_combination_elements(body)
    return elements + [
        e for e in _extract_passive_agent_elements(_tokenize(body))
        if e not in elements
    ]


# 本体とやり取りする相手（通信・接続・装着の相手）としての現れ方
_COUNTERPART_TAIL = (
    r'(?:(?:に|へ|から)[^、。]{0,15}?(?:送信|受信|接続|装着|通信|取り付け)'
    r'|と[^、。]{0,6}?(?:通信|接続|連携))'
)


def _is_counterpart(body: str, noun: str) -> bool:
    """noun が本体の通信・接続・装着の相手として書かれているか。"""
    return re.search(re.escape(noun) + _COUNTERPART_TAIL, body) is not None


def check_other_device_internals(
    claims: dict[int, str],
    kinds: dict[int, str],
) -> list[dict[str, Any]]:
    """M2c-A: 独立項において発明主体以外の装置の内部構成を記述している場合に知らせる。

    「前記サーバBは、データベースとクエリ処理部とを有し」のように
    発明主体でも内部構成要素でもない装置の内部構成が記述されている場合が対象。
    """
    issues: list[dict] = []

    for num in sorted(claims.keys()):
        if kinds.get(num) != KIND_INDEPENDENT:
            continue

        body = claims[num]
        main_subj = _extract_main_subject(body)
        if not main_subj or len(main_subj) < 2:
            continue
        # システムの請求項では通信相手もシステムの構成要素なので対象外
        if main_subj.endswith('システム'):
            continue

        internal_components = _internal_components(body)
        hits = _find_other_device_internals(body, main_subj, internal_components)

        # 相手として現れない語（データ・内部の部品等）は告知しない（見逃しより確実さを優先）
        for other_device in (h for h in hits if _is_counterpart(body, h)):
            issues.append({
                'claim': num,
                'level': 'info',
                'check': 'subcombination_other_internals',
                'msg': (
                    f'請求項{num}：「{other_device}」（他のサブコンビネーション）の'
                    f'内部構成についての記載です。'
                    + _ignored_notice(main_subj)
                    + '条件節・関係節を含む場合は誤検知の可能性があります。'
                ),
            })

    return issues


# 用途限定のみのパターン（パターンC）
_PURPOSE_ONLY_PAT = re.compile(
    r'(?:からなる|を含む|により構成される|で構成される|から構成される)'
    r'(?:システム|ネットワーク|装置群|環境|プラットフォーム)'
    r'(?:に用いられる|に使用される|のための|に適用される'
    r'|において用いられる|において使用される)',
    re.UNICODE,
)


def check_purpose_only(
    claims: dict[int, str],
    kinds: dict[int, str],
) -> list[dict[str, Any]]:
    """M2c-C: 独立項において用途限定のみの他サブコンビネーション参照を検出する。

    パターンC（審査基準第II部第2章第3節4.2）:
      「スマートフォンとサーバとからなるシステムに用いられる装置」のように
      他のサブコンビネーション群への参照が用途限定にとどまり、
      発明主体の構造・機能を何ら特定しない可能性を知らせる。
    """
    issues: list[dict] = []

    for num in sorted(claims.keys()):
        if kinds.get(num) != KIND_INDEPENDENT:
            continue

        body = claims[num]
        for m in _PURPOSE_ONLY_PAT.finditer(body):
            matched = m.group(0)
            issues.append({
                'claim': num,
                'level': 'info',
                'check': 'subcombination_purpose_only',
                'msg': (
                    f'請求項{num}：「{matched}」は他のサブコンビネーションを'
                    f'用途として挙げる記載です。'
                    + _ignored_notice(_extract_main_subject(body))
                ),
            })

    return issues
