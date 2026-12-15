# -*- coding: utf-8 -*-
"""
パーサーモジュール — 明細書のセクション分割・請求項解析

テキストをセクション（特許請求の範囲、発明の詳細な説明等）に分割し、
請求項の番号・本文・従属関係・種別を解析する。
"""
import re


def z2h(s):
    """全角数字・英字→半角"""
    result = []
    for c in s:
        cp = ord(c)
        if 0xFF01 <= cp <= 0xFF5E:
            result.append(chr(cp - 0xFEE0))
        else:
            result.append(c)
    return ''.join(result)


def from_bytes(data):
    for enc in ["utf-8-sig", "utf-8", "shift_jis", "cp932", "euc-jp"]:
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


SECTION_PATTERNS = {
    "title":       r"【発明の名称】",
    "claims":      r"【特許請求の範囲】",
    "drawings":    r"【図面の簡単な説明】",
    # 背景技術・先行技術文献は本願自身の図面符号の説明対象ではないため
    # 独立キーに分離（未分離のままだと直前セクションに紛れ込み、
    # 背景技術中の他社文献の符号言及が本願の符号として誤って扱われる）
    "background":  r"【背景技術】|【先行技術文献】",
    # 技術分野・課題・解決手段・効果は独立キーには分離するが、いずれの
    # チェックからも参照しない（"捨てバケツ"）。これらの見出しを認識せず
    # 放置すると、未認識の見出しが直前セクション（background 等）に
    # 際限なく雪崩れ込んでしまう。特に「課題を解決するための手段」は
    # 出願人自身の解決手段の記載（請求項に近い内容）であり、これが
    # background に混入すると本願自身の記載を他社文献の符号言及として
    # 誤って警告してしまう
    "misc_front":  (r"【技術分野】|【発明が解決しようとする課題】"
                    r"|【課題を解決するための手段】|【発明の効果】"),
    # 「発明の詳細な説明」「発明を実施するための形態」「実施例Ｎ」両方を description に
    "description": (r"【発明の詳細な説明】|【発明を実施するための形態】"
                     r"|【発明を実施するための最良の形態】|【発明の実施の形態】"
                     r"|【実施例[０-９0-9]*】"),
    "abstract":    r"【要約】|【書類名】[\s　]*要約書",
    # 符号の説明は文章でないため独立キーに分離（description に混入させない）
    "fugo_desc":   r"【符号の説明】",
}


def split_sections(text):
    """
    【セクション名】でテキストを分割。
    同一キーに複数のセクションが対応する場合（descriptionなど）は追記する。
    """
    sections = {}
    current_key = None
    current_lines = []

    def flush():
        if current_key and current_lines:
            existing = sections.get(current_key, "")
            new_text = "\n".join(current_lines)
            sections[current_key] = (existing + "\n" + new_text).strip()

    for line in text.splitlines():
        matched = False
        for key, pat in SECTION_PATTERNS.items():
            if re.search(pat, line):
                flush()
                current_key = key
                current_lines = [line]
                matched = True
                break
        if not matched and current_key:
            current_lines.append(line)

    flush()

    # 要約書はコンテンツ後の空行（選択図・書類名等）でテキストを切る
    if 'abstract' in sections:
        trimmed = []
        for line in sections['abstract'].splitlines():
            if not line.strip() and trimmed:
                break
            trimmed.append(line)
        sections['abstract'] = '\n'.join(trimmed).strip()

    return sections


# 【請求項Ｎ】直後・改行までの「禁止位置」に書かれたメモの開始記号
# （技術用語の頭文字との衝突を避けるため記号のみに限定。【〔［「は既存の
#  セクション見出し／引用符と衝突するため除外）
_HEADER_MEMO_MARKERS = ('（', '(', '※', '＃', '#', '＊', '*')
_WS_PAT = re.compile(r'[ \t　]')


