# -*- coding: utf-8 -*-
"""M4: 符号チェック（特許法第37条・36条6項関連）。

図面符号（全角数字/英字略称+数字）と変数記号（全角英字1文字+添字）の
要素名との対応整合性をチェックする。

依存: tokenizer.py（MeCab/fugashi 必須）
"""

from __future__ import annotations

import re
from collections import Counter

from ..parser import z2h
from ..tokenizer import (
    _tokenize,
    _is_noun_tok,
    _is_formal_noun_tok,
    _strip_quant_prefix,
    _is_fugo_tok,
    _is_alpha_fugo_tok,
    _ZENSHOU_WORDS,
    _ORDINAL_MODS,
    _QUANT_MODS,
)


# 半角の単位語（数字＋単位は「10V」「5mm」のような正当な数量表現であり、
# 符号ではない）。_collect_fugo_suffix（全角符号の単位除外）と
# check_fugo の半角数字符号チェックの両方で共用する。
_ASCII_UNIT_WORDS = frozenset({
    'V', 'A', 'W', 'N', 'J', 'F', 'K', 'S', 'T', 'H', 'L', 'C', 'Pa',
    'mm', 'cm', 'km', 'kg', 'mg', 'ms', 'ns', 'nm', 'Hz', 'kHz', 'MHz', 'GHz',
    'dB', 'kPa', 'MPa', 'Wb', 'Sv', 'Gy', 'Bq', 'lm', 'lx', 'eV', 'Da',
    '℃', '°C', '%', '°',
})


# ── 文字種ヘルパー ──────────────────────────────────────────

def _is_zenkaku_digit(c):
    """全角数字か判定"""
    return '\uff10' <= c <= '\uff19'

def _is_zenkaku_upper(c):
    """全角大文字か判定"""
    return '\uff21' <= c <= '\uff3a'

def _is_zenkaku_lower(c):
    """全角小文字か判定"""
    return '\uff41' <= c <= '\uff5a'

def _is_zenkaku_alpha(c):
    """全角英字か判定"""
    return _is_zenkaku_upper(c) or _is_zenkaku_lower(c)

def _is_half_digit(s):
    """半角数字を含むか"""
    return any('0' <= c <= '9' for c in s)

def _is_katakana_lead(s):
    """文字列の先頭がカタカナ（全角）か判定"""
    return bool(s) and ('\u30A0' <= s[0] <= '\u30FF')


# 活用のある通常の形容詞（「高い」「大きい」等）の典型的な語尾。
# これらで終わるトークンは活用形容詞として除外し、要素名への取り込み対象にしない。
_ADJ_INFLECTION_ENDINGS = ('い', 'く', 'かっ', 'けれ', 'かろ')


def _is_bare_adj_stem(t):
    """活用を伴わない形容詞語幹トークンか判定（例：「凹」「凸」「高」「低」等）。

    MeCab(unidic-lite)は「凹」のような文語形容詞語幹の品詞を、直前の
    文脈によって形容詞/名詞に揺らして解析することがある（例：「凹溝」の
    「凹」が文頭では形容詞、「前記凹溝」の後では名詞になる等）。
    この揺れそのものを追いかけるのではなく、活用のない形容詞語幹は
    名詞と同様に複合名詞の構成要素として扱うことで吸収する。
    """
    return (t['pos'] == '形容詞'
            and t['surf']
            and not t['surf'].endswith(_ADJ_INFLECTION_ENDINGS))


def _is_name_tok(t):
    """要素名の構成要素として取り込み可能なトークンか判定。

    _is_noun_tok（名詞・接頭辞・接尾辞の名詞的/形状詞的のみ）よりも広く、
    以下も許容する:
      - 接尾辞全般（「者」等の中間的な接尾辞で名詞列の連結を打ち切らないため。
        符号直前の接尾辞列は既存の連結ロジックで従来通り拾える）
      - 活用のない形容詞語幹（_is_bare_adj_stem）

    助詞・助動詞・動詞・句読点等は _is_noun_tok 同様に対象外のまま。
    """
    if t['pos'] == '接尾辞':
        return True
    if _is_bare_adj_stem(t):
        return True
    return _is_noun_tok(t)


def _is_adjv_compound_head(tokens, j):
    """形状詞（ナ形容詞語幹）が直後の名詞に直結する複合語の構成要素か判定。

    MeCabは「最適」「最大」系の語を形状詞と解析することがあり
    （「最適初期刺激ＤＢ」→ 最適/形状詞 + 初期 + 刺激 + ＤＢ）、
    _is_name_tok（名詞系のみ許容）では要素名の先頭から脱落して、
    【符号の説明】の「最適初期刺激ＤＢ」と不一致と誤検知される。
    「最適な〜」「最適に〜」のように助動詞・助詞を介する場合は修飾であり
    複合語ではないため、直後が名詞系で隣接している場合のみ対象にする。
    """
    t = tokens[j]
    if t['pos'] != '形状詞' or j + 1 >= len(tokens):
        return False
    nxt = tokens[j + 1]
    return (t['end'] == nxt['start']
            and nxt['pos'] != '接尾辞'
            and _is_noun_tok(nxt))


def _is_nakaguro_join(tokens, j):
    """中点（・）が複合名の連結記号として機能しているか判定。

    fugashi/MeCabは「・」を補助記号として分割するため、_is_name_tok の
    継続判定では複合名の途中で名詞列が打ち切られてしまう
    （例：「属性・関連度データベース」→「属性」で切れて「関連度データベース」
    のみが要素名になる）。前後どちらも名詞相当トークンであれば連結記号
    として扱い、名詞列の継続を許可する。
    """
    n = len(tokens)
    if j <= 0 or j + 1 >= n:
        return False
    if tokens[j]['surf'] != '・':
        return False
    return _is_name_tok(tokens[j - 1]) and _is_name_tok(tokens[j + 1])


# ── 公報番号パターン ──────────────────────────────────────────

_KOHO_PAT = re.compile(
    r'^(?:特開|特公|特許|特願|実開|実公|実願|国際公開|WO|JP'
    r'|特表|再公表(?:特許)?|韓国公開特許|登録実用新案|実用新案登録)'
    r'(?:第|昭|平|令|和)?'
)
# 公報番号トークン分割後に残りうる断片を明示列挙（正規表現の組み合わせ生成だと
# 「昭和」「令和」「公平」等の実在語まで誤って捕捉してしまうため、実際に
# 出現しうる形だけを列挙する）
_KOHO_PART_FRAGMENTS = {
    '開', '公', '報', '昭', '平', '令',
    '開昭', '開平', '開令',
    '公昭', '公平', '公令',
}
_KOHO_SUFFIX = {'公報', '号', '号公報', '公開'}

FUGO_EXCLUDE_LIST = {
    # 参照番号接頭語（「図１」「表２」「段落【0001】」等）
    '図', '表', '式', '数式', '段落', '頁', 'ページ', '第', '項',
    # 特許定型語
    '特許', '請求項',
    # 手順参照語（ステップＳ→変数記号誤検出防止）
    'ステップ',
    # 数量・変化語（「数１」「化１」等の誤検出防止）
    '数', '化', '乃至',
    # 日付・年号（「平成３年」「昭和２０年」「令和５年」等）
    '年', '月', '日', '平成', '昭和', '令和',
    # 通信規格名（後続数字が規格バージョンであり図面符号でない）
    'Ｗｉ−ｆｉ', 'Ｗｉ−Ｆｉ', 'ＣＤＭＡ', 'ＯＦＤＭ', 'ＭＩＭＯ',
    # 量化子（「M個」「N個」の「個」→変数記号誤検出防止）
    '個',
}


def _is_koho_name(name):
    """公報番号の冒頭パターンに該当する要素名か判定。"""
    return bool(_KOHO_PAT.match(name))


def _is_koho_name_part(name):
    """公報番号トークン分割後の残り部分（開昭・開平等）か判定。"""
    return name in _KOHO_PART_FRAGMENTS or name in _KOHO_SUFFIX


def _is_fugo_exclude_tok(tok):
    """トークン単体がFUGO除外対象か（品詞ルール）。"""
    p, p2 = tok['pos'], tok.get('pos2', '*')
    # 動詞（化・向け等）
    if p == '動詞':
        return True
    # 副詞可能名詞（うち等）
    if p == '名詞' and p2 == '副詞可能':
        return True
    return False


