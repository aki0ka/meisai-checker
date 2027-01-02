# -*- coding: utf-8 -*-
"""M3: 前記・当該の照応詞チェック（特許法第36条6項2号関連）。

依存: tokenizer.py（MeCab/fugashi 必須）
"""

from __future__ import annotations
import re

from ..tokenizer import (
    _tokenize,
    _noun_span,
    _span_to_str,
    _collect_defined_nouns,
    _without_purpose,
    _is_purpose_suffix,
    _collect_distributive_refs,
    _find_dearu_defs,
    _scan_first_seen_as_plural,
    _noun_after_zenshou,
    _found_in_scope,
    _found_in_scope_ex,
    _get_title_noun_start,
    _PAREN_PAT,
    _ZENSHOU_WORDS,
    _TOUGAI_WORDS,
    _LOC_SUFFIXES_BOUNDARY,
    _LEADING_QUANT_PREFIXES,
)

# 従属項引用句パターン（独立導入ではなく依存参照）
# 亜種: に記載の（標準）・記載の（に省略）・に記載される・に記載した・に示した・に係る
_CLAIM_REF_PAT = re.compile(
    r'請求項.{1,25}'
    r'(?:に記載の|に記載される|に記載した|記載の|に示した|に係る)'
    r'.{0,5}'
)

# 「前記/上記/当該/該 + (量化子) + noun」パターン検出用
# 例: 前記各N, 前記複数のN, 上記すべてのN など
_ZENSHOU_QUANT_PRE_PAT = re.compile(
    r'(?:前記|上記|当該|該)(?:各|複数の|すべての|全ての|それぞれの|多数の|少数の)?$'
)

# 照応詞の直前に置かれた量化修飾語（「複数の前記X」型）の表層パターン。
# 語彙集合（_QUANT_MODS）だけでは以下を取りこぼすため、トークン境界に
# 揃えた表層マッチで補う：
#   ・「夫々」「其々」：MeCabが「夫」＋「々」（補助記号）に分割する
#   ・「複数個」「多数個」：「複数」＋「個」の2トークンになる
#   ・「２つ」「三個」「数本」：数詞＋助数詞接尾辞
_QUANT_PREFIX_SURF_PAT = re.compile(
    r'(?:各々|夫々|其々|おのおの|それぞれ'
    r'|複数個?|多数個?|少数|全て|すべて|全部|一部|双方|両方|各'
    r'|[0-9０-９一二三四五六七八九十百幾数]+(?:つ|個|本|台|枚|組|対|群|以上|以下))$'
)

# 「それぞれ／各々」等は群参照の量化子（複数・全て等）と異なり、分配を表す
# 演算子であるため正しい語順は後置（「前記Xのそれぞれ」）。前置の
# 「それぞれの前記X」を群参照と同じ文言（「前記それぞれのX」等）で
# 書き換え提案すると、不自然な日本語（「前記それぞれの」）や
# それぞれの二重表記（「前記それぞれのXのそれぞれ」）になってしまうため、
# この集合に該当する場合は専用の書き換え提案を出す。
_DISTRIB_QUANT_WORDS = {'それぞれ', '各々', '夫々', '其々', 'おのおの'}

def _quant_prefix_before(tokens, i):
    """tokens[i]（照応詞）の直前が「量化修飾語＋の」なら、その表層を返す。

    「複数の前記端末」→ "複数"、「２つの前記端末」→ "２つ"、
    「夫々の前記端末」→ "夫々"。該当しなければ None。

    トークン境界に揃えた部分文字列にのみ fullmatch をかけ、
    「総数の前記X」のような語中一致を拾わないようにする。
    """
    if i < 2 or tokens[i - 1]['surf'] != 'の':
        return None
    for k in range(max(0, i - 5), i - 1):
        cand = ''.join(t['surf'] for t in tokens[k:i - 1])
        if _QUANT_PREFIX_SURF_PAT.fullmatch(cand):
            return cand
    return None

def _distrib_has_domain(tokens, i, quant):
    """「Nのそれぞれの前記X」型か。quant（分配語）の直前が「名詞＋の」ならTrue。"""
    k = i - 1  # 'の'
    j = k
    while j > 0 and ''.join(t['surf'] for t in tokens[j:k]) != quant:
        j -= 1
        if k - j > 4:
            return False
    return (j >= 2 and tokens[j - 1]['surf'] == 'の'
            and tokens[j - 2].get('pos', '').startswith('名詞'))

# 請求項前文の候補パターン（"…であって"/"…において" の後）
# 実装では末尾名詞との繰り返しを確認して判定
_PREAMBLE_CANDIDATE_PAT = re.compile(r'(?<!も)(?<!ステップ)(?:であって|において)[、,]')

# 複合位置語（2文字以上）：「基板直下」→「基板」+「直下」のように名詞境界を侵害するケース
_LOC_COMPOUND = ['直下', '近傍', '直上', '直前', '直後', '付近', '周辺', '周囲', '近傍部', '周り']


def _strip_loc_suffix(noun: str) -> str:
    """位置接尾辞を除去した基底名詞を返す。

    例: 「土台側」→「土台」、「範囲内」→「範囲」、「走査線上」→「走査線」
    複合位置語の場合も処理：「基板直下」→「基板」
    MeCabが接尾辞品詞として認識した場合のみ除去する（区間・期間等を誤除去しない）。
    """
    if not noun:
        return noun

    # 複合位置語（2文字以上）を優先チェック
    for loc_compound in _LOC_COMPOUND:
        if noun.endswith(loc_compound):
            return noun[:-len(loc_compound)]

    # 単純な位置接尾辞（1文字）: 助詞「に」を後置した分離位置確認
    # 「noun + に」をトークナイズし、「に」直前が loc_suffix の単独1文字トークンであれば除去。
    # 「区間」「期間」等は「区間に」→[区間(名詞),に]で区間が2文字トークンになるため除去しない。
    # 「土台側」は「土台側に」→[土台,側(1文字),に]で側が単独トークンになるため除去する。
    # 「ノード間」等の「間」は単独で新しい談話参照子を形成しうるため除去対象外。
    for loc_suffix in _LOC_SUFFIXES_BOUNDARY:
        if noun.endswith(loc_suffix):
            toks = _tokenize(noun + 'に')
            if (len(toks) >= 2
                    and toks[-2]['surf'] == loc_suffix
                    and toks[-1]['surf'] == 'に'):
                return noun[:-len(loc_suffix)]
            break  # 末尾文字は一致したが単独トークンでない → 除去しない

    return noun


def get_all_ancestors(num, dep_map, _cache=None, _visiting=None):
    """指定請求項の全祖先（直接・間接の従属元）を再帰的に収集する。

    誤記載等で従属関係に循環がある場合でも無限再帰に陥らないよう、
    探索中の経路（_visiting）を追跡し循環を検出したら打ち切る。
    """
    if _cache is None:
        _cache = {}
    if num in _cache:
        return _cache[num]
    if _visiting is None:
        _visiting = set()
    if num in _visiting:
        return set()
    _visiting = _visiting | {num}
    ancestors = set()
    for d in dep_map.get(num, []):
        ancestors.add(d)
        ancestors |= get_all_ancestors(d, dep_map, _cache, _visiting)
    _cache[num] = ancestors
    return ancestors


def _scope_tokens_for_parent(parent, dep_map, claim_tokens, cache, _scope_cache=None):
    """親請求項1つのフルスコープ（親＋その全祖先）のトークンリストを返す。

    claim_tokens: プリトークナイズ済みの dict[int, list[token]]
    _scope_cache: 親ごとの結果キャッシュ（呼び出し元が渡す）
    """
    if _scope_cache is not None and parent in _scope_cache:
        return _scope_cache[parent]
    anc = get_all_ancestors(parent, dep_map, cache)
    toks = []
    for a in sorted(anc | {parent}):
        toks += claim_tokens.get(a, [])
    if _scope_cache is not None:
        _scope_cache[parent] = toks
    return toks


def _extract_final_noun(tokens):
    """請求項末尾の発明種類名詞を抽出。例：「装置」「システム」「方法」など。"""
    if not tokens:
        return None
    # 末尾から逆順に最初の名詞を探す（助詞や句読点を除外）
    for i in range(len(tokens) - 1, -1, -1):
        t = tokens[i]
        if t['pos'] == '名詞' and len(t['surf']) >= 2:
            return t['surf']
    return None


def _bare_claims_tokenized(noun, scope_body_items, precomputed_defined=None):
    """nounが照応詞なしで出現する請求項番号のセットを返す。

    scope_body_items: dict[claim_num, (tokens, claim_text)]
    precomputed_defined: dict[claim_num, dict] — _collect_defined_nouns の結果キャッシュ
    """
    found_in = set()
    for claim_num, (body_toks, body_text) in scope_body_items.items():
        if precomputed_defined is not None and claim_num in precomputed_defined:
            defined = precomputed_defined[claim_num]
        else:
            title_start = _get_title_noun_start(body_toks)
            check_toks = body_toks[:title_start] if title_start is not None else body_toks
            defined = _collect_defined_nouns(check_toks)
        if noun not in defined:
            continue
        # noun が請求項引用で導入されている請求項は継承とみなして除外
        is_inherited = False
        idx = 0
        while True:
            pos = body_text.find(noun, idx)
            if pos < 0:
                break
            pre = body_text[max(0, pos - 30):pos]
            if _CLAIM_REF_PAT.search(pre):
                is_inherited = True
                break
            idx = pos + 1
        if is_inherited:
            continue
        found_in.add(claim_num)
    return found_in


def _loc_compound_hint(noun, scope_tokens):
    """nounが複合位置語で終わり、基底名詞がスコープ内に定義されていれば (base, loc) を返す。"""
    for loc in _LOC_COMPOUND:
        if noun.endswith(loc) and len(noun) > len(loc):
            base = noun[:-len(loc)]
            if len(base) >= 2 and _found_in_scope(base, scope_tokens):
                return base, loc
    return None, None


def _each_prefixed(noun):
    """「各」を冠する名詞句を返す。nounが既に「各」で始まる場合は二重に付けない。"""
    return noun if noun.startswith('各') else f'各{noun}'


# 繰り返し行われる処理の「別の回」を表す語（「今回」「毎回」は別の回ではないので含めない）
_ITERATION_WORDS = r'(?:次々回|前々回|次回|前回|翌回)(?:以降|以後|以前)?'
_ITERATION_BEFORE_ZENSHOU = re.compile(rf'({_ITERATION_WORDS})の$')
_ITERATION_RELATION = r'[後前]に(?:行われる|行う|実行される|実行する|実施される|実施する)'


def _is_event_noun(noun):
    """処理・動作を表す名詞（加工・発酵工程等）か。「回」を数えられるのは出来事だけで、
    「次回以降の前記生成手段による…」のような物の名前は別の回と読めないため区別する。"""
    toks = _tokenize(noun)
    return bool(toks) and (toks[-1].get('pos2') == 'サ変可能'
                           or toks[-1]['surf'] in ('工程', 'ステップ'))


def _iteration_alias(noun, texts):
    """重複の一方が「次回以降のN」「〜より後に行われるN」のように別の回を指すなら
    (その語句, 別名の例) を返す。なければ None。"""
    if not _is_event_noun(noun):
        return None
    pat = re.compile(rf'(?:{_ITERATION_WORDS}の|{_ITERATION_RELATION}){re.escape(noun)}'
                     r'(?![一-龥々ァ-ヶーＡ-Ｚａ-ｚA-Za-z０-９0-9])')
    for text in texts:
        m = pat.search(text)
        if m:
            return m.group(0), _iteration_alias_name(m.group(0), noun)
    return None


def _iteration_alias_name(phrase, noun):
    return ('先行' if phrase.startswith('前') else '後続') + noun


def _iteration_relation_example(surf, noun, alias):
    when = '前' if alias.startswith('先行') else '後'
    return f"「{surf}{noun}より{when}に行われる{alias}」"


def _iteration_alias_advice(surf, noun, iteration):
    phrase, alias = iteration
    return (f"「{phrase}」は「{surf}{noun}」とは別の回を指すとみられるため、"
            f"「{surf}」を付けるのではなく、{_iteration_relation_example(surf, noun, alias)}"
            f"のように別名を付けることを検討してください。")


def _iteration_zenshou_notice(num, surf, noun, word):
    """「次回の前記N」型：別の回を表す語と「前記」の併用の告知。"""
    alias = _iteration_alias_name(word, noun)
    return {
        'claim': num, 'level': 'info',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{word}の{surf}{noun}」は、「{surf}{noun}」が導入済みの"
                f"「{noun}」そのものを指すため、「{word}」と矛盾する可能性があります。"
                f"別の回の「{noun}」を指す場合は、"
                f"{_iteration_relation_example(surf, noun, alias)}のように別名を付けてください。"
                f"「{word}」が後ろの別の語にかかる場合は、その語の直前に移してください。"),
    }


