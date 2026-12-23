# -*- coding: utf-8 -*-
"""네이버 블로그(sky65_) 새 글 → 홈페이지 '청량리 소식지' 정리 글 자동 생성.

GitHub Actions(.github/workflows/blog-news.yml)가 몇 시간마다 실행한다.
  1) 블로그 RSS 에서 아직 홈페이지에 없는 정보성 글을 찾는다 (매물 광고 글은 제외).
  2) 글 본문을 읽어 Claude 에게 '원문에 있는 사실만, 원문 문장은 베끼지 않고' 다시 정리하게 한다.
  3) 숫자 · 호수 · 전화번호 · 베낀 문장을 검사해서 통과한 글만 news/<글번호>.html 로 만든다.
  4) news/index.html (소식지 목록), news/sitemap.xml, blog.js (첫 화면 소식지 4개) 를 갱신한다.

로컬 시험:  python blog_news.py --site <사이트 폴더> --fake <정리결과.json>  (API 를 부르지 않는다)
"""
import argparse, concurrent.futures, html, io, json, os, re, sys, time, urllib.request
from email.utils import parsedate_to_datetime

BLOG_ID = "sky65_"
RSS = "https://rss.blog.naver.com/%s.xml" % BLOG_ID
POST = "https://m.blog.naver.com/PostView.naver?blogId=%s&logNo=%%s" % BLOG_ID
SITE_URL = "https://castleking.co.kr/"
MODEL = "claude-opus-5-6"
UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"

# 홈페이지 글로 만들 블로그 분류 (매물 광고 · 방문예약 · 사무소 소개는 넣지 않는다)
ALLOW = {"청량리 아파트 정보", "단지별 시세", "평면도 분석", "부동산 뉴스", "세금 정보", "시세 정보"}
MIN_DATE = os.environ.get("NEWS_MIN_DATE", "2026-01-01")      # 이보다 오래된 글은 자동으로 만들지 않는다
MAX_NEW = int(os.environ.get("NEWS_MAX_NEW", "3"))            # 한 번 실행에 새로 만드는 글 수 (비용 상한)

TEL, TEL2 = "010-2660-8120", "010-2617-8120"
KAKAO = "https://open.kakao.com/o/s6TVeKWi"
OFFICE = "청량리 캐슬킹부동산 공인중개사사무소"
COMPLEX = {
    "l65": ("lotte-castle-sky-l65", "청량리역 롯데캐슬 SKY-L65"),
    "suzain": ("hanyang-sujain-graciel", "청량리역 한양수자인 그라시엘"),
    "thefirst": ("hillstate-cheongnyangni-thefirst", "힐스테이트 청량리 더퍼스트"),
    "harrington": ("harrington-place", "청량리역 해링턴플레이스"),
    "biz": ("sangga-office", "청량리역 상가 · 사무실"),
}
E = lambda v: html.escape(str(v), quote=True)


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://m.blog.naver.com/%s" % BLOG_ID})
            return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        except Exception as e:
            err = e
            time.sleep(3 * (i + 1))
    raise err


def clean(v):
    v = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", v, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(v)))).strip()


def read_rss():
    xml = get(RSS)
    out = []
    for it in re.findall(r"<item>(.*?)</item>", xml, re.S):
        g = lambda t: clean((re.search(r"<%s>(.*?)</%s>" % (t, t), it, re.S) or [None, ""])[1])
        link = g("link").split("?")[0]
        m = re.search(r"/(\d{9,})$", link)
        if not m:
            continue
        d = parsedate_to_datetime(g("pubDate"))
        desc = g("description")
        out.append({"no": m.group(1), "t": g("title"), "u": link, "c": g("category"),
                    "date": d.strftime("%Y-%m-%d"), "d": d.strftime("%Y.%m.%d"),
                    "s": desc[:90] + ("…" if len(desc) > 90 else "")})
    return out


def read_post(no):
    """모바일 글 보기에서 본문 문단만 뽑는다 (사진 · 지도 · 링크 카드는 버린다)."""
    s = get(POST % no)
    lines = []
    for p in re.findall(r'<p[^>]*class="se-text-paragraph[^"]*"[^>]*>(.*?)</p>', s, re.S):
        t = html.unescape(re.sub(r"<[^>]+>", "", p)).replace("\u200b", "").strip()
        if t:
            lines.append(t)
    return "\n".join(lines)