def _is_fugo_exclude(name, toks=None):
    """要素名（名詞句全体）がFUGO除外対象か判定。
    name: 結合済み文字列
    toks: name を構成するトークンリスト（あれば品詞ルールも適用）

    ※ トークン単体の「全トークン走査」チェックは廃止。
       「位置表」の「表」のように複合語末尾に参照番号接頭語が来る場合の
       誤除外を防ぐため、先頭トークンのみをチェックする。
    """
    # 名前全体のリスト完全一致
    if name in FUGO_EXCLUDE_LIST:
        return True
    # 末尾パターン
    if name.endswith('文献'):
        return True
    if name.endswith('例'):
        return True
    if name.endswith('形態'):
        return True
    # 国際特許分類（Ａ３１Ｂ７／０２等）
    if name.startswith('国際特許分類'):
        return True
    # 全角大文字4文字以上の技術規格略称（ＩＥＥＥ, ＣＤＭＡ等）を除外
    if len(name) >= 4 and all(_is_zenkaku_upper(c) for c in name):
        return True
    # 全角英字のみかつ小文字を含む（Ｒｉ, Ｌｕ等の変数記号添字）は要素名から除外
    if (all(_is_zenkaku_alpha(c) for c in name)
            and any(_is_zenkaku_lower(c) for c in name)):
        return True
    # 全角数字始まりは数値表現（３０ＧＨｚ以上等）であり要素名ではない
    if _is_zenkaku_digit(name[0]):
        return True
    # 先頭が大小混在の全角英字（単位記号）＋後続文字あり（ＧＨｚ以上/ＭＨｚ以下等）
    _ai = 0
    while _ai < len(name) and _is_zenkaku_alpha(name[_ai]):
        _ai += 1
    if (_ai >= 2
            and any(_is_zenkaku_lower(name[k]) for k in range(_ai))
            and _ai < len(name)):
        return True
    # 公報番号パターン
    if _is_koho_name(name) or _is_koho_name_part(name):
        return True
    # 先行技術文献の引用パターン（「米国特許第」「欧州特許第」「同第」
    # 「米国特許出願公開第」「欧州特許出願公表第」等）
    if (name.endswith('特許第') or name.endswith('実用新案第')
            or name.endswith('出願公開第') or name.endswith('出願公表第')
            or name == '同第'):
        return True
    # 先頭トークンがリストに含まれる場合（「ステップＳ」→先頭「ステップ」等）
    if toks and toks[0]['surf'] in FUGO_EXCLUDE_LIST:
        return True
    # カタカナ先行語は品詞が不安定なため品詞ルールをスキップ
    if _is_katakana_lead(name):
        return False
    # 1トークンの品詞ルール（副詞可能・動詞等）
    if toks and len(toks) == 1 and _is_fugo_exclude_tok(toks[0]):
        return True
    return False


def classify_fugo(fugo):
    """符号文字列を分類して返す。
    戻り値: 'drawing'（図面符号）| 'variable'（変数記号）| None（無視）

    図面符号:
      (A) 全角数字始まり + 末尾に全角英字0〜2文字
          例: １２、１２ａ、１３Ｂ
      (B) 全角英字2文字以上始まり + 全角数字列
          例: ＣＰＵ１０、ＶＲＡＭ１３３、ＬＥＤ２５

    変数記号:
      全角英字ちょうど1文字 + (全角数字 or 半角英数字)*
      例: Ｖ、ｔ、Ｖ０、Ｔmax、Ｉ１
    """
    if not fugo:
        return None
    c0 = fugo[0]

    # パターン(A): 全角数字始まり
    if _is_zenkaku_digit(c0):
        # 数字部分
        k = 0
        while k < len(fugo) and _is_zenkaku_digit(fugo[k]):
            k += 1
        # ハイフン付きサフィックス: －数字列 または －英字1〜2文字 または －ｎ等
        if k < len(fugo) and fugo[k] == '－':
            rest = fugo[k+1:]
            # サフィックスが全角数字列・全角英字1〜2文字・全角小文字英字(ｎ等)のいずれか
            if rest and (
                all(_is_zenkaku_digit(c) for c in rest) or
                (len(rest) <= 2 and all(_is_zenkaku_alpha(c) for c in rest))
            ):
                return 'drawing'
            return None
        # 残りは全角英字0〜2文字まで
        suffix = fugo[k:]
        if len(suffix) <= 2 and all(_is_zenkaku_alpha(c) for c in suffix):
            return 'drawing'
        return None

    # パターン(B): 全角英字2文字以上始まり
    if _is_zenkaku_alpha(c0):
        alpha_len = 0
        while alpha_len < len(fugo) and _is_zenkaku_alpha(fugo[alpha_len]):
            alpha_len += 1
        if alpha_len >= 2:
            # 全角大文字のみ（Ｗｉ-Ｆｉ等の小文字混在ケースを除外）
            if not all(_is_zenkaku_upper(fugo[k]) for k in range(alpha_len)):
                return None
            # 残りが全角数字列
            rest = fugo[alpha_len:]
            if rest and all(_is_zenkaku_digit(c) for c in rest):
                return 'drawing'
            # 数字なしの純英字略称（ＣＰＵ単体等）はスルー
            return None
        # 全角英字1文字始まり → 変数記号
        # 添字: 全角数字 or 半角英数字
        rest = fugo[1:]
        if all(_is_zenkaku_digit(c) or c.isascii() and c.isalnum() or c == '_' for c in rest):
            return 'variable'
        return None

    return None


# 数字の直後に来れば数量と分かるが、unidic-lite が助数詞と区別しない語。
# 誤検知が見つかったらここに足す。形態素1つ分の表層で完全一致させるので、
# 「人感センサ」（「人感」で1トークン）等は巻き込まない。
# 符号の直後にも来る語（層・重量、「装置７群」の群等）は入れない
_COUNTER_NOT_IN_DICT = frozenset({
    '人', '冊', '世帯', '種類', '種別', '文字', '画素', '次元', '列', '万',
    '分', '月間', '年度', '世紀',
})

# 辞書では助数詞になり得るが、符号の直後にも現れる語
# （「区画１５間」「軸受２１寄り」「機器２０等」「軸１回り」「端子ＴＡ１組立」
# 「第２面」「車両８００方位」）
_COUNTER_AFTER_FUGO = frozenset({'間', '寄り', '等', '回り', '組', '面', '方'})


