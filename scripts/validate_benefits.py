#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""benefits.json の構造検証。push 前に必ず実行すること:

    python scripts/validate_benefits.py

`build_benefits_pages.py` はページを生成するだけでデータの妥当性は見ない（別の仕事なので混ぜない）。
このスクリプトは「壊れたデータが push されて、アプリが無言で古いキャッシュへ落ちる」事故を
push 前に止めるためのもの。標準ライブラリのみ使用。

検出する不正:
  - JSON構文エラー
  - 必須項目の欠落（company/title/category/ticker/usableStores/description/
    balanceUnit/quantityUnit/exchange/auditedAt/auditScope が空文字、
    balance/unitPrice/rating のキー欠落）
  - 型違い（文字列であるべき項目が数値、等）
  - ticker の重複（templates + siteOnly を通して）
  - tiers / quo.tiers の minShares が昇順でない
  - dataVersion の形式違反（YYYY-MM-DD.連番）
  - auditedAt の形式違反（YYYY-MM-DD。quo.auditedAt も対象）
  - auditSource が "official" / "secondary" / "" 以外、formerNames が文字列の配列でない（2026-09-26 追加）
  - companyKana がひらがな（ー・ゔ・空白区切り）以外を含む（2026-11-14 追加。空・欠けは警告）

警告（終了コードは 0 のまま。2026-09-10 追加。2026-09-11 に判定を作り直した）:
  - アプリの BenefitTierCalculator.select が絶対に選ばない tiers の段。
    v1.15.03.046（2026-09-10）で select の base 選択が「amount 最大」から
    「株数区分（minShares）最大 → minHoldMonths → amount」に変わったため、
    amount が前の段より下がるだけでは段は死ななくなった（相鉄HD 9003 の5,000株や
    阪急阪神HD 9042 の6,200株以上のように、区分が上がると額が下がる優待は正しく選ばれる）。
    いま死ぬのは (minShares, minHoldMonths) が完全に重複していて amount が小さい段だけ。
    判定は select と同じ関数を当てて行う（規則を2箇所に書かないため）。
  - `validUntil` が過ぎたエントリ・段（2026-09-19 追加）。**エラーにはしない**——期限切れは
    辞書から消さずに残す設計なので、残っていること自体は正常。棚卸しの入口として出すだけ。
  - auditSource が "official" なのに sourceUrl が空（2026-09-26 追加）。「公式で確かめた」と書くなら
    どのページを読んだかを残す。