def _strip_header_memo(raw_body):
    """【請求項Ｎ】直後・改行までの間（禁止位置）に記載されたメモを検出し除去する。

    現行の特許庁運用では【請求項Ｎ】と改行の間に文字があってはならないが、
    実務では編集用メモ（旧請求項番号等）が書き込まれることがある。
    記号（（(※＃#＊*）で始まる場合のみメモとみなし、それ以外（旧様式で
    改行前に正規の請求項本文が始まるケース等）はそのまま残す。

    戻り値: (cleaned_body, memo_text or None)
    """
    nl = raw_body.find('\n')
    if nl < 0:
        return raw_body, None
    first_line = raw_body[:nl]
    stripped = _WS_PAT.sub('', first_line)
    if not stripped or stripped[0] not in _HEADER_MEMO_MARKERS:
        return raw_body, None
    return raw_body[nl + 1:], first_line.strip()


_WS_CLASS = r'[\s\u3000]'
_ASCII_WORD = r'[A-Za-z0-9]'
# 英数字どうしの間の空白（語の区切り）
_WS_BETWEEN_ASCII = re.compile(rf'(?<={_ASCII_WORD}){_WS_CLASS}+(?={_ASCII_WORD})')
# 上記以外の空白（日本語どうし・日本語と英数字の間）
_WS_OTHER = re.compile(rf'(?<!{_ASCII_WORD}){_WS_CLASS}+|{_WS_CLASS}+(?!{_ASCII_WORD})')


def collapse_claim_whitespace(body):
    """請求項本文の改行・字下げ・空白を取り除き、連結した一文にする。

    クレームの改行や字下げは読みやすさのためだけにあり、意味を持たない。
    全角空白はトークンとして残り名詞句の隣接判定を壊すため、解析前に除く。
    英数字どうしの間だけは語の区切りとして半角空白1個に畳む。
    """
    body = _WS_BETWEEN_ASCII.sub(' ', body)
    return _WS_OTHER.sub('', body)


def parse_claims(text, _memo_issues=None):
    """請求項テキストを番号→本文の辞書に分解する。
    最大番号の請求項は「。」で終端し、それ以降のノイズ（詳細な説明等）を除去する。

    _memo_issues: 渡された場合、【請求項Ｎ】直後の禁止位置から除去したメモを
                  {'claim': num, 'level': 'info', 'msg': ...} の形で追記する。
    """
    claims = {}
    for m in re.finditer(
            r'【請求項([０-９0-9]+)】(.*?)(?=【請求項[０-９0-9]+】|【[^０-９0-9]|$)',
            text, re.DOTALL):
        num  = int(z2h(m.group(1)))
        raw_body, memo = _strip_header_memo(m.group(2))
        if memo is not None and _memo_issues is not None:
            _memo_issues.append({
                'claim': num, 'level': 'info',
                'msg': (f"請求項{num}：【請求項{num}】の直後（改行前の禁止位置）に"
                        f"記載されていた「{memo}」を除去して解析しました。"),
            })
        body = collapse_claim_whitespace(raw_body.strip())
        # 最初の「。」で切り捨て（それ以降は次請求項との間のノイズ）
        kuten = body.find('。')
        if kuten >= 0:
            body = body[:kuten + 1]
        claims[num] = body
    if not claims:
        for m in re.finditer(
                r'^\s*(\d+)\.\s+(.*?)(?=^\s*\d+\.\s|\Z)',
                text, re.MULTILINE | re.DOTALL):
            body = collapse_claim_whitespace(m.group(2).strip())
            kuten = body.find('。')
            if kuten >= 0:
                body = body[:kuten + 1]
            claims[int(m.group(1))] = body
    return claims