def _collect_fugo_suffix(tokens, start_idx):
    """トークンリストから符号サフィックスを収集するヘルパー。
    戻り値: (サフィックス部品リスト, 次のインデックス)
    """
    fugo_parts = []
    j = start_idx
    n = len(tokens)

    # 全角数詞列を収集
    while j < n and _is_fugo_tok(tokens[j]):
        fugo_parts.append(tokens[j]['surf'])
        j += 1

    # 小数点（全角ピリオド）が続く場合は数値表現（電圧１．０Ｖ等）として符号ではない
    if j < n and tokens[j]['surf'] in ('．', '.'):
        return [], j

    # 単位記号が続く場合は数値表現として符号ではない（濃度１０％、角度３６０度等）
    _UNIT_AFTER_DIGITS = frozenset({'度', '％', '℃', '°'})
    if j < n and tokens[j]['surf'] in _UNIT_AFTER_DIGITS:
        return [], j

    # 半角の単位語が続く場合も数値表現として符号ではない（最低５mm等）
    if j < n and tokens[j]['surf'] in _ASCII_UNIT_WORDS:
        return [], j

    # 助数詞が続く場合は数量表現として符号ではない（合計３つ、計５個等）
    if j < n and tokens[j]['pos'] == '接尾辞' and tokens[j].get('pos2') == '助数詞':
        return [], j

    # 辞書が助数詞と区別しない数量の語が続く場合（作業員３人、条件３種類等）
    if j < n and tokens[j]['surf'] in _COUNTER_NOT_IN_DICT:
        return [], j

    # 「４１重量％」「３０質量％」。「装置１０重量」は符号なので％まで見る
    if (j + 1 < n and tokens[j]['surf'] in ('重量', '質量')
            and tokens[j + 1]['surf'] in ('％', '%')):
        return [], j

    # 漢字の助数詞（名・台・回・秒・ヶ月等）が続く場合は数量であり符号ではない。
    # 漢字全般を対象にすると「１０及び」「１０内」「１０上」等の符号を落とすため、
    # 品詞で絞り、符号にも付く語は _COUNTER_AFTER_FUGO で除く
    if (j < n and tokens[j].get('pos2') == '助数詞可能'
            and '一' <= tokens[j]['surf'][-1] <= '龥'
            and tokens[j]['surf'] not in _COUNTER_AFTER_FUGO):
        return [], j

    # カタカナ単位語が続く場合は寸法・数量表現として符号ではない（幅７０ミリメートル等）
    _UNIT_KATAKANA = frozenset({
        'ミリメートル', 'センチメートル', 'メートル', 'キロメートル',
        'ミリ', 'センチ', 'キロ', 'メガ', 'ギガ', 'テラ', 'マイクロ', 'ナノ', 'ピコ',
        'グラム', 'キログラム', 'ミリグラム',
        'リットル', 'ミリリットル', 'ミクロン',
        'パスカル', 'メガパスカル', 'ギガパスカル',
        'ニュートン', 'ワット', 'キロワット',
        'ヘルツ', 'キロヘルツ', 'メガヘルツ', 'ギガヘルツ',
        'ボルト', 'アンペア', 'オーム',
        'ミリ秒', 'マイクロ秒', 'ナノ秒',
    })
    if j < n and tokens[j]['surf'] in _UNIT_KATAKANA:
        return [], j

    # ハイフン付きサフィックス: 全角数詞の後に「－」＋数詞/名詞
    # 例: １００３－１, １００３－ｎ, １００１－Ａ
    if (j + 1 < n
            and tokens[j]['surf'] == '－'
            and tokens[j]['pos'] == '補助記号'):
        nxt = tokens[j+1]
        nxt_s = nxt['surf']
        # サフィックス: 全角数字列 or 全角英字1〜2文字
        if (all(_is_zenkaku_digit(c) for c in nxt_s) or
                (len(nxt_s) <= 2 and all(_is_zenkaku_alpha(c) for c in nxt_s))):
            fugo_parts.append('－')
            fugo_parts.append(nxt_s)
            j += 2

    # サフィックス（全角英字1〜2文字、ハイフンなし）
    elif j < n and _is_alpha_fugo_tok(tokens[j]):
        # 2文字の単位略称（ｍｍ・ｃｍ・ｋｍ・ｋｇ等）は数値表現として符号ではない
        _UNIT_2CHAR = frozenset({'ｍｍ', 'ｃｍ', 'ｋｍ', 'ｋｇ', 'ｍｇ',
                                  'ｍｓ', 'ｎｍ', 'ｄＢ', 'Ｈｚ'})
        if tokens[j]['surf'] in _UNIT_2CHAR:
            return [], j
        next_tok = tokens[j + 1] if j + 1 < n else None
        next_surf = next_tok['surf'] if next_tok else ''
        # 「以外」「以上」「以下」「など」等の後置語は次の要素名ではないのでサフィックスを収集する
        _alpha_allow_next = {'以外', '以上', '以下', '以内', 'など', '等', 'を', 'に', 'の', 'は', 'が', 'も', 'で', 'と', 'へ', 'より'}
        # 「１１２ａ周り」「１２ａ側」等、名詞的接尾辞は符号に付く後置語であり
        # 次の要素名の開始ではないので、英字サフィックスを符号として収集する
        if (next_tok is not None
                and _is_noun_tok(next_tok)
                and next_tok['pos1'] != '数詞'
                and next_tok['pos'] != '接尾辞'
                and next_surf not in _alpha_allow_next):
            # 次が名詞の場合はスキップ（要素名扱い）
            # ただしメトリクス接頭辞（ｍ→ｍＡｈ等）の場合は単位連鎖として全体を破棄
            _METRIC_PREFIX = frozenset({'ｋ', 'ｍ', 'μ', 'ｎ', 'ｐ'})
            if tokens[j]['surf'] in _METRIC_PREFIX:
                return [], j
            pass
        else:
            # SI単位記号（Ｗ: ワット、Ｖ: ボルト等）は図面符号サフィックスではない
            _SI_UNIT_ALPHA = frozenset({'Ｗ', 'Ｖ', 'Ｊ', 'Ｎ', 'Ｆ'})
            if tokens[j]['surf'] in _SI_UNIT_ALPHA:
                return [], j
            fugo_parts.append(tokens[j]['surf'])
            j += 1
    elif j < n and _is_noun_tok(tokens[j]) and tokens[j]['pos1'] != '数詞' and tokens[j]['pos'] != '接尾辞':
        # 名詞が来た場合はスキップ（次の要素名扱い）
        # ただし全角英字2文字以上の名詞（ｍＡｈ・ｋＷｈ等の単位略称）は全体を破棄
        nxt_s = tokens[j]['surf']
        if len(nxt_s) >= 2 and all(_is_zenkaku_alpha(c) for c in nxt_s):
            return [], j
        pass

    return fugo_parts, j


def _collect_var_symbol(tokens, i):
    """tokens[i] が全角英字1文字トークンであることを前提に、後続の添字
    （全角数字または半角英数字）を連結して変数記号本体を組み立てる。
    戻り値: (変数記号文字列, 次のインデックス)
    """
    n = len(tokens)
    var_parts = [tokens[i]['surf']]
    k = i + 1
    while k < n:
        ns = tokens[k]['surf']
        if (all(_is_zenkaku_digit(c) for c in ns) or
                (ns.isascii() and ns.replace('_', '').isalnum() and len(ns) <= 4)):
            var_parts.append(ns)
            k += 1
        else:
            break
    return ''.join(var_parts), k


# 章立て見出し行の行頭（「２．」「１−１．」「（１）」）
_HEADING_LINE_RE = re.compile(
    r'^[\s　]*(?:[０-９]+(?:[−－\-‐][０-９]+)*[．.、]|（[０-９]+）)')