エラーがあれば終了コードを 0 以外にする。正常なら何も出さず 0 で終わる。
"""
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(ROOT, "data", "benefittracker", "benefits.json")

DATA_VERSION_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.\d+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# 社名の読み（companyKana）: ひらがな・ー・ゔ。別の呼び方は半角空白で区切る（2026-11-14）
KANA_RE = re.compile(r"^[ぁ-ゖゔー]+( [ぁ-ゖゔー]+)*$")
# validUntil は月粒度（"YYYY-MM"・その月末まで有効）。→ data/benefittracker/README.md
YEAR_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# 現行データで全件に存在する文字列項目（空文字は不可）
REQUIRED_STR_FIELDS = (
    "company", "title", "category", "ticker", "usableStores",
    "description", "balanceUnit", "quantityUnit", "exchange",
    "auditedAt", "auditScope",
)
# 現行データで全件に存在する数値項目（キー自体の欠落のみ検出。値は0でもよい）
REQUIRED_INT_FIELDS = ("balance", "unitPrice", "rating")

# 型が決まっている任意項目（あれば型だけ見る）
OPTIONAL_STR_FIELDS = ("usageNotes", "shipMonths", "tiersNote", "siteGroup", "validUntil",
                       "auditSource", "sourceUrl")
# 確認元（2026-09-26）。official=各社の公式 IR・適時開示・会社概要 / secondary=優待情報サイト・検索 / ""=不明
AUDIT_SOURCES = ("official", "secondary", "")

# next（次の制度・2026-10-02）。from 以外は任意で、無い項目は本体の値を使う
NEXT_OPTIONAL_STR = ("label", "title", "balanceUnit", "quantityUnit", "usageNotes", "tiersNote", "shipMonths")
NEXT_OPTIONAL_INT = ("balance", "unitPrice")
# legacy[]（旧制度・2026-10-02）
LEGACY_REQUIRED_STR = ("until", "title", "balanceUnit", "quantityUnit")
LEGACY_REQUIRED_INT = ("balance", "unitPrice")
LEGACY_OPTIONAL_STR = ("usageNotes", "label")

TIER_INT_FIELDS = ("minShares", "minHoldMonths", "amount")
QUO_TIER_INT_FIELDS = ("minShares", "minHoldMonths", "amountYen")
QUO_STR_FIELDS = ("rightsMonths", "note", "auditedAt", "auditScope")


class Errors:
    def __init__(self):
        self.items = []

    def add(self, line, label, message):
        self.items.append((line, label, message))

    def __bool__(self):
        return bool(self.items)


def line_of(text, char_offset):
    return text.count("\n", 0, char_offset) + 1


def scan_top_level_objects(text, array_open_idx):
    """array_open_idx は配列の '[' の直後の位置。直下の {...} の (start, end) を順番に返す。"""
    objects = []
    i = array_open_idx
    n = len(text)
    depth = 0
    in_string = False
    escape = False
    obj_start = None
    while i < n:
        c = text[i]
        if in_string:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
        else:
            if c == '"':
                in_string = True
            elif c == "{":
                if depth == 0:
                    obj_start = i
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0 and obj_start is not None:
                    objects.append((obj_start, i + 1))
                    obj_start = None
            elif c == "]" and depth == 0:
                break
        i += 1
    return objects


def find_array_open(text, key):
    m = re.search(r'"%s"\s*:\s*\[' % re.escape(key), text)
    return m.end() if m else None


def item_label(item, index):
    ticker = item.get("ticker") if isinstance(item, dict) else None
    company = item.get("company") if isinstance(item, dict) else None
    parts = []
    if ticker:
        parts.append("ticker=%s" % ticker)
    if company:
        parts.append("company=%s" % company)
    return " ".join(parts) if parts else "(index %d)" % index


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def is_str(v):
    return isinstance(v, str)


def validate_tiers(tiers, line, label, errors, int_fields, where):
    """minShares の昇順は「同じ minHoldMonths（継続保有条件）どうし」でのみ成り立つ。
    実データは 100株(条件なし)→500株(条件なし)→…→100株(12ヶ月継続)→500株(12ヶ月継続)…
    のように継続保有ボーナスの段が挟まり、その段の minShares は基本段より小さく戻ってよい
    （ビックカメラ・コジマ等で実在するパターン）。minHoldMonths が同じ段どうしの中でだけ判定する。"""
    if not isinstance(tiers, list):
        errors.add(line, label, "%s が配列ではありません" % where)
        return
    prev_by_hold = {}
    for i, tier in enumerate(tiers):
        if not isinstance(tier, dict):
            errors.add(line, label, "%s[%d] がオブジェクトではありません" % (where, i))
            continue
        for f in int_fields:
            if f in tier and not is_int(tier[f]):
                errors.add(line, label, "%s[%d].%s が数値ではありません（値: %r）" % (where, i, f, tier[f]))
        if "timesPerYear" in tier and tier["timesPerYear"] is not None and not is_int(tier["timesPerYear"]):
            errors.add(line, label, "%s[%d].timesPerYear が数値ではありません（値: %r）" % (where, i, tier["timesPerYear"]))
        vu = tier.get("validUntil")
        if "validUntil" in tier and not is_str(vu):
            errors.add(line, label, "%s[%d].validUntil が文字列ではありません（値: %r）" % (where, i, vu))
        elif is_str(vu) and vu and not YEAR_MONTH_RE.match(vu):
            errors.add(line, label, "%s[%d].validUntil の形式が不正です（YYYY-MM ではない: %r）" % (where, i, vu))
        # extras: この段で届く「ほかの品目」（2026-11-21。例 9946 のコーヒー）。title は文字列・amount は正の整数
        if "extras" in tier:
            ex = tier["extras"]
            if not isinstance(ex, list):
                errors.add(line, label, "%s[%d].extras が配列ではありません" % (where, i))
            else:
                for j, e in enumerate(ex):
                    if not isinstance(e, dict) or not is_str(e.get("title")) or not e.get("title")                             or not is_int(e.get("amount")) or e.get("amount") <= 0:
                        errors.add(line, label, "%s[%d].extras[%d] は {title:文字列, amount:正の整数} が必要です（値: %r）" % (where, i, j, e))
                    elif "timesPerYear" in e and e["timesPerYear"] is not None and not is_int(e["timesPerYear"]):
                        errors.add(line, label, "%s[%d].extras[%d].timesPerYear が数値ではありません" % (where, i, j))
        min_shares = tier.get("minShares")
        hold = tier.get("minHoldMonths")
        # additive（上乗せ）の段は自動採用されず「＋◯円」と表示するだけなので、段の並び（昇順）の検査から外す（2026-10-02）
        if is_int(min_shares) and is_int(hold) and not tier.get("additive"):
            prev = prev_by_hold.get(hold)
            if prev is not None and min_shares <= prev:
                errors.add(
                    line, label,
                    "%s の minShares が昇順ではありません（%d件目: minHoldMonths=%d の中で %d は直前の %d 以下）"
                    % (where, i + 1, hold, min_shares, prev),
                )
            prev_by_hold[hold] = min_shares


def validate_item(item, line, index, errors, is_site_only):
    label = item_label(item, index)
    if not isinstance(item, dict):
        errors.add(line, "(index %d)" % index, "銘柄がオブジェクトではありません")
        return

    for f in REQUIRED_STR_FIELDS:
        if f not in item:
            errors.add(line, label, "必須項目 '%s' が欠落" % f)
        elif not is_str(item[f]):
            errors.add(line, label, "'%s' が文字列ではありません（値: %r）" % (f, item[f]))
        elif item[f].strip() == "":
            errors.add(line, label, "'%s' が空文字です" % f)

    for f in REQUIRED_INT_FIELDS:
        if f not in item:
            errors.add(line, label, "必須項目 '%s' が欠落" % f)
        elif not is_int(item[f]):
            errors.add(line, label, "'%s' が数値ではありません（値: %r）" % (f, item[f]))

    for f in OPTIONAL_STR_FIELDS:
        if f in item and not is_str(item[f]):
            errors.add(line, label, "'%s' が文字列ではありません（値: %r）" % (f, item[f]))

    auditedAt = item.get("auditedAt")
    if is_str(auditedAt) and auditedAt and not DATE_RE.match(auditedAt):
        errors.add(line, label, "auditedAt の形式が不正です（YYYY-MM-DD ではない: %r）" % auditedAt)

    audit_source = item.get("auditSource")
    if is_str(audit_source) and audit_source not in AUDIT_SOURCES:
        errors.add(line, label, "auditSource は official / secondary / 空文字のどれか（値: %r）" % audit_source)

    if "formerNames" in item:
        fn = item["formerNames"]
        if not isinstance(fn, list):
            errors.add(line, label, "formerNames が配列ではありません（値: %r）" % (fn,))
        else:
            for name in fn:
                if not is_str(name) or name.strip() == "":
                    errors.add(line, label, "formerNames の要素は空でない文字列にする（値: %r）" % (name,))

    # 社名の読み（2026-11-14）。アプリの検索が社名の読みにも当てる。ひらがなだけ・別の呼び方は空白で区切る
    # 欠け・空は collect_missing_kana の WARN（巡回で付け忘れても止めない）
    kana = item.get("companyKana")
    if kana is not None and (not is_str(kana) or (kana.strip() and not KANA_RE.match(kana))):
        errors.add(line, label, "companyKana はひらがな・ー・空白だけにする（値: %r）" % (kana,))

    valid_until = item.get("validUntil")
    if is_str(valid_until) and valid_until and not YEAR_MONTH_RE.match(valid_until):
        errors.add(line, label, "validUntil の形式が不正です（YYYY-MM ではない: %r）" % valid_until)

    if "tiers" in item:
        validate_tiers(item["tiers"], line, label, errors, TIER_INT_FIELDS, "tiers")

    # 制度の切り替わり（2026-10-02）。本体＝新しい制度、legacy＝まだ手元に残る旧制度。→ README「`legacy` / `currentFrom`」
    current_from = item.get("currentFrom")
    if "currentFrom" in item and not (is_str(current_from) and YEAR_MONTH_RE.match(current_from)):
        errors.add(line, label, "currentFrom の形式が不正です（YYYY-MM ではない: %r）" % (current_from,))
    if "legacy" in item:
        lg = item["legacy"]
        if not isinstance(lg, list):
            errors.add(line, label, "legacy が配列ではありません（値: %r）" % (lg,))
        else:
            for i, old in enumerate(lg):
                if not isinstance(old, dict):
                    errors.add(line, label, "legacy[%d] がオブジェクトではありません" % i)
                    continue
                for f in LEGACY_REQUIRED_STR:
                    if not is_str(old.get(f)) or old.get(f).strip() == "":
                        errors.add(line, label, "legacy[%d].%s が無いか空です" % (i, f))
                for f in LEGACY_REQUIRED_INT:
                    if not is_int(old.get(f)):
                        errors.add(line, label, "legacy[%d].%s が数値ではありません（値: %r）" % (i, f, old.get(f)))
                for f in LEGACY_OPTIONAL_STR:
                    if f in old and not is_str(old[f]):
                        errors.add(line, label, "legacy[%d].%s が文字列ではありません" % (i, f))
                if is_str(old.get("until")) and not YEAR_MONTH_RE.match(old["until"]):
                    errors.add(line, label, "legacy[%d].until の形式が不正です（YYYY-MM ではない: %r）" % (i, old["until"]))

    # 次の制度（2026-10-02）。本体＝今の制度、next＝まだ始まっていない新制度。from（最初の基準月）から読み替える。
    if "next" in item:
        nx = item["next"]
        if not isinstance(nx, dict):
            errors.add(line, label, "next がオブジェクトではありません（値: %r）" % (nx,))
        else:
            if not (is_str(nx.get("from")) and YEAR_MONTH_RE.match(nx["from"])):
                errors.add(line, label, "next.from が無いか形式が不正です（YYYY-MM・最初の基準月: %r）" % (nx.get("from"),))
            for f in NEXT_OPTIONAL_STR:
                if f in nx and not is_str(nx[f]):
                    errors.add(line, label, "next.%s が文字列ではありません" % f)
            for f in NEXT_OPTIONAL_INT:
                if f in nx and not is_int(nx[f]):
                    errors.add(line, label, "next.%s が数値ではありません（値: %r）" % (f, nx[f]))
            if "tiers" in nx:
                validate_tiers(nx["tiers"], line, label, errors, TIER_INT_FIELDS, "next.tiers")

    quo = item.get("quo")
    if quo is not None:
        if not isinstance(quo, dict):
            errors.add(line, label, "quo がオブジェクトではありません")
        else:
            for f in QUO_STR_FIELDS:
                if f in quo and not is_str(quo[f]):
                    errors.add(line, label, "quo.%s が文字列ではありません（値: %r）" % (f, quo[f]))
            quo_audited = quo.get("auditedAt")
            if is_str(quo_audited) and quo_audited and not DATE_RE.match(quo_audited):
                errors.add(line, label, "quo.auditedAt の形式が不正です（YYYY-MM-DD ではない: %r）" % quo_audited)
            if "tiers" in quo:
                validate_tiers(quo["tiers"], line, label, errors, QUO_TIER_INT_FIELDS, "quo.tiers")


def validate(text):
    errors = Errors()

    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        errors.add(e.lineno, "-", "JSON構文エラー: %s（%d行目 %d列目）" % (e.msg, e.lineno, e.colno))
        return errors

    if not isinstance(data, dict):
        errors.add(1, "-", "トップレベルがオブジェクトではありません")
        return errors

    # Markdown の太字記号はサイトでもアプリでもそのまま表示される（2026-12-28）
    for line, row in enumerate(text.split("\n"), 1):
        if "**" in row:
            errors.add(line, "-", "'**' は使わない（画面にそのまま出る）")

    # トップレベルの必須項目
    if "schemaVersion" not in data or not is_int(data.get("schemaVersion")):
        errors.add(1, "-", "schemaVersion が欠落、または数値ではありません")

    data_version = data.get("dataVersion")
    if not is_str(data_version) or not data_version:
        errors.add(1, "-", "dataVersion が欠落しています")
    elif not DATA_VERSION_RE.match(data_version):
        errors.add(1, "-", "dataVersion の形式が不正です（YYYY-MM-DD.連番 ではない: %r）" % data_version)

    updated_at = data.get("updatedAt")
    if is_str(updated_at) and updated_at and not DATE_RE.match(updated_at):
        errors.add(1, "-", "updatedAt の形式が不正です（YYYY-MM-DD ではない: %r）" % updated_at)

    templates = data.get("templates")
    if not isinstance(templates, list) or len(templates) == 0:
        errors.add(1, "-", "templates が空、または配列ではありません")
        templates = templates if isinstance(templates, list) else []

    site_only = data.get("siteOnly", [])
    if not isinstance(site_only, list):
        errors.add(1, "-", "siteOnly が配列ではありません")
        site_only = []

    # 行番号を突き合わせるため、生テキスト側も同じ順序で走査する
    templates_open = find_array_open(text, "templates")
    site_only_open = find_array_open(text, "siteOnly")
    template_spans = scan_top_level_objects(text, templates_open) if templates_open is not None else []
    site_only_spans = scan_top_level_objects(text, site_only_open) if site_only_open is not None else []

    all_items = []
    for i, item in enumerate(templates):
        span = template_spans[i] if i < len(template_spans) else None
        line = line_of(text, span[0]) if span else 1
        validate_item(item, line, i, errors, is_site_only=False)
        all_items.append((item, line))

    for i, item in enumerate(site_only):
        span = site_only_spans[i] if i < len(site_only_spans) else None
        line = line_of(text, span[0]) if span else 1
        validate_item(item, line, i, errors, is_site_only=True)
        all_items.append((item, line))

    # ticker の重複（空は対象外）
    seen = {}
    for item, line in all_items:
        if not isinstance(item, dict):
            continue
        ticker = item.get("ticker")
        if not ticker:
            continue
        if ticker in seen:
            first_line, first_label = seen[ticker]
            errors.add(
                line, item_label(item, -1),
                "ticker '%s' が重複しています（%d行目の %s と重複）" % (ticker, first_line, first_label),
            )
        else:
            seen[ticker] = (line, item_label(item, -1))

    return errors


def select_base(tiers, shares, months_held):
    """BenefitTierCalculator.select の base 選択をそのまま写したもの（v1.15.03.046 以降）。

    条件を満たす非 additive の段のうち (minShares, minHoldMonths, amount) が最大のものを採る。
    additive（上乗せ型）は別枠なのでここでは扱わない。
    """
    def hold_ok(t):
        return t.get("minHoldMonths", 0) <= 0 or (
            months_held is not None and months_held >= t.get("minHoldMonths", 0)
        )

    eligible = [
        t for t in tiers
        if not t.get("additive")
        and shares >= t.get("minShares", 0)
        and hold_ok(t)
    ]
    if not eligible:
        return None
    return max(
        eligible,
        key=lambda t: (t.get("minShares", 0), t.get("minHoldMonths", 0), t.get("amount", 0)),
    )


def collect_unreachable_tiers(text):
    """アプリが絶対に選ばない tiers の段を (行, ラベル, メッセージ) で返す（警告用）。

    ある段 T のしきい値ちょうど（T.minShares 株・T.minHoldMonths か月）の株主に select を当てて、
    T 以外が採られるなら T は永久に選ばれない。株数区分が大きいほど強いので、
    実際に引っかかるのは (minShares, minHoldMonths) が重複していて amount が小さい段だけになる。
    """
    try:
        data = json.loads(text)
    except ValueError:
        return []
    warnings = []
    for key in ("templates", "siteOnly"):
        items = data.get(key)
        if not isinstance(items, list):
            continue
        open_idx = find_array_open(text, key)
        spans = scan_top_level_objects(text, open_idx) if open_idx is not None else []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            tiers = [t for t in (item.get("tiers") or []) if isinstance(t, dict)]
            if len([t for t in tiers if not t.get("additive")]) < 2:
                continue
            line = line_of(text, spans[i][0]) if i < len(spans) else 1
            for tier in tiers:
                if tier.get("additive"):
                    continue
                best = select_base(tiers, tier.get("minShares", 0), tier.get("minHoldMonths", 0))
                if best is not None and best is not tier:
                    warnings.append((
                        line, item_label(item, i),
                        "%d株〜/%dか月 の段（amount=%s）は %d株〜/%dか月 の段（amount=%s）に負けるため"
                        "アプリが選びません。株数区分か継続保有月数が重複していないか確認してください" % (
                            tier.get("minShares", 0), tier.get("minHoldMonths", 0), tier.get("amount", 0),
                            best.get("minShares", 0), best.get("minHoldMonths", 0), best.get("amount", 0),
                        ),
                    ))
    return warnings


def collect_expired(text, today=None):
    """`validUntil` が過ぎたエントリ・段を (行, ラベル, メッセージ) で返す（警告用。2026-09-19 追加）。

    **エラーにはしない。** 期限が過ぎたエントリは辞書から消さずに残す設計で（アプリは「終了」バッジを
    付けて最後に並べる）、残っていること自体は正常だから。ここで出すのは**棚卸しの入口**——
    「もう出番が無いので消してよいか、会社が再実施したので条件を書き直すか」を人が決めるための一覧。
    """
    import datetime
    if today is None:
        today = datetime.date.today()
    now_key = today.year * 12 + today.month

    def expired(vu):
        if not isinstance(vu, str):
            return False
        m = YEAR_MONTH_RE.match(vu.strip())
        if not m:
            return False
        y, mo = int(vu.strip()[:4]), int(vu.strip()[5:7])
        return (y * 12 + mo) < now_key

    try:
        data = json.loads(text)
    except ValueError:
        return []
    out = []
    for key in ("templates", "siteOnly"):
        items = data.get(key)
        if not isinstance(items, list):
            continue
        open_idx = find_array_open(text, key)
        spans = scan_top_level_objects(text, open_idx) if open_idx is not None else []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            line = line_of(text, spans[i][0]) if i < len(spans) else 1
            label = item_label(item, i)
            nx = item.get("next")
            if isinstance(nx, dict) and isinstance(nx.get("from"), str) and YEAR_MONTH_RE.match(nx["from"]):
                y, mo = int(nx["from"][:4]), int(nx["from"][5:7])
                if y * 12 + mo <= now_key:
                    out.append((line, label, "next.from=%s を迎えました。本体へ昇格し（next の値で本体を書き換え）、"
                                "まだ手元に残る旧制度の券があれば legacy へ移してください（旧アプリは next を読まない）"
                                % nx["from"]))
            for j, old in enumerate(item.get("legacy") or []):
                if isinstance(old, dict) and expired(old.get("until")):
                    out.append((line, label, "legacy[%d].until=%s が過ぎています（旧制度は表示されない。消してよい）"
                                % (j, old.get("until"))))
            if expired(item.get("validUntil")):
                out.append((line, label, "validUntil=%s が過ぎています（終了済み）。"
                                         "消してよいか、会社が再実施したので条件を書き直すかを判断してください"
                            % item.get("validUntil")))
            for where in ("tiers", "quo.tiers"):
                tiers = (item.get("quo") or {}).get("tiers") if where == "quo.tiers" else item.get("tiers")
                for j, tier in enumerate(tiers or []):
                    if isinstance(tier, dict) and expired(tier.get("validUntil")):
                        out.append((line, label, "%s[%d].validUntil=%s が過ぎています（この段は終了済み）"
                                    % (where, j, tier.get("validUntil"))))
    return out


def collect_store_separator(text):
    """usableStores のブランドを「・」で区切っているもの（2026-10-02）。WARN だけ。

    アプリの券面スキャン（CardTextParser.BRAND_SPLIT = [、,／/]）はこの欄をブランドに分けて券面と照合する。
    「・」区切りだと全体が1語になり、配布中の旧アプリも含めて銘柄を当てられなくなる（7550 すき家で実際に起きた）。
    「・」が2つ以上あるのに「、,／/」が1つも無いものを出す（ザ・メンチ等、名前の中の「・」1つは対象外）。
    """
    out = []
    try:
        data = json.loads(text)
    except ValueError:
        return out
    items = data.get("templates")
    if not isinstance(items, list):
        return out
    open_idx = find_array_open(text, "templates")
    spans = scan_top_level_objects(text, open_idx) if open_idx is not None else []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        us = item.get("usableStores") or ""
        if isinstance(us, str) and us.count("・") >= 2 and not re.search(r"[、,／/]", us):
            line = line_of(text, spans[i][0]) if i < len(spans) else 1
            out.append((line, item_label(item, i),
                        "usableStores のブランドが「・」区切り。券面スキャンが拾えないので「、」で区切る（README）"))
    return out


def collect_official_without_url(text):
    """auditSource が official なのに sourceUrl が空のもの（2026-09-26）。WARN だけで止めない。"""
    out = []
    try:
        data = json.loads(text)
    except ValueError:
        return out
    for key in ("templates", "siteOnly"):
        items = data.get(key)
        if not isinstance(items, list):
            continue
        open_idx = find_array_open(text, key)
        spans = scan_top_level_objects(text, open_idx) if open_idx is not None else []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            if item.get("auditSource") == "official" and not item.get("sourceUrl"):
                line = line_of(text, spans[i][0]) if i < len(spans) else 1
                out.append((line, item_label(item, i), "auditSource が official なのに sourceUrl が空"))
    return out


def collect_missing_kana(text):
    """companyKana（社名の読み）が無い・空のもの（2026-11-14）。WARN だけで止めない。
    無いとアプリの検索がひらがなの社名に当たらない（かなの同一視でカタカナ社名は当たる）。"""
    out = []
    try:
        data = json.loads(text)
    except ValueError:
        return out
    for key in ("templates", "siteOnly"):
        items = data.get(key)
        if not isinstance(items, list):
            continue
        open_idx = find_array_open(text, key)
        spans = scan_top_level_objects(text, open_idx) if open_idx is not None else []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            kana = item.get("companyKana")
            if not isinstance(kana, str) or not kana.strip():
                line = line_of(text, spans[i][0]) if i < len(spans) else 1
                out.append((line, item_label(item, i), "companyKana（社名の読み・ひらがな）が無い"))
    return out


def main():
    if not os.path.exists(DATA_PATH):
        print("ERROR: %s が見つかりません" % DATA_PATH, file=sys.stderr)
        return 1

    with open(DATA_PATH, encoding="utf-8") as f:
        text = f.read()

    errors = validate(text)

    for line, label, message in collect_unreachable_tiers(text):
        print("WARN [%d行目] %s: %s" % (line, label, message))

    for line, label, message in collect_expired(text):
        print("WARN [%d行目] %s: %s" % (line, label, message))

    for line, label, message in collect_store_separator(text):
        print("WARN [%d行目] %s: %s" % (line, label, message))
    for line, label, message in collect_official_without_url(text):
        print("WARN [%d行目] %s: %s" % (line, label, message))
    for line, label, message in collect_missing_kana(text):
        print("WARN [%d行目] %s: %s" % (line, label, message))

    if not errors:
        print("OK: %s は正常です" % os.path.relpath(DATA_PATH, ROOT))
        return 0

    for line, label, message in errors.items:
        print("[%d行目] %s: %s" % (line, label, message))
    print("--- %d件のエラー ---" % len(errors.items), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
