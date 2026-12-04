#!/usr/bin/env python3
"""Build data/news.json and news.html: short, dated news items, newest first (owner, 4 Dec 2026).

One item per published thing:
  - every published blog post, on its own date (the first date in its byline, as in seo-head.py);
  - every @bWalletX post on X that links somewhere other than the blog (releases, bChatX pages...);
  - every wallet release on /releases newer than RELEASES_AFTER (older ones are covered by blog posts):
    "bWalletX <version>: <the first one or two bullets, shortened>", linked to /releases#v<version>.
    A release bullet that trips the word filter is dropped; a release with no bullets left is dropped.
    New releases are picked up on every run, so the release flow just re-runs this script.
Summary: the X post's text when it was posted on X, else the post's meta description; 1-2 sentences.
"On X" link: https://x.com/bWalletX/status/<id> when the X id is numeric (id "manual" = no link).
Duplicates are merged by URL.

Compliance (CTO, 4 Dec 2026): items whose title or summary invite buying, selling, trading, swapping,
investing, launching coins, prices, returns or earning are left out, and so is anything not live yet
("coming soon"). Rooms are never described as tokens. Left-out items are printed, never published.

X data, two sources:
  - data/x-timeline.json (default for --x-timeline): what @bWalletX actually published, fetched read-only
    from X by bwalletx-x and copied here. Every non-retweet post from X_TIMELINE_FROM on becomes an item,
    or adds its "On X" link to the blog post / release / item its expanded URL points at. Link-only posts
    with no matching item are skipped; repeats (same page, or near-identical text) merge into the earliest.
  - the bwalletx-x poster's state.json (read only, never committed), for posts before X_TIMELINE_FROM:
      python3 scripts/gen-news.py --state ../bwalletx-x/state.json
    Without --state (or if the file is missing), those older X links and X-only items are kept from
    data/news.json.
Refresh the timeline: cp ../bwalletx-x/data/x-timeline.json data/ (or --x-timeline <file>).
Then: python3 scripts/seo-head.py && python3 scripts/gen-llms.py
"""
import argparse, ast, datetime, difflib, glob, html, json, os, re, sys
from urllib.parse import urlsplit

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

# Releases: news items start after this version (5.2.41-5.2.48 shipped what the 088-105 blog posts cover).
RELEASES_AFTER = (5, 2, 48)
# A release bullet about a build that hasn't shipped yet (the iPhone build "follows") is not live news.
REL_NOT_LIVE = r'\bfollows\b|\bApp Store build\b|\biPhone build of this version\b'

# X timeline (data/x-timeline.json): posts from this date on; earlier X links come from state.json/news.json.
X_TIMELINE = os.path.join(ROOT, 'data', 'x-timeline.json')
X_TIMELINE_FROM = '2026-11-01'
OUR_HOST = r'(^|\.)(bwalletx\.com|b[a-z0-9]+x\.com)$'
# Timeline posts reworded (keyed by the item's link): words the filter would catch in a harmless sense,
# or a post whose text doesn't stand on its own. Title, summary.
X_WORDING = {
    '/subscriptions': ('Subscriptions in bWalletX are set in dollars and paid from a pot',
                       'The pot balance is the most anyone can take. Pause or cancel any time.'),
    'https://bspacesx.com/': ('Come check out bSpacesX.com', ''),
    'https://x.com/bWalletX/status/2119443995822846219': (
        '"WELCOME TO TERRORNODE" did 9M live transactions on the BSV Blockchain',
        'During the stress test on 31 October.'),
}
LEAVE_OUT.update({
    '/strategies/spec': 'listing spec for the strategies market on the Exchange (trading strategies)',
    '/mint': 'invites minting coins (launching coins)',
    'https://bgamesx.com/add': 'invites tokenising a game (launching a coin)',
})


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
    return blocked(item['title'] + '. ' + item['summary'])


def blocked(hay):
    for word, rx in BLOCK:
        m = re.search(rx, hay, re.I)
        if m: return 'invites %s ("%s")' % (word, m.group(0))
    m = re.search(NOT_LIVE, hay, re.I)
    if m: return 'not live ("%s")' % m.group(0)
    m = re.search(ROOM_AS_TOKEN, hay, re.I)
    if m: return 'describes a room as a token ("%s")' % m.group(0)
    return None


def vtuple(v):
    return tuple(int(x) for x in v.split('.'))


def first_sentence(t):
    return re.split(r'(?<=[.!?])\s+(?=[A-Z0-9$@"“‘])', t.strip())[0]


def releases():
    """One item per release newer than RELEASES_AFTER, built from its bullets; drops are returned too."""
    s = open(os.path.join(ROOT, 'releases.html'), encoding='utf-8').read()
    out, left = [], []
    for m in re.finditer(r'<article class="rel" id="v([\d.]+)">(.*?)</article>', s, re.S):
        v, body = m.groups()
        if vtuple(v) <= RELEASES_AFTER: continue
        d = re.search(r'<small>\s*(\d{4}-\d{2}-\d{2})\s*</small>', body)
        if not d: continue
        kept = []
        for li in re.finditer(r'<li([^>]*)>(.*?)</li>', body, re.S):
            og = re.search(r'data-og="([^"]*)"', li.group(1))
            og = html.unescape(og.group(1)).strip() if og else ''
            t = text(li.group(2))
            why = blocked(og + '. ' + t)
            if not why:
                r = re.search(REL_NOT_LIVE, t)
                why = r and 'not live ("%s")' % r.group(0)
            if why:
                left.append(dict(title='bWalletX %s bullet: %s' % (v, t), url='/releases#v' + v, why=why))
                continue
            kept.append((og, t))
        if not kept:
            left.append(dict(title='bWalletX %s (whole release)' % v, url='/releases#v' + v, why='every bullet left out'))
            continue
        short = [og or first_sentence(t).rstrip('.').split(': ')[0] for og, t in kept[:2]]
        summary = ' '.join(first_sentence(t) for _, t in kept[:2])
        out.append(dict(date=d.group(1), title='bWalletX %s: %s' % (v, ' · '.join(short)), summary=summary,
                        url='/releases#v' + v, x=None, source='release'))
    return out, left


