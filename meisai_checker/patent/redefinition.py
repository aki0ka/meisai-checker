# -*- coding: utf-8 -*-
"""M2：請求項間の構成要素の重複定義チェック。

照応詞（前記・当該）の解決ではなく、請求項間で同名の構成要素が
「前記」なしで二重に導入されていないかを突き合わせる。
補正で並列従属項の一方の構成要素を独立項に取り込んだ結果、
同名の構成要素が祖先と従属項で二重に定義されることがある。
"""
from __future__ import annotations

from ..tokenizer import _tokenize, _noun_span, _collect_defined_nouns, _get_title_noun_start
from .anaphora import get_all_ancestors


# 祖先での再導入検出から外す名詞（引用記載・汎用語）
_REDEF_SKIP_NOUNS = {'請求項', '記載', '前記', '上記', '場合', '状態', 'もの', 'こと'}


# 構成要素の列挙・取り込みに使う述語（「Nを含む」「Nを備える」等）
_REDEF_CONSTITUENT_VERBS = ('含', '備え', '有', '具備', '具え', '包含', '備わ')


def _is_intro_occurrence(tokens, occ):
    """Occurrence が発明の構成要素として列挙・取り込まれているか。

    構成要素 = 次のいずれかの形の名詞句（「Nを得る」のような産物・目的語は対象外）。
      ・「Nと、」  … 読点で区切られた列挙の項目末尾
      ・「Nとを備える」「Nを含む」 … 取り込み述語の直前
    """
    span = _noun_span(tokens, occ.position)
    if not span:
        return False
    nxt = occ.position + len(span)
    if nxt >= len(tokens):
        return False
    t1 = tokens[nxt]['surf']
    t2 = tokens[nxt + 1]['surf'] if nxt + 1 < len(tokens) else ''
    t3 = tokens[nxt + 2]['surf'] if nxt + 2 < len(tokens) else ''
    if t1 == 'と' and t2 == '、':
        return True
    if t1 == 'を' and t2.startswith(_REDEF_CONSTITUENT_VERBS):
        return True
    if t1 == 'と' and t2 == 'を' and t3.startswith(_REDEF_CONSTITUENT_VERBS):
        return True
    # 「Nをさらに有する」「Nを更に備える」
    if t1 == 'を' and t2 in ('さらに', '更に', 'また') and t3.startswith(_REDEF_CONSTITUENT_VERBS):
        return True
    return False


def _check_ancestor_redefinition(claims, dep_map, claim_defined_nouns, claim_tokens):
    """従属項が、引用先（祖先）請求項で既に裸導入された名詞を再び裸で導入していないか。

    補正で並列従属項の一方の構成要素を独立項に取り込んだ結果、
    「二次生地を得る発酵工程」のような同名の構成要素が祖先と従属項で二重に
    定義されることがある。従属項では「前記発酵工程」で受けるべきである。
    """
    cache = {}
    out = []
    for num in sorted(claims):
        mine = claim_defined_nouns.get(num, {})
        if not mine:
            continue
        ancestors = sorted(get_all_ancestors(num, dep_map, cache))
        for noun in mine:
            if len(noun) < 2 or noun in _REDEF_SKIP_NOUNS or '請求項' in noun:
                continue
            if not any(_is_intro_occurrence(claim_tokens[num], o) for o in mine[noun]):
                continue
            hit = [a for a in ancestors
                   if any(_is_intro_occurrence(claim_tokens[a], o)
                          for o in claim_defined_nouns.get(a, {}).get(noun, []))]
            if not hit:
                continue
            out.append({
                'claim': num, 'level': 'warning',
                'word': noun, 'noun': noun,
                'msg': (f"請求項{num}：「{noun}」は引用先の請求項{hit}で既に導入されていますが、"
                        f"請求項{num}でも「前記」なしで導入されています（同名の構成要素の重複定義）。"
                        f"請求項{hit[0]}の「{noun}」を指すなら「前記{noun}」とし、"
                        f"別の要素なら固有の名称を付与してください。"),
            })
    return out




def check_redefinition(claims, dep_map):
    """従属項が、祖先請求項で構成要素として導入済みの名詞を再び導入していないか。"""
    claim_tokens = {n: _tokenize(b) for n, b in claims.items()}
    defined = {}
    for n, toks in claim_tokens.items():
        ts = _get_title_noun_start(toks)
        defined[n] = _collect_defined_nouns(toks[:ts] if ts is not None else toks)
    return _check_ancestor_redefinition(claims, dep_map, defined, claim_tokens)
