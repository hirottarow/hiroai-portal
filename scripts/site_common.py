# -*- coding: utf-8 -*-
"""全ページ共通のヘッダー・フッター（正本はこのファイル1つ）。

build_site.py（トップ・アプリ紹介・既存ページへの差し込み）と
build_benefits_pages.py（銘柄ページ）の両方がここを使う。
prefix はページから見たサイト直下への相対パス（直下のページは ""、benefits/ の中は "../"）。
"""

import re

from site_icons import icon

BASE_URL = "https://hiroaiplayground.com/"
SITE_NAME = "ひろのAI遊び場"
CONTACT = "hiro.ai.playground@gmail.com"
ZENN_URL = "https://zenn.dev/hiroxasobiba"

# (表示名, アイコンの名前＝site_icons.PATHS の鍵, リンク, 印を付けるキー)
NAV = [
    ("アプリ", "smartphone", "./#apps", "apps"),
    ("株主優待", "redeem", "benefits.html", "benefits"),
    ("ツール", "home_repair_service", "tools.html", "tools"),
    ("記事", "article", "./#articles", "articles"),
]

FOOTER = [
    ("ホーム", "./"),
    ("アプリ", "./#apps"),
    ("株主優待データベース", "benefits.html"),
    ("便利ツール", "tools.html"),
    ("AIキー取得ガイド", "ai-keys.html"),
    ("Zenn", ZENN_URL),
    ("利用規約", "terms.html"),
    ("プライバシーポリシー", "privacy.html"),
    ("ライセンス", "licenses.html"),
    ("お問い合わせ", "mailto:" + CONTACT),
]

HEADER_BEGIN = "<!-- site:header -->"
HEADER_END = "<!-- /site:header -->"
FOOTER_BEGIN = "<!-- site:footer -->"
FOOTER_END = "<!-- /site:footer -->"
CSS_MARK = "<!-- site:css -->"

# 閲覧数を数える Cloudflare Web Analytics の1行（正本はここ）。token は公開ページに載る値で、鍵ではない。
# 配信ソフトで開きっぱなしにする tool-japan-map-display.html と、Search Console の確認用ファイルには入れない
ANALYTICS = (
    "<!-- Cloudflare Web Analytics -->"
    "<script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' "
    "data-cf-beacon='{\"token\": \"1aefec831eae4ef6b5810483034fb781\"}'></script>"
    "<!-- End Cloudflare Web Analytics -->"
)
ANALYTICS_RE = re.compile(r"<!-- Cloudflare Web Analytics -->.*?<!-- End Cloudflare Web Analytics -->", re.S)


def with_analytics(page):
    """</body> の直前に計測の1行を置く。すでにあれば今の1行に置き換える（何度掛けても同じ）。"""
    if ANALYTICS_RE.search(page):
        return ANALYTICS_RE.sub(lambda m: ANALYTICS, page, count=1)
    return page.replace("</body>", ANALYTICS + "\n</body>", 1)


def css_link(prefix=""):
    return f'{CSS_MARK}<link rel="stylesheet" href="{prefix}assets/site.css">'


def join(prefix, href):
    """トップは「./」（index.html を付けない）。下の階層からは「../」だけにする。"""
    return prefix + href[2:] if prefix and href.startswith("./") else prefix + href


def header_html(prefix="", current=None):
    links = []
    for label, ico, href, key in NAV:
        cur = ' aria-current="page"' if key == current else ""
        links.append(f'<a href="{join(prefix, href)}"{cur}>{icon(ico, "sh-ico")}{label}</a>')
    return (
        f'{HEADER_BEGIN}\n'
        f'<div class="sh" role="banner"><div class="sh-in">'
        f'<a class="sh-brand" href="{join(prefix, './')}"><img src="{prefix}logo.jpg" alt="" width="32" height="32">'
        f'<span>{SITE_NAME}</span></a>'
        f'<div class="sh-nav" role="navigation" aria-label="サイト内">{"".join(links)}</div>'
        f'</div></div>\n{HEADER_END}'
    )


def footer_html(prefix=""):
    def link(label, href):
        if href.startswith("https://"):  # 外のサイト（Play のボタンと同じく新しいタブ）
            return f'<a href="{href}" target="_blank" rel="noopener">{label}</a>'
        return f'<a href="{href if href.startswith("mailto:") else join(prefix, href)}">{label}</a>'

    links = "".join(link(label, href) for label, href in FOOTER)
    return (
        f'{FOOTER_BEGIN}\n'
        f'<div class="sf" role="contentinfo"><div class="sf-links">{links}</div>'
        f'<div class="sf-copy">&copy; 2026 Hiro\'s AI Playground. All Rights Reserved.</div></div>\n'
        f'{FOOTER_END}'
    )