def _extract_elements_tokens(text):
    """テキストをトークン化し（要素名, 符号, char_offset）ペアを返す。

    符号パターン:
      図面符号(A): 全角数字列 + (全角英字0〜2文字)?  例: １２、１２ａ、１３Ｂ
      図面符号(B): 全角英字2文字以上 + 全角数字列    例: ＣＰＵ１０、ＬＥＤ２５
      変数記号:    全角英字1文字 + (全角数字/半角英数字)* 例: Ｖ、ｔ、Ｖ０、Ｔmax

    戻り値: (drawing_pairs, variable_pairs)
      drawing_pairs:  [(要素名, 符号, offset), ...]  図面符号
      variable_pairs: [(物理量名, 変数記号, offset), ...]  変数記号
    """
    drawing_pairs  = []   # 図面符号ペア
    variable_pairs = []   # 変数記号ペア
    lines = text.splitlines(keepends=True)
    offset = 0

    idx = 0
    n_lines = len(lines)
    while idx < n_lines:
        line = lines[idx]
        consumed = 1
        # 行末が中点（・）で終わる場合、PDF/Word由来のテキストで複合名詞の
        # 途中に改行が入っている可能性がある（例：「教育・\nスキルデータ
        # ベース」。本来は「教育・スキルデータベース」の1語）。次の非空行が
        # 続く限り改行を除去して連結し、_is_nakaguro_join による中点結合
        # 複合語の判定が行をまたいでも機能するようにする。offsetは連結した
        # 元の行の文字数合計で進めるため、連結箇所より後のトークンの
        # オフセットは除去した改行文字数（1〜2文字）分だけずれうる。
        while (line.rstrip('\r\n').endswith('・')
               and idx + consumed < n_lines
               and lines[idx + consumed].strip()):
            line = line.rstrip('\r\n') + lines[idx + consumed]
            consumed += 1

        # カギカッコ内をマスク（同じ文字数でオフセットを保持）
        masked = re.sub(r'「[^」]*」|『[^』]*』',
                         lambda m: '　' * len(m.group()), line)
        # 章立て見出し行（「２．動作（１）基本動作（２）応用動作」等）の枝番
        # 「（１）」は符号ではない。行頭が章番号で句点を含まない行に限りマスクする
        if _HEADING_LINE_RE.match(masked) and '。' not in masked:
            masked = re.sub(r'（[０-９]+）', lambda m: '　' * len(m.group()), masked)
        tokens = _tokenize(masked)
        for t in tokens:
            t['start'] += offset
            t['end']   += offset

        i = 0
        n = len(tokens)
        while i < n:
            t = tokens[i]

            # 形式名詞（とき・ため・うち等）はスキャン開始点にしない
            if _is_noun_tok(t) and not _is_fugo_tok(t) and _is_formal_noun_tok(t):
                i += 1
                continue

            # ── 変数記号スキャン ──────────────────────────────
            # 全角英字1文字トークン（単独または添字付き）で要素名が直前にある場合
            if (_is_zenkaku_alpha(t['surf'][0]) if t['surf'] else False) and len(t['surf']) == 1:
                # 直前トークンが全角数字列なら単位（１０ｍ等）としてスキップ
                prev_surf = tokens[i-1]['surf'] if i > 0 else ''
                prev_is_digit = (i > 0 and
                    all(_is_zenkaku_digit(c) for c in prev_surf) and len(prev_surf) >= 1)
                if not prev_is_digit:
                    # 変数記号本体を組み立て（全角英字1文字 + 全角数字 or 半角英数字の連続）
                    var_sym, k = _collect_var_symbol(tokens, i)
                    # classify_fugo で変数記号と確認
                    if classify_fugo(var_sym) == 'variable':
                        # 直前の名詞列を物理量名として取得
                        # 形式名詞（ため・とき等）は物理量名に含めない（品詞ルール）
                        j2 = i - 1
                        phys_parts = []
                        while j2 >= 0 and _is_noun_tok(tokens[j2]) and tokens[j2]['pos1'] != '数詞':
                            if _is_formal_noun_tok(tokens[j2]):
                                break  # 形式名詞で区切る
                            surf = tokens[j2]['surf']
                            if surf in _ZENSHOU_WORDS:
                                # 照応詞（前記・当該等）はここで区切る
                                # （「前記ｎ」の「前記」を物理量名に含めない。
                                # 「前記データ長ｎ」のようにさらに手前へ実質的な
                                # 名詞列がある場合はそこまでは保持する）
                                break
                            phys_parts.insert(0, surf)
                            j2 -= 1
                        # 形容詞語幹 + 名詞的接尾辞（深さ・高さ・長さ等）の取り込み
                        # 「さ/み/げ」等の接尾辞/名詞的 の直前が形容詞の場合、形容詞語幹も含める
                        if (phys_parts and j2 >= 0
                                and tokens[j2]['pos'] == '形容詞'
                                and len(phys_parts) >= 1
                                and tokens[j2 + 1]['pos'] == '接尾辞'
                                and tokens[j2 + 1]['pos1'] == '名詞的'):
                            phys_parts.insert(0, tokens[j2]['surf'])
                            j2 -= 1
                        phys = ''.join(phys_parts)
                        # 除外チェック（品詞ルール＋残留リスト）
                        phys_toks = _tokenize(phys) if phys else []
                        bad = (not phys or _is_fugo_exclude(phys, phys_toks))
                        if not bad:
                            char_off = tokens[i]['start']
                            variable_pairs.append((phys, var_sym, char_off))
                        i = k
                        continue

            # ── 図面符号スキャン ──────────────────────────────
            # 序列修飾の先行検出: 通常収集では拾えないパターンを先に処理
            #   「第１センサ１０」: 第(接頭辞)→１(fugo)→センサ→１０
            #   「一方のセンサ１０」: 一方→の→センサ→１０
            _ordinal_handled = False
            if _is_noun_tok(t) and not _is_fugo_tok(t):
                # 「第」接頭辞 + 数詞(fugo) + 名詞列 + 符号
                if (t['pos'] == '接頭辞' and t['surf'] == '第'
                        and i+1 < n and _is_fugo_tok(tokens[i+1])):
                    oj = i + 2
                    while (oj < n and (_is_name_tok(tokens[oj]) or _is_nakaguro_join(tokens, oj))
                           and not _is_fugo_tok(tokens[oj])
                           and tokens[oj]['surf'] not in _ZENSHOU_WORDS
                           # 全角英字1文字＋直後が全角数字 → 変数記号側で停止
                           # （「第１データベースＤ１」の「Ｄ」を名詞側に
                           # 取り込んでしまい「Ｄ」と「１」が分断されるのを防ぐ）
                           and not (len(tokens[oj]['surf']) == 1
                                    and _is_zenkaku_alpha(tokens[oj]['surf'][0])
                                    and oj + 1 < n and _is_fugo_tok(tokens[oj + 1]))):
                        oj += 1
                    if oj < n and oj > i+2:
                        o_name = ''.join(tok['surf'] for tok in tokens[i:oj])
                        o_core = ''.join(tok['surf'] for tok in tokens[i+2:oj])
                        if _is_fugo_tok(tokens[oj]) and len(o_core) >= 2:
                            ofp, oj2 = _collect_fugo_suffix(tokens, oj)
                            o_fugo = ''.join(ofp)
                            if classify_fugo(o_fugo) == 'drawing':
                                drawing_pairs.append((o_name, o_fugo, tokens[i]['start'], o_core, 'ordinal'))
                                i = oj2
                                _ordinal_handled = True
                        elif (len(tokens[oj]['surf']) == 1
                                and _is_zenkaku_alpha(tokens[oj]['surf'][0])
                                and len(o_core) >= 2):
                            # 「第１データベースＤ１」型：符号側が変数記号（Ｄ１等）
                            # 図面符号側の序数ブランチ（上のif節）と同様、_is_fugo_exclude
                            # は適用しない。「第」がFUGO_EXCLUDE_LISTに含まれるため
                            # （汎用スキャン向けのルール）、ここで適用すると「第１」を
                            # 含む名前が一律弾かれてしまう
                            var_sym, oj2 = _collect_var_symbol(tokens, oj)
                            if classify_fugo(var_sym) == 'variable':
                                variable_pairs.append((o_name, var_sym, tokens[i]['start']))
                                i = oj2
                                _ordinal_handled = True
                # 「一方/他方」+ 'の' + 名詞列 + 符号
                elif (t['surf'] in _ORDINAL_MODS
                        and i+1 < n and tokens[i+1]['surf'] == 'の'):
                    oj = i + 2
                    while (oj < n and (_is_name_tok(tokens[oj]) or _is_nakaguro_join(tokens, oj))
                           and not _is_fugo_tok(tokens[oj])
                           and tokens[oj]['surf'] not in _ZENSHOU_WORDS
                           # 全角英字1文字＋直後が全角数字 → 変数記号側で停止
                           and not (len(tokens[oj]['surf']) == 1
                                    and _is_zenkaku_alpha(tokens[oj]['surf'][0])
                                    and oj + 1 < n and _is_fugo_tok(tokens[oj + 1]))):
                        oj += 1
                    if oj < n and oj > i+2:
                        o_core = ''.join(tok['surf'] for tok in tokens[i+2:oj])
                        o_name = t['surf'] + 'の' + o_core
                        if _is_fugo_tok(tokens[oj]) and len(o_core) >= 2:
                            ofp, oj2 = _collect_fugo_suffix(tokens, oj)
                            o_fugo = ''.join(ofp)
                            if classify_fugo(o_fugo) == 'drawing':
                                drawing_pairs.append((o_name, o_fugo, tokens[i]['start'], o_core, 'ordinal'))
                                i = oj2
                                _ordinal_handled = True
                        elif (len(tokens[oj]['surf']) == 1
                                and _is_zenkaku_alpha(tokens[oj]['surf'][0])
                                and len(o_core) >= 2):
                            # 「他方のデータベースＤ１」型：符号側が変数記号
                            var_sym, oj2 = _collect_var_symbol(tokens, oj)
                            if classify_fugo(var_sym) == 'variable':
                                variable_pairs.append((o_name, var_sym, tokens[i]['start']))
                                i = oj2
                                _ordinal_handled = True

            # パターン(A): 非fugo名詞列 → 全角数詞
            if (not _ordinal_handled
                    and (_is_name_tok(t) or _is_adjv_compound_head(tokens, i))
                    and not _is_fugo_tok(t)):
                # 直前が図面符号トークンはスキップ
                if i > 0 and _is_fugo_tok(tokens[i-1]):
                    i += 1
                    continue
                # 接尾辞（ら・等・的）はスキャン開始点にしない
                if t['pos'] == '接尾辞':
                    i += 1
                    continue
                # 汎用修飾語+の: 「システム推奨の運行経路案」「その他の経路案」等
                # 名詞列+'の'の後に名詞列+符号が続く場合、前半修飾語を除去してwarning
                _mod_handled = False
                _mj = i
                while (_mj < n and _is_noun_tok(tokens[_mj])
                       and not _is_fugo_tok(tokens[_mj])
                       and not _is_formal_noun_tok(tokens[_mj])
                       and tokens[_mj]['surf'] not in _ZENSHOU_WORDS
                       and tokens[_mj]['pos'] != '接尾辞'):
                    _mj += 1
                if (_mj < n and tokens[_mj]['surf'] == 'の'
                        and tokens[_mj]['pos'] == '助詞'
                        and _mj > i):  # 名詞列+'の'を確認
                    _mj2 = _mj + 1  # 'の'の次から核名詞列
                    while (_mj2 < n and _is_noun_tok(tokens[_mj2])
                           and not _is_fugo_tok(tokens[_mj2])
                           and not _is_formal_noun_tok(tokens[_mj2])
                           and tokens[_mj2]['surf'] not in _ZENSHOU_WORDS
                           and tokens[_mj2]['pos'] != '接尾辞'):
                        # 全角英字1文字 + 直後が全角数字 → 変数記号で停止
                        _s = tokens[_mj2]['surf']
                        if (len(_s) == 1 and _is_zenkaku_alpha(_s[0])
                                and _mj2 + 1 < n and _is_fugo_tok(tokens[_mj2 + 1])):
                            break
                        _mj2 += 1
                    if (_mj2 < n and _is_fugo_tok(tokens[_mj2])
                            and _mj2 > _mj + 1):  # 核名詞列が存在
                        _mod_name = ''.join(tok['surf'] for tok in tokens[i:_mj])
                        _core_name = ''.join(tok['surf'] for tok in tokens[_mj+1:_mj2])
                        if len(_core_name) >= 2 and _mod_name:
                            ofp, _mj2 = _collect_fugo_suffix(tokens, _mj2)
                            o_fugo = ''.join(ofp)
                            if classify_fugo(o_fugo) == 'drawing':
                                # 修飾語付きはwarning候補として登録（mod_kind='mod'）
                                drawing_pairs.append((_core_name, o_fugo,
                                    tokens[i]['start'], _core_name, 'mod'))
                                i = _mj2
                                _mod_handled = True
                if _mod_handled:
                    continue
                # 名詞列収集：_is_name_tok（名詞相当トークン全般。境界は
                # 助詞・助動詞・動詞・句読点・符号・照応詞・形式名詞のみ）で
                # 継続する「境界マーカー方式」。品詞タグの許可リストではなく
                # 何が境界かで判定するため、接尾辞（者等）が名詞列の途中に
                # 来ても打ち切らず、MeCabが文脈依存で品詞タグを揺らす語
                # （凹・凸等の活用しない形容詞語幹）にも影響されない。
                # 形式名詞（とき・ため・うち等）は要素名の核ではないので停止
                j = i
                while (j < n and (_is_name_tok(tokens[j]) or _is_adjv_compound_head(tokens, j)
                                  or _is_nakaguro_join(tokens, j))
                       and not _is_fugo_tok(tokens[j])
                       and (not _is_formal_noun_tok(tokens[j])
                            or _is_adjv_compound_head(tokens, j))
                       and tokens[j]['surf'] not in _ZENSHOU_WORDS):
                    # 全角英字1文字 + 直後が全角数字 → 変数記号（Ｖ１等）で停止
                    # 「電圧Ｖ１」の「Ｖ」で止めて「電圧Ｖ」を要素名にしない
                    surf_j = tokens[j]['surf']
                    if (len(surf_j) == 1
                            and _is_zenkaku_alpha(surf_j[0])
                            and j + 1 < n and _is_fugo_tok(tokens[j + 1])):
                        break
                    j += 1
                # 上記ループが _is_name_tok により接尾辞列（部・口・体・器・面・
                # 化・帯等）も自然に取り込むため、専用の接尾辞連結処理は不要
                # 例: 吸入口２２１ → 「吸入口」／連続厚化帯１０８１ → 「連続厚化帯」

                # 括弧形式「要素名（符号）」: 全角開き括弧を読み飛ばす
                # 例: 吸収体（１０８１）→ j が「（」を指している場合にスキップ
                # name_end は「（」を含めない要素名の境界（jはこの後符号トークンまで進める）
                name_end = j
                in_bracket = False
                if (j < n and tokens[j]['surf'] == '（'
                        and j + 1 < n and _is_fugo_tok(tokens[j + 1])):
                    j += 1  # 「（」をスキップして符号トークンへ
                    in_bracket = True

                if j < n and _is_fugo_tok(tokens[j]):
                    noun_toks_raw = tokens[i:name_end]
                    # 逆スキャン: 1文字接尾辞かつ直前に動詞が隣接する場合、
                    # 動詞連用形も要素名に取り込む（例: 切り刃→切り+刃）
                    # 接尾辞限定：普通名詞（蓋・歯等）は連体節末尾の動詞を取り込まない
                    if (len(noun_toks_raw) == 1
                            and len(noun_toks_raw[0]['surf']) == 1
                            and noun_toks_raw[0]['pos'] == '接尾辞'
                            and i > 0):
                        _back = i - 1
                        verb_prefix = []
                        while _back >= 0 and tokens[_back]['pos'] == '動詞':
                            next_start = (verb_prefix[0]['start'] if verb_prefix
                                          else tokens[i]['start'])
                            if tokens[_back]['end'] != next_start:
                                break
                            verb_prefix.insert(0, tokens[_back])
                            _back -= 1
                        if verb_prefix:
                            noun_toks_raw = verb_prefix + noun_toks_raw
                    # 量化/序列修飾語を正規化
                    noun_toks, mod_kind = _strip_quant_prefix(noun_toks_raw)
                    name = ''.join(tok['surf'] for tok in noun_toks)
                    # 量化修飾（各・複数等）: 核名詞が空になる場合はスキップ
                    if mod_kind == 'quant' and not name:
                        i = j + 1
                        continue
                    # 序列修飾（第N・一方等）: 元の修飾語付きフル名を保持しつつ
                    # core_name を記録してM4②の除外判定に使う
                    full_name = ''.join(tok['surf'] for tok in noun_toks_raw)
                    core_name = name  # quant除去後 or ordinal除去後の核名詞
                    if mod_kind == 'ordinal':
                        name = full_name  # 登録はフル名で行う
                    if not (_is_fugo_exclude(core_name, noun_toks)
                            or _is_koho_name(core_name)
                            or _is_koho_name_part(core_name)
                            or len(core_name) < 1):
                        fugo_parts, j = _collect_fugo_suffix(tokens, j)
                        fugo = ''.join(fugo_parts)
                        # 括弧形式は「（符号）」が丸ごと符号のみで閉じている場合に限る。
                        # 「マップ（２次元マップ）」のように括弧内に符号以外の
                        # 文字が続く場合は「２」を符号と誤認しない
                        if in_bracket and not (j < n and tokens[j]['surf'] == '）'):
                            fugo = ''
                        if classify_fugo(fugo) == 'drawing':
                            char_off = noun_toks[0]['start'] if noun_toks else (
                                noun_toks_raw[0]['start'] if noun_toks_raw else offset)
                            drawing_pairs.append((name, fugo, char_off, core_name, mod_kind))
                        i = j if j > i else i + 1
                        continue
                    # 除外された場合は名詞列全体をスキップする。1トークンだけ
                    # 進めて再試行すると、切り詰めた部分文字列が除外パターンを
                    # すり抜けることがある（例：「実用新案登録第」が公報番号
                    # として除外された後、「実用」だけ読み飛ばして「新案登録第」
                    # から再試行すると _is_koho_name が一致しなくなり、公報番号の
                    # 断片が誤って符号として登録されてしまう）
                    i = j if j > i else i + 1
                    continue

                # パターン(B): 名詞列の末尾が全角英字2文字以上 + 直後が全角数詞
                # fugashiが「ＣＰＵ」を名詞として切り出すケース
                # 名詞列の末尾トークンが全角英字2文字以上かチェック
                if j > i:
                    last_tok = tokens[j-1]
                    alpha_run = last_tok['surf']
                    if (len(alpha_run) >= 2
                            and all(_is_zenkaku_alpha(c) for c in alpha_run)
                            and j < n and _is_fugo_tok(tokens[j])
                            # 小文字混在（Ｒｉ等の変数添字）はパターンBでも除外
                            and not any(_is_zenkaku_lower(c) for c in alpha_run)
                            and not _is_fugo_exclude(alpha_run)):
                        # ＣＰＵ１０ パターン: alpha_run=ＣＰＵ, 数字=１０
                        fugo_parts, j = _collect_fugo_suffix(tokens, j)
                        fugo = ''.join(fugo_parts)
                        if classify_fugo(fugo) == 'drawing':
                            # 要素名はalpha_runを除いた名詞列
                            pre_toks = tokens[i:tokens.index(last_tok, i)]
                            name = ''.join(tok['surf'] for tok in pre_toks) if pre_toks else alpha_run
                            if len(name) < 1:
                                name = alpha_run  # ＣＰＵ単体が要素名
                            char_off = tokens[i]['start']
                            core_name = name
                            mod_kind = None
                            drawing_pairs.append((name, fugo, char_off, core_name, mod_kind))
                            i = j
                            continue

            i += 1

        offset += len(line)
        idx += consumed
    # 数字の直前がハイフンのもの（ＨＢ－３、ＤＢ－０３１等の型番）は符号ではない。
    # 「１００１－Ａ」のような枝番は要素名側にハイフンが残らないので影響しない
    drawing_pairs = [p for p in drawing_pairs
                     if not p[0].endswith(('－', '-', '‐', '−'))]
    return drawing_pairs, variable_pairs


