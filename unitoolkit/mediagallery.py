#!/usr/bin/env python3
"""The Canvas media gallery (Kaltura): list a course's recordings and download them.

Why this exists: the school records its lectures into Kaltura, and the media is only reachable
through the Kaltura player inside Canvas. There is no public URL: the player receives a short-lived
Kaltura session token (`ks`) from the LTI launch, and every download URL is signed with it. Asking
the CDN directly answers 404 (verified 2026-12-01 on three manifest forms and a hand-built
playManifest URL), which is why the video looked undownloadable.

The way in, which is what this module does: open the entry page in the signed-in agent browser,
read the `ks` the player itself sends on its API calls, then ask the Kaltura API for the flavor
list and a signed download URL. Read-only against Canvas; the download is the student's own
course material into their own course folder.

Entry points (also exposed as the `mediagallery` tool):
    entries(course_id)            -> [{id, entry_id, title, url}]
    download(course_id, entry, out) -> {path, bytes, duration, title}
    captions(entry_id, ks)        -> [{id, language, label}]  (usually empty: no captions exist)
"""
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

CANVAS = 'https://shh.instructure.com'
GALLERY_TOOL = '/external_tools/66'      # the "Mediagalleriet" LTI tab in every course
KALTURA_API = 'https://api.kltr.nordu.net/api_v3/index.php'
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36'


class GalleryError(RuntimeError):
    pass


def _page():
    """A CDP tab against the agent browser (the same one Canvas and Ladok use)."""
    from . import browser
    from .koha import _Page          # one CDP client in the package, not two
    # Agent browser (9233): the gallery needs the Canvas session, not the library profile.
    # Always a fresh tab: never navigate away from a page another reader is using.
    return _Page(cdp=browser.base(), fresh=True)


def _ks_from(url):
    """Open a Kaltura page and read the session token the player puts on its own API calls."""
    with _page() as p:
        p.events = []          # _Page keeps the last CDP events here when set
        p.loop.run_until_complete(p.call('Network.enable'))
        p.goto(url, marker='document.readyState')
        import time
        deadline = time.time() + 25
        found = []
        while time.time() < deadline and not found:
            time.sleep(1.5)
            for e in list(p.events):
                if e.get('method') != 'Network.requestWillBeSent':
                    continue
                found += re.findall(r'[?&]ks=([A-Za-z0-9_\-]{60,})', (e.get('params') or {})
                                    .get('request', {}).get('url', ''))
            if not found:
                # The gallery app also embeds the token in its own page source. That path survives
                # the media page's player living in a cross-site iframe, whose requests never reach
                # this tab's Network stream (it cost an hour on 2026-12-01 before this was noticed).
                try:
                    html = p.eval('document.documentElement.innerHTML') or ''
                except Exception:
                    html = ''
                m = re.search(r'ks["\']?\s*[:=]\s*["\']([A-Za-z0-9_\-]{60,})', html)
                if m:
                    found.append(m.group(1))
        if not found:
            raise GalleryError('no Kaltura session token appeared on %s (is the browser signed in '
                               'to Canvas?)' % url[:80])
        return max(found, key=len)     # the widget's full token is the longest one seen


def _api(ks, **params):
    q = {'apiVersion': '3.1', 'format': '1', 'ks': ks}
    q.update({k: v for k, v in params.items() if v is not None})
    url = KALTURA_API + '?' + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=40) as r:
        body = r.read().decode('utf-8', 'replace')
    try:
        return json.loads(body)
    except ValueError:
        raise GalleryError('Kaltura answered non-JSON: %s' % body[:200])


def _api_checked(ks, what, expect, **params):
    """_api, but a Kaltura error string becomes a GalleryError instead of an AttributeError.

    Kaltura answers some failures with a bare JSON string ("ENTRY_ID_NOT_FOUND") rather than an
    object, so `for f in flavors` walked the characters and raised "'str' object has no attribute
    'get'", which says nothing about the cause. These calls are also flaky: the same entry that
    answers an error string answers correctly on the next attempt, so one retry is made.
    """
    last = None
    for attempt in range(2):
        got = _api(ks, **params)
        if isinstance(got, expect):
            return got
        last = got
    raise GalleryError('%s failed: Kaltura said %r' % (what, last))


def _ensure_canvas():
    """Canvas drops the session after a browser restart; re-enter through SAML like the other
    readers do, otherwise every gallery call lands on the shh.se front page."""
    from . import browser
    try:
        return browser.canvas_heal(wait=20)
    except Exception as exc:                    # noqa: BLE001 - reported by the caller's own error
        return {'ok': False, 'error': str(exc)[:160]}


