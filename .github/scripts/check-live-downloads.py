#!/usr/bin/env python3
"""Checks that what bwalletx.com SERVES right now is what this repo holds (security, 20 Dec 2026).

check-downloads.py checks the repo against itself on every push. This checks the live site against the repo on a
schedule, so a file swapped on the server side (a deploy made outside git, a hijacked Vercel login, a bad CDN copy)
is noticed within hours:
  - the live download/latest.json equals the committed one (the Android updater and the extension banner trust it);
  - every file it names, and the Mac DMG the download redirects point at, is served with status 200 and has the same
    SHA-256 as the committed file (a redirect loop or a 404 is a problem too: users can't download it);
  - the live Android APK is signed by the bWalletX release certificate (APK_CERT_SHA256 below);
  - every page (*.html at the root) is served byte-for-byte as committed, except pages vercel.json redirects away.
Run from a checkout that has the named files (the workflow sparse-checks them out). Exit 1 with a plain list of
problems; exit 0 when everything matches.
"""
import concurrent.futures
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

SITE = 'https://bwalletx.com'
PREFIX = SITE + '/download/'
# The certificate every bWalletX Android release is signed with (direct APK and Play upload; checked 20 Dec 2026 on
# 5.1.72 and 5.2.75: CN=Yours Wallet Mobile (unofficial), O=The Bitcoin Corporation Ltd, C=GB).
APK_CERT_SHA256 = '3fb1069dfc51a21f3cd408e4597e01dc17851cfeddaa3d74614399d53664dcb6'
UA = {'User-Agent': 'bwalletx-site-live-check/1 (+https://github.com/b0ase/bwalletx-site)'}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def fetch(url, dest=None):
    """(status, final url, sha256, body or None). Follows up to 10 redirects; a loop shows up as an error."""
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            h = hashlib.sha256()
            chunks = []
            out = open(dest, 'wb') if dest else None
            try:
                for block in iter(lambda: r.read(1 << 20), b''):
                    h.update(block)
                    if out:
                        out.write(block)
                    else:
                        chunks.append(block)
            finally:
                if out:
                    out.close()
            return r.status, r.geturl(), h.hexdigest(), (None if dest else b''.join(chunks))
    except urllib.error.HTTPError as e:
        return e.code, url, None, None
    except Exception as e:  # a redirect loop, a timeout, TLS
        return f'error: {e}', url, None, None


def files_to_check(doc, vercel):
    """(label, file name) for the files latest.json names, plus the current Mac DMG."""
    seen = set()
    urls = [('android-direct', doc.get('apk'))] + [(n, c.get('url')) for n, c in (doc.get('channels') or {}).items()]
    for label, url in urls:
        if url and url.startswith(PREFIX) and url not in seen:
            seen.add(url)
            yield label, url[len(PREFIX):]
    for r in vercel.get('redirects', []):
        dst = r.get('destination', '')
        if re.fullmatch(r'/download/bwalletx-desktop-[0-9.]+-mac\.dmg', dst):
            yield 'mac-dmg', dst[len('/download/'):]
            break


def apk_cert(path):
    tools = sorted(glob.glob(os.path.join(os.environ.get('ANDROID_HOME', '/usr/local/lib/android/sdk'), 'build-tools', '*', 'apksigner')))
    if not tools:
        return None, 'apksigner not found (ANDROID_HOME build-tools)'
    p = subprocess.run([tools[-1], 'verify', '--print-certs', path], capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        return None, 'signature does not verify: ' + (p.stderr or p.stdout).strip()[:300]
    certs = set(re.findall(r'certificate SHA-256 digest: ([0-9a-f]{64})', p.stdout))
    return certs, None


def redirected_sources(vercel):
    out = set()
    for r in vercel.get('redirects', []):
        src = r.get('source', '')
        if re.fullmatch(r'/[A-Za-z0-9._-]+', src):
            out.add(src[1:])
    return out


def main():
    problems = []
    doc = json.load(open('download/latest.json'))
    vercel = json.load(open('vercel.json'))

    status, _, _, body = fetch(PREFIX + 'latest.json')
    if status != 200:
        problems.append(f'latest.json: live status {status}')
    else:
        try:
            if json.loads(body) != doc:
                problems.append('latest.json: the live copy differs from the committed one')
        except ValueError:
            problems.append('latest.json: the live copy is not JSON')

    tmp = tempfile.mkdtemp()
    checked = 0
    for label, name in files_to_check(doc, vercel):
        local = os.path.join('download', name)
        if not os.path.isfile(local):
            problems.append(f'{label}: {local} is not in this checkout')
            continue
        dest = os.path.join(tmp, name)
        status, final, live_sha, _ = fetch(PREFIX + name, dest)
        if status != 200:
            problems.append(f'{label}: {PREFIX + name} answers {status} (users cannot download it)')
            continue
        if final != PREFIX + name:
            problems.append(f'{label}: {PREFIX + name} ends up at {final}')
        want = sha256_file(local)
        if live_sha != want:
            problems.append(f'{label}: live {name} SHA-256 is {live_sha}, the repo has {want}')
        if name.endswith('.apk'):
            certs, err = apk_cert(dest)
            if err:
                problems.append(f'{label}: {name}: {err}')
            elif certs != {APK_CERT_SHA256}:
                problems.append(f'{label}: {name} is signed by {sorted(certs)}, not the bWalletX release certificate {APK_CERT_SHA256}')
        checked += 1

    skip = redirected_sources(vercel)
    pages = sorted(p for p in os.listdir('.') if p.endswith('.html'))

    def check_page(p):
        path = p[:-5]
        if path in skip:
            return None
        url = SITE + '/' + ('' if path == 'index' else path)
        status, _, live_sha, _ = fetch(url)
        if status != 200:
            return f'page {p}: {url} answers {status}'
        if live_sha != sha256_file(p):
            return f'page {p}: the live page differs from the committed one'
        return None

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        problems += [m for m in pool.map(check_page, pages) if m]

    if problems:
        print('The live bwalletx.com does not match the repo:')
        for m in problems:
            print(' -', m)
        return 1
    print(f'ok: latest.json, {checked} downloads (APK certificate included) and {len(pages) - len(skip & {p[:-5] for p in pages})} pages match the repo')
    return 0


if __name__ == '__main__':
    sys.exit(main())
