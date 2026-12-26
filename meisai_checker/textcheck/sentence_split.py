# -*- coding: utf-8 -*-
"""TC9: 短文化ヒントチェック（特許ライティングマニュアル第2版 1-3/1-4）。

1-3: 文中箇条書き — 一文の中に（１）（２）等の箇条書きが埋め込まれている
1-4: 長いかっこ書き — かっこ内が長く（40文字超）、次の文に切り出せる可能性がある

スコープ: 明細書本文
"""

from __future__ import annotations

import re


# 1-3: 文中に複数の箇条番号が含まれる（半角・全角数字、括弧形式）
# （１）〜、（２）〜 または (1)〜、(2)〜 形式
_INLINE_ENUM_PAT = re.compile(
    r'[（(][０-９0-9１-９1-9]+[）)][^。]{2,}'   # 最初の番号付き要素
    r'(?:[、，,][（(][０-９0-9１-９1-9]+[）)][^。]{2,}){1,}'  # 続く番号付き要素
)

# 1-4: 長いかっこ書き（40文字超）
# 全角かっこ・半角かっこ両対応
_LONG_PAREN_PAT = re.compile(r'[（(]([^）)\n]{40,})[）)]')

# 1-4 除外: 英字略称のスペルアウト（ＣＰＵ：Central Processing Unit 等）
# 「[英字略称][：or :][英語フルネーム先頭]」パターンを含む括弧は容認
_ACRONYM_SPELLING_PAT = re.compile(r'[Ａ-ＺＡ-ｚA-Za-z]+[：:][A-Za-z]')

# 1-5: 条件節の多重化
# 〜するとき / 〜した場合 / 〜であれば / 〜ならば 等のマーカーを検出
# 「このとき」「そのとき」等の指示語連結は除外（直前がこ/そ/ど/あ+の）
_CONDITIONAL_PAT = re.compile(
    r'(?:する|した|される|された|の|な|た)とき'   # た: 超えたとき等
    r'|(?:する|した|される|された|で)あれば'
    r'|(?:する|した|される|された|な|で)ならば?'
    r'|(?:する|した|される|された|ある|な)(?:場合|際)に?(?:は|も)?',  # ある: である場合等
    re.UNICODE,
)
_DEICTIC_TOKI_PAT = re.compile(r'[こそどあ]のとき', re.UNICODE)
# OR接続詞で並列されている条件節はネストではないので除外
_OR_CONNECTIVE_PAT = re.compile(r'又は|若しくは|または|もしくは', re.UNICODE)
# 条件の帰結が「Ｘを実行し、」で閉じてから次の条件が来る形は並列であり入れ子ではない
_CLOSED_CONSEQUENT_PAT = re.compile(r'を[^、。を]{1,15}し、')


def _count_nested_conditions(sent):
    """条件節マーカーのうち、並列関係にあるものを除いた重なり数を返す。

    マーカー直後に読点がある場合（「場合に、利用者が項目を選択し、…した場合」）は、
    「し、」が次の条件の中身でありうるので並列とみなさない。
    """
    matches = list(_CONDITIONAL_PAT.finditer(sent))
    if not matches:
        return 0
    count = 1
    for prev, cur in zip(matches, matches[1:]):
        between = sent[prev.end():cur.start()]
        if between.startswith('、') or not _CLOSED_CONSEQUENT_PAT.search(between):
            count += 1
    return count


_SENTENCE_SPLIT_PAT = re.compile(r'[。．]')

_PARA_ID_PAT = re.compile(r'【(\d{4,5})】')
_HEADING_PAT = re.compile(r'^【[^】\d][^】]*】\s*$')
_PARA_NUM_PAT = re.compile(r'【\d{4,5}】')
# 対象セクション: 発明を実施するための形態（とそのバリアント）
_IMPL_PAT = re.compile(
    r'【(?:発明を実施するための(?:最良の)?形態'
    r'|発明の実施の形態'
    r'|実施(?:形態)?[０-９0-9]*'
    r')】(.*?)(?=\n【[^\d０-９】][^】]*】|\Z)',
    re.DOTALL,
)


def check_sentence_split(sections):
    """TC9: 短文化ヒントチェック（1-3 文中箇条書き / 1-4 長いかっこ書き）。

    sections: split_sections() の戻り値
    戻り値: issue dict のリスト
    """
    issues = []
    seen = set()

    raw = sections.get("_raw", "") or sections.get("description", "")

    # 発明を実施するための形態のみを対象とする
    impl_parts = _IMPL_PAT.findall(raw)
    if not impl_parts:
        return issues
    desc = '\n'.join(impl_parts)

    current_para = None
    for line in desc.splitlines():
        stripped = line.strip()
        m = _PARA_ID_PAT.match(stripped)
        if m:
            current_para = 'p-' + m.group(1)

        if _HEADING_PAT.match(stripped):
            continue

        body = _PARA_NUM_PAT.sub('', stripped).strip()
        if len(body) < 10:
            continue

        # 1-3: 文中箇条書き
        for match in _INLINE_ENUM_PAT.finditer(body):
            snippet = match.group(0)[:60].strip()
            key = ('1-3', current_para, snippet[:20])
            if key in seen:
                continue
            seen.add(key)
            issue = {
                "milestone": "TC9",
                "level": "info",
                "msg": "文中に箇条書きが埋め込まれています—「以下の〇つがある。（１）〜」の形式への分割を検討（1-3）",
                "detail": snippet,
            }
            if current_para:
                issue["para_id"] = current_para
            issues.append(issue)

        # 1-4: 長いかっこ書き
        for match in _LONG_PAREN_PAT.finditer(body):
            inner = match.group(1)
            # 英字略称のスペルアウト（ＣＰＵ：Central Processing Unit等）は容認
            if _ACRONYM_SPELLING_PAT.search(inner):
                continue
            snippet = match.group(0)[:60].strip()
            key = ('1-4', current_para, snippet[:20])
            if key in seen:
                continue
            seen.add(key)
            issue = {
                "milestone": "TC9",
                "level": "info",
                "msg": (f"かっこ内が{len(inner)}文字と長くなっています"
                        f"—次の文に切り出すことを検討（1-4）"),
                "detail": snippet,
            }
            if current_para:
                issue["para_id"] = current_para
            issues.append(issue)

        # 1-5: 条件節の多重化
        for sent in _SENTENCE_SPLIT_PAT.split(body):
            sent = sent.strip()
            if len(sent) < 20:
                continue
            # 指示語連結（このとき・そのとき等）を除去してからカウント
            sent_stripped = _DEICTIC_TOKI_PAT.sub('', sent)
            n_conditions = _count_nested_conditions(sent_stripped)
            if n_conditions < 2:
                continue
            # OR接続詞（又は・または等）で並列した条件節はネストでない
            if _OR_CONNECTIVE_PAT.search(sent):
                continue
            snippet = sent[:60].strip()
            key = ('1-5', current_para, sent[:20])
            if key in seen:
                continue
            seen.add(key)
            issue = {
                "milestone": "TC9",
                "level": "info",
                "msg": (
                    f"条件節が{n_conditions}つ重なっています"
                    f"—文を分割するか「かつ」「又は」で並列化することを検討（1-5）"
                ),
                "detail": snippet,
            }
            if current_para:
                issue["para_id"] = current_para
            issues.append(issue)

    return issues