def _token_at(tokens, pos):
    """文字位置 pos から始まるトークンの添字（なければ -1）。"""
    return next((k for k, t in enumerate(tokens) if t['start'] == pos), -1)


_ITERATION_NO = re.compile(rf'({_ITERATION_WORDS})の')


def _iteration_purpose_notices(claims, dep_map, claim_tokens):
    """「次回以降のN用に」型の告知。

    「N用」だけなら用途だが、「次回以降の」が付くと「次回以降のN」という別の回に触れて
    いる。同じ請求項又は引用関係にある請求項に「前記N」があるときだけ、別名を勧める。
    """
    issues, seen = [], set()
    for num, body in claims.items():
        tokens = claim_tokens[num]
        for m in _ITERATION_NO.finditer(body):
            k = _token_at(tokens, m.end())
            span = _noun_span(tokens, k) if k >= 0 else None
            noun = _span_to_str(span) if span else ''
            if (not noun or not _is_purpose_suffix(tokens, k + len(span))
                    or not _is_event_noun(noun)):
                continue
            phrase = f"{m.group(0)}{noun}"
            if (num, phrase) in seen:
                continue
            ref = re.compile(rf'(?:前記|上記|当該){re.escape(noun)}'
                             r'(?![一-龥々ァ-ヶーＡ-Ｚａ-ｚA-Za-z０-９0-9])')
            family = {num} | get_all_ancestors(num, dep_map) | {
                c for c in claims if num in get_all_ancestors(c, dep_map)}
            if not any(ref.search(claims.get(c, '')) for c in family):
                continue
            seen.add((num, phrase))
            suffix = tokens[k + len(span)]['surf']
            alias = _iteration_alias_name(phrase, noun)
            issues.append({
                'claim': num, 'level': 'info', 'word': '', 'noun': noun,
                'msg': (f"請求項{num}：「{phrase}{suffix}」の「{phrase}」は、「前記{noun}」とは"
                        f"別の回を指すとみられます。区別を明確にするため、"
                        f"{_iteration_relation_example('前記', noun, alias)}のように"
                        f"別名を付けることを検討してください。"),
            })
    return issues


def _uniqueness_warning(num, surf, noun, bare_claims, iteration=None):
    return {
        'claim': num, 'level': 'warning',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{surf}{noun}」の先行詞が"
                f"複数の請求項（{sorted(bare_claims)}）に存在します（先行詞重複）。"
                + (_iteration_alias_advice(surf, noun, iteration) if iteration else
                   f"{_each_prefixed(noun)}に固有の名称を付与することを検討してください。")),
    }


def _uniqueness_warning_same_claim(num, surf, noun, count, extra_claims=None, iteration=None):
    """同一請求項内で同じ名詞句が複数回、照応詞なしで導入された場合の警告。

    例：「生地の弾力を推定する推定手段と、〜生地の弾力を測定する測定手段と、
    前記弾力を示す〜」で「弾力」が同一請求項内に2箇所裸定義されているため、
    「前記弾力」がどちらを指すか特定できない（先行詞重複の請求項内版）。
    """
    extra = ""
    if extra_claims and len(extra_claims) > 1:
        extra = f"さらに複数の請求項（{sorted(extra_claims)}）にも先行詞が存在します。"
    return {
        'claim': num, 'level': 'warning',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{surf}{noun}」の先行詞が同一請求項内に{count}箇所存在し、"
                f"どちらを指すか特定できません（先行詞重複）。{extra}"
                + (_iteration_alias_advice(surf, noun, iteration) if iteration else
                   f"{_each_prefixed(noun)}に固有の名称を付与することを検討してください。")),
    }


def _uniqueness_warning_ancestor_claim(num, surf, noun, anc, count, iteration=None):
    """引用先の請求項内で同じ名詞句が複数回、照応詞なしで導入されている場合の警告。"""
    return {
        'claim': num, 'level': 'warning',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{surf}{noun}」の先行詞が請求項{anc}内に{count}箇所存在し、"
                f"どちらを指すか特定できません（先行詞重複）。"
                + (_iteration_alias_advice(surf, noun, iteration) if iteration else
                   f"請求項{anc}で2回目以降を「{surf}{noun}」に改めるか、"
                   f"それぞれに固有の名称を付与することを検討してください。")),
    }


_GENITIVE_CHAIN_POS = ('名詞', '接尾辞', '接頭辞', '代名詞')


def _genitive_before(tokens, zenshou_idx):
    """照応詞の直前にある「Nの」連鎖（名詞句＋の）の表層を返す。なければ ''。

    「第１領域の前記センサ」→「第１領域の」。句読点・動詞・助詞（の以外）で止める。
    """
    i = zenshou_idx
    if i < 2 or tokens[i - 1]['surf'] != 'の':
        return ''
    k = i - 1
    while k > 0:
        t = tokens[k - 1]
        if t['pos'] in _GENITIVE_CHAIN_POS or (t['surf'] == 'の' and t['pos'] == '助詞'):
            k -= 1
        else:
            break
    return ''.join(t['surf'] for t in tokens[k:i])


_TEMPORAL_LIMITERS = {'時', '際', 'とき', '後', '前', '時点', '直後', '直前', '間', '場合', '状態'}


def _temporal_limiter_start(tokens, zenshou_idx):
    """「…時の（Nの）前記X」型：時点・場合を表す名詞＋「の」が前記Xの前にあれば、
    その時点名詞を含む名詞句の開始トークン位置を返す（なければ None）。

    前記Xは先行詞を一意に選ぶので、「発酵開始時の前記温度」のように時点で再び
    限定することはできない。時点名詞と前記Xの間は「名詞＋の」の連鎖だけを許し、
    動詞・読点・助詞（の以外）を挟む場合は別の節なので対象外とする。
    動詞連体形が直前にある形・受身節＋時間名詞は既存の検出が受け持つ。
    """
    i = zenshou_idx
    if i < 2 or tokens[i - 1]['surf'] != 'の':
        return None, None
    k = i - 1
    found = None
    while k > 0:
        t = tokens[k - 1]
        if t['surf'] in _TEMPORAL_LIMITERS and k < len(tokens) and tokens[k]['surf'] == 'の':
            found = k - 1
        if t['pos'] in _GENITIVE_CHAIN_POS or (t['surf'] == 'の' and t['pos'] == '助詞'):
            k -= 1
        else:
            break
    if found is None:
        return None, None
    # 時点名詞を含む名詞句の始点（連鎖の左端）
    start = found
    while start > 0 and (tokens[start - 1]['pos'] in _GENITIVE_CHAIN_POS):
        start -= 1
    return start, found


def _temporal_limiter_warning(num, surf, noun, mod_text, when):
    if len(mod_text) > 30:
        mod_text = '…' + mod_text[-30:]
    return {
        'claim': num, 'level': 'warning',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{mod_text}{surf}{noun}」は、導入済みの「{noun}」を"
                f"「{surf}」で指したうえで、時点・場合を表す語で再び限定しています。"
                f"「{surf}{noun}」は先行詞を一意に選ぶので、「{noun}」を時点で絞り込むことは"
                f"できず、時点ごとの別の値を指すように読めてしまいます。"
                f"次のいずれかへの書き換えを検討してください："
                f"（１）先行詞側で時点を含めて導入する"
                f"（「{when}の{noun}を測定する〜部」のように、時点付きの{noun}として先に名付け、"
                f"以降は「{surf}{noun}」で受ける）、"
                f"（２）時点ごとの値が別々に必要なら、{noun}を別名で導入し分ける"
                f"（例：「第１{noun}」「第２{noun}」）、"
                f"（３）時点を条件として切り出す（「{when}、〜する場合に、{surf}{noun}が…」）。"),
    }


def _plural_intro_warning(num, surf, noun, quant='複数', gen=''):
    """早いものがち戦略：群（複数のN）が先行しているのに裸の「前記N」で照応した場合の警告。

    gen: 前記Nの直前の「Aの」（例「第１領域の」）。群の一部を「Aの」で選ぼうとしている
         場合、前記は先行詞を選ぶだけで部分集合を作れない旨と書き換え案を足す。
    """
    extra = ''
    if gen:
        extra = (f"また「{gen}{surf}{noun}」は「{gen.rstrip('の')}」で群の一部を選ぼうとしていますが、"
                 f"「{surf}」は先行詞を選ぶ語なので、これだけでは部分集合を作れません。"
                 f"「{surf}{quant}の{noun}のうち{gen.rstrip('の')}に対応するもの」とするか、"
                 f"先行詞側で「{gen.rstrip('の')}に対応する第１の{noun}」のように個別に導入してください。")
    return {
        'claim': num, 'level': 'warning',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{noun}」は「{quant}の{noun}」（群）として先に導入されています。"
                f"裸の「{surf}{noun}」では群中のどの個体を指すか定まらず唯一性が崩れます。"
                f"群全体を指すなら「{surf}{quant}の{noun}」、"
                f"個体を指すなら「{surf}{quant}の{noun}のそれぞれ」「{surf}{quant}の{noun}のうちの少なくとも１つ」、"
                f"又は先行詞側に固有名称を付与することを検討してください。{extra}"),
    }


def _verb_origin_suggestion(num, surf, noun):
    """「比較することにより」の「比較」のように、サ変語幹＋「する」（事象名詞化）
    としてのみ登場した語を「前記/上記」で受けた場合の情報レベル提案。
    """
    return {
        'claim': num, 'level': 'info',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{surf}{noun}」の先行詞「{noun}」は"
                f"「{noun}することにより」のように動詞の一部としてのみ登場しており、"
                f"名詞として明示的に導入されていません。"
                f"「{noun}を行うことにより」等、格助詞を伴う名詞句として"
                f"導入する書き方への切り替えを検討してください。"),
    }


# 照応詞の直後に続く序数の列挙形（第N、第Mの）。TC12 と同じ形
_SERIAL_ENUM_AFTER_PAT = re.compile(r'第[0-9０-９]+(?:、第?[0-9０-９]+)+の')

_COORD_WORDS = {'および', '及び', '並びに', 'ならびに', '又は', 'または', '若しくは', 'もしくは', 'と', 'や'}


def _pre_modifier_clause_start(tokens, zenshou_idx, noun_end=None):
    """照応詞の直前に置かれた連体修飾節の開始トークン位置を返す（該当なければ None）。

    「出力された前記データ」「記憶される前記データ」「前記Aが変形した前記B」
    のように、節内に「前記Aが」という主語を持つ・持たないいずれの形も対象。
    主語の有無や時制・態（した/する/している等）を問わないのは、問題の
    本質が構文形式ではなく「前記/当該は先行詞を一意に選択済み（ι演算子）
    なので、その手前に置かれた連体修飾節は絞り込みとして機能しない」という
    論理的な余剰性だから（再絞り込み不可）。

    「前記Aが〜した前記BのC」のように「前記B」の直後が「の」でさらに
    名詞句が続く場合も対象に含める（2026-11-28）。修飾がCにかかるように
    読めても、間に前記Bが挟まるため部分的には余剰修飾の形になり、かつ
    B・Cのどちらにかかるか二通りに読めて曖昧だから。info なので書き手に
    考えさせる。通知文言は _following_no_head で分岐する。noun_end は
    読点を挟む場合に、前記Xの直後の語を見るためだけに使う。

    並列の非先頭要素（「演算された前記A及び前記B」の前記B）は直前が接続語で
    連体形ではないため対象外になる。修飾が並列全体にかかるか先頭要素だけに
    かかるかは字面から決まらず、告知は先頭要素側で1回出せば足りる。
    """
    i = zenshou_idx
    if i == 0:
        return None
    # 「許容範囲である、前記Xを」：読点を1つ飛ばして判定する。読点の直前は
    # 連体形が終止形とタグ付けされる（「である、」「する、」「高い、」）ため、
    # このときだけ終止形も認める。
    # ただし公報では「種類に対応する、前記記憶部に設定された閾値」のように、
    # 後ろの名詞へかけるために読点を打つ書き方が大半。前記Xが格の項
    # （を・が・は・も）か列挙の要素（と、）として立つ場合に限る（2027-01-02）。
    forms = ('連体形',)
    if tokens[i - 1]['surf'] in ('、', '，'):
        after = [t['surf'] for t in tokens[i + 1:]
                 if noun_end is not None and t['start'] >= noun_end][:2]
        if not after or not (after[0] in ('を', 'が', 'は', 'も') or after == ['と', '、']):
            return None
        i -= 1
        if i == 0:
            return None
        forms = ('連体形', '終止形')
    prev = tokens[i - 1]
    if not prev['cform'].startswith(forms):
        return None
    if prev['pos'] not in ('動詞', '助動詞', '形容詞'):
        return None
    clause_start = 0
    for k in range(i - 2, -1, -1):
        if tokens[k]['pos'] == '補助記号':
            clause_start = k + 1
            break
        # 名詞句同士の並列境界（「Aの着色剤と指定された前記B」の「と」）でも
        # 遡りを止める。接続語の直前が名詞的なら別の構成要素の終わりとみなす。
        # 動詞の中止形に続く接続語（「変形し、かつ接触した前記C」）は対象外。
        # 結果の格助詞「と」（「最大となる」）は並列境界ではない。
        if (tokens[k]['surf'] in _COORD_WORDS and k >= 1
                and tokens[k - 1]['pos'] in ('名詞', '接尾辞', '代名詞')
                and not (tokens[k]['surf'] == 'と' and k + 1 < len(tokens)
                         and tokens[k + 1]['surf'] == 'なる'
                         and tokens[k + 1]['pos'] == '動詞')):
            clause_start = k + 1
            break
    # 読点直後の節接続語（「〜させ、及び算定させた前記X」の「及び」）は修飾節に含めない
    while clause_start < i - 1 and tokens[clause_start]['surf'] in _COORD_WORDS:
        clause_start += 1
    return clause_start


