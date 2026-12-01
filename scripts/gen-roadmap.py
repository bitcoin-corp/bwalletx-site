#!/usr/bin/env python3
"""Build roadmap.html from data/roadmap.json plus b0-x.com's site list.

One data source for the family (owner, 1 Dec 2026): b0-x.com's list of b*X sites lives in
bitcoin-corp/b0x-site `sites.json` and is served at https://b0-x.com/sites.json. This script reads it for
each app's name, one-line promise and audited stage, so b0-x and the roadmap can't disagree:
  - the name and promise shown here are b0-x's, never typed twice;
  - an app's roadmap status may be more careful than b0-x's stage, never more hopeful
    (b0-x `soon` = Placeholder at most, `coming` = Coming at most, `live` = anything);
  - roadmap.html also re-reads b0-x.com/sites.json in the browser and applies the same cap, so a b0-x change
    shows here even before this script is run again.
data/roadmap.json holds only what b0-x doesn't: groups, app statuses and the roadmap items, each with a
stable id and a status (live / building / planned), for the later bJobsX export (Live = testing jobs,
Planned = build jobs). Features only: no security work, bug fixes or reports go in the roadmap.

Run:  python3 scripts/gen-roadmap.py            (fetches b0-x.com/sites.json)
      python3 scripts/gen-roadmap.py --b0x FILE (a local copy of sites.json, e.g. from the b0x-site repo)
      python3 scripts/gen-roadmap.py --check    (exit 1 if roadmap.html is out of date or a status is too hopeful)
Then:  python3 scripts/seo-head.py && python3 scripts/gen-llms.py
"""
import argparse, datetime, html, json, os, re, sys, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data', 'roadmap.json')
OUT = os.path.join(ROOT, 'roadmap.html')
B0X_URL = 'https://b0-x.com/sites.json'

APP_STATUS = {  # rank, label, legend
    'live': (3, 'Live', 'you can use it today'),
    'early': (2, 'Early', 'the site is up and the app is being built'),
    'coming': (1, 'Coming', 'being built, not open yet'),
    'placeholder': (0, 'Placeholder', 'a holding page for now'),
}
B0X_CAP = {'live': 3, 'coming': 1, 'soon': 0, 'sale': 0, 'down': 0}
ITEM_STATUS = [('live', 'Live now'), ('building', 'Building now'), ('planned', 'Planned')]
ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$')
MONTHS = 'January February March April May June July August September October November December'.split()


def esc(s):
    return html.escape(s, quote=True)


def load_b0x(path):
    if path:
        with open(path, encoding='utf-8') as f:
            raw = json.load(f)
    else:
        req = urllib.request.Request(B0X_URL, headers={'user-agent': 'bwalletx.com roadmap build'})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = json.load(r)
    return {s['domain']: s for s in raw['sites']}


def validate(data, b0x):
    errors, warnings = [], []
    seen = set()
    groups = {g['id'] for g in data['groups']}
    placed = set()
    for app in data['apps']:
        aid = app['id']
        if aid in seen: errors.append('duplicate app id %s' % aid)
        seen.add(aid)
        if app['group'] not in groups: errors.append('%s: unknown group %s' % (aid, app['group']))
        if app['status'] not in APP_STATUS: errors.append('%s: unknown status %s' % (aid, app['status']))
        d = app.get('domain')
        if d:
            placed.add(d)
            s = b0x.get(d)
            if s:
                if 'name' in app or 'line' in app:
                    errors.append('%s: name/line come from b0-x for %s; remove them here' % (aid, d))
                cap = B0X_CAP.get(s['stage'], 0)
                if APP_STATUS[app['status']][0] > cap:
                    errors.append('%s: status %s is more hopeful than b0-x (%s)' % (aid, app['status'], s['stage']))
            elif not app.get('name'):
                errors.append('%s: %s is not on b0-x, so it needs its own name and line' % (aid, d))
        for it in app.get('items', []):
            iid = it['id']
            if not ID_RE.match(iid) or not iid.startswith(aid + '.'):
                errors.append('bad item id %s (must start with %s.)' % (iid, aid))
            if iid in seen: errors.append('duplicate item id %s' % iid)
            seen.add(iid)
            if it['status'] not in dict(ITEM_STATUS): errors.append('%s: unknown item status %s' % (iid, it['status']))
            if it['status'] == 'live' and app['status'] in ('coming', 'placeholder'):
                errors.append('%s: a Live item under a %s app' % (iid, app['status']))
    for d in sorted(set(b0x) - placed - set(data.get('not_on_roadmap', {}))):
        warnings.append('b0-x lists %s but the roadmap does not' % d)
    return errors, warnings


def app_view(app, b0x):
    s = b0x.get(app.get('domain') or '', {})
    return {
        'name': s.get('name') or app.get('name') or app['id'],
        'line': s.get('line') or app.get('line') or '',
        'stage': s.get('stage'),
    }