# ---------------------------------------------------------------- Claude 정리
SYSTEM = """당신은 청량리 캐슬킹부동산 홈페이지의 편집자입니다. 대표가 직접 쓴 네이버 블로그 글(원문)을 홈페이지 '청량리 소식지'에 올릴 정리 글로 다시 씁니다. 검색과 AI 답변에서 정확한 출처로 쓰일 수 있도록, 사실을 빠짐없이 그러나 간결하게 정리하는 것이 목적입니다.

반드시 지킬 것:
1. 원문에 있는 사실만 씁니다. 원문에 없는 숫자, 날짜, 가격, 시설, 학교, 교통, 개발 계획, 전망은 더하지 않습니다. 일반 상식으로 보충하거나 추측하지 않습니다.
2. 숫자(가격, 면적, 평형, 세대수, 층수, 날짜, 비율)는 원문 표기 그대로 옮깁니다. 계산하거나 반올림하거나 단위를 바꾸지 않습니다.
3. 원문 문장을 그대로 베끼지 않습니다. 같은 사실을 표, 짧은 목록, 새 문장으로 다시 정리합니다.
4. 이모지, 해시태그, 인사말, '이웃추가'·'댓글'·'클릭'·링크 안내, 홍보 문구(급매 추천, 꼭 잡으세요 등)는 뺍니다.
5. 호수(예: 1203호), 집주인·세입자 이름, 전화번호, 카카오톡 주소는 쓰지 않습니다. 사무소 연락처는 페이지 아래에 따로 붙습니다.
6. 가격·시세·세금·제도는 글 작성일 기준 정보입니다. '현재', '지금' 대신 '작성일 기준' 또는 '2026년 12월 기준'처럼 시점을 밝히고, 투자 권유나 단정적인 전망 표현은 쓰지 않습니다.
7. 정리할 사실이 거의 없는 글(짧은 공지, 행사 안내, 사진 위주 글)이면 skip 을 true 로 하고 skip_reason 에 이유를 적습니다. 이 경우 나머지 칸은 빈 값으로 둡니다.
8. complexes 에는 글이 주로 다루는 단지만 고릅니다: l65(청량리역 롯데캐슬 SKY-L65), suzain(한양수자인 그라시엘), thefirst(힐스테이트 청량리 더퍼스트), harrington(해링턴플레이스), biz(상가·사무실). 해당 없으면 빈 목록입니다.
9. 표가 어울리는 내용(타입별 비교, 동별 구성, 시세 비교)은 table 에 넣고, 표가 필요 없는 섹션은 columns 와 rows 를 빈 목록으로 둡니다.
10. faq 에는 원문만으로 답할 수 있는 질문을 0~4개 만듭니다. 사람들이 검색창이나 AI 에게 물을 법한 말투로 씁니다.
11. 이 글은 대표 자신의 홈페이지에 실립니다. '원문은 ~라고 설명합니다', '중개사의 설명입니다'처럼 남의 글을 소개하는 말투를 쓰지 말고 사실을 바로 씁니다. 출력에 '원문'이라는 낱말을 쓰지 않습니다. 표에서 값이 없는 칸은 '-' 로 둡니다.
12. 오피스텔(SKY-L65 오피스텔, 힐스테이트 청량리 더퍼스트 등)의 면적은 전용 ㎡ 와 타입명으로만 쓰고 '평'은 쓰지 않습니다. 아파트는 평형을 함께 써도 됩니다.
13. 본문 안에서 서로 맞지 않는 값이 있으면 그 값은 빼고, 맞지 않는다는 말도 쓰지 않습니다."""

TABLE = {"type": "object", "additionalProperties": False, "required": ["columns", "rows"],
         "properties": {"columns": {"type": "array", "items": {"type": "string"}},
                        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}}}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["skip", "skip_reason", "title", "description", "summary", "sections", "faq", "complexes"],
    "properties": {
        "skip": {"type": "boolean"},
        "skip_reason": {"type": "string"},
        "title": {"type": "string", "description": "홈페이지 글 제목. 단지명과 핵심 주제를 넣고 60자 이내."},
        "description": {"type": "string", "description": "검색 결과에 보일 설명. 120자 이내."},
        "summary": {"type": "array", "items": {"type": "string"}, "description": "핵심 요약 3~5줄"},
        "sections": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["heading", "paragraphs", "bullets", "table"],
            "properties": {"heading": {"type": "string"},
                           "paragraphs": {"type": "array", "items": {"type": "string"}},
                           "bullets": {"type": "array", "items": {"type": "string"}},
                           "table": TABLE}}},
        "faq": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["q", "a"],
            "properties": {"q": {"type": "string"}, "a": {"type": "string"}}}},
        "complexes": {"type": "array", "items": {"type": "string", "enum": list(COMPLEX)}},
    },
}