_TEMPORAL_NOUNS_PRE_ZENSHOU = {'後', '時', '際', '場合', '状態'}


def _passive_temporal_clause_start(tokens, zenshou_idx):
    """「〜された{後/時/際等}の前記X」構造を検出する。

    受身形（れる/られる）を含む連体修飾節の直後に時間名詞＋「の」が続き、
    その直後に前記/上記が来るパターン。節の開始トークン位置を返す
    （該当なければ None）。

    「後の」は _pre_modifier_clause_start では検出できない：直前トークンが
    連体形動詞ではなく「の」（助詞）だから（間に時間名詞が挟まるため）。

    理論的背景：この構造はXの同一性（指示対象）が事象の前後で保たれて
    いるかを機械的には判定できない。「作業が行われた後の前記容器」の
    ように容器が物理的に持続する個体（コンテナ型）ならXは変化しておらず
    問題ないが、「加熱された後の前記水」のように値・材料そのものが
    同一性の基準（コンテナ型でない）場合はXが事象後に別対象になっている
    可能性がある。この判別はツールからはできないため、エラー・警告では
    なく確認を促す情報レベルの通知とする。
    """
    i = zenshou_idx
    if i < 3:
        return None
    if tokens[i - 1]['surf'] != 'の' or tokens[i - 1]['pos'] != '助詞':
        return None
    if tokens[i - 2]['surf'] not in _TEMPORAL_NOUNS_PRE_ZENSHOU:
        return None
    clause_start = 0
    for k in range(i - 3, -1, -1):
        if tokens[k]['pos'] == '補助記号':
            clause_start = k + 1
            break
    has_passive = any(
        tokens[j]['pos'] == '助動詞' and tokens[j]['base'] in ('れる', 'られる')
        for j in range(clause_start, i - 2)
    )
    if not has_passive:
        return None
    return clause_start


def _passive_temporal_notice(num, surf, noun, mod_text):
    if len(mod_text) > 30:
        mod_text = '…' + mod_text[-30:]
    return {
        'claim': num, 'level': 'info',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{mod_text}{surf}{noun}」は受身形の修飾節の後に"
                f"「{surf}{noun}」が続いています。「{noun}」がこの事象の前後で"
                f"同一の対象を指しているか確認してください。"
                f"容器・部品等、物理的に持続する対象であれば問題ありませんが、"
                f"材料・測定値・組成等、値そのものが同一性の基準となるものは"
                f"事象後に別の対象になっている可能性があります。"
                f"その場合は「{noun}」に新しい名称を与える、"
                f"又は「〜した後に、{noun}が〜する」のような動詞構文への"
                f"書き換えを検討してください。"),
    }


def _preceding_clause_disambiguates(tokens, zenshou_idx):
    """zenshou_idxを含む節（直前の句読点以降）に、他の前記/当該参照が
    先行して含まれていれば True。

    「前記第１媒体を透過した前記直線偏光」（動詞由来の修飾節）・
    「前記第１光源からの前記直線偏光」（の格による修飾）のように、
    直前の修飾がどのインスタンスかを別の前記/当該Xで特定している場合、
    同一請求項内での同名詞の複数回裸定義があっても曖昧ではないとみなし、
    唯一性崩壊警告（請求項内版）から除外する。
    _pre_modifier_clause_start とは判定基準が異なる（あちらは「絞り込みとして
    冗長かどうか」、こちらは「実際に曖昧性を解消しているか」を見るため）。
    """
    i = zenshou_idx
    if i == 0:
        return False
    clause_start = 0
    for k in range(i - 1, -1, -1):
        if tokens[k]['pos'] == '補助記号':
            clause_start = k + 1
            break
    return any(tokens[j]['surf'] in _ZENSHOU_WORDS for j in range(clause_start, i))


# 「それぞれ」が名詞に直接かかる場合のみ分配参照とみなす：
# 「Nがそれぞれ」「Nのそれぞれ」「N及び前記Mのそれぞれ」。
# 「前記Nを再配分後Nとしてそれぞれ予測する」のように、を・に・として等を挟んで
# 動詞にかかる「それぞれ」は名詞の分配ではないので対象外。
_DISTRIB_TAIL_PAT = re.compile(
    r'^(?:(?:及び|および|並びに|又は|若しくは|と|、)前記[^、。がをにのはもでと]{1,12})*'
    r'(?:が|は|も|の)?(?:それぞれ|各々|おのおの)')


def _followed_by_distributive_marker(body, noun_end_pos):
    """noun直後（次の句読点まで）に「それぞれ／各々／おのおの」があれば True。

    「前記光学ノイズがそれぞれ除去された前記第１検出部および前記第２検出部」
    のように、直前で複数回裸定義された名詞を「それぞれ」で分配参照している
    場合は、どれを指すか特定できない曖昧参照ではなく意図的な分配参照なので、
    唯一性崩壊警告（請求項内版）の対象から除外する。
    """
    return bool(_DISTRIB_TAIL_PAT.search(body[noun_end_pos:noun_end_pos + 40]))


# 「前記Xの各々」等、照応済み名詞句に後置で分配をかける表現
# 導入子（新しい対象を談話に導入する語）。照応詞（既出の対象を指す語）の直後には
# 置けない：一つの名詞句で「導入」と「参照」は両立しない（範疇の衝突）。
# 「ある」はMeCabが動詞に誤タグする（前記ある→動詞）ためトークンではなく
# 照応詞直後の本文文字列で判定する。「あるいは」「あると」等を除くため、
# 「ある」「或る」の直後は名詞を構成する文字に限る。
_INTRODUCER_AFTER_ZENSHOU_PAT = re.compile(
    r'^(?:(?:ある|或る)(?=[\u4e00-\u9fff\u30a0-\u30ffA-Za-z0-9])'
    r'|(?:何らか|いずれか|何れか|いづれか)の)'
)


def _introducer_after_zenshou(body, tokens, i):
    """照応詞 tokens[i] の直後が導入子なら (導入子表層, 後続名詞) を返す。なければ None。"""
    m = _INTRODUCER_AFTER_ZENSHOU_PAT.match(body[tokens[i]['end']:tokens[i]['end'] + 8])
    if not m:
        return None
    intro_end = tokens[i]['end'] + m.end()
    j = i + 1
    while j < len(tokens) and tokens[j]['start'] < intro_end:
        j += 1
    noun = _span_to_str(_noun_span(tokens, j)) if j < len(tokens) else ''
    return m.group(0), noun


def _introducer_collision_issue(num, zenshou, intro, noun):
    shown = f"{zenshou}{intro}{noun}"
    example = f"{zenshou}{noun}" if noun else f"{zenshou}〇〇"
    return {
        'claim': num, 'level': 'warning',
        'word': zenshou, 'noun': noun,
        'msg': (
            f"請求項{num}：「{shown}」は導入と参照を同時に行う書き方です。"
            f"「{intro.rstrip('の')}」は新しい対象を導入する語、「{zenshou}」は既に導入された"
            f"対象を指す語で、一つの名詞句で両方を行うことはできません。"
            f"先行詞を参照するなら「{example}」とし、"
            f"先行詞の一部を選ぶ意図なら「{zenshou}複数の{noun or '〇〇'}のうちの"
            f"{intro.rstrip('の')}{'の' if intro.endswith('の') else ''}{noun or '〇〇'}」のように"
            f"参照と導入を分けて書いてください。"
        ),
    }


def _description_anaphor_issue(num, zenshou, noun, mod_text, mod_tokens, scope_text):
    """「前記＋修飾＋N」（記述照応詞）の通知を返す。

    修飾が先行する出来事・先行詞の記述に支えられているなら info（公開記事
    「記述は名前になれない」の立場：先行詞Nに解決した上で名称化を提案）。
    支えが無い修飾は、先行詞に無い限定を「前記」の中で後から足すもの
    （再絞り込み禁止）として warning。

    支えの判定（近似）：修飾に含まれる内容語（2文字以上の名詞・動詞・形容詞・
    形状詞・副詞）のいずれかが、スコープ内の前方テキストに現れるか、
    「修飾＋N」全体が前方に現れる（全文繰り返し）。偽陽性回避のため、
    偶然の一致で支えありと判定される側に倒す。
    """
    content = [x['surf'] for x in mod_tokens
               if x['pos'] in ('名詞', '動詞', '形容詞', '形状詞', '副詞') and len(x['surf']) >= 2]
    supported = (mod_text + noun) in scope_text or any(c in scope_text for c in content)
    if supported:
        return {
            'claim': num, 'level': 'info',
            'word': zenshou, 'noun': noun,
            'msg': (f"請求項{num}：「{zenshou}{mod_text}{noun}」は記述照応詞です。"
                    f"先行詞は「{noun}」として解決しますが、"
                    f"「{noun}」に固有の名称を与える書き方への切り替えを検討してください。"),
        }
    return _retighten_warning(num, zenshou, noun, mod_text)


def _retighten_warning(num, zenshou, noun, mod_text):
    """「前記＋後付け修飾＋N」：先行詞に無い修飾を前記の中で足す（再絞り込み禁止）。"""
    return {
        'claim': num, 'level': 'warning',
        'word': zenshou, 'noun': noun,
        'msg': (f"請求項{num}：「{zenshou}{mod_text}{noun}」は、先行詞「{noun}」に無い修飾"
                f"「{mod_text}」を「{zenshou}」の中で足しています。"
                f"「{zenshou}」は導入済みの対象の内容を指す語であり、後から限定を加えて"
                f"絞り込むことはできません（再絞り込み禁止）。"
                f"「{zenshou}{noun}」とするか、限定を残したい場合は先行詞の導入時に"
                f"「{mod_text}{noun}」と書いてください。"),
    }


# 序数（第N）の表記ゆれ（第１／第1／第一）判定用
_KANJI_DIGITS = {'〇': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5,
                 '六': 6, '七': 7, '八': 8, '九': 9}
_ORDINAL_NAME_PAT = re.compile(r'^第([０-９0-9一二三四五六七八九十〇]+)の(.{2,})$')


def _ordinal_value(text):
    """序数表記を整数に直す（全角・半角数字、漢数字〜99）。読めなければ None。"""
    t = text.translate(str.maketrans('０１２３４５６７８９', '0123456789'))
    if t.isdigit():
        return int(t)
    if '十' in t:
        head, _, tail = t.partition('十')
        tens = _KANJI_DIGITS.get(head, 1) if head else 1
        if head and head not in _KANJI_DIGITS:
            return None
        if tail and tail not in _KANJI_DIGITS:
            return None
        return tens * 10 + (_KANJI_DIGITS[tail] if tail else 0)
    if all(c in _KANJI_DIGITS for c in t):
        v = 0
        for c in t:
            v = v * 10 + _KANJI_DIGITS[c]
        return v
    return None


def _ordinal_notation_variant(noun, scope_tokens):
    """「前記第1のN」に対し、スコープに「第１のN」「第一のN」等、値が同じで表記だけ
    異なる名前があれば、その先行詞側の名前を返す。無ければ None。"""
    m = _ORDINAL_NAME_PAT.match(noun)
    if not m:
        return None
    val = _ordinal_value(m.group(1))
    if val is None:
        return None
    for key in _collect_defined_nouns(scope_tokens):
        km = _ORDINAL_NAME_PAT.match(key)
        if (km and key != noun and km.group(2) == m.group(2)
                and _ordinal_value(km.group(1)) == val):
            return key
    return None


def _ordinal_notation_warning(num, zenshou, noun, antecedent):
    return {
        'claim': num, 'level': 'warning',
        'word': zenshou, 'noun': noun,
        'msg': (f"請求項{num}：「{zenshou}{noun}」は、先行詞「{antecedent}」と序数の表記が"
                f"異なります。同じ対象を指す意図でも、名前が一致しないと同一性を"
                f"保証できません。「{zenshou}{antecedent}」のように、導入時の表記に"
                f"揃えてください。"),
    }