def parse_dependencies(claim_text):
    """従属先番号リスト（全角数字対応・範囲展開・省略形対応）

    対応パターン:
      請求項１又は４       → [1, 4]  ← 省略形（「請求項」を省略）
      請求項１又は請求項４  → [1, 4]
      請求項１、２又は４   → [1, 2, 4]
      請求項１〜３         → [1, 2, 3]
    """
    text = z2h(claim_text)
    deps = set()

    # 範囲展開: 請求項N〜M / 請求項NからM / 請求項N乃至M
    for m in re.finditer(
            r'請求項(\d+)\s*(?:[〜～~]|乃至|から)\s*(?:請求項)?(\d+)', text):
        deps |= set(range(int(m.group(1)), int(m.group(2)) + 1))

    # 接続詞をカンマに正規化
    text2 = re.sub(r'又は|または|もしくは|若しくは', ',', text)

    # 「請求項N,M,L,...」パターン（省略形を含む）
    # 「請求項」に続く最初の数字から、カンマ区切りで続く数字群（「請求項」は任意）を全て取得
    for m in re.finditer(
            r'請求項\s*(\d+(?:\s*[,、]\s*(?:請求項\s*)?\d+)*)',
            text2):
        for nm in re.finditer(r'\d+', m.group(1)):
            deps.add(int(nm.group()))

    return sorted(deps)


def extract_invention_type(claim_text):
    """請求項末尾の名詞句（発明の種類）
    「…請求項Nに記載のXXX。」形式にも対応。
    J-PlatPat形式の末尾ノイズ（詳細な説明等）も除去。
    """
    text = claim_text.strip()
    # 「。」以降のノイズ（詳細な説明\t等）を除去
    m_end = re.search(r'。', text)
    if m_end:
        text = text[:m_end.end()].strip()
    # パターン1：「に記載の〈発明種類〉。」
    m = re.search(
        r'に記載の([\u4E00-\u9FFF\u30A0-\u30FF\uFF21-\uFF5A]+)。?\s*$', text)
    if m:
        return m.group(1)
    # パターン2：末尾の漢字・カタカナ・全角英字の連続
    m = re.search(
        r'([\u4E00-\u9FFF\u30A0-\u30FF\uFF21-\uFF5A]+)。?\s*$', text)
    return m.group(1) if m else "不明"


KIND_INDEPENDENT = "独立"
KIND_SINGLE_DEP  = "単項従属"
KIND_MULTI       = "マルチクレーム"
KIND_MULTI_MULTI = "マルチマルチ"


def classify_claims(claims, dep_map):
    kinds = {}
    for num in sorted(claims.keys()):
        deps = dep_map.get(num, [])
        if   len(deps) == 0: kinds[num] = KIND_INDEPENDENT
        elif len(deps) == 1: kinds[num] = KIND_SINGLE_DEP
        else:                kinds[num] = KIND_MULTI
    # マルチマルチ判定
    for num in sorted(claims.keys()):
        if kinds[num] != KIND_MULTI:
            continue
        for d in dep_map.get(num, []):
            if kinds.get(d) == KIND_MULTI:
                kinds[num] = KIND_MULTI_MULTI
                break
    return kinds


def check_dependency(claims, dep_map, kinds):
    """M2: 従属関係チェック（自己引用・引用先より前に記載・存在チェック・マルチマルチ）"""
    issues = []

    for num in sorted(claims.keys()):
        deps = dep_map.get(num, [])
        # 自己引用
        if num in deps:
            issues.append({
                "claim": num, "level": "error",
                "msg": f"請求項{num}が自身を引用しています（特施規24条の3第2号）"
            })
        for d in deps:
            # 引用する請求項が引用先より前に記載されている（特施規24条の3第4号）
            if d >= num:
                issues.append({
                    "claim": num, "level": "error",
                    "msg": f"請求項{num}は引用先の請求項{d}より前に記載されています（特施規24条の3第4号）"
                })
            # 存在しない請求項
            if d not in claims:
                issues.append({
                    "claim": num, "level": "error",
                    "msg": f"請求項{num}：引用先の請求項{d}が存在しません"
                })
        # マルチマルチ
        if kinds.get(num) == KIND_MULTI_MULTI:
            multi_parents = [d for d in deps if kinds.get(d) == KIND_MULTI]
            issues.append({
                "claim": num, "level": "error",
                "msg": (f"請求項{num}：マルチマルチクレームです。"
                        f"請求項{multi_parents}はマルチクレームです。"
                        f"令和4年4月以降の出願は禁止（特施規24条の3第5号）")
            })
    return issues
