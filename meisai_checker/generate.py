# -*- coding: utf-8 -*-
"""
明細書本文から定型の文章・集計を生成する（旧 pcheck.html の「図説」「計数」「手段」の移植）。
元の文書は書き換えず、結果の文字列だけを返す。
"""

import math
import re

from .parser import parse_claims, parse_dependencies, split_sections, z2h
from .preprocessor import normalize

_FIG_NO = r'[０-９0-9]+(?:[Ａ-Ｚａ-ｚ]|（[ａ-ｚＡ-Ｚ]）)?'
_FIG_SENT_PAT = re.compile(rf'図({_FIG_NO})は、?([^。\n]*である)。')
_FIG_REF_PAT = re.compile(rf'図({_FIG_NO})')

_CHARS_PER_LINE = 40
_LINES_PER_PAGE = 50


def _fig_key(no):
    m = re.match(r'([0-9]+)(.*)', z2h(no))
    return (int(m.group(1)), m.group(2))


def _figures(text):
    """（{図番号: 説明}, 本文にあるのに拾えなかった図番号のリスト）を返す。"""
    norm = normalize(text).text
    # 見出しがない（本文だけ貼り付けた）場合は全体を対象にする
    body = split_sections(norm).get('description') or norm
    found = {}
    for m in _FIG_SENT_PAT.finditer(body):
        # 同じ図番号は最初の1つだけ採る
        found.setdefault(m.group(1), m.group(2)[:-len('である')] + '。')
    missing = sorted(set(_FIG_REF_PAT.findall(body)) - set(found), key=_fig_key)
    return found, missing


def drawing_list(text):
    """本文の「図ｎは〜である。」から【図面の簡単な説明】を生成する。"""
    found, missing = _figures(text)
    if not found:
        return {'title': '図面の簡単な説明', 'text': '',
                'note': '「図ｎは〜である。」の文が見つかりません'}
    lines = ['【図面の簡単な説明】', '　【００００】']
    lines += [f'　　【図{no}】{found[no]}' for no in sorted(found, key=_fig_key)]
    note = ''
    if missing:
        note = ('拾えなかった図番号（「図ｎは〜である。」の文なし）：'
                + '、'.join('図' + n for n in missing))
    return {'title': '図面の簡単な説明', 'text': '\n'.join(lines), 'note': note}


# 書類ごとの（開始見出し, 終了見出し）。【書類名】がない原稿は明細書内の見出しで区切る
_DOC_BOUNDS = {
    '特許請求の範囲': (r'【特許請求の範囲】|【請求項[０-９0-9]+】',
                r'【(?:発明の名称|発明の詳細な説明|技術分野|明細書|要約)】'),
    '明細書': (r'【(?:発明の名称|発明の詳細な説明|技術分野)】',
            r'【(?:特許請求の範囲|請求項[０-９0-9]+|要約)】'),
}


def _count_range(lines, start, end):
    """start に一致する行から end に一致する行の手前までを40字詰で数える。
    開始行がなければ None。空行は数えない。
    """
    total = None
    for line in lines:
        head = line.lstrip()
        if total is None:
            if not start.match(head):
                continue
            total = 0
        elif end.match(head):
            break
        if line.strip():
            total += math.ceil(len(line.rstrip()) / _CHARS_PER_LINE)
    return total


def _document_lines(text, name):
    """書類 name の行数（見出し行を含む）。該当箇所がなければ None。"""
    lines = text.splitlines()
    n = _count_range(lines, re.compile(rf'【書類名】[\s　]*{name}'),
                     re.compile(r'【書類名】'))
    if n is not None:
        return n
    start, end = _DOC_BOUNDS[name]
    return _count_range(lines, re.compile(start),
                        re.compile(rf'【書類名】|{end}'))


def count_stats(text):
    """請求項ごとの文字数と、特許請求の範囲・明細書の行数・頁数、総図数。"""
    out = [f'（{_CHARS_PER_LINE}字詰・{_LINES_PER_PAGE}行で換算）', '']
    missing = []
    for name in _DOC_BOUNDS:
        n = _document_lines(text, name)
        if n is None:
            missing.append(name)
            continue
        pages = n / _LINES_PER_PAGE
        out.append(f'{name}：{n}行　{pages:.2f}頁（切上げ{math.ceil(pages)}頁）')

    out.append(f'総図数：{len(_figures(text)[0])}（「図ｎは〜である。」の数）')

    claims = parse_claims(text)
    if claims:
        out += ['', '請求項の文字数（空白・改行を除く）']
        out += [f'請求項{no}：{len(re.sub(r"[ 　]", "", claims[no]))}文字'
                for no in sorted(claims)]
    note = ''
    if missing:
        note = '見出しがないため行数を算出していません：' + '、'.join(missing)
    return {'title': '計数', 'text': '\n'.join(out), 'note': note}


# 「請求項１〜３のいずれか一項に記載の」等の引用句
_CITE = r'請求項[０-９0-9][^。]{0,40}?記載(?:の|された|する)、?'
# 請求項末尾の名称
_LAST_NOUN_PAT = re.compile(r'[一-鿿々ァ-ヶーＡ-Ｚａ-ｚA-Za-z]+(?=。$)')


def _dependent_body(claim):
    """従属請求項から引用句と末尾の名称を除いた限定部分を返す。
    従属の形を読み取れなければ None。
    """
    m = _LAST_NOUN_PAT.search(claim)
    if not m:
        return None
    # 「パンの製造方法」のような「の」を含む名称も末尾の名称として扱う。
    # 「請求項１に記載の装置と通信する端末」は引用する独立請求項なので対象外
    name = rf'[^、。をがはと]{{0,20}}?{m.group()}'

    # 「請求項１に記載の装置であって、〜、装置。」
    lead = re.match(rf'{_CITE}{name}(?:において|であって)、?', claim)
    if lead:
        rest = claim[lead.end():]
        return re.sub(rf'、{name}。$', '', rest).rstrip('。')

    # 「〜、請求項１に記載の装置。」
    tail = re.search(rf'、?{_CITE}{name}。$', claim)
    if tail and tail.start() > 0:
        return claim[:tail.start()]
    return None


def solution_means(text):
    """特許請求の範囲から【課題を解決するための手段】を生成する。"""
    title = '課題を解決するための手段'
    claims = parse_claims(text)
    if not claims:
        return {'title': title, 'text': '', 'note': '請求項が見つかりません'}

    paragraphs, unread = [], []
    for no in sorted(claims):
        claim = claims[no]
        if not claim.endswith('。'):
            claim += '。'
        cites = parse_dependencies(claim)
        body = _dependent_body(claim) if cites else None
        if body:
            paragraphs.append(f'　好ましい態様において、{body}。')
        else:
            if cites:
                unread.append(f'請求項{no}')
            paragraphs.append(f'　本発明は、一の態様において、{claim[:-1]}を提供する。')

    note = ''
    if unread:
        note = ('引用のある次の請求項は、独立請求項の形で出力しました（要確認）：'
                + '、'.join(unread))
    head = f'【{title}】\n　【００００】\n'
    return {'title': title, 'text': head + '\n　【００００】\n'.join(paragraphs), 'note': note}


GENERATORS = {
    'means': solution_means,
    'drawings': drawing_list,
    'count': count_stats,
}
