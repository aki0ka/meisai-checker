# -*- coding: utf-8 -*-
"""TC12: 序数の列挙形「第N、第Mの○○」の検知。

「第１、第２の電極」のように序数を読点で並べて1つの名前にする書き方は、
(1) 「第１」だけが宙に浮く読みや読点の節区切りとの二義性があり、
(2) 構成要素が2つなのに1つの名前の形で書かれるため、
    「前記第２、第１の電極」のように1つの照応詞が2つの先行詞を同時に指し、
    順序の逆転で対応関係を表すなど、読み取りにくくなる。
公式の事例集にも現れる書き方だが、誤読の余地があるため検知する（warning）。
「第１の電極及び第２の電極」のように個別に記載することを提案する。

スコープ: 明細書本文・請求項。対象外: 見出し行。
"""

from __future__ import annotations

import re

_NUM = r'[0-9０-９]+'
_REF = r'(?P<ref>前記|上記|当該|該)?'
_PAT = re.compile(
    _REF + r'(?P<seq>第' + _NUM + r'(?:、第?' + _NUM + r')+)の'
    r'(?P<noun>[一-龥々ァ-ヴー゠]{1,15})'
)
_NUM_PAT = re.compile(_NUM)

_HEADING_PAT = re.compile(r'^【[^】]+】\s*$')
_PARA_NUM_PAT = re.compile(r'^【\d{4,5}】')
_PARA_ID_PAT = re.compile(r'^【(\d{4,5})】')
_CLAIM_NUM_PAT = re.compile(r'^【請求項(\d+)】')

_ZEN = str.maketrans('０１２３４５６７８９', '0123456789')


def _expand(nums, ref, noun):
    items = [f"{ref}第{n}の{noun}" for n in nums]
    if len(items) == 2:
        return f"{items[0]}及び{items[1]}"
    return "、".join(items[:-1]) + f"及び{items[-1]}"


def check_serial_enum(sections):
    """TC12: 序数列挙形（第N、第Mの○○）の検知。

    sections: split_sections() の戻り値
    戻り値: issue dict のリスト
    """
    issues = []
    targets = [
        ("明細書", sections.get("description", "")),
        ("請求項", sections.get("claims", "")),
    ]
    seen = set()

    for section_name, text in targets:
        if not text:
            continue
        current_para = None
        current_claim = None
        for line in text.splitlines():
            stripped = line.strip()
            pm = _PARA_ID_PAT.match(stripped)
            if pm:
                current_para = 'p-' + pm.group(1)
            cm = _CLAIM_NUM_PAT.match(stripped)
            if cm:
                current_claim = int(cm.group(1))
            if _HEADING_PAT.match(stripped):
                continue
            body = _PARA_NUM_PAT.sub('', stripped).strip()
            if not body:
                continue

            for m in _PAT.finditer(body):
                ref = m.group('ref') or ''
                seq = m.group('seq')
                noun = m.group('noun')
                nums = _NUM_PAT.findall(seq)
                anchor = current_claim if current_claim else current_para
                key = (section_name, anchor, ref, seq, noun)
                if key in seen:
                    continue
                seen.add(key)
                surface = f"{ref}{seq}の{noun}"
                proposal = _expand(nums, ref, noun)
                reversed_order = [int(n.translate(_ZEN)) for n in nums] != sorted(
                    int(n.translate(_ZEN)) for n in nums)
                if ref:
                    why = (f"「{ref}」が複数の先行詞を同時に指す形になり、"
                           f"どの要素を指すかが読み取りにくくなります")
                    if reversed_order:
                        why += "（順序の逆転で対応関係を表している場合は特に誤読のおそれがあります）"
                else:
                    why = ("読点の併記は係り方が一意に定まらず、"
                           "構成要素が2つ以上なのに1つの名前の形で書かれています")
                issue = {
                    "milestone": "TC12", "level": "warning",
                    "msg": f"序数の列挙形「{surface}」（{section_name}）：{why}。"
                           f"「{proposal}」のように個別に記載することを検討してください",
                    "detail": f"…{body[max(0, m.start() - 10):m.end() + 10]}…",
                }
                if current_claim:
                    issue["claim"] = current_claim
                elif current_para:
                    issue["para_id"] = current_para
                issues.append(issue)

    return issues