# 記述的な限定詞（「所定の」等）。先行詞が裸のNなのに「前記所定のN」と書くのは
# 後付け修飾（再絞り込み禁止）。先行詞が「所定のN」なら名前が一致して受理される。
_DESCRIPTIVE_LIMITER_PAT = re.compile(r'^((?:所定|特定|任意|一定|所望)の)(.{2,})$')


def _zenshou_kaku_issue(num, zenshou, core, plural):
    """「前記各N」の通知。

    「前記各N」は、前記（参照）と各（分配）が同じ核名詞を取り合い、各が分配する
    ドメインが句内で明示されない。複数先行詞なら論理矛盾ではなく起草規約上の
    非推奨（info）、単数先行詞なら分配するドメインそのものが無いので warning。
    （理論: project_note_kaku_quantifier 2026-08-06 改訂、検証ケース C3）
    """
    if plural:
        return {
            'claim': num, 'level': 'info',
            'word': zenshou, 'noun': core,
            'msg': (f"請求項{num}：「{zenshou}各{core}」は、参照（{zenshou}）と分配（各）が"
                    f"同じ「{core}」を取り合い、「各」が分配するドメインが句の中で明示されません"
                    f"（論理矛盾ではなく起草上の非推奨）。ドメインを明示する次の書き方を"
                    f"検討してください：「{zenshou}複数の{core}のそれぞれ」／"
                    f"「{zenshou}複数の{core}のうちの各{core}」。"),
        }
    return {
        'claim': num, 'level': 'warning',
        'word': zenshou, 'noun': core,
        'msg': (f"請求項{num}：「{zenshou}各{core}」の先行詞「{core}」は複数として導入されて"
                f"いません。「各」が分配する集合（ドメイン）が無いため、分配が成立しません。"
                f"先行詞を「複数の{core}」として導入するか、「{zenshou}{core}」に"
                f"改めてください。"),
    }


# 前記の直後に来る全称・分配の量化子（「各」は接頭辞で別経路、「複数の」は数の保存で正当）。
# 「全て」はMeCabが形式名詞扱いにして名詞句が空になる（_FORMAL_ADVERBIAL_NOUNS）
# ため、トークンではなく照応詞直後の本文文字列で判定する。
_QUANT_AFTER_ZENSHOU_PAT = re.compile(r'^(全ての|すべての|全部の|それぞれの)')


def _quant_after_zenshou(body, tokens, i):
    """照応詞 tokens[i] の直後が全称・分配の量化子なら (量化子表層, 後続名詞) を返す。"""
    m = _QUANT_AFTER_ZENSHOU_PAT.match(body[tokens[i]['end']:tokens[i]['end'] + 5])
    if not m:
        return None
    quant_end = tokens[i]['end'] + m.end()
    j = i + 1
    while j < len(tokens) and tokens[j]['start'] < quant_end:
        j += 1
    noun = _span_to_str(_noun_span(tokens, j)) if j < len(tokens) else ''
    if not noun:
        return None
    return m.group(1), noun


def _zenshou_quant_issue(num, zenshou, quant, noun, plural):
    """「前記全ての／それぞれのN」の通知（「前記各N」と同型。_zenshou_kaku_issue 参照）。

    複数先行詞：参照と分配が同じ核名詞を取り合いドメインが句内で明示されない
    起草上の非推奨（info）。単数先行詞：分配するドメインが無く warning。
    """
    shown = f"{zenshou}{quant}{noun}"
    if plural:
        if quant == 'それぞれの':
            alt = f"「{zenshou}複数の{noun}のそれぞれ」"
        else:
            alt = f"「{zenshou}複数の{noun}の全て」／「{zenshou}複数の{noun}のうちの{quant}{noun}」"
        return {
            'claim': num, 'level': 'info',
            'word': zenshou, 'noun': noun,
            'msg': (f"請求項{num}：「{shown}」は、参照（{zenshou}）と量化（{quant.rstrip('の')}）が"
                    f"同じ「{noun}」を取り合い、量化するドメインが句の中で明示されません"
                    f"（論理矛盾ではなく起草上の非推奨）。ドメインを明示する次の書き方を"
                    f"検討してください：{alt}。"),
        }
    return {
        'claim': num, 'level': 'warning',
        'word': zenshou, 'noun': noun,
        'msg': (f"請求項{num}：「{shown}」の先行詞「{noun}」は複数として導入されていません。"
                f"「{quant.rstrip('の')}」が量化する集合（ドメイン）が無いため、量化が成立しません。"
                f"先行詞を「複数の{noun}」として導入するか、「{zenshou}{noun}」に"
                f"改めてください。"),
    }


# 弁別失敗の候補：「X＋の＋N」のXが記述限定詞・一・他・別・一方・他方・序数のもの。
# 量化子（複数の・各・全ての）は含めない（群先行警告・前記各N等の別経路）。
_BENSETSU_CAND_PAT = re.compile(r'^(?:所定|特定|任意|一定|所望|一|他|別|一方|他方|第.{1,4})の(.+)$')


def _bensetsu_candidates(noun, keys, dearu_pairs):
    """短縮形「前記N」の先行詞候補（完全一致なしの場合）：X＋の＋N 形の定義名と、
    定義構文「Nである呼称」の呼称。"""
    cands = set()
    for k in keys:
        m = _BENSETSU_CAND_PAT.match(k)
        if m and m.group(1) == noun:
            cands.add(k)
    for genus, named, *_ in dearu_pairs:
        if genus == noun:
            cands.add(named)
    return sorted(cands)


def _bensetsu_issue(num, zenshou, noun, cands):
    listed = '」「'.join(cands)
    return {
        'claim': num, 'level': 'warning',
        'word': zenshou, 'noun': noun,
        'msg': (f"請求項{num}：「{zenshou}{noun}」は、先行詞の候補が複数あり特定できません"
                f"（「{listed}」）。同じ名詞を持つ要素が複数ある場合、識別の語"
                f"（一の・他の・第１の等）を省いた短縮形では、どれを指すか定まりません。"
                f"識別の語を保持して「{zenshou}{cands[0]}」のように書いてください。"),
    }


_POST_DISTRIB_PAT = re.compile(r'^の(?:それぞれ|各々|おのおの|すべて|全て)')
# 並列の後半（「前記Aおよび前記Bのそれぞれ」）は並列全体への分配なので対象外
_COORD_BEFORE_PAT = re.compile(r'(?:および|及び|並びに|ならびに|又は|または|若しくは|もしくは|と|や)$')
# 導入名詞句の先頭に付いた量化子（「複数の」「２つの」「１つ以上の」「一対の」等）
_INTRO_QUANT_PAT = re.compile(
    r'^(?:複数|多数|各|それぞれ|全て|すべて|全部|一対|両|一又は複数|１又は複数|少なくとも.*'
    r'|[0-9０-９一二三四五六七八九十]+[つ個本枚台対組]?(?:以上)?)の?$'
)
# 導入名詞句の後置数量詞（「組み合わせを、１以上含み」「Xを複数備え」）
_FLOAT_QUANT_PAT = re.compile(
    r'^[をがはも]、?(?:複数|多数|少なくとも|[0-9０-９一二三四五六七八九十]+(?:つ|個|本|枚|台|以上))'
)
# 導入節内の分配語（「複数の筐体のそれぞれに収容された検査装置」）
_DISTRIB_WORDS_IN_CLAUSE = {'それぞれ', '各々', 'おのおの', 'ごと', '毎'}


def _post_distrib_cardinality_issue(num, surf, noun, scope_tokens):
    """「前記Xの各々」の先行詞Xが単数（数の宣言なし）で導入されていないかを判定する。

    戻り値: issue dict（問題なしなら None）
      - Xが「複数のX」「２つのX」等で導入済み、または裸で複数回導入 → None
      - Xの導入節に分配語がある（「複数の筐体のそれぞれに収容された検査装置」）
        → info：Xが複数かどうかは述語の意味（収容＝一つの筐体にしか入れない等）
          次第で、字面からは決まらない
      - それ以外 → warning：単数で導入したXに分配をかけている
    """
    # 参照側自体に量化子がある（「前記２つのXのそれぞれ」）→ 数は宣言済み
    if 'の' in noun and _INTRO_QUANT_PAT.match(noun[:noun.index('の') + 1]):
        return None
    defined = _collect_defined_nouns(scope_tokens)
    bare = defined.get(noun, [])
    if len(bare) != 1:
        return None
    for key in defined:
        if key != noun and key.endswith(noun) and _INTRO_QUANT_PAT.match(key[:-len(noun)]):
            return None
    pos = bare[0].position
    span = _noun_span(scope_tokens, pos) or [scope_tokens[pos]]
    after = ''.join(t['surf'] for t in scope_tokens[pos + len(span):pos + len(span) + 6])
    if _FLOAT_QUANT_PAT.match(after):
        return None
    k = pos - 1
    dependent = False
    while k >= 0 and scope_tokens[k]['pos'] != '補助記号':
        tk = scope_tokens[k]
        if tk['surf'] in _DISTRIB_WORDS_IN_CLAUSE or (tk['surf'] == '各' and tk.get('pos') == '接頭辞'):
            dependent = True
            break
        k -= 1
    if dependent:
        return {
            'claim': num, 'level': 'info',
            'word': surf, 'noun': noun,
            'msg': (f"請求項{num}：「{surf}{noun}」は分配の中で導入されており、"
                    f"数が明示されていません。複数かどうかは述語の意味次第です"
                    f"（「複数の筐体のそれぞれに収容されたX」なら筐体ごとに別のX、"
                    f"「複数の筐体のそれぞれを検査するX」なら１つのXでもよい）。"
                    f"複数の意図であれば「複数の{noun}」として導入することを検討してください。"),
        }
    return {
        'claim': num, 'level': 'warning',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{noun}」は数を示さずに（単数として）導入されていますが、"
                f"「{surf}{noun}」に後置の分配（の各々・のそれぞれ等）がかかっています。"
                f"複数の意図であれば「複数の{noun}」として導入してください。"),
    }


def _following_no_head(tokens, zenshou_idx, noun_end):
    """前記Xの直後が「の＋名詞」なら、その名詞（複合名詞全体）を返す。なければ None。"""
    if noun_end is None:
        return None
    nxt = [tk for tk in tokens[zenshou_idx + 1:] if tk['start'] >= noun_end]
    if len(nxt) >= 2 and nxt[0]['start'] == noun_end and nxt[0]['surf'] == 'の' \
            and nxt[0]['pos'] == '助詞' and nxt[1]['pos'] in ('名詞', '接頭辞', '代名詞', '接尾辞') \
            and nxt[1]['surf'] not in _ZENSHOU_WORDS:
        # 「前記Xの前記Y」は後方の照応詞に修飾はかからない（かかれば再絞り込み）ので
        # 二通りの読みにならず、従来の余剰修飾の文言にする
        # 「中心位置」が「中心」に切れないよう、複合名詞全体を返す
        return _span_to_str(_noun_span(tokens, tokens.index(nxt[1]))) or nxt[1]['surf']
    return None


def _pre_modifier_warning(num, surf, noun, mod_text, head=None):
    # 節が長い場合（「〜であって、」を挟まない長文の連体修飾）はメッセージが
    # 読めなくなるため、照応詞に近い側を残して先頭を省略する。
    if len(mod_text) > 30:
        mod_text = '…' + mod_text[-30:]
    if mod_text.endswith(('、', '，')):
        # 読点があると後ろの語にもかかりうるので、余剰とは断定しない
        return {
            'claim': num, 'level': 'info',
            'word': surf, 'noun': noun,
            'msg': (f"請求項{num}：「{mod_text}{surf}{noun}」の修飾「{mod_text[:-1]}」は、"
                    f"読点があるため、「{surf}{noun}」にかかるとも、"
                    f"それより後ろの語にかかるとも読めます。"
                    f"「{surf}{noun}」にかかる場合は先行詞が一意に定まっているため"
                    f"絞り込みとして機能せず、削除を検討してください。"
                    f"後ろの語にかかる場合は、その語の直前に移すことを検討してください。"),
        }
    if head:
        return {
            'claim': num, 'level': 'info',
            'word': surf, 'noun': noun,
            'msg': (f"請求項{num}：「{mod_text}{surf}{noun}の{head}」の修飾「{mod_text}」は、"
                    f"「{surf}{noun}」にかかるとも「{head}」にかかるとも読めます。"
                    f"「{surf}{noun}」にかかる場合は先行詞が一意に定まっているため"
                    f"絞り込みとして機能せず、削除を検討してください。"
                    f"「{head}」にかかる場合は「{surf}{noun}の、{mod_text}{head}」のように"
                    f"係り先が一つに定まる書き方にしてください。"),
        }
    return {
        'claim': num, 'level': 'info',
        'word': surf, 'noun': noun,
        'msg': (f"請求項{num}：「{mod_text}{surf}{noun}」の「{surf}{noun}」は"
                f"それだけで先行詞が一意に定まります。"
                f"直前の修飾「{mod_text}」は絞り込みとして機能しないため、"
                f"新しい技術的事実を追加する意図でなければ削除を検討してください。"),
    }


