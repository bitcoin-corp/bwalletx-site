#!/usr/bin/env python3
"""Build data/news.json and news.html: short, dated news items, newest first (owner, 4 Dec 2026).

One item per published thing:
  - every published blog post, on its own date (the first date in its byline, as in seo-head.py);
  - every @bWalletX post on X that links somewhere other than the blog (releases, bChatX pages...).
Summary: the X post's text when it was posted on X, else the post's meta description; 1-2 sentences.
"On X" link: https://x.com/bWalletX/status/<id> when the X id is numeric (id "manual" = no link).
Duplicates are merged by URL.

Compliance (CTO, 4 Dec 2026): items whose title or summary invite buying, selling, trading, swapping,
investing, launching coins, prices, returns or earning are left out, and so is anything not live yet
("coming soon"). Rooms are never described as tokens. Left-out items are printed, never published.

X data comes from the bwalletx-x poster's state.json (read only, never committed):
  python3 scripts/gen-news.py --state ../bwalletx-x/state.json
Without --state (or if the file is missing), X links and X-only items are kept from data/news.json.
Then: python3 scripts/seo-head.py && python3 scripts/gen-llms.py
"""
import argparse, ast, datetime, glob, html, json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = 'https://bwalletx.com'
DATA = os.path.join(ROOT, 'data', 'news.json')
OUT = os.path.join(ROOT, 'news.html')
X_STATUS = 'https://x.com/bWalletX/status/%s'
MONTHS = 'January February March April May June July August September October November December'.split()
MON = {m[:3]: i + 1 for i, m in enumerate(MONTHS)}

# Words that invite buying, selling, trading, swapping, investing, launching coins, prices, returns or earning.
BLOCK = [
    ('buy', r'\bbuy(s|ing)?\b'), ('sell', r'\bsell(s|ing|er|ers)?\b'), ('trade', r'\btrad(e|es|ed|ing|er|ers)\b'),
    ('swap', r'\bswap(s|ped|ping)?\b'), ('exchange', r'\bexchange'), ('launchpad', r'\blaunch ?pad'),
    ('launch your own coin', r'\blaunch your own coin'), ('launching coins', r'\blaunch\w*\b[^.]{0,30}\b(coin|token)s?\b|\b(coin|token)s?\b[^.]{0,20}\blaunch'),
    ('invest', r'\binvest'), ('returns', r'\breturns?\b'), ('profit', r'\bprofit'), ('price', r'\bpric(e|es|ed|ing)\b'),
    ('earn', r'\bearn(s|ed|ing|ings)?\b'), ('yield', r'\byield'), ('APY', r'\bapy\b'), ('pump', r'\bpump'), ('moon', r'\bmoon'),
]
NOT_LIVE = r'\bcoming\b|\bsoon\b|\bnot (yet )?live\b|\bnot live yet\b|\bplanned\b|\bstill to do\b'
ROOM_AS_TOKEN = r'\brooms?\b[^.]{0,30}\b(are|is|as)\b( also)?( an?)? tokens?\b'

# X posts that announce the same thing as another post (same day, same bullets): merged into the first.
SAME_AS = {'https://www.bchatx.com/features/token-pages': 'https://www.bchatx.com/features'}
# Plain-English wording for X posts written as bullet lists (the post's own words, joined into sentences).
WORDING = {
    'https://www.bchatx.com/features': ('New on bChatX: token pages and one name',
        'Every token has its own page at bchatx.com/t/TICKER, and the Holdings feed shows posts from the tokens in your wallet. '
        'One name works everywhere: @you to chat, $you to get paid, and you@bchatx.com is a working paymail.'),
    'https://web.bwalletx.com': ('New in bWalletX: Pots & Locks, subscriptions in dollars',
        'Pots & Locks keep savings, pension and bills each in their own pot, and subscriptions are set in dollars and paid in BSV at the day\'s rate. '
        'Portfolio vs market compares your wallet with holding BSV, BTC or dollars, and you can swap other coins into BSV from the home screen.'),
    'https://bwalletx.com/releases?v=5.1.93': ('bWalletX 5.1.93',
        'bWalletX 5.1.93 is out with Pots & Locks for savings, pension and bills, and subscriptions in dollars, paid in BSV. '
        'Portfolio vs market compares you with BSV, BTC or dollars, and you can swap other coins into BSV.'),
    'https://bwalletx.com/releases?v=5.2.40#v5.2.40': ('bWalletX 5.2.40', 'bWalletX 5.2.40 is out, with what\'s new written up in plain English.'),
}
# Left out by hand, beyond the word list (kept conservative: easier to add back than to take down).
LEAVE_OUT = {
    '/blog/018-testers': 'a paid testing offer that has closed',
    '/blog/010-agents-strategies-cli': 'describes a market for (trading) strategies',
    '/blog/056-bshares': 'company shares (securities), and in testing only',
}
LINKS = {'https://bwalletx.com/releases?v=5.2.40#v5.2.40': '/releases#v5.2.40', 'https://bwalletx.com/releases?v=5.1.93': '/releases#v5.1.93'}