def name_html(name):
    # bWalletX family names: the trailing X in gold, as elsewhere on the site.
    if len(name) > 2 and name[0] == 'b' and name.endswith('X'):
        return '%s<span class="gold">X</span>' % esc(name[:-1])
    return esc(name)


def item_html(it):
    text = esc(it['text'])
    if it.get('href'):
        text = '<a href="%s">%s</a>' % (esc(it['href']), text)
    return '<li data-id="%s">%s</li>' % (esc(it['id']), text)


def card(app, b0x):
    v = app_view(app, b0x)
    st = app['status']
    _, label, _ = APP_STATUS[st]
    head = '<h3>%s <span class="tag st-%s" data-st>%s</span></h3>' % (name_html(v['name']), st, label)
    line = '<p class="pl">%s</p>' % esc(v['line']) if v['line'] else ''
    link = ''
    if app.get('domain'):
        link = '<p class="go"><a href="https://%s" target="_blank" rel="noopener">%s &rarr;</a></p>' % (esc(app['domain']), esc(app['domain']))
    elif app.get('href'):
        link = '<p class="go"><a href="%s">%s &rarr;</a></p>' % (esc(app['href']), esc(app.get('href_label') or 'More'))
    lists = []
    for key, title in ITEM_STATUS:
        items = [it for it in app.get('items', []) if it['status'] == key]
        if items:
            lists.append('<h4 class="k-%s">%s</h4><ul>%s</ul>' % (key, title, ''.join(item_html(it) for it in items)))
    body = ''.join(lists) or ('' if app.get('note') else '<p class="tbc">Details to come.</p>')
    note = '<p class="note">%s</p>' % esc(app['note']) if app.get('note') else ''
    attrs = ' data-domain="%s"' % esc(app['domain']) if app.get('domain') else ''
    return '<section class="rcard" id="%s" data-status="%s"%s>%s%s%s%s%s</section>' % (
        esc(app['id']), st, attrs, head, line, note, body, link)


def updated_text(d):
    y, m, day = (int(x) for x in d.split('-'))
    return '%d %s %d' % (day, MONTHS[m - 1], y)


def render(data, b0x):
    groups = []
    for g in data['groups']:
        apps = [a for a in data['apps'] if a['group'] == g['id']]
        if not apps: continue
        groups.append('<h2 id="%s">%s</h2><p class="small">%s</p><div class="rgrid">%s</div>' % (
            esc(g['id']), esc(g['title']), esc(g['line']), ''.join(card(a, b0x) for a in apps)))
    jump = ''.join('<a href="#%s">%s</a>' % (esc(g['id']), esc(g['short'])) for g in data['groups']) + '<a href="/releases">Releases</a>'
    legend = ''.join('<li><span class="tag st-%s">%s</span> %s</li>' % (k, v[1], v[2]) for k, v in APP_STATUS.items())
    caps = json.dumps({k: v for k, v in B0X_CAP.items()})
    ranks = json.dumps({k: v[0] for k, v in APP_STATUS.items()})
    labels = json.dumps({k: v[1] for k, v in APP_STATUS.items()})
    updated = updated_text(data['updated'])
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'roadmap.tmpl.html'), encoding='utf-8') as f:
        tmpl = f.read()
    return (tmpl.replace('{{UPDATED_ISO}}', esc(data['updated']))
            .replace('{{UPDATED}}', esc(updated))
            .replace('{{JUMP}}', jump)
            .replace('{{LEGEND}}', legend)
            .replace('{{GROUPS}}', '\n      '.join(groups))
            .replace('{{CAPS}}', caps).replace('{{RANKS}}', ranks).replace('{{LABELS}}', labels))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--b0x', help='local copy of b0-x sites.json instead of fetching %s' % B0X_URL)
    ap.add_argument('--check', action='store_true', help='fail if roadmap.html would change')
    a = ap.parse_args()
    with open(DATA, encoding='utf-8') as f:
        data = json.load(f)
    b0x = load_b0x(a.b0x)
    errors, warnings = validate(data, b0x)
    for w in warnings: print('warning:', w)
    if errors:
        for e in errors: print('error:', e)
        sys.exit(1)
    out = render(data, b0x)
    old = open(OUT, encoding='utf-8').read() if os.path.exists(OUT) else ''
    # seo-head.py leaves roadmap.html alone (it has a canonical, description and og:image, and no JSON-LD).
    if a.check:
        if out != old:
            print('roadmap.html is out of date: run python3 scripts/gen-roadmap.py'); sys.exit(1)
        print('roadmap.html is up to date'); return
    if out != old:
        with open(OUT, 'w', encoding='utf-8') as f:
            f.write(out)
    n_items = sum(len(x.get('items', [])) for x in data['apps'])
    print('roadmap.html: %d apps, %d items, updated %s' % (len(data['apps']), n_items, data['updated']))


if __name__ == '__main__':
    main()