def _head_match_error(num, surf, noun, head_only_source):
    """当該/該で「所定のN」等の限定詞付き先行詞に対し、限定詞を落とした核名詞
    （主要部）のみで参照した場合のERROR。修飾語の脱落は候補数に関わらず
    曖昧性を確定させる（project_toukei_checker_design③）ため、常にERRORとする。
    """
    return {
        'claim': num, 'level': 'error',
        'word': surf, 'noun': noun,
        'msg': (
            f"請求項{num}：「{surf}{noun}」は「{head_only_source}」の主要部のみと一致します。"
            f"修飾語を省略すると、後から類似要素（同じ主要部を持つ別の限定）が"
            f"追加された場合に指示先が曖昧になります。"
            f"「{surf}{head_only_source}」への変更、又は「{noun}」を"
            f"独立した先行詞として先に定義することを検討してください。"
        ),
    }


def check_zenshou(claims, dep_map):
    """前記・上記・当該・該の先行詞チェック（fugashiトークンベース）。

    スコープ：
      前記・上記 → 同一請求項の前方 ＋ 全祖先請求項
                   多項従属の場合は直接親ごとに独立してスコープを評価し、
                   全ての直接親のスコープで先行詞が見つかる場合のみOKとする
      当該・該   → 同一請求項の前方のみ
    """
    issues = []
    _cache = {}
    _uniqueness_seen = set()  # (claim_num, noun) — 唯一性崩壊警告の重複排除

    # 全請求項をプリトークナイズ（繰り返し tokenize を避ける）
    claim_tokens = {n: _tokenize(b) for n, b in claims.items()}
    # 本文トークン列（前文除外）と本文テキストのペアを構築（唯一性チェック用）
    claim_body_items = {
        n: (claim_tokens[n], b) for n, b in claims.items()
    }

    # _collect_defined_nouns / _find_dearu_defs をプリ計算（ループ内での再計算を避ける）
    # _collect_defined_nouns はタイトル名詞句を除外した範囲で計算（_bare_claims_tokenized と同条件）
    claim_defined_nouns = {}
    for _n, _toks in claim_tokens.items():
        _title_start = _get_title_noun_start(_toks)
        _check_toks = _toks[:_title_start] if _title_start is not None else _toks
        claim_defined_nouns[_n] = _collect_defined_nouns(_check_toks)
    # 先行詞重複の判定用：「N用」「N可能な」等（用途・性質）の登場を導入箇所に数えない
    claim_uniq_nouns = {n: _without_purpose(d) for n, d in claim_defined_nouns.items()}
    claim_dearu_defs = {
        n: _find_dearu_defs(toks) for n, toks in claim_tokens.items()
    }
    # _scope_tokens_for_parent の結果キャッシュ
    _scope_toks_cache: dict[int, list] = {}

    _plural_intro_seen = set()  # (claim_num, noun) — 群先行警告の重複排除

    for num in sorted(claims.keys()):
        body = claims[num]
        tokens = claim_tokens[num]

        # 「X である Y」定義構文を検出してINFO発行
        for genus_str, named_str, _ in claim_dearu_defs[num]:
            issues.append({
                'claim': num, 'level': 'info',
                'word': named_str, 'noun': named_str,
                'msg': (
                    f"請求項{num}：「{genus_str}である{named_str}」を定義構文として処理しました。"
                    f"「{genus_str}」は型指定（属）として先行詞から除外し、"
                    f"「{named_str}」を先行詞として登録します。"
                ),
            })

        # プリアンブル判定：末尾名詞が繰り返される「であって」「において」のみを判定
        final_noun = _extract_final_noun(tokens)

        # 候補パターンを検出
        m_pre = re.search(_PREAMBLE_CANDIDATE_PAT, body)
        is_preamble = False

        if m_pre and final_noun:
            # 「であって」「において」の直後で末尾名詞が繰り返されるかチェック
            # 末尾付近（末尾200文字以内）でのチェック
            preamble_text = body[:m_pre.end()]
            tail_text = body[-200:]  # 末尾200文字

            # ジェプソン型プリアンブルの必要条件：「であって/において」の直前が
            # 末尾名詞（発明種類）そのものであること（例：「〜を備える検出装置において、」）。
            # 「において」は「所定の条件において」のような本文中の場所格としても
            # 頻出するため、この条件なしでは誤検出が多い（「であって」は型宣言の
            # 接続としての用法が支配的で誤検出が少ないが、同じ条件で統一する）。
            immediately_before_final_noun = body[:m_pre.start()].endswith(final_noun)

            # 末尾200文字内で final_noun が出現するかチェック
            if (immediately_before_final_noun
                    and final_noun in tail_text and final_noun in body[m_pre.end():]):
                is_preamble = True

        # 前文に照応詞がある場合は警告（前文はタイプ表現のみにすべき）
        if is_preamble:
            preamble_text = body[:m_pre.end()]
            if any(z in preamble_text for z in _ZENSHOU_WORDS):
                # 従属項の冒頭照応詞は許可（従属項では先行項からの照応が常態）
                # 「請求項1に記載の装置において、前記センサは...」という形式は正当
                direct_parents = dep_map.get(num, [])
                is_dependent = len(direct_parents) > 0

                if not is_dependent:
                    issues.append({
                        'claim': num, 'level': 'warning',
                        'msg': (f"請求項{num}：前文（「であって/において」以前）に照応詞があります。"
                                f"前文はタイプ表現のみにし、要素の導入・参照は本文で行ってください。"
                                f"前文内の先行詞・照応詞はM3チェック対象外です。"),
                    })

        direct_parents = dep_map.get(num, [])
        ancestors = get_all_ancestors(num, dep_map, _cache)
        ancestor_tokens = []
        for a in sorted(ancestors):
            ancestor_tokens += claim_tokens.get(a, [])

        # 早いものがち戦略：この請求項の実際のスコープ（祖先請求項＋自請求項）
        # の中でのみ、各核名詞の初出時の量化子状態（複数のN が先か裸 N が先か）
        # を判定する。請求項番号順の全体走査だと、無関係な独立請求項が先に
        # 「複数のN」を導入しただけで、別の独立請求項の裸「前記N」まで
        # 群先行警告になってしまう（例：請求項1「複数の回線」導入後、
        # 独立した請求項2で「回線」を単数導入しても誤って群参照扱いされる）。
        plural_intro_words = {}
        _serial_enum_seen = set()
        first_seen_as_plural = _scan_first_seen_as_plural(
            ancestor_tokens + tokens, intro_words=plural_intro_words)

        for i, t in enumerate(tokens):
            if t['surf'] not in _ZENSHOU_WORDS:
                continue
            if t['surf'] == '該' and i > 0 and tokens[i-1]['surf'] == '当':
                continue

            # 導入子（ある・或る・何らかの・いずれかの）が照応詞の直後に来る
            # 「前記あるX」は、導入と参照の範疇の衝突（形式的に誤り）。
            _intro = _introducer_after_zenshou(body, tokens, i)
            if _intro:
                issues.append(_introducer_collision_issue(num, t['surf'], *_intro))
                continue

            # 「前記第２、第１の電極」（序数の列挙形）：1つの照応詞が複数の先行詞を
            # 同時に指す書き方で、先行詞の照合（「前記第２」だけを切り出した error 等）は
            # 意味を成さない。書き方そのものの問題として TC12 が警告するので、
            # ここでは照合せず TC12 参照の info にする。
            _em = _SERIAL_ENUM_AFTER_PAT.match(body, tokens[i]['end'])
            if _em:
                if (num, _em.group(0)) not in _serial_enum_seen:
                    _serial_enum_seen.add((num, _em.group(0)))
                    issues.append({
                        'claim': num, 'level': 'info',
                        'word': t['surf'], 'noun': _em.group(0),
                        'msg': (f"請求項{num}：「{t['surf']}{_em.group(0)}…」は序数の列挙形のため、"
                                f"先行詞の照合を行っていません。個別に記載する書き換えは"
                                f"TC12（序数の列挙形）の指摘を参照してください。"),
                    })
                continue

            # 「前記全ての／すべての／それぞれのN」（「前記各N」と同型の二重委任）
            if t['surf'] not in _TOUGAI_WORDS:
                _qa = _quant_after_zenshou(body, tokens, i)
                if _qa:
                    _quant, _qnoun = _qa
                    _plural = first_seen_as_plural.get(_qnoun) is True
                    _single = (not _plural) and (
                        _found_in_scope(_qnoun, tokens[:i])
                        or (len(direct_parents) <= 1
                            and _found_in_scope(_qnoun, ancestor_tokens)))
                    if ((_plural or _single)
                            and (num, _qnoun, 'quant', _quant) not in _uniqueness_seen):
                        _uniqueness_seen.add((num, _qnoun, 'quant', _quant))
                        issues.append(_zenshou_quant_issue(
                            num, t['surf'], _quant, _qnoun, plural=_plural))
                    continue

            noun, noun_start, _noun_end = _noun_after_zenshou(tokens, i)
            if not noun:
                continue

            # 「次回の前記N」：「前記N」は導入済みの回そのものなので「次回」と食い違う。
            # 「次回のN」の名前で導入済みなら、その名前の参照なので対象外。
            _iw = _ITERATION_BEFORE_ZENSHOU.search(body[:t['start']])
            if (_iw and _is_event_noun(noun)
                    and (num, noun, 'iteration', _iw.group(1)) not in _uniqueness_seen):
                _intro_name = f"{_iw.group(1)}の{noun}"
                if (_intro_name not in body[:t['start']]
                        and not any(_intro_name in claims.get(a, '') for a in ancestors)):
                    _uniqueness_seen.add((num, noun, 'iteration', _iw.group(1)))
                    issues.append(_iteration_zenshou_notice(num, t['surf'], noun, _iw.group(1)))

            # 弁別失敗：完全一致する定義名が無く、識別語（一の・他の・第Nの等）を省いた
            # 短縮形に当たる先行詞候補が複数ある（前記・上記のみ。当該は局所スコープ）。
            # 群として導入済みの名詞は既存の群先行警告があるため除く。
            if (t['surf'] not in _TOUGAI_WORDS
                    and first_seen_as_plural.get(noun) is not True
                    and (num, noun, 'bensetsu') not in _uniqueness_seen):
                _quick = set()
                for _a in [num] + sorted(ancestors):
                    _quick.update(_bensetsu_candidates(
                        noun, claim_defined_nouns.get(_a, {}), claim_dearu_defs.get(_a, [])))
                if len(_quick) >= 2:
                    _scope = ancestor_tokens + tokens[:i]
                    _defined_here = _collect_defined_nouns(_scope)
                    if noun not in _defined_here:
                        _cands = _bensetsu_candidates(noun, _defined_here, _find_dearu_defs(_scope))
                        if (len(_cands) >= 2
                                and not _preceding_clause_disambiguates(tokens, i)):
                            _uniqueness_seen.add((num, noun, 'bensetsu'))
                            issues.append(_bensetsu_issue(num, t['surf'], noun, _cands))

            # 注：位置接尾辞（側・内・上等）の除去はここでは行わない。
            # 「肌面側」のようにフルネームが先行詞として正しく定義されている場合、
            # 事前に剥ぎ取ってしまうとフルネームでの照合機会を失う。
            # _found_in_scope_ex が「フルネームで先に照合→ダメなら位置接尾辞を
            # 剥いだ基底名詞で再照合」という正しい優先順位を内部で行うため、
            # ここでは noun を書き換えずそのまま渡す（tokenizer.py の
            # _found_in_scope_ex 例外1・design memo 参照）。

            # 「量化子＋の＋前記X」パターン検出（例：「複数の前記端末」）
            # 日本語名詞は数のマーキングがないため常に誤りとは言い切れないが、
            # 群全体か一部かの指示範囲が文脈なしには定まらず曖昧になりやすい。
            quant = None
            if t['surf'] in _ZENSHOU_WORDS and t['surf'] not in _TOUGAI_WORDS:
                quant = _quant_prefix_before(tokens, i)
            # 「前記複数のパン生地のそれぞれの前記膨張率」のように、それぞれの直前が
            # 「名詞＋の」なら、それぞれは後置分配（Nのそれぞれ）で分配先Nが文面に
            # 明示されている。「それぞれの前記X」の前置型（分配先不明）とは別物なので対象外。
            if quant and quant in _DISTRIB_QUANT_WORDS and _distrib_has_domain(tokens, i, quant):
                quant = None
            if quant and quant in _DISTRIB_QUANT_WORDS:
                issues.append({
                    'claim': num, 'level': 'warning',
                    'word': t['surf'], 'noun': noun,
                    'msg': (
                        f"請求項{num}：「{quant}の{t['surf']}{noun}」は「{quant}」が"
                        f"何を一つずつ指しているか文面だけでは特定できません。"
                        f"「{noun}」が単数で導入されている場合、何に対する「{quant}」なのか"
                        f"不明確になります（明確性要件のリスク）。「{noun}」が複数導入されている"
                        f"場合も、その複数性が「{noun}」自身によるものか別の先行する複数物に"
                        f"よるものかが文面から読み取れません。「{quant}」が指す対象を"
                        f"明示する書き方への変更を検討してください。"
                    ),
                })
            elif quant:
                issues.append({
                    'claim': num, 'level': 'warning',
                    'word': t['surf'], 'noun': noun,
                    'msg': (
                        f"請求項{num}：「{quant}の{t['surf']}{noun}」は指す範囲（群全体か一部か）が"
                        f"曖昧になりやすい書き方です。書き換え例："
                        f"「前記{quant}の{noun}」（群参照）／"
                        f"「前記{quant}の{noun}のそれぞれ」（分配参照）／"
                        f"「前記{quant}の{noun}のうちの少なくとも１つ」（部分参照）。"
                    ),
                })

            # 「接頭辞としての各＋前記X」パターン検出（例：「各前記端末」）
            # 「前記X」は導入済みの対象を指す参照で、「各」はそれを一つずつ分配する量化。
            # 分配する集合（ドメイン）が先行詞の側に明示されていないと、「各」が何を一つずつ
            # 指すのかを読み手が補うことになる。実例（複数のXで導入されず、「各AにXが設置され」
            # 型の単数導入やXごと・各Xで導入されたもの）はこの形に集中するため、
            # 先行詞を「複数のX」として導入し直す案を最初に示す。
            if (t['surf'] in _ZENSHOU_WORDS and t['surf'] not in _TOUGAI_WORDS
                    and i >= 1
                    and tokens[i - 1]['surf'] == '各'
                    and tokens[i - 1].get('pos') == '接頭辞'):
                issues.append({
                    'claim': num, 'level': 'warning',
                    'word': t['surf'], 'noun': noun,
                    'msg': (
                        f"請求項{num}：「各{t['surf']}{noun}」は、導入済みの「{noun}」を"
                        f"「{t['surf']}」で指したうえで「各」で分配する語順です。"
                        f"分配する集合（ドメイン）が先行詞の側に明示されていないと、"
                        f"「各」が何を一つずつ指しているかを読み手が補うことになります。"
                        f"意図に応じて次のいずれかに書き換えてください："
                        f"先行詞を「複数の{noun}」として導入する、"
                        f"「{t['surf']}複数の{noun}のそれぞれ」（複数の群から分配）、"
                        f"「{t['surf']}{noun}のそれぞれ」（複数先行詞がある場合）。"
                    ),
                })

            # 「前記Xの各々」：単数導入のXへの後置分配（多項従属は対象外）
            # 「複数の前記Xの各々」は上の量化子前置ルールで警告済みのため対象外
            if (t['surf'] not in _TOUGAI_WORDS and len(direct_parents) <= 1
                    and not quant
                    and _POST_DISTRIB_PAT.match(body[_noun_end:_noun_end + 6])
                    and not _COORD_BEFORE_PAT.search(body[max(0, t['start'] - 4):t['start']])
                    and (num, noun, 'post_distrib') not in _uniqueness_seen):
                _pd_issue = _post_distrib_cardinality_issue(
                    num, t['surf'], noun, ancestor_tokens + tokens[:i])
                if _pd_issue:
                    _uniqueness_seen.add((num, noun, 'post_distrib'))
                    issues.append(_pd_issue)

            zenshou_end = tokens[i]['end']
            verb_modified = noun_start > zenshou_end  # 「前記AしたB」パターン

            prefix = tokens[:i]  # 同一請求項の前方

            _bridge_src = None
            _head_only_src = None
            if t['surf'] in _TOUGAI_WORDS:
                # 当該・該：同一請求項の前方のみ
                # allow_modifier_bridge=False: 「所定のN」等の限定詞を落とした
                # 主要部のみ一致は found とみなさない（③、下の not found ブロックで
                # 専用ERRORにする）。_head_only_src にその際の先行詞側の文字列が残る。
                found, _, _, _head_only_src = _found_in_scope_ex(
                    noun, prefix, allow_modifier_bridge=False)
                if not found:
                    # ② 束縛変数回収: 「各N」「Nのそれぞれ」等、実際に分配
                    # （各要素ごとの束縛変数）が確立された先行詞がある場合のみ
                    # 「当該N」の束縛変数受け取りを許容する。「複数のN」のように
                    # 分配マーカー（各／それぞれ等）を伴わず群として導入された
                    # だけの場合は対象外（分配文脈がなければ「当該N」がどの
                    # 個体を指すか定まらないため。E-type照応の成立条件）。
                    # 判定は「直近の群の言及」で行う（2026-11-18）。遠い位置の
                    # 「前記複数のNのそれぞれ」だけを根拠に、その後に分配語なしで
                    # 再び群が言及された後の「当該N」まで許容すると、分配の効力範囲
                    # （ループ変数のブロック）を越えた参照を見逃す。直近の言及が
                    # 分配つきであるときだけ束縛変数として受ける。
                    _defined_prefix = _collect_defined_nouns(prefix)
                    _ref_prefix = _collect_distributive_refs(prefix)
                    _mentions = []  # (トークン位置, 分配つきか)
                    for _qpfx, _ in _LEADING_QUANT_PREFIXES:
                        _key = _qpfx + noun
                        for _o in _defined_prefix.get(_key, []) + _ref_prefix.get(_key, []):
                            _mentions.append((_o.position, bool(_o.distributive)))
                        # 分配語を伴わない「前記＋群」の参照も言及として数える
                        _dist_pos = {_o.position for _o in _ref_prefix.get(_key, [])}
                        for _j, _tj in enumerate(prefix):
                            if _tj['surf'] in _ZENSHOU_WORDS:
                                _sp = _noun_span(prefix, _j + 1)
                                if _sp and _span_to_str(_sp) == _key:
                                    _mentions.append((_j + 1, (_j + 1) in _dist_pos))
                    if _mentions and max(_mentions)[1]:
                        found = True
                if found:
                    # 後付け修飾節：「推定された当該吸気量」のように、当該Xの
                    # 直前に連体修飾節が付いている場合、Xは既に一意に定まって
                    # いるため絞り込みとして機能しない（前記と同じ理由、
                    # _pre_modifier_clause_start参照）。前記側は実装済みだが
                    # 当該側は未対応だった（2026-10-06ユーザー指摘で発見）。
                    _mod_start = _pre_modifier_clause_start(tokens, i, _noun_end)
                    if _mod_start is not None:
                        mod_text = body[tokens[_mod_start]['start']:tokens[i]['start']]
                        issues.append(_pre_modifier_warning(
                            num, t['surf'], noun, mod_text,
                            _following_no_head(tokens, i, _noun_end)))
                    else:
                        _mod_start = _passive_temporal_clause_start(tokens, i)
                        if _mod_start is not None:
                            mod_text = body[tokens[_mod_start]['start']:tokens[i]['start']]
                            issues.append(_passive_temporal_notice(num, t['surf'], noun, mod_text))
                        else:
                            _tl, _te = _temporal_limiter_start(tokens, i)
                            if _tl is not None:
                                issues.append(_temporal_limiter_warning(
                                    num, t['surf'], noun,
                                    body[tokens[_tl]['start']:tokens[i]['start']],
                                body[tokens[_tl]['start']:tokens[_te + 1]['start']]))
            else:
                # 前記・上記
                # まず同一請求項の前方で見つかれば常にOK
                _prefix_found, _bridge_src, _verb_origin, _ = _found_in_scope_ex(
                    noun, prefix, plural_map=first_seen_as_plural)
                if _prefix_found:
                    if _bridge_src:
                        issues.append({
                            'claim': num, 'level': 'info',
                            'word': t['surf'], 'noun': noun,
                            'msg': (f"請求項{num}：「{t['surf']}{noun}」の先行詞「{_bridge_src}」に"
                                    f"スペルアウト括弧書きが含まれています。"
                                    f"括弧書きを省いた「{_PAREN_PAT.sub('', _bridge_src)}」で"
                                    f"先に導入することを推奨します。"),
                        })
                    if verb_modified:
                        issues.append(_description_anaphor_issue(
                            num, t['surf'], noun, body[zenshou_end:noun_start],
                            [x for x in tokens[i + 1:] if x['start'] >= zenshou_end
                             and x['end'] <= noun_start],
                            body[:t['start']] + ''.join(claims[a] for a in sorted(ancestors))))
                    else:
                        if _verb_origin and (num, noun, 'verb_origin') not in _uniqueness_seen:
                            _uniqueness_seen.add((num, noun, 'verb_origin'))
                            issues.append(_verb_origin_suggestion(num, t['surf'], noun))
                        # 同一請求項内でnounが照応詞なしで複数回導入されていないか
                        # （唯一性崩壊の請求項内版：例えば推定手段と測定手段が
                        # それぞれ独立に「生地の弾力」を裸名詞で導入した場合、
                        # 後続の「前記弾力」がどちらを指すか特定できない）
                        same_claim_defined = _collect_defined_nouns(tokens[:i])
                        # 「前記N用の〜」は用途どうしの参照なので「N用」も数える
                        _uniq_nouns = claim_defined_nouns
                        if not _is_purpose_suffix(tokens, _token_at(tokens, noun_start + len(noun))):
                            _uniq_nouns = claim_uniq_nouns
                            same_claim_defined = _without_purpose(same_claim_defined)
                        same_claim_dup = (len(same_claim_defined.get(noun, [])) > 1
                                           and not _preceding_clause_disambiguates(tokens, i)
                                           and not _followed_by_distributive_marker(
                                               body, noun_start + len(noun)))
                        if len(direct_parents) > 1:
                            # 多項従属: 各親スコープで独立して唯一性を評価。
                            # 「請求項1又は2に記載の〜」は一方を選べば必ず一意なので、
                            # いずれか1つの親スコープ内で複数定義がある場合のみ警告する。
                            bare = set()
                            for parent in direct_parents:
                                p_ancs = get_all_ancestors(parent, dep_map, _cache) | {parent}
                                p_items = {a: claim_body_items[a] for a in p_ancs if a in claim_body_items}
                                p_bare = _bare_claims_tokenized(noun, p_items, _uniq_nouns)
                                if len(p_bare) > 1:
                                    bare |= p_bare
                        else:
                            anc_body_toks = {a: claim_body_items[a] for a in ancestors if a in claim_body_items}
                            bare = _bare_claims_tokenized(noun, anc_body_toks, _uniq_nouns)
                            if noun in same_claim_defined:
                                bare.add(num)
                        # 祖先請求項の中で同じ名詞句が照応詞なしで複数回導入されている場合
                        # （請求項1内に「複数のN」が2箇所）。請求項単位の集計では1件に
                        # 数えられて見逃すため、導入箇所数でも判定する。
                        _anc_dup = None
                        if not same_claim_dup and len(bare) <= 1:
                            for _a in sorted(bare - {num}):
                                _cnt = len(_uniq_nouns.get(_a, {}).get(noun, []))
                                if _cnt > 1:
                                    _anc_dup = (_a, _cnt)
                                    break
                        if (len(bare) > 1 or same_claim_dup or _anc_dup) and (num, noun) not in _uniqueness_seen:
                            _uniqueness_seen.add((num, noun))
                            _iteration = _iteration_alias(
                                noun, [claims[a] for a in sorted(ancestors) if a in claims] + [body[:t['start']]])
                            if _anc_dup:
                                issues.append(_uniqueness_warning_ancestor_claim(
                                    num, t['surf'], noun, *_anc_dup, iteration=_iteration))
                            elif same_claim_dup:
                                issues.append(_uniqueness_warning_same_claim(
                                    num, t['surf'], noun, len(same_claim_defined[noun]),
                                    bare if len(bare) > 1 else None, _iteration))
                            else:
                                issues.append(_uniqueness_warning(num, t['surf'], noun, bare, _iteration))
                        # 早いものがち：群（複数のN）が先行しているのに裸照応
                        if (first_seen_as_plural.get(noun) is True
                                and (num, noun) not in _plural_intro_seen):
                            _plural_intro_seen.add((num, noun))
                            issues.append(_plural_intro_warning(
                                num, t['surf'], noun, plural_intro_words.get(noun, '複数'),
                                _genitive_before(tokens, i)))
                        # 後付け修飾節：先行詞が既に一意なのに直前の連体修飾節
                        # （「前記Aが〜した前記B」「出力された前記B」等、主語の
                        # 有無・時制を問わない）で絞り込もうとしている。
                        # 群として導入された先行詞は部分参照の意図がありうるため対象外。
                        if (len(bare) <= 1 and not same_claim_dup
                                and first_seen_as_plural.get(noun) is not True):
                            _mod_start = _pre_modifier_clause_start(tokens, i, _noun_end)
                            if _mod_start is not None:
                                mod_text = body[tokens[_mod_start]['start']:tokens[i]['start']]
                                issues.append(_pre_modifier_warning(
                            num, t['surf'], noun, mod_text,
                            _following_no_head(tokens, i, _noun_end)))
                            else:
                                # 「〜された後の前記X」：受身節＋時間名詞を挟むパターン
                                _mod_start = _passive_temporal_clause_start(tokens, i)
                                if _mod_start is not None:
                                    mod_text = body[tokens[_mod_start]['start']:tokens[i]['start']]
                                    issues.append(_passive_temporal_notice(num, t['surf'], noun, mod_text))
                                else:
                                    _tl, _te = _temporal_limiter_start(tokens, i)
                                    if _tl is not None:
                                        issues.append(_temporal_limiter_warning(
                                            num, t['surf'], noun,
                                            body[tokens[_tl]['start']:tokens[i]['start']],
                                body[tokens[_tl]['start']:tokens[_te + 1]['start']]))
                    continue
                if len(direct_parents) <= 1:
                    # 単項従属または独立：全祖先を結合してチェック
                    found, _bridge_src, _verb_origin, _ = _found_in_scope_ex(
                        noun, ancestor_tokens, plural_map=first_seen_as_plural)
                else:
                    # 多項従属：択一引用はどの枝で読んでも明確でなければならない
                    # （36条6項2号）。全ての直接親のスコープで見つかる場合のみ成立。
                    # 「請求項1，8又は9に記載の〜」で先行詞が請求項8にしかない場合、
                    # 請求項1を選んで読むと先行詞が欠落し不明確になる。
                    _parent_results = [
                        (p, _found_in_scope_ex(
                            noun,
                            _scope_tokens_for_parent(p, dep_map, claim_tokens, _cache, _scope_toks_cache),
                            plural_map=first_seen_as_plural))
                        for p in direct_parents
                    ]
                    found = all(r[0] for _, r in _parent_results)
                    _bridge_src = next((r[1] for _, r in _parent_results if r[1]), None)
                    _verb_origin = next((r[2] for _, r in _parent_results if r[0]), False)
                    _missing_parents = [p for p, r in _parent_results if not r[0]]

            if not found:
                suppressed = False
                if t['surf'] in _TOUGAI_WORDS and _head_only_src:
                    # ③ 主要部のみ一致（修飾語脱落）：候補数を問わず曖昧性確定のためERROR。
                    # 「前記」側の限定詞ブリッジ（同じ例外3）は許容したままなので
                    # ここで初めて not found になるのは当該・該のみ。
                    issues.append(_head_match_error(num, t['surf'], noun, _head_only_src))
                    continue
                if t['surf'] in _TOUGAI_WORDS:
                    for j, tj in enumerate(prefix):
                        if tj['surf'] in ('前記', '上記'):
                            prev_noun, *_ = _noun_after_zenshou(tokens, j)
                            if prev_noun == noun:
                                prev_scope = ancestor_tokens + tokens[:j]
                                if _found_in_scope(noun, prev_scope):
                                    suppressed = True
                                    break
                # 早いものがち戦略：前記/上記で裸の先行詞が見つからないが、
                # 「複数のN」（群）として先に導入されている場合は、
                # 「先行詞なしエラー」ではなく「群先行による唯一性崩れ」警告にする。
                # （群は登録済みであり、欠けているのは原子としての名称だけ）
                # 当該・該はこのルールの対象外（局所スコープのため従来エラーを維持）。
                if (not suppressed and t['surf'] not in _TOUGAI_WORDS
                        and first_seen_as_plural.get(noun) is True):
                    if (num, noun) not in _plural_intro_seen:
                        _plural_intro_seen.add((num, noun))
                        issues.append(_plural_intro_warning(
                                num, t['surf'], noun, plural_intro_words.get(noun, '複数'),
                                _genitive_before(tokens, i)))
                    suppressed = True

                # 「前記各X」: 「各」は前記と違い先行詞（談話参照点）を要求しない
                # 量化子で、核名詞Xの外延から自前でドメインを調達できる。核名詞Xが
                # スコープ内で定義済み（複数のX・裸のX・数詞X等）であれば、
                # 「前記各X」はその確立済みドメインを指す正当な参照として扱う
                # （「前記各X」を検出する専用ルールが無く、字面一致頼みで
                #  「先行詞なし」誤エラーになっていたのを修正：特許7919105等で発見）。
                if (not suppressed and t['surf'] not in _TOUGAI_WORDS
                        and noun.startswith('各') and len(noun) > 1):
                    _core = noun[1:]
                    if first_seen_as_plural.get(_core) is True:
                        suppressed = True
                        if (num, noun, 'kaku') not in _uniqueness_seen:
                            _uniqueness_seen.add((num, noun, 'kaku'))
                            issues.append(_zenshou_kaku_issue(num, t['surf'], _core, plural=True))
                    elif _found_in_scope(_core, prefix):
                        suppressed = True
                        if (num, noun, 'kaku') not in _uniqueness_seen:
                            _uniqueness_seen.add((num, noun, 'kaku'))
                            issues.append(_zenshou_kaku_issue(num, t['surf'], _core, plural=False))
                    elif len(direct_parents) <= 1 and _found_in_scope(_core, ancestor_tokens):
                        suppressed = True
                        if (num, noun, 'kaku') not in _uniqueness_seen:
                            _uniqueness_seen.add((num, noun, 'kaku'))
                            issues.append(_zenshou_kaku_issue(num, t['surf'], _core, plural=False))
                    elif len(direct_parents) > 1 and any(
                            _found_in_scope(
                                _core,
                                _scope_tokens_for_parent(
                                    p, dep_map, claim_tokens, _cache, _scope_toks_cache))
                            for p in direct_parents):
                        suppressed = True

                if not suppressed and t['surf'] in _TOUGAI_WORDS:
                    # ⑤ 先行詞が親請求項に存在 → WARN（前記推奨）
                    if _found_in_scope(noun, ancestor_tokens):
                        issues.append({
                            'claim': num, 'level': 'warning',
                            'word': t['surf'], 'noun': noun,
                            'msg': (
                                f"請求項{num}：「{t['surf']}{noun}」の先行詞は"
                                f"同一請求項内ではなく親請求項に存在します。"
                                f"「当該」のスコープは同一請求項内のみです。"
                                f"「前記{noun}」への変更を検討してください。"
                            ),
                        })
                        suppressed = True
                    # else: ⑤より先行詞が見つからない → suppressedのまま → 下のエラー報告へ

                if not suppressed:
                    if t['surf'] not in _TOUGAI_WORDS and len(direct_parents) > 1:
                        # 多項従属の場合、先行詞が欠落している枝（親請求項）を示す
                        # （択一引用はどの枝で読んでも明確でなければならないため）
                        detail = f"（請求項{_missing_parents}を選択した場合に先行詞が見つかりません）"
                    elif t['surf'] not in _TOUGAI_WORDS:
                        dep_chain = sorted(ancestors)
                        detail = (f"（参照先：同一請求項前方＋従属元{dep_chain}）"
                                  if dep_chain else "")
                    else:
                        detail = "（当該・該のスコープは従属元を含みません）"
                    # 序数の表記ゆれ（第１／第1／第一）：値が同じで表記だけ違う先行詞があれば
                    # 「先行詞なし」ではなく表記の不一致として示す
                    if t['surf'] not in _TOUGAI_WORDS:
                        _ov = (_ordinal_notation_variant(noun, tokens[:i])
                               or _ordinal_notation_variant(noun, ancestor_tokens))
                        if _ov:
                            issues.append(_ordinal_notation_warning(
                                num, t['surf'], noun, _ov))
                            continue
                    # 記述限定詞（所定の等）＋N：核名詞Nが先行詞にあれば「先行詞が無い」ではなく
                    # 「後付け修飾（再絞り込み禁止）」が正確な理由
                    _dm = (_DESCRIPTIVE_LIMITER_PAT.match(noun)
                           if t['surf'] not in _TOUGAI_WORDS else None)
                    if _dm and (_found_in_scope(_dm.group(2), tokens[:i])
                                or _found_in_scope(_dm.group(2), ancestor_tokens)):
                        issues.append(_retighten_warning(
                            num, t['surf'], _dm.group(2), _dm.group(1)))
                        continue
                    # 複合位置語ヒント：「前記基板直下」→「基板」が定義済みなら書き換えを提案
                    full_scope = ancestor_tokens + tokens[:i]
                    base, loc = _loc_compound_hint(noun, full_scope)
                    if base:
                        detail += f"。「{base}」は定義済みです。「{t['surf']}{base}の{loc}」と書き換えることを検討してください"
                    issues.append({
                        'claim': num, 'level': 'error',
                        'word': t['surf'], 'noun': noun,
                        'msg': f"請求項{num}：「{t['surf']}{noun}」の先行詞がスコープ内に見つかりません{detail}",
                    })
            elif verb_modified:
                # 先行詞は見つかったが「前記AしたB」パターン（祖先スコープから解決）
                if _bridge_src:
                    issues.append({
                        'claim': num, 'level': 'info',
                        'word': t['surf'], 'noun': noun,
                        'msg': (f"請求項{num}：「{t['surf']}{noun}」の先行詞「{_bridge_src}」に"
                                f"スペルアウト括弧書きが含まれています。"
                                f"括弧書きを省いた「{_PAREN_PAT.sub('', _bridge_src)}」で"
                                f"先に導入することを推奨します。"),
                    })
                issues.append(_description_anaphor_issue(
                    num, t['surf'], noun, body[zenshou_end:noun_start],
                    [x for x in tokens[i + 1:] if x['start'] >= zenshou_end
                     and x['end'] <= noun_start],
                    body[:t['start']] + ''.join(claims[a] for a in sorted(ancestors))))
            elif t['surf'] not in _TOUGAI_WORDS:
                # 前記/上記・先行詞あり・動詞修飾なし → ブリッジ通知 + 唯一性チェック
                if _bridge_src:
                    issues.append({
                        'claim': num, 'level': 'info',
                        'word': t['surf'], 'noun': noun,
                        'msg': (f"請求項{num}：「{t['surf']}{noun}」の先行詞「{_bridge_src}」に"
                                f"スペルアウト括弧書きが含まれています。"
                                f"括弧書きを省いた「{_PAREN_PAT.sub('', _bridge_src)}」で"
                                f"先に導入することを推奨します。"),
                    })
                if _verb_origin and (num, noun, 'verb_origin') not in _uniqueness_seen:
                    _uniqueness_seen.add((num, noun, 'verb_origin'))
                    issues.append(_verb_origin_suggestion(num, t['surf'], noun))
                # 同一請求項内でnounが照応詞なしで複数回導入されていないか
                # （唯一性崩壊の請求項内版。上のブロックと同じロジック）
                same_claim_defined = _collect_defined_nouns(tokens[:i])
                # 「前記N用の〜」は用途どうしの参照なので「N用」も数える
                _uniq_nouns = claim_defined_nouns
                if not _is_purpose_suffix(tokens, _token_at(tokens, noun_start + len(noun))):
                    _uniq_nouns = claim_uniq_nouns
                    same_claim_defined = _without_purpose(same_claim_defined)
                same_claim_dup = (len(same_claim_defined.get(noun, [])) > 1
                                   and not _preceding_clause_disambiguates(tokens, i)
                                   and not _followed_by_distributive_marker(
                                       body, noun_start + len(noun)))
                if len(direct_parents) > 1:
                    # 多項従属: 各親スコープで独立して唯一性を評価。
                    # 「請求項3又は4に記載の〜」は一方を選べば必ず一意なので、
                    # いずれか1つの親スコープ内で複数定義がある場合のみ警告する。
                    bare = set()
                    for parent in direct_parents:
                        p_ancs = get_all_ancestors(parent, dep_map, _cache) | {parent}
                        p_items = {a: claim_body_items[a] for a in p_ancs if a in claim_body_items}
                        p_bare = _bare_claims_tokenized(noun, p_items, _uniq_nouns)
                        if len(p_bare) > 1:
                            bare |= p_bare
                else:
                    anc_body_toks = {a: claim_body_items[a] for a in ancestors if a in claim_body_items}
                    bare = _bare_claims_tokenized(noun, anc_body_toks, _uniq_nouns)
                    if noun in same_claim_defined:
                        bare.add(num)
                # 引用先の1つの請求項内で同じ名詞句が照応詞なしで複数回導入されている場合
                # （請求項1内に「複数のN」が2箇所）。請求項単位の集計では1件に数えられて
                # 見逃すため、導入箇所数でも判定する。
                _anc_dup = None
                if not same_claim_dup and len(bare) <= 1:
                    if len(direct_parents) > 1:
                        _dup_scope = set()
                        for parent in direct_parents:
                            _dup_scope |= get_all_ancestors(parent, dep_map, _cache) | {parent}
                    else:
                        _dup_scope = set(ancestors)
                    for _a in sorted(_dup_scope):
                        _cnt = len(_uniq_nouns.get(_a, {}).get(noun, []))
                        if _cnt > 1:
                            _anc_dup = (_a, _cnt)
                            break
                if (len(bare) > 1 or same_claim_dup or _anc_dup) and (num, noun) not in _uniqueness_seen:
                    _uniqueness_seen.add((num, noun))
                    _iteration = _iteration_alias(
                        noun, [claims[a] for a in sorted(ancestors) if a in claims] + [body[:t['start']]])
                    if _anc_dup:
                        issues.append(_uniqueness_warning_ancestor_claim(
                            num, t['surf'], noun, *_anc_dup, iteration=_iteration))
                    elif same_claim_dup:
                        issues.append(_uniqueness_warning_same_claim(
                            num, t['surf'], noun, len(same_claim_defined[noun]),
                            bare if len(bare) > 1 else None, _iteration))
                    else:
                        issues.append(_uniqueness_warning(num, t['surf'], noun, bare, _iteration))
                # 早いものがち：群（複数のN）が先行しているのに裸照応
                if (first_seen_as_plural.get(noun) is True
                        and (num, noun) not in _plural_intro_seen):
                    _plural_intro_seen.add((num, noun))
                    issues.append(_plural_intro_warning(
                                num, t['surf'], noun, plural_intro_words.get(noun, '複数'),
                                _genitive_before(tokens, i)))
                # 後付け修飾節：先行詞が既に一意なのに直前の連体修飾節
                # （「前記Aが〜した前記B」「出力された前記B」等、主語の
                # 有無・時制を問わない）で絞り込もうとしている。
                # 群として導入された先行詞は部分参照の意図がありうるため対象外。
                if (len(bare) <= 1 and not same_claim_dup
                        and first_seen_as_plural.get(noun) is not True):
                    _mod_start = _pre_modifier_clause_start(tokens, i, _noun_end)
                    if _mod_start is not None:
                        mod_text = body[tokens[_mod_start]['start']:tokens[i]['start']]
                        issues.append(_pre_modifier_warning(
                            num, t['surf'], noun, mod_text,
                            _following_no_head(tokens, i, _noun_end)))
                    else:
                        # 「〜された後の前記X」：受身節＋時間名詞を挟むパターン
                        _mod_start = _passive_temporal_clause_start(tokens, i)
                        if _mod_start is not None:
                            mod_text = body[tokens[_mod_start]['start']:tokens[i]['start']]
                            issues.append(_passive_temporal_notice(num, t['surf'], noun, mod_text))
                        else:
                            _tl, _te = _temporal_limiter_start(tokens, i)
                            if _tl is not None:
                                issues.append(_temporal_limiter_warning(
                                    num, t['surf'], noun,
                                    body[tokens[_tl]['start']:tokens[i]['start']],
                                body[tokens[_tl]['start']:tokens[_te + 1]['start']]))
    issues.extend(_iteration_purpose_notices(claims, dep_map, claim_tokens))
    return issues