def ask_claude(post, body, log, feedback=None):
    import anthropic
    client = anthropic.Anthropic()
    user = "원문 제목: %s\n분류: %s\n원문 작성일: %s\n\n[원문 본문]\n%s" % (post["t"], post["c"], post["d"], body)
    msgs = [{"role": "user", "content": user}]
    if feedback:
        msgs[0]["content"] += "\n\n[이전 정리에서 고칠 점]\n" + "\n".join(feedback)
    r = client.beta.messages.create(
        model=MODEL, max_tokens=16000, system=SYSTEM, messages=msgs,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
    )
    if r.stop_reason != "end_turn":
        raise RuntimeError("정리 결과를 받지 못했습니다: %s" % r.stop_reason)
    text = next(b.text for b in reversed(r.content) if b.type == "text")
    u = r.usage
    log.append("    토큰: 입력 %s · 출력 %s" % (u.input_tokens, u.output_tokens))
    return json.loads(text)


# ---------------------------------------------------------------- 검사
def all_text(d):
    out = [d["title"], d["description"]] + d["summary"]
    for s in d["sections"]:
        out += [s["heading"]] + s["paragraphs"] + s["bullets"] + s["table"]["columns"]
        for row in s["table"]["rows"]:
            out += row
    for f in d["faq"]:
        out += [f["q"], f["a"]]
    return out


def check(d, src, post):
    """원문에 없는 숫자, 호수, 전화번호, 원문을 길게 베낀 문장이 있으면 문제 목록을 돌려준다."""
    probs = []
    y, m, day = post["date"].split("-")
    # 글 작성일은 어떤 모양으로 써도 된다 (2026.12.17 / 2026년 12월 17일)
    base = (src + " " + post["t"]).replace(",", "") + " %s.%s.%s %s.%s %s %s %d %d" % (y, m, day, y, m, m, day, int(m), int(day))
    no_py = "오피스텔" in post["t"]
    flat = re.sub(r"\s+", "", src)
    for t in all_text(d):
        if re.search(r"\d{3,4}\s*호(?!선|점|기)", t):
            probs.append("호수로 보이는 표기: %s" % t[:60])
        if re.search(r"01[016789]-?\d{3,4}-?\d{4}|open\.kakao|pf\.kakao", t):
            probs.append("연락처가 들어 있음: %s" % t[:60])
        if "원문" in t:
            probs.append("'원문'이라는 말을 씀 (사실을 바로 쓸 것): %s" % t[:60])
        if no_py and re.search(r"\d\s*평", t):
            probs.append("오피스텔 면적을 평으로 씀 (㎡ 로만 쓸 것): %s" % t[:60])
        for n in re.findall(r"\d[\d,]*(?:\.\d+)?", t):
            n2 = n.replace(",", "")
            if len(n2) == 1 or re.search(r"(?<![\d.])%s(?![\d])" % re.escape(n2), base):
                continue
            probs.append("원문에 없는 숫자 %s: %s" % (n, t[:60]))
    long_ = [d["description"]] + d["summary"] + [f["a"] for f in d["faq"]]
    for s in d["sections"]:
        long_ += s["paragraphs"] + s["bullets"]
    for t in long_:
        if len(re.findall(r"→|·|,|/", t)) >= 5:      # 역 이름 · 시설 이름을 늘어놓은 줄은 원문과 같을 수밖에 없다
            continue
        z = re.sub(r"\s+", "", t)
        for i in range(0, max(0, len(z) - 40) + 1, 5):
            if len(z) >= 40 and z[i:i + 40] in flat:
                probs.append("원문 문장을 그대로 옮김: %s" % t[:60])
                break
    if not d["skip"] and (not d["title"] or not d["sections"]):
        probs.append("제목이나 본문이 비어 있음")
    return sorted(set(probs))