def _offset_to_para_id(desc_text, char_offset):
    """文字オフセットから最も近い【XXXX】段落IDを返す"""
    para_pat = re.compile(r'【(\d{4})】')
    current = None
    for m in para_pat.finditer(desc_text):
        if m.start() <= char_offset:
            current = 'p-' + m.group(1)
        else:
            break
    return current


def _lineno_to_para_id(desc_text, lineno):
    """旧API互換：行番号→段落ID"""
    para_pat = re.compile(r'^【(\d{4})】', re.MULTILINE)
    current = None
    for i, line in enumerate(desc_text.splitlines(), 1):
        m = para_pat.match(line)
        if m:
            current = 'p-' + m.group(1)
        if i == lineno:
            return current
    return current


def _is_parallel_numbering(fugos: list[str]) -> bool:
    """１１・２１・３１ 等、末尾桁が共通で先頭桁が異なる系列番号パターンか判定。

    例:
      ["１１", "２１"]       → True  （一の位が同じ）
      ["１０", "２０", "３０"] → True
      ["１１", "１２"]       → False （末尾桁が異なる）
    """
    if len(fugos) < 2:
        return False

    def _unit_suffix(f: str) -> str:
        hf = z2h(f)
        i = len(hf)
        while i > 0 and hf[i - 1].isalpha():
            i -= 1
        if i > 0 and hf[i - 1].isdigit():
            return hf[i - 1] + hf[i:]
        return ''

    tails = [_unit_suffix(f) for f in fugos]
    return bool(tails[0]) and len(set(tails)) == 1