# check_zenshou から参照される旧API互換ラッパー
def extract_noun_phrase_after(text, pos):
    """旧API互換：pos以降の名詞句を (noun, consumed) で返す。"""
    tokens = _tokenize(text[pos:])
    span = _noun_span(tokens, 0)
    noun = _span_to_str(span)
    consumed = len(noun)
    return noun, consumed


def extract_defined_nouns(text):
    """テキスト中の名詞句を収集して {名詞句: list[Occurrence]} を返す。"""
    tokens = _tokenize(text)
    return _collect_defined_nouns(tokens)


def build_noun_groups(claims, dep_map, ref_hits, m3_issues):
    """
    名詞句ごとにグループ化した前記チェック情報を返す。
    各グループ：
    {
      "noun":        "通行人",
      "error":       False,       # いずれかの参照がエラーなら True
      "first_claim": 1,           # 初出請求項番号（先行詞がある最初の請求項）
      "refs": [                   # この名詞句への「前記」出現一覧
        {"claim": 2, "word": "前記", "error": False},
        ...
      ]
    }
    """
    # m3_issueのエラーセット: (claim, noun, word)
    # word を含めることで「前記物体」(正常)と「当該物体」(エラー)を区別する
    error_set = {(i['claim'], i['noun'], i.get('word', '')) for i in m3_issues
                 if i.get('level') == 'error'}
    # 互換用: (claim, noun) のみのセット（wordなしのissueに対応）
    error_set_no_word = {(i['claim'], i['noun']) for i in m3_issues
                         if i.get('level') == 'error' and 'word' not in i}
    info_set = {(i['claim'], i['noun'], i.get('word', '')) for i in m3_issues
                if i.get('level') == 'info'}
    warning_set = {(i['claim'], i.get('noun', ''), i.get('word', '')) for i in m3_issues
                   if i.get('level') == 'warning'}

    # ref_hitsを名詞句でグループ化
    groups = {}  # noun → group dict
    for hit in ref_hits:
        noun = hit['noun']
        if not noun:
            continue
        if noun not in groups:
            groups[noun] = {
                'noun': noun,
                'error': False,
                'first_claim': None,
                'refs': [],
            }
        is_err  = ((hit['claim'], noun, hit['word']) in error_set or
                   (hit['claim'], noun) in error_set_no_word)
        is_info = (hit['claim'], noun, hit['word']) in info_set
        is_warn = (hit['claim'], noun, hit['word']) in warning_set
        groups[noun]['refs'].append({
            'claim': hit['claim'],
            'word':  hit['word'],
            'pos':   hit.get('pos', 0),   # 請求項内文字位置
            'error': is_err,
            'verb_modified': is_info,
            'uniqueness_warning': is_warn,
        })
        if is_err:
            groups[noun]['error'] = True

    # 初出請求項を特定
    def _find_first_in(noun, target_nums):
        candidates = [noun]
        # 位置接尾辞フォールバック:
        # 「収容部内」→「収容部」も候補に追加
        # 「土台側」→「土台」も候補に追加
        # UniDicが複合語を一体化した場合、定義語は基底名詞であり
        # 請求項本文に接尾辞付き版が現れた場合、完全一致検索が失敗するため
        base = _strip_loc_suffix(noun)
        if base != noun and len(base) >= 2:
            candidates.append(base)
        # 「管理制御盤側」のようにUniDicが「盤側」を一語化して単独トークンにならない
        # 場合は _strip_loc_suffix が除去できない。M3本体（tokenizer の末尾位置接尾辞除去）は
        # これを許容して照合するので、一覧側も同じ基準で基底名詞を候補に加える
        # （しないと、M3はerrorを出さないのに一覧だけ「先行詞なし」になる不整合が出る）。
        if noun[-1:] in _LOC_SUFFIXES_BOUNDARY and len(noun) > 2:
            _b2 = noun[:-1]
            if _b2 not in candidates:
                candidates.append(_b2)
        for num in target_nums:
            body = claims.get(num)
            if body is None:
                continue
            for cand in candidates:
                idx = 0
                while True:
                    pos = body.find(cand, idx)
                    if pos < 0:
                        break
                    prefix = body[max(0, pos-2):pos]
                    if prefix not in ('前記', '上記', '当該') and body[max(0,pos-1):pos] != '該':
                        return num
                    idx = pos + 1
        return None

    _tok_cache: dict[int, list] = {}
    def _get_toks(num):
        toks = _tok_cache.get(num)
        if toks is None:
            toks = _tokenize(claims.get(num, ''))
            _tok_cache[num] = toks
        return toks

    for noun, g in groups.items():
        # 全refにref個別のfirst_claimを設定する
        # スコープ規則：
        #   前記/上記 → 同一請求項 ＋ 直接・間接の全従属元（get_all_ancestors）
        #   当該/該   → 同一請求項のみ
        #              ただし同一請求項前方に「前記N」（エラーなし）があれば祖先まで拡張
        g['first_claim'] = None  # グループレベルは使わない（UI互換のため後でも設定）
        for r in g['refs']:
            # キャッシュなしで呼び出し（各ref個別に計算）
            ancestors = get_all_ancestors(r['claim'], dep_map)
            if r['word'] in ('当該', '該'):
                # 当該拡張ルール: 同一請求項前方に正常な「前記N」があれば祖先スコープも使用
                claim_tokens = _get_toks(r['claim'])
                anc_tokens = []
                for a in sorted(ancestors):
                    anc_tokens += _get_toks(a)
                # 同一請求項の前方トークン列で「前記N」を探す
                suppressed_first = None
                for j, tj in enumerate(claim_tokens):
                    if tj['surf'] in ('前記', '上記'):
                        prev_noun, *_ = _noun_after_zenshou(claim_tokens, j)
                        if prev_noun == noun:
                            prev_scope = anc_tokens + claim_tokens[:j]
                            if _found_in_scope(noun, prev_scope):
                                # 「前記N」が正常 → 祖先スコープで先行詞を探せる
                                suppressed_first = _find_first_in(noun, sorted(ancestors | {r['claim']}))
                                break
                if suppressed_first is not None:
                    scope_nums = sorted(ancestors | {r['claim']})
                else:
                    scope_nums = [r['claim']]
            else:
                scope_nums = sorted(ancestors | {r['claim']})
            # エラー行（先行詞なし）はfirst_claim=Noneに固定
            if r['error']:
                r['first_claim'] = None
            else:
                r['first_claim'] = _find_first_in(noun, scope_nums)
        # first_claim=None かつ error=False → 先行詞が見つからなかった → エラーに補正
        for r in g['refs']:
            if not r['error'] and r['first_claim'] is None:
                r['error'] = True
        # グループレベルのfirst_claim: refのfirst_claimの最小値（フォールバック用）
        valid = [r['first_claim'] for r in g['refs'] if r['first_claim'] is not None]
        g['first_claim'] = min(valid) if valid else None

    # 全 (group, ref) をフラット化して請求項昇順→noun名昇順でソートして返す
    for g in groups.values():
        g['refs'].sort(key=lambda r: r['claim'])
    return sorted(groups.values(), key=lambda g: (g['refs'][0]['claim'] if g['refs'] else 0, g['noun']))