def gallery_url(course_id):
    """The course's gallery frame, e.g. https://kaf-....net/channel/2417/865673."""
    _ensure_canvas()
    with _page() as p:
        p.goto('%s/courses/%s%s' % (CANVAS, course_id, GALLERY_TOOL), marker='document.readyState')
        import time
        deadline = time.time() + 45
        healed = False
        while time.time() < deadline:
            time.sleep(2)
            if not healed and 'shh.se' in (p.eval('location.href') or ''):
                _ensure_canvas()                # bounced mid-way: sign in again and reload
                p.goto('%s/courses/%s%s' % (CANVAS, course_id, GALLERY_TOOL), marker='document.readyState')
                healed = True
                continue
            # The Kaltura gallery is a cross-site iframe, so it is a separate CDP target and does
            # not appear in this tab's frame tree. Read the target list instead.
            try:
                infos = (p.loop.run_until_complete(p.call('Target.getTargets')) or {}).get('targetInfos', [])
            except Exception:
                continue
            for t in infos:
                if 'kaltura' in (t.get('url') or '') and '/channel/' in t.get('url', ''):
                    return t['url']
        raise GalleryError('the mediagalleriet frame did not load for course %s' % course_id)


def entries(course_id):
    """Every media item in the course gallery, newest first."""
    with _page() as p:
        p.goto(gallery_url(course_id), marker='document.readyState')
        import time
        time.sleep(6)
        raw = p.eval("""JSON.stringify([...document.querySelectorAll('a[href*="/media/"]')]
            .map(a => ({href: a.href, text: (a.innerText || '').trim()})))""") or '[]'
    seen, out = set(), []
    for item in json.loads(raw):
        m = re.search(r'/media/[^/]+/(0_[a-z0-9]+)/(\d+)', item['href'])
        if not m:
            continue
        entry_id, item_id = m.group(1), m.group(2)
        if entry_id in seen:
            continue
        seen.add(entry_id)
        title = item['text'].split('\n')[0].strip() or entry_id
        out.append({'entry_id': entry_id, 'id': item_id, 'title': title[:140], 'url': item['href']})
    return out


def _pick(flavors, quality):
    live = [f for f in flavors if f.get('status') == 2 and f.get('fileExt') == 'mp4']
    if not live:
        raise GalleryError('no ready mp4 flavor for this entry')
    live.sort(key=lambda f: (f.get('size') or 0))
    if quality == 'best':
        return live[-1]
    if quality == 'smallest':
        return live[0]
    # default "small": lowest bitrate that is still readable for notes (~360p)
    return min(live, key=lambda f: abs((f.get('height') or 0) - 360))


def download(course_id, entry, out=None, quality='small'):
    """Fetch one recording to disk and return what landed there.

    `entry` is an entry id (0_xxx) or a title fragment. Never overwrites: a second copy gets a
    numeric suffix, so a lecture already transcribed is not silently replaced.
    """
    items = entries(course_id)
    hit = None
    for it in items:
        if entry == it['entry_id'] or entry in it['title']:
            hit = it
            break
    if not hit:
        raise GalleryError('no media matching %r in course %s; %d items: %s'
                           % (entry, course_id, len(items), ', '.join(i['title'] for i in items[:6])))
    ks = _ks_from(hit['url'])
    info = _api_checked(ks, 'baseEntry.get', dict, service='baseEntry', action='get',
                        entryId=hit['entry_id'])
    flavors = _api_checked(ks, 'flavorAsset.getByEntryId', list, service='flavorAsset',
                           action='getByEntryId', entryId=hit['entry_id'])
    flavor = _pick(flavors, quality)
    src = _api(ks, service='flavorAsset', action='getUrl', id=flavor['id'])
    if not isinstance(src, str) or not src.startswith('http'):
        raise GalleryError('Kaltura gave no download URL for flavor %s' % flavor.get('id'))

    out_dir = Path(os.path.expanduser(out or '~/courses/media')).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r'[^\w\s.-]', '', hit['title']).strip().replace(' ', '_')[:80] or hit['entry_id']
    dest = out_dir / (safe + '.mp4')
    n = 2
    while dest.exists():
        dest = out_dir / ('%s_%d.mp4' % (safe, n))
        n += 1
    req = urllib.request.Request(src, headers={'User-Agent': UA})
    tmp = dest.with_suffix('.part')
    with urllib.request.urlopen(req, timeout=120) as r, tmp.open('wb') as fh:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
    tmp.replace(dest)
    return {'path': str(dest), 'bytes': dest.stat().st_size, 'title': info.get('name'),
            'duration_s': round((info.get('msDuration') or 0) / 1000), 'entry_id': hit['entry_id'],
            'quality': '%sx%s' % (flavor.get('width'), flavor.get('height'))}


def captions(entry_id, ks=None):
    """Caption tracks on an entry. Empty in practice: this school publishes none."""
    ks = ks or _ks_from(entry_id if entry_id.startswith('http') else
                        'https://kaf-canvas-328.kaltura.nordu.net/media/x/%s/0' % entry_id)
    res = _api(ks, service='caption_captionasset', action='list',
               **{'filter:objectType': 'KalturaAssetFilter', 'filter:entryIdEqual': entry_id})
    objs = res.get('objects') if isinstance(res, dict) else res
    return [{'id': c.get('id'), 'language': c.get('language'), 'label': c.get('label'),
             'status': c.get('status')} for c in (objs or [])]