def check_background_fugo_mention(sections):
    """背景技術に「要素名＋符号」形式の符号言及があれば警告する（M4）。

    符号は本願の図面（発明を実施するための形態等）で使用されるものだけを
    説明するのが正しい使い方であり、背景技術（多くは従来技術・他社文献の
    図の説明）に現れる符号言及はスタイル上の問題として扱う。本願自身の
    符号と偶然一致するか否かは問わない（一致していてもいなくても、
    背景技術に符号要素を書くこと自体が対象）。

    なお「符号は要素名を表す」のような語り口調（「１はハウジング」等）は
    _extract_elements_tokens が「要素名＋符号」の連結形のみを抽出対象と
    しているため、そもそもこの関数の対象外（自然に無視される）。
    """
    issues = []
    bg_text = sections.get("background", "")
    if not bg_text:
        return issues
    drawing_pairs, variable_pairs = _extract_elements_tokens(bg_text)
    seen = set()
    for row in drawing_pairs:
        name, fugo, off = row[0], row[1], row[2]
        key = (name, fugo)
        if key in seen:
            continue
        seen.add(key)
        issues.append({
            "milestone": "M4", "level": "warning",
            "msg": (f"背景技術に符号要素「{name}{fugo}」の記載があります。"
                    f"符号は本願の図面（発明を実施するための形態等）で"
                    f"使用されるもののみを説明するのが正しい使い方です。"),
            "detail": f"offset {off}",
            "para_ids": [_offset_to_para_id(bg_text, off)],
        })
    for phys, vsym, off in variable_pairs:
        key = (phys, vsym)
        if key in seen:
            continue
        seen.add(key)
        issues.append({
            "milestone": "M4", "level": "warning",
            "msg": (f"背景技術に変数記号「{phys}{vsym}」の記載があります。"
                    f"符号は本願の図面（発明を実施するための形態等）で"
                    f"使用されるもののみを説明するのが正しい使い方です。"),
            "detail": f"offset {off}",
            "para_ids": [_offset_to_para_id(bg_text, off)],
        })
    return issues