def esc(s):
    return html.escape(s, quote=True)


def text(x):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', x))).strip()


def meta(s, name):
    m = re.search(r'<meta\s+(?:name|property)="%s"\s+content="([^"]*)"' % re.escape(name), s)
    return html.unescape(m.group(1)) if m else ''


def first_date(s):
    m = re.search(r'class="meta">(.*?)</p>', s, re.S)
    m = m and re.search(r'·\s*\d{3}\s*·\s*([^·]*)', text(m.group(1)))
    if not m: return None
    t = m.group(1)
    year = int(re.search(r'\d{4}', t).group(0)); t = t.replace(str(year), '')
    day = int(re.findall(r'\b\d{1,2}\b', t)[0]); mon = re.findall(r'[A-Z][a-z]{2}', t)[0]
    return datetime.date(year, MON[mon], day).isoformat()


def two_sentences(t):
    t = re.sub(r'\s+', ' ', t).strip()
    parts = re.split(r'(?<=[.!?])\s+(?=[A-Z0-9$@"“‘])', t)
    return ' '.join(parts[:2]).strip()


def from_x(t):
    """An X post's text as a summary: no links and no '026 · ' post number."""
    t = re.sub(r'https?://\S+', '', t).strip()
    t = re.sub(r'^\d{3}\s*·\s*', '', t)
    return two_sentences(t)


def skipped_blog():
    """Posts gen-llms.py keeps out of the sitemap (retired or dropped) are not news either."""
    src = open(os.path.join(ROOT, 'scripts', 'gen-llms.py'), encoding='utf-8').read()
    m = re.search(r'^SKIP = (\{.*?\})', src, re.S | re.M)
    return ast.literal_eval(m.group(1)) if m else set()


def blog_posts():
    skip = skipped_blog()
    out, left = [], []
    for p in sorted(glob.glob(os.path.join(ROOT, 'blog', '[0-9][0-9][0-9]-*.html'))):
        s = open(p, encoding='utf-8').read()
        slug = os.path.basename(p)[:-5]
        h = re.search(r'<h1[^>]*>(.*?)</h1>', s, re.S)
        title = text(h.group(1)) if h else meta(s, 'og:title')
        if os.path.basename(p) in skip or re.search(r'<meta name="robots" content="[^"]*noindex', s):
            left.append(dict(title='%s %s' % (slug[:3], title), url='/blog/' + slug, why='not published (noindex or retired in gen-llms SKIP)'))
            continue
        out.append(dict(date=first_date(s), title=title, url=BASE + '/blog/' + slug, desc=meta(s, 'description'), num=slug[:3]))
    return out, left


def x_posts(state_path):
    """{url: {at, id, text}} for posts on X, from state.json history (with text) and x.posted (ids)."""
    st = json.load(open(state_path, encoding='utf-8'))
    posts = {}
    for e in st.get('history', []):
        if e.get('channel') not in (None, 'x'): continue
        t = e.get('text') or ''
        url = e.get('url')
        if not url:
            m = re.findall(r'https?://\S+', t)
            url = m[-1] if m else None
        if not url: continue  # e.g. a 'test' post with no link
        if url not in posts:
            posts[url] = dict(at=e['at'], id=str(e.get('id') or ''), text=t)
    for url, v in st.get('x', {}).get('posted', {}).items():
        p = posts.setdefault(url, dict(at=v.get('at'), id='', text=''))
        if not re.fullmatch(r'\d+', p['id']) and re.fullmatch(r'\d+', str(v.get('id', ''))):
            p['id'] = str(v['id'])
    for p in posts.values():
        if not re.fullmatch(r'\d+', p['id']): p['id'] = ''
    return posts


def check(item):
    if item['url'] in LEAVE_OUT: return LEAVE_OUT[item['url']]
    hay = item['title'] + '. ' + item['summary']
    for word, rx in BLOCK:
        m = re.search(rx, hay, re.I)
        if m: return 'invites %s ("%s")' % (word, m.group(0))
    m = re.search(NOT_LIVE, hay, re.I)
    if m: return 'not live ("%s")' % m.group(0)
    m = re.search(ROOM_AS_TOKEN, hay, re.I)
    if m: return 'describes a room as a token ("%s")' % m.group(0)
    return None