# ---------------------------------------------------------------- 페이지
CSS = """.news-meta{color:#6b6b6b;font-size:14px;margin:10px 0 18px}
.news-sum{background:#f6f3ee;border-radius:12px;padding:16px 20px;margin:0 0 24px}
.news-sum ul{margin:0;padding-left:18px}.news-sum li{margin:4px 0}
.news-body table{border-collapse:collapse;width:100%;margin:12px 0 18px;font-size:14px}
.news-body th,.news-body td{border:1px solid #ddd6cc;padding:8px 10px;text-align:left;vertical-align:top}
.news-body th{background:#f6f3ee}.news-tbl{overflow-x:auto}
.news-faq dt{font-weight:700;margin-top:14px}.news-faq dd{margin:4px 0 0}
.news-src{font-size:14px;color:#6b6b6b;border-top:1px solid #eee;padding-top:14px;margin-top:28px}
.news-more{margin:32px 0 24px;text-align:center}
.news-list{list-style:none;padding:0}.news-list li{border-bottom:1px solid #eee;padding:14px 0}
.news-list a{font-weight:700}.news-list small{display:block;color:#6b6b6b;margin-top:4px}"""


def shell(path, title, desc, body, depth, extra_head=""):
    up = "../" * depth
    url = SITE_URL + path
    return """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<script>if(window.top!==window.self){document.documentElement.style.display="none";try{window.top.location.replace(window.self.location.href)}catch(e){}}</script>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s | 캐슬킹부동산</title>
<meta name="description" content="%(desc)s">
<link rel="canonical" href="%(url)s">
<meta property="og:type" content="article">
<meta property="og:site_name" content="캐슬킹부동산">
<meta property="og:title" content="%(title)s">
<meta property="og:description" content="%(desc)s">
<meta property="og:url" content="%(url)s">
<meta property="og:image" content="%(site)simages/og.jpg">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@400;500;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="%(up)sseo.css">
<style>%(css)s</style>
<script src="%(up)sanalytics.js" defer></script>
%(extra)s</head>
<body>
<header class="top"><div class="w">
  <a class="brand" href="%(up)sindex.html">청량리 캐슬킹부동산 <small>공인중개사사무소</small></a>
  <nav><a href="%(up)sindex.html#listings">전체 매물</a><a href="%(up)snews/">청량리 소식지</a><a href="%(up)sindex.html#location">오시는 길</a></nav>
  <a class="btn" href="tel:%(tel)s">%(tel)s</a>
</div></header>
<main class="w">
%(body)s
</main>
<footer class="bottom"><div class="w">
  <p><b>단지별 매물</b> %(links)s</p>
  <p>%(office)s | 대표 윤보희 | 등록번호 11230-2023-00038<br>서울특별시 동대문구 답십리로 27, 롯데캐슬 SKY-L65 C동 1층 117호 | <a href="tel:%(tel)s">%(tel)s</a> / <a href="tel:%(tel2)s">%(tel2)s</a></p>
</div></footer>
</body>
</html>
""" % dict(title=E(title), desc=E(desc), url=E(url), site=SITE_URL, up=up, css=CSS, extra=extra_head, body=body,
           tel=TEL, tel2=TEL2, office=OFFICE,
           links=" · ".join('<a href="%s%s.html">%s</a>' % (up, v[0], E(v[1])) for v in COMPLEX.values()))