def check_fugo(claims, sections):
    """符号チェック（図面符号と変数記号）。"""
    issues = []
    # スコープ: 「発明を実施するための形態」「実施例（N）」のみを対象とする。
    # parser.py の SECTION_PATTERNS が背景技術・先行技術文献を独立キーに
    # 分離しているため、description には実施の形態／実施例Ｎ以外
    # （技術分野・背景技術・先行技術文献・課題・効果等）が混入しない。
    # drawings（図面の簡単な説明）は符号登録源として含める
    desc_text = sections.get("description", "")
    desc_text += sections.get("drawings", "")
    # 【符号の説明】は「符号：要素名　次の符号」形式の連続行で誤ペアが大量発生するため除外
    # （照合は check_fugo_setsumeisho が別途行う）
    desc_text = re.sub(r'【符号の説明】.*', '', desc_text, flags=re.DOTALL)
    # 「付記」節（「＜付記１＞」「〔９　付記〕」等、クレームを平易に
    # 言い換えて列挙する近年の実務慣行）の見出し・括弧参照・本文中の相互
    # 参照（「付記１に記載の」等）はいずれも「付記」＋全角数字という表層が
    # 図面符号パターン（名詞＋全角数字）と一致してしまい、「符号１＝要素名
    # 『付記』」のように誤って符号対応表に登録される
    # （2026-10-03公報スキャンで発見）。「付記」直後の番号だけを除去すれば
    # 見出し・括弧・裸表記のいずれも後続の符号抽出に引っからなくなる。
    desc_text = re.sub(r'付記\s*[0-9０-９]+', '付記', desc_text)
    claims_text = sections.get("claims", "")

    # 抽出: 図面符号ペアと変数記号ペアを分離
    drawing_pairs, variable_pairs = _extract_elements_tokens(desc_text)

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # 図面符号チェック
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    fugo_to_names = {}   # {fugo: {name: offset}}
    name_to_fugos = {}   # {name: {fugo: offset}}
    # core_name_map: 登録名 → 核名詞（序列修飾除去後）
    core_name_map  = {}  # {name: core_name}
    # ordinal_cores: 序列修飾語付きの核名詞セット（M4②の除外判定用）
    ordinal_cores  = {}  # {core_name: set of names}
    for row in drawing_pairs:
        name, fugo, off = row[0], row[1], row[2]
        core_name = row[3] if len(row) > 3 else name
        mod_kind  = row[4] if len(row) > 4 else None
        fugo_to_names.setdefault(fugo, {})[name] = \
            min(fugo_to_names.get(fugo, {}).get(name, off), off)
        name_to_fugos.setdefault(name, {})[fugo] = \
            min(name_to_fugos.get(name, {}).get(fugo, off), off)
        core_name_map[name] = core_name
        if mod_kind == 'ordinal':
            ordinal_cores.setdefault(core_name, set()).add(name)

    def _is_ordinal_exception(name_map):
        """符号に対応する複数要素名が「一方のＸ／他方のＸ」型の意図的な
        型参照（誤記ではない）かどうかを判定する。

        fugo_table の is_dup（GUI符号一覧の色分け元）と、この直後のM4
        エラー判定の両方から呼ぶことで判定基準を1箇所に統一する
        （以前は fugo_table.is_dup がこの例外を適用しない素朴な
        len(name_map) > 1 のままだったため、CLI/analyze()側のM4エラーは
        出ないのにGUIの符号一覧だけ赤くハイライトされる不整合があった）。
        """
        if len(name_map) <= 1:
            return False
        cores = {core_name_map.get(n, n) for n in name_map}
        if len(cores) != 1:
            return False
        core = next(iter(cores))
        return (core in ordinal_cores
                and all(n in ordinal_cores[core] or n == core
                        for n in name_map))

    # ① 1符号 → 複数要素名（ERROR）
    for fugo, name_map in sorted(fugo_to_names.items()):
        if len(name_map) > 1:
            # 全名称が同一核名詞の序列修飾グループなら正常
            # （一方のＸ／他方のＸが同じ符号に対応するのは意図的な型参照）
            if _is_ordinal_exception(name_map):
                continue
            names = list(name_map.keys())
            issues.append({
                "milestone": "M4", "level": "error",
                "msg": (f"符号「{fugo}」に複数の要素名が対応しています：" +
                        "・".join(names) + "（誤記又は表記ゆれの可能性）"),
                "detail": f"offset {list(name_map.values())}",
                "para_ids": [_offset_to_para_id(desc_text, off)
                             for off in name_map.values()],
            })

    # ② 1要素名 → 複数符号（WARNING）
    # 序列修飾語グループ（第N・一方/他方）の核名詞は除外
    for name, fugo_map in sorted(name_to_fugos.items()):
        if len(fugo_map) <= 1:
            continue
        core = core_name_map.get(name, name)
        # 序列修飾グループ内の要素名は「第１センサ→１０」「第２センサ→２０」が正常なため除外
        if core in ordinal_cores and name in ordinal_cores[core]:
            continue
        fugos = sorted(fugo_map.keys(), key=lambda f: z2h(f))
        def is_hierarchical(f1, f2):
            h1, h2 = z2h(f1), z2h(f2)
            return h2.startswith(h1) or h1.startswith(h2)
        non_hier = [(f1, f2) for i2, f1 in enumerate(fugos)
                    for f2 in fugos[i2+1:] if not is_hierarchical(f1, f2)]
        if non_hier and not _is_parallel_numbering(fugos):
            issues.append({
                "milestone": "M4", "level": "warning",
                "msg": (f"要素名「{name}」に複数の符号が対応しています：" +
                        "・".join(fugos) +
                        "（意図的な場合もありますが確認を推奨）"),
                "detail": f"offset {list(fugo_map.values())}",
                "para_ids": [_offset_to_para_id(desc_text, off)
                             for off in fugo_map.values()],
            })

    # ③ 請求項内の括弧付き符号（STYLE）
    CLAIM_FUGO_PAT = re.compile(
        r'[（(](?:[０-９]+[Ａ-Ｚａ-ｚ]*|[0-9]+[A-Za-z]*)[）)]')
    for m in CLAIM_FUGO_PAT.finditer(claims_text):
        pos = m.start()
        claim_num = "?"
        for mm in re.finditer(r'【請求項([０-９0-9]+)】', claims_text):
            if mm.start() <= pos:
                claim_num = z2h(mm.group(1))
        issues.append({
            "milestone": "M4", "level": "style",
            "msg": (f"請求項{claim_num}に符号「{m.group(0)}」が含まれています。"
                    f"請求項には符号を入れないスタイルを推奨します。"),
            "detail": "",
        })

    # ④ 半角数字の符号（STYLE）
    # 半角数字＋単位（例: 10V, 5mm）は「数量は半角で書く」という規約上正当なので対象外とする。
    # 単位が続かない半角数字（第1・請求項1・収容部10 等）は引き続き警告する。
    seen_half = set()
    for line_no, line in enumerate(desc_text.splitlines(), 1):
        tokens = _tokenize(line)
        for i2, t in enumerate(tokens):
            if not _is_half_digit(t['surf']) or t['pos1'] != '数詞':
                continue
            next_surf = tokens[i2 + 1]['surf'] if i2 + 1 < len(tokens) else ''
            if next_surf in _ASCII_UNIT_WORDS:
                continue
            j2 = i2 - 1
            name_parts = []
            while j2 >= 0 and _is_noun_tok(tokens[j2]) and tokens[j2]['pos1'] != '数詞':
                name_parts.insert(0, tokens[j2]['surf'])
                j2 -= 1
            name = ''.join(name_parts)
            if len(name) < 2:
                continue
            key = (name, t['surf'])
            if key in seen_half:
                continue
            seen_half.add(key)
            issues.append({
                "milestone": "M4", "level": "style",
                "msg": (f"半角数字の符号が使用されています：「{name}{t['surf']}」。"
                        f"全角数字への統一を推奨します。"),
                "detail": f"行{line_no}：{line.strip()[:40]}",
                "para_ids": [_lineno_to_para_id(desc_text, line_no)],
            })

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # 変数記号チェック
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    vsym_to_phys = {}   # {変数記号: {物理量名: offset}}
    phys_to_vsym = {}   # {物理量名: {変数記号: offset}}
    for phys, vsym, off in variable_pairs:
        if not phys:
            continue
        vsym_to_phys.setdefault(vsym, {})[phys] = \
            min(vsym_to_phys.get(vsym, {}).get(phys, off), off)
        phys_to_vsym.setdefault(phys, {})[vsym] = \
            min(phys_to_vsym.get(phys, {}).get(vsym, off), off)

    # ⑤ 1変数記号 → 複数物理量名（INFO: 意味の衝突の可能性）
    for vsym, phys_map in sorted(vsym_to_phys.items()):
        if len(phys_map) > 1:
            physnames = list(phys_map.keys())
            issues.append({
                "milestone": "M4", "level": "info",
                "msg": (f"変数記号「{vsym}」に複数の物理量名が対応しています：" +
                        "・".join(physnames) + "（意味の衝突の可能性）"),
                "detail": "",
                "para_ids": [_offset_to_para_id(desc_text, off)
                             for off in phys_map.values()],
            })

    # テーブル生成
    all_names = sorted({row[0] for row in drawing_pairs})
    element_table = [
        {"name": name, "fugos": sorted(name_to_fugos.get(name, {}).keys())}
        for name in all_names
    ]
    fugo_count = Counter(row[1] for row in drawing_pairs)
    fugo_table = [
        {
            "fugo":   fugo,
            "names":  sorted(fugo_to_names[fugo].keys()),
            "count":  fugo_count[fugo],
            "is_dup": len(fugo_to_names[fugo]) > 1
                      and not _is_ordinal_exception(fugo_to_names[fugo]),
        }
        for fugo in sorted(fugo_to_names.keys())
    ]
    # 変数記号テーブル
    var_table = [
        {
            "vsym":    vsym,
            "physnames": sorted(vsym_to_phys[vsym].keys()),
            "count":   sum(1 for _, v, _ in variable_pairs if v == vsym),
            "is_dup":  len(vsym_to_phys[vsym]) > 1,
        }
        for vsym in sorted(vsym_to_phys.keys())
    ]

    return issues, element_table, fugo_table, var_table


_FUGO_ZENKAKU_DIGITS = re.compile(r'([０-９Ａ-Ｚ]*?)([０-９]+)$')