def link_key(url):
    """Where an expanded URL points, in the form items use: /path[#frag] on bwalletx.com, the full
    https URL (no query) on our other domains, None elsewhere. ?v= cache-busters are dropped."""
    u = urlsplit(url)
    host = (u.hostname or '').lower()
    if not re.search(OUR_HOST, host): return None
    path = u.path if u.path not in ('', '/') else '/'
    if path != '/': path = path.rstrip('/')
    frag = '#' + u.fragment if u.fragment else ''
    if host in ('bwalletx.com', 'www.bwalletx.com'): return path + frag
    return 'https://%s%s%s' % (host[4:] if host.startswith('www.') else host, path, frag)


def words_only(t):
    return re.sub(r'\s+', ' ', re.sub(r'https?://\S+', '', t)).strip()


def timeline(path):
    """Non-retweet @bWalletX posts from X_TIMELINE_FROM on, oldest first, with their link key."""
    tl = json.load(open(path, encoding='utf-8'))
    out = []
    for p in sorted(tl.get('posts', []), key=lambda p: p['at']):
        if p.get('retweet') or p['at'][:10] < X_TIMELINE_FROM: continue
        keys = [k for k in (link_key(u) for u in p.get('urls') or []) if k]
        out.append(dict(id=str(p['id']), date=p['at'][:10], text=p.get('text') or '', key=keys[0] if keys else None))
    return out


def add_timeline(items, posts, left):
    """Each timeline post joins the item its link points at (adding its On X link) or becomes an item."""
    by_key = {}
    for i in items.values():
        k = link_key(i['url']) if i['url'].startswith('http') else i['url']
        by_key.setdefault(k, i)
    mine = []  # items made from timeline posts, for near-duplicate text checks
    for p in posts:
        xlink = X_STATUS % p['id']
        words = words_only(p['text'])
        target = by_key.get(p['key']) if p['key'] else None
        if target is None and words:
            for i in mine:
                if difflib.SequenceMatcher(None, words.lower(), i['_words'].lower()).ratio() >= 0.85:
                    target = i; break
        if target is not None:
            if not target.get('x'): target['x'] = xlink
            elif target.get('source') == 'x-timeline':
                left.append(dict(title=words or p['key'], url=xlink, why='repeat of %s (%s), merged into the earliest' % (target['url'], target['date'])))
            continue
        if not words:
            left.append(dict(title='(link only) ' + ', '.join(p['key'] and [p['key']] or []), url=xlink, why='only a link, and no item it matches'))
            continue
        url = p['key'] or xlink
        if url in X_WORDING:
            title, summary = X_WORDING[url]
        else:
            first = first_sentence(words)
            title, summary = first.rstrip('.'), words[len(first):].strip()
            if len(first) > 90 and ': ' in first:  # long first sentence: title up to the colon, the rest leads the summary
                title, rest = first.split(': ', 1)
                summary = (rest[:1].upper() + rest[1:] + ' ' + summary).strip()
        i = dict(date=p['date'], title=title, summary=summary, url=url, x=xlink, source='x-timeline', _words=words)
        # The filter sees the post's own words too, unless X_WORDING rewrote them.
        why = check(i if url in X_WORDING else dict(i, summary=summary + ' ' + words))
        if why:
            left.append(dict(title=words, url=url, why=why))
            continue
        items[url] = i; mine.append(i)
        if p['key']: by_key[p['key']] = i
    for i in mine: i.pop('_words', None)


def build(state_path, timeline_path=None):
    posts, left = blog_posts()
    old = {}
    if os.path.exists(DATA):
        old = {i['url']: i for i in json.load(open(DATA, encoding='utf-8'))['items']}
    xs = x_posts(state_path) if state_path and os.path.exists(state_path) else None
    tl = timeline(timeline_path) if timeline_path and os.path.exists(timeline_path) else None
    if xs is not None and tl is not None:  # the timeline is the record from X_TIMELINE_FROM on
        xs = {u: x for u, x in xs.items() if (x.get('at') or '')[:10] < X_TIMELINE_FROM}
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
    rel, rel_left = releases()
    left += rel_left
    for r in rel:
        items.setdefault(r['url'], r)
    if tl is not None:
        add_timeline(items, tl, left)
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
    summary = '<p>%s</p>' % esc(i['summary']) if i['summary'] else ''
    return ('<li><p class="meta"><time datetime="%s">%s</time>%s</p><a class="t" href="%s"%s>%s</a>%s</li>'
            % (esc(i['date']), esc(day_label(i['date'])), on_x, esc(i['url']), a, esc(i['title']), summary))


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
    ap.add_argument('--x-timeline', default=X_TIMELINE, help='@bWalletX timeline JSON (default data/x-timeline.json)')
    a = ap.parse_args()
    items, left = build(a.state, a.x_timeline)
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