def render(post, d):
    path = "news/%s.html" % post["no"]
    b = ['<p class="crumb"><a href="../index.html">홈</a> &rsaquo; <a href="./">청량리 소식지</a></p>',
         "<h1>%s</h1>" % E(d["title"]),
         '<p class="news-meta">작성일 %s · %s · 가격과 제도는 작성일 기준입니다.</p>' % (E(post["d"]), E(post["c"]))]
    if d["summary"]:
        b.append('<div class="news-sum"><b>핵심 요약</b><ul>%s</ul></div>' % "".join("<li>%s</li>" % E(x) for x in d["summary"]))
    b.append('<div class="news-body">')
    for s in d["sections"]:
        b.append("<h2>%s</h2>" % E(s["heading"]))
        b += ["<p>%s</p>" % E(p) for p in s["paragraphs"]]
        if s["bullets"]:
            b.append('<ul class="info">%s</ul>' % "".join("<li>%s</li>" % E(x) for x in s["bullets"]))
        t = s["table"]
        if t["columns"] and t["rows"]:
            b.append('<div class="news-tbl"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (
                "".join("<th>%s</th>" % E(c) for c in t["columns"]),
                "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % E(c) for c in r) for r in t["rows"])))
    b.append("</div>")
    if d["faq"]:
        b.append('<h2>자주 묻는 질문</h2><dl class="news-faq">%s</dl>' % "".join(
            "<dt>%s</dt><dd>%s</dd>" % (E(f["q"]), E(f["a"])) for f in d["faq"]))
    b.append('<p class="news-more"><a class="btn naver" href="%s" target="_blank" rel="noopener">블로그에서 자세한 정보 보기 ↗</a></p>' % E(post["u"]))
    cx = [c for c in d["complexes"] if c in COMPLEX]
    if cx:
        b.append('<p class="deal-jumps">%s</p>' % "".join(
            '<a href="../%s.html">%s 매물 보기</a>' % (COMPLEX[c][0], E(COMPLEX[c][1])) for c in cx))
    b.append('<div class="cta"><a class="btn" href="tel:%s">전화 상담 %s</a><a class="btn kakao" href="%s" target="_blank" rel="noopener">카카오톡 상담</a></div>' % (TEL, TEL, KAKAO))
    b.append('<p class="news-src">이 글은 %s 대표가 네이버 블로그에 쓴 글을 홈페이지용으로 정리한 것입니다.</p>' % E(OFFICE))
    ld = [{"@context": "https://schema.org", "@type": "Article", "headline": d["title"], "description": d["description"],
           "datePublished": post["date"], "dateModified": post["date"], "inLanguage": "ko",
           "mainEntityOfPage": SITE_URL + path, "isBasedOn": post["u"],
           "author": {"@type": "Organization", "name": OFFICE, "url": SITE_URL},
           "publisher": {"@type": "Organization", "name": OFFICE, "url": SITE_URL}}]
    if d["faq"]:
        ld.append({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in d["faq"]]})
    head = "".join('<script type="application/ld+json">%s</script>\n' % json.dumps(x, ensure_ascii=False).replace("</", "<\\/") for x in ld)
    return path, shell(path, d["title"], d["description"], "\n".join(b), 1, head)


def render_index(entries):
    ok = sorted([e for e in entries if e.get("status") == "ok"], key=lambda e: e["date"], reverse=True)
    items = "".join('<li><a href="%s.html">%s</a><small>블로그 원문 %s · %s</small><p>%s</p></li>' % (
        e["no"], E(e["title"]), E(e["d"]), E(e["c"]), E(e["description"])) for e in ok)
    body = ('<p class="crumb"><a href="../index.html">홈</a> &rsaquo; 청량리 소식지</p>'
            '<h1>청량리 소식지 <span>단지 정보 · 평면 · 시세 · 교통</span></h1>'
            '<p class="lead">청량리 캐슬킹부동산 대표가 블로그에 쓴 청량리 신축 단지 이야기를 홈페이지용으로 정리했습니다.</p>'
            '<ul class="news-list">%s</ul>' % items)
    return shell("news/", "청량리 소식지 · 단지 정보 · 평면 · 시세", "청량리역 롯데캐슬 SKY-L65, 한양수자인 그라시엘, 힐스테이트 청량리 더퍼스트, 해링턴플레이스 단지 정보와 평면, 시세, 교통 소식을 정리했습니다.", body, 1)


def render_sitemap(entries):
    ok = [e for e in entries if e.get("status") == "ok"]
    urls = ['<url><loc>%snews/</loc></url>' % SITE_URL] + [
        '<url><loc>%snews/%s.html</loc><lastmod>%s</lastmod></url>' % (SITE_URL, e["no"], e["date"]) for e in ok]
    return '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n%s\n</urlset>\n' % "\n".join(urls)