def _expand_fugo_range(start, end, limit=200):
    """「７０１～７０７」のような符号範囲を個別の符号リストへ展開する。
    末尾の全角数字部分だけが増分し、それ以外の接頭部分（変数記号のＭ等）が
    一致している場合のみ展開する。展開できない場合は None を返す。
    """
    m1 = _FUGO_ZENKAKU_DIGITS.match(start)
    m2 = _FUGO_ZENKAKU_DIGITS.match(end)
    if not m1 or not m2:
        return None
    prefix1, digits1 = m1.group(1), m1.group(2)
    prefix2, digits2 = m2.group(1), m2.group(2)
    if prefix1 != prefix2 or len(digits1) != len(digits2):
        return None
    n1, n2 = int(z2h(digits1)), int(z2h(digits2))
    if n1 > n2 or (n2 - n1 + 1) > limit:
        return None
    width = len(digits1)
    result = []
    for n in range(n1, n2 + 1):
        digits_z = ''.join(chr(ord(c) + 0xFEE0) for c in str(n).zfill(width))
        result.append(prefix1 + digits_z)
    return result


def _parse_fugo_setsumeisho(text):
    """【符号の説明】セクションのテキストから (符号, 名称) ペアを抽出。
    対応形式:
      ① 符号…名称、符号…名称  （全角三点リーダ区切り）
      ② 符号　名称\n           （タブ/全角スペース区切り・改行）
      ③ 符号 名称\n            （半角スペース区切り）
      ④ 符号～符号…名称        （範囲指定、全符号に同一名称を対応付け）
    """
    pairs = {}   # {符号: 名称}
    # 段落番号行を除去
    body = re.sub(r'【\d{4,5}】', '', text)

    # パターン④: 符号～符号…名称（範囲指定）
    for m in re.finditer(
            r'([０-９Ａ-Ｚ][０-９a-zA-Zａ-ｚＡ-Ｚ－]*)'
            r'[〜～~]'
            r'([０-９Ａ-Ｚ][０-９a-zA-Zａ-ｚＡ-Ｚ－]*)'
            r'[…‥・\-－]+'
            r'([^、，,\r\n【】]{1,30})',
            body):
        fugo_start = m.group(1).strip()
        fugo_end = m.group(2).strip()
        name = m.group(3).strip().rstrip('、，,。．.')
        if not name:
            continue
        expanded = _expand_fugo_range(fugo_start, fugo_end)
        if not expanded:
            continue
        for fugo in expanded:
            if classify_fugo(fugo):
                pairs[fugo] = name

    # パターン①: 符号…名称（全角三点リーダまたは…）
    # 符号の先頭は全角数字（図面符号）または全角英字1文字（変数記号、例：Ｍ１）
    for m in re.finditer(
            r'([\uff10-\uff19\uff21-\uff3a][\uff10-\uff19a-zA-Z\uff41-\uff5a\uff21-\uff3a\uff0d]*)'
            r'[\u2026\u2025\u30fb\-\uff0d]+'
            r'([^\u3001\uff0c,\r\n\u3010\u3011]{1,30})',
            body):
        fugo = m.group(1).strip()
        name = m.group(2).strip().rstrip('、，,。．.')
        if fugo and name and classify_fugo(fugo):
            pairs[fugo] = name

    # パターン②③: 符号[スペース/タブ]名称（行単位）。①④で拾えなかった行を補完する
    for line in body.splitlines():
        line = line.strip()
        m2 = re.match(
            r'^([０-９Ａ-Ｚ][０-９a-zA-Zａ-ｚＡ-Ｚ－]*)'
            r'[\s　	]+(.+)$',
            line)
        if m2:
            fugo = m2.group(1).strip()
            name = m2.group(2).strip().rstrip('、，,。．.')
            if fugo and name and fugo not in pairs and classify_fugo(fugo):
                pairs[fugo] = name

    return pairs


# 量化・序列修飾語の先頭除去（文字列ベース）。body側の要素名は _strip_quant_prefix
# によりトークン単位で既に正規化されているが、【符号の説明】側は自由記述文字列
# （_parse_fugo_setsumeisho の抽出結果）であり同じ正規化を経ていない。
# 「第１のセンサ」（本文）⇔「センサ」（符号の説明）のような、修飾語の
# 有無だけの差異を許容するために使う。
_SETSU_MODIFIER_PREFIX_RE = re.compile(
    '^(?:' +
    '|'.join(sorted(_QUANT_MODS | _ORDINAL_MODS, key=len, reverse=True)) +
    ')の?|^第[０-９0-9]+の?'
)


def _strip_setsu_modifier_prefix(name):
    """先頭の量化/序列修飾語（既知語彙のみ）を繰り返し除去する。"""
    while True:
        m = _SETSU_MODIFIER_PREFIX_RE.match(name)
        if not m or not m.group():
            break
        name = name[m.end():]
    return name


def _names_equivalent(setsu_name, body_name):
    """【符号の説明】の名称と本文の要素名が実質同一とみなせるか判定。

    単純な部分文字列一致（in演算子）では、「教育・スキルデータベース」
    （本文）に対し「スキルデータベース」（符号の説明、中点以降のみ記載）
    のような、内容語の脱落まで一致と誤判定してしまう。先頭の既知の
    量化/序列修飾語（各・複数の・第１の等）の有無の差異だけを許容し、
    それ以外の文字列差異は不一致として扱う。
    """
    if setsu_name == body_name:
        return True
    a = _strip_setsu_modifier_prefix(setsu_name)
    b = _strip_setsu_modifier_prefix(body_name)
    return a == b


def check_fugo_setsumeisho(fugo_table, text):
    """明細書本文の符号テーブルと【符号の説明】セクションを照合。
    fugo_table: check_fugoが返す [{fugo, names, count, is_dup}, ...]
    """
    issues = []

    # 【符号の説明】を抽出
    m = re.search(r'【符号の説明】(.*?)(?=\n【[^】\d][^】]*】|\Z)', text, re.DOTALL)
    if not m:
        issues.append({
            'milestone': 'M4', 'level': 'info',
            'msg': '【符号の説明】セクションが見つかりません',
            'detail': '図面がある場合は符号の説明を記載することが推奨されます',
        })
        return issues, {}

    setsu_pairs = _parse_fugo_setsumeisho(m.group(1))
    if not setsu_pairs:
        issues.append({
            'milestone': 'M4', 'level': 'info',
            'msg': '【符号の説明】の符号エントリを読み取れませんでした',
        })
        return issues, setsu_pairs

    # 本文符号セット
    body_fugos = {row['fugo']: row['names'] for row in fugo_table}

    # ① 本文にあって説明にない符号
    for fugo, names in sorted(body_fugos.items()):
        if fugo not in setsu_pairs:
            issues.append({
                'milestone': 'M4', 'level': 'warning',
                'msg': f'符号「{fugo}」（{"/".join(names)}）が【符号の説明】にありません',
            })

    # ② 説明にあって本文にない符号
    for fugo, name in sorted(setsu_pairs.items()):
        if fugo not in body_fugos:
            # 「外部端末９５」のようにカギカッコ内で要素名＋符号が使われている場合、
            # 符号抽出はカギカッコ内をマスクする（UIラベル等の誤抽出防止）ため
            # body_fugosに現れない。本文に実在するので「未使用」とは言わない。
            if re.search(r'[「『][^」』]*' + re.escape(name) + re.escape(fugo)
                         + r'[^」』]*[」』]', text):
                continue
            issues.append({
                'milestone': 'M4', 'level': 'info',
                'msg': f'【符号の説明】の「{fugo}　{name}」が明細書本文で使用されていません',
            })

    # ③ 両方にあるが名称が不一致
    for fugo in sorted(set(body_fugos) & set(setsu_pairs)):
        body_names = body_fugos[fugo]
        setsu_name = setsu_pairs[fugo]
        # 説明の名称が本文の要素名のいずれとも一致しない場合
        if not any(_names_equivalent(setsu_name, bn) for bn in body_names):
            issues.append({
                'milestone': 'M4', 'level': 'warning',
                'msg': (f'符号「{fugo}」の名称が不一致：'
                        f'本文「{"/".join(body_names)}」⇔説明「{setsu_name}」'),
            })

    return issues, setsu_pairs