# ══════════════════════════════════════════════════════════
# 表記ゆれ警告：「夫々」「其々」「同士」
# ══════════════════════════════════════════════════════════

def check_pronoun_variants(claims: dict[int, str]) -> list[dict]:
    """「夫々」「其々」のような表記ゆれと助詞「の」の省略を警告する。

    問題パターン：
      1. 「前記端末夫々」（「の」なし）→ 「前記…の夫々」を推奨
      2. 「同士」（漢字）→ 「どうし」ひらがなを推奨
    """
    issues = []

    # パターン1: 「前記/上記/当該/該 + ... + [夫其各]々」（「の」なし）
    # または、「複数の」などの限定詞 + ... + 「各々」（「の」なし）
    futatsu_pat = re.compile(
        r'((?:前記|上記|当該|該|複数の|複数個の|多数の|複数).+?)([夫其各]々)(?!の)',
        re.UNICODE | re.DOTALL
    )

    # パターン2: 「同士」（漢字）
    doushi_pat = re.compile(r'同士', re.UNICODE)

    for num in sorted(claims.keys()):
        body = claims[num]

        # パターン1: 「夫々」「其々」の「の」なないケース
        for m in futatsu_pat.finditer(body):
            issues.append({
                'claim': num,
                'level': 'info',
                'check': 'style_pronoun_variants',
                'msg': (
                    f'請求項{num}：「{m.group(0)}」の表記について。'
                    f'「{m.group(2)}」は読みにくいため、ひらがなで「それぞれ」と書くことを推奨します。'
                    f'また、助詞「の」を挟んで「{m.group(1)}…の{m.group(2)}」と表記してください。'
                )
            })

        # パターン2: 「同士」（漢字）
        for m in doushi_pat.finditer(body):
            # 「を同士」「で同士」など、前置詞的な用法を確認
            start = max(0, m.start() - 2)
            context = body[start:m.end() + 2]
            issues.append({
                'claim': num,
                'level': 'info',
                'check': 'style_pronoun_variants',
                'msg': (
                    f'請求項{num}：「同士」について。'
                    f'読みやすくするため、ひらがなで「どうし」と表記することを推奨します。'
                )
            })

    return issues