def write(site, rel, text):
    full = os.path.join(site, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    io.open(full, "w", encoding="utf-8", newline="\n").write(text)


def work(p, fake=None):
    """글 하나를 정리한다 → (index.json 항목, (경로, HTML), 기록)"""
    log = ["- %s %s" % (p["d"], p["t"])]
    fail = lambda status, reason: dict(no=p["no"], status=status, reason=reason, t=p["t"], date=p["date"])
    try:
        body = read_post(p["no"])
    except Exception as e:
        return None, None, log + ["  본문을 읽지 못해 다음에 다시 시도합니다: %s" % e]
    if len(body) < 300:
        return fail("skipped", "본문 %d자" % len(body)), None, log + ["  본문이 너무 짧아 건너뜁니다 (%d자)" % len(body)]
    probs = []
    for attempt in range(1 if fake else 2):
        try:
            d = json.load(io.open(fake, encoding="utf-8")) if fake else ask_claude(p, body, log, probs)
        except Exception as e:
            return None, None, log + ["  정리하지 못해 다음에 다시 시도합니다: %s: %s" % (type(e).__name__, str(e)[:200])]
        if d["skip"]:
            return fail("skipped", d["skip_reason"]), None, log + ["  정리하지 않음: %s" % d["skip_reason"]]
        probs = check(d, body, p)
        if not probs:
            path, doc = render(p, d)
            entry = dict(no=p["no"], status="ok", title=d["title"], description=d["description"], c=p["c"],
                         d=p["d"], date=p["date"], u=p["u"], complexes=d["complexes"])
            return entry, (path, doc), log + ["  만들었습니다: %s" % path]
        log += ["  검사에서 걸린 곳 %d개" % len(probs)] + ["    · " + x for x in probs[:8]]
    return fail("rejected", probs[:5]), None, log + ["  검사를 통과하지 못해 올리지 않습니다. (index.json 에서 이 글을 지우면 다시 시도)"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default=".")
    ap.add_argument("--fake", help="API 대신 쓸 정리 결과 JSON (시험용)")
    ap.add_argument("--only", help="이 글 번호만 처리 (시험용)")
    a = ap.parse_args()
    site = a.site
    idx_path = os.path.join(site, "news", "index.json")
    entries = json.load(io.open(idx_path, encoding="utf-8")) if os.path.exists(idx_path) else []
    done = {e["no"] for e in entries}

    posts = read_rss()
    print("블로그 글 %d개 확인" % len(posts))
    todo = [p for p in posts if p["no"] not in done and p["c"] in ALLOW and p["date"] >= MIN_DATE]
    if a.only:
        todo = [p for p in posts if p["no"] == a.only]
    if not a.fake and not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY 가 없어 새 글 정리는 건너뜁니다. (소식지 목록만 갱신)")
        todo = []
    made = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        for entry, page, log in ex.map(lambda p: work(p, a.fake), todo[:MAX_NEW]):
            print("\n" + "\n".join(log))
            if entry:
                entries.append(entry)
            if page:
                write(site, page[0], page[1])
                made.append((entry["title"], SITE_URL + page[0], entry["u"]))

    entries.sort(key=lambda e: e["date"], reverse=True)
    write(site, "news/index.json", json.dumps(entries, ensure_ascii=False, indent=1) + "\n")
    write(site, "news/index.html", render_index(entries))
    write(site, "news/sitemap.xml", render_sitemap(entries))
    pages = {e["no"]: "news/%s.html" % e["no"] for e in entries if e.get("status") == "ok"}
    latest = [dict(t=p["t"], u=p["u"], c=p["c"], d=p["d"], s=p["s"], **({"h": pages[p["no"]]} if p["no"] in pages else {})) for p in posts[:4]]
    write(site, "blog.js", "window.BLOG = " + json.dumps(latest, ensure_ascii=False, indent=1) + ";\n")
    print("\n새 글 %d개 · 소식지 전체 %d개" % (len(made), len(pages)))

    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with io.open(out, "a", encoding="utf-8") as f:
            f.write("made=%d\n" % len(made))
    mail = os.environ.get("NEWS_MAIL")
    if mail and made:
        with io.open(mail, "w", encoding="utf-8") as f:
            f.write("홈페이지 청량리 소식지에 새 글이 올라갔습니다. 내용을 한 번 확인해 주세요.\n\n")
            for t, url, src in made:
                f.write("- %s\n  홈페이지: %s\n  블로그 원문: %s\n\n" % (t, url, src))
            f.write("고칠 곳이 있으면 Claude 에게 '소식지 글 고쳐 줘' 라고 말씀해 주세요.\n")


if __name__ == "__main__":
    main()