def build(state_path):
    posts, left = blog_posts()
    old = {}
    if os.path.exists(DATA):
        old = {i['url']: i for i in json.load(open(DATA, encoding='utf-8'))['items']}
    xs = x_posts(state_path) if state_path and os.path.exists(state_path) else None
    items = {}
    for b in posts:
        path = '/blog/' + b['url'].rsplit('/', 1)[1]
        if xs is not None:
            x = xs.get(b['url'])
            summary = from_x(x['text']) if x and x['text'] else two_sentences(b['desc'])
            xlink = X_STATUS % x['id'] if x and x['id'] else None
        else:  # no state.json here: keep what the last run found on X
            o = old.get(path, {})
            summary, xlink = o.get('summary') or two_sentences(b['desc']), o.get('x')
        items[b['url']] = dict(date=b['date'], title=b['title'], summary=summary, url=path, x=xlink, source='blog')
    if xs is not None:
        for url, x in sorted(xs.items(), key=lambda kv: kv[1]['at']):
            if url in items or url.startswith(BASE + '/blog/'): continue
            if url in SAME_AS: continue
            title, summary = WORDING.get(url) or (None, from_x(x['text']))
            if not title: title = summary.split(':')[0][:80]
            items[url] = dict(date=x['at'][:10], title=title, summary=summary, url=LINKS.get(url, url),
                              x=X_STATUS % x['id'] if x['id'] else None, source='x')
    else:
        for i in old.values():
            if i.get('source') == 'x': items[i['url']] = i
    kept = []
    for i in items.values():
        why = check(i)
        if why: left.append(dict(title=i['title'], url=i['url'], why=why))
        else: kept.append(i)
    kept.sort(key=lambda i: (i['date'], i['url']), reverse=True)
    return kept, left


def month_label(d):
    y, m, _ = d.split('-')
    return '%s %s' % (MONTHS[int(m) - 1], y)


def day_label(d):
    y, m, day = (int(x) for x in d.split('-'))
    return '%d %s %d' % (day, MONTHS[m - 1][:3], y)


def item_html(i):
    ext = i['url'].startswith('http')
    a = ' target="_blank" rel="noopener"' if ext else ''
    on_x = ' · <a class="onx" href="%s" target="_blank" rel="noopener">On X</a>' % esc(i['x']) if i.get('x') else ''
    return ('<li><p class="meta"><time datetime="%s">%s</time>%s</p><a class="t" href="%s"%s>%s</a><p>%s</p></li>'
            % (esc(i['date']), esc(day_label(i['date'])), on_x, esc(i['url']), a, esc(i['title']), esc(i['summary'])))


def render(items):
    tmpl = open(os.path.join(ROOT, 'scripts', 'news.tmpl.html'), encoding='utf-8').read()
    months, body = [], []
    for i in items:
        ml = month_label(i['date'])
        if not months or months[-1][0] != ml: months.append((ml, []))
        months[-1][1].append(i)
    for ml, its in months:
        mid = ml.lower().replace(' ', '-')
        body.append('<h2 id="%s">%s</h2>\n      <ul class="news">%s</ul>' % (mid, esc(ml), ''.join(item_html(i) for i in its)))
    jump = ''.join('<a href="#%s">%s</a>' % (ml.lower().replace(' ', '-'), esc(ml)) for ml, _ in months)
    latest = items[0]['date'] if items else datetime.date.today().isoformat()
    return (tmpl.replace('{{UPDATED_ISO}}', latest).replace('{{UPDATED}}', day_label(latest))
            .replace('{{JUMP}}', jump).replace('{{MONTHS}}', '\n      '.join(body))), months


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--state', help='bwalletx-x state.json (X post history); read only')
    a = ap.parse_args()
    items, left = build(a.state)
    out, months = render(items)
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    with open(DATA, 'w', encoding='utf-8') as f:
        json.dump({'updated': items[0]['date'] if items else None, 'items': items}, f, ensure_ascii=False, indent=1)
        f.write('\n')
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write(out)
    print('news.html: %d items (%s)' % (len(items), ', '.join('%s %d' % (m, len(its)) for m, its in months)))
    print('left out: %d' % len(left))
    for l in left: print('  - %s (%s): %s' % (l['title'], l['url'], l['why']))


if __name__ == '__main__':
    main()
