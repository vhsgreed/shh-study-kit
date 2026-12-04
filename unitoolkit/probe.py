"""Account-free checks of a school's systems, and the registry rows they justify.

The problem this solves: the registry can only honestly claim a school works once someone with an
account has run the real adapters there, and we have one account, at one school. So this layer tests
what can be tested without any account at all - is the system where we expect it, is it the product
we think it is, does it answer a plain request - and writes rows that say exactly that and nothing
more. A row written here carries ``verified_by: "public probe"`` so nobody mistakes reachability for
a working adapter.

What is checked, per system, with no login:
  canvas   the login page answers 200 and mentions Canvas
  timeedit a 200 with an Origin header (without it the CDN answers 412 to everything)
  koha     the OPAC answers 200 and looks like Koha
  moodle   /login/index.php answers 200 and looks like Moodle
  swamid   the school's identity provider is listed in the SWAMID federation metadata

What is never checked here: anything behind a login. Ladok, SharePoint, OneDrive, the media gallery
and the EZproxy session all stay ``untested`` until a student at that school confirms them.

    python -m unitoolkit probe school=ki
    python -m unitoolkit probe school=ki write=true      # writes the rows into registry.json

Programmatic use, with the network swapped out in tests::

    from unitoolkit import probe
    res = probe.probe_school('ki', fetch=fake_fetch)
    probe.merge(probe.load_registry(), res)
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

UA = 'unitoolkit-probe/1 (+https://github.com/vhsgreed/shh-study-kit)'
TIMEOUT = 12
SWAMID_URL = 'https://mds.swamid.se/md/swamid-idp.xml'
CACHE_DIR = Path.home() / '.cache' / 'unitoolkit'

# Seeded catalogue: enough to probe the schools that teach nursing in Sweden. `timeedit_org` is
# separate because TimeEdit organisation codes do not always equal the school's short name.
SCHOOLS = {
    'shh': {'name': 'Sophiahemmet Högskola', 'domain': 'shh.se'},
    'ki': {'name': 'Karolinska institutet', 'domain': 'ki.se', 'timeedit_org': 'ki'},
    'esh': {'name': 'Ersta Sköndal Bräcke högskola', 'domain': 'esh.se'},
    'rkh': {'name': 'Röda Korsets Högskola', 'domain': 'rkh.se'},
    'gu': {'name': 'Göteborgs universitet', 'domain': 'gu.se', 'timeedit_org': 'gu'},
    'lu': {'name': 'Lunds universitet', 'domain': 'lu.se', 'timeedit_org': 'lu'},
    'uu': {'name': 'Uppsala universitet', 'domain': 'uu.se', 'timeedit_org': 'uu'},
    'hb': {'name': 'Högskolan i Borås', 'domain': 'hb.se'},
    'du': {'name': 'Högskolan Dalarna', 'domain': 'du.se'},
    'his': {'name': 'Högskolan i Skövde', 'domain': 'his.se'},
    'mdu': {'name': 'Mälardalens universitet', 'domain': 'mdu.se'},
    'oru': {'name': 'Örebro universitet', 'domain': 'oru.se', 'timeedit_org': 'oru'},
    'umu': {'name': 'Umeå universitet', 'domain': 'umu.se', 'timeedit_org': 'umu'},
    'liu': {'name': 'Linköpings universitet', 'domain': 'liu.se', 'timeedit_org': 'liu'},
    'su': {'name': 'Stockholms universitet', 'domain': 'su.se', 'timeedit_org': 'su'},
    'kth': {'name': 'KTH Kungliga Tekniska högskolan', 'domain': 'kth.se', 'timeedit_org': 'kth'},
    'chalmers': {'name': 'Chalmers tekniska högskola', 'domain': 'chalmers.se',
                 'timeedit_org': 'chalmers'},
    'hhs': {'name': 'Handelshögskolan i Stockholm', 'domain': 'hhs.se', 'timeedit_org': 'hhs'},
    'sbs': {'name': 'Stockholm Business School (SU)', 'domain': 'sbs.su.se',
            'timeedit_org': 'su'},
    'miun': {'name': 'Mittuniversitetet', 'domain': 'miun.se', 'timeedit_org': 'miun'},
    'mdh': {'name': 'Mälardalens universitet (mdh)', 'domain': 'mdh.se', 'timeedit_org': 'mdh'},
    'kau': {'name': 'Karlstads universitet', 'domain': 'kau.se', 'timeedit_org': 'kau'},
    'ltu': {'name': 'Luleå tekniska universitet', 'domain': 'ltu.se', 'timeedit_org': 'ltu'},
    'hv': {'name': 'Högskolan Väst', 'domain': 'hv.se', 'timeedit_org': 'hv'},
    'hhj': {'name': 'Hälsohögskolan i Jönköping', 'domain': 'ju.se', 'timeedit_org': 'ju'},
}

REQUIRES_LOGIN = ('ladok', 'sharepoint', 'onedrive', 'mediagallery', 'ezproxy', 'viva-engage')


def _default_fetch(url, headers=None, timeout=TIMEOUT):
    """GET a URL and return (status, text). Never raises: a failure is a status, not an exception."""
    req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            # 4 MB, not 200 kB: the SWAMID metadata file is 636 kB and a truncated copy silently
            # loses the schools listed after the cut, which reads as "that school is not in SWAMID".
            raw = r.read(4000000)
            return r.status, raw.decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        try:
            body = e.read(4000000).decode('utf-8', 'replace')
        except Exception:                                   # noqa: BLE001
            body = ''
        return e.code, body
    except Exception as e:                                  # noqa: BLE001  (DNS, TLS, timeout)
        return 0, '%s: %s' % (type(e).__name__, str(e)[:120])


def _candidates(system, cfg):
    """URLs worth trying for one system at one school, most likely first."""
    c, d = cfg['code'], cfg['domain']
    if system == 'canvas':
        # Hosts, not pages: the login page is served generically by Instructure for any subdomain
        # that exists, so the school is confirmed through its API instead (see _canvas_answer).
        return ['https://%s.instructure.com' % c, 'https://canvas.%s' % d,
                'https://%s/canvas' % d]
    if system == 'timeedit':
        org = cfg.get('timeedit_org') or c
        return ['https://cloud.timeedit.net/%s/web/' % org,
                'https://cloud.timeedit.net/%s/web/' % d.split('.')[0]]
    if system == 'koha':
        return ['https://opac.%s' % d, 'https://koha.%s' % d, 'https://bibliotek.%s' % d]
    if system == 'moodle':
        return ['https://moodle.%s/login/index.php' % d, 'https://%s/moodle/login/index.php' % d]
    return []


def _fingerprint(system, body):
    """Does this response look like the product, rather than a proxy error or a parking page?"""
    low = (body or '').lower()
    if system == 'canvas':
        return 'canvas' in low and ('instructure' in low or 'login' in low)
    if system == 'timeedit':
        return 'timeedit' in low
    if system == 'koha':
        return 'koha' in low
    if system == 'moodle':
        return 'moodle' in low
    return False


def _canvas_answer(code, body):
    """What a Canvas host is, judged by /api/v1/accounts.

    A school that runs Canvas answers 401 with {"status":"unauthenticated"}: the domain exists and
    wants a login. An Instructure subdomain that no school has claimed answers 404 "domain not
    found", and a half-configured one answers 500. The login page cannot tell these apart, because
    Instructure serves a generic page for any subdomain that resolves.
    """
    if code == 401 and 'unauthenticated' in (body or '').lower():
        return 'ok', 'the Canvas API answers 401 unauthenticated: this school runs Canvas'
    if code == 404 and 'domain not found' in (body or '').lower():
        return 'none', 'no school has claimed this Canvas address'
    if code == 200:
        return 'ok', 'the Canvas API answered 200'
    return 'none', 'answered %s without looking like a Canvas tenant' % (code or 'nothing')


def check_system(system, cfg, fetch=None):
    """Probe one system at one school. Returns a row dict in the registry's vocabulary."""
    fetch = fetch or _default_fetch
    urls = _candidates(system, cfg)
    if not urls:
        return {'system': system, 'status': 'untested', 'url': None,
                'detail': 'no account-free check defined'}
    seen, wrong_page, walled = [], False, False
    for url in urls:
        if system == 'canvas':
            code, body = fetch(url.rstrip('/') + '/api/v1/accounts',
                               headers={'Accept': 'application/json'})
            seen.append('%s -> %s' % (url, code or 'no answer'))
            verdict, why = _canvas_answer(code, body)
            if verdict == 'ok':
                return {'system': system, 'status': 'ok', 'url': url, 'detail': why, 'tried': seen}
            continue                      # not this school's address: try the next candidate
        headers = {'Origin': 'https://cloud.timeedit.net', 'Referer': 'https://cloud.timeedit.net/'} \
            if system == 'timeedit' else None
        code, body = fetch(url, headers=headers)
        seen.append('%s -> %s' % (url, code or 'no answer'))
        if code == 200 and _fingerprint(system, body):
            return {'system': system, 'status': 'ok', 'url': url,
                    'detail': 'answered %d and looks like %s' % (code, system),
                    'tried': seen}
        if code == 200:
            wrong_page = True          # it answered, and it is not the product
        elif code in (401, 403, 412, 429, 503):
            walled = True              # bot wall or rate limit: the system is there, unverifiable
    if wrong_page:
        return {'system': system, 'status': 'fail', 'url': urls[0], 'tried': seen,
                'detail': 'answered 200 but the page is not %s (%s)' % (system, '; '.join(seen))}
    if walled:
        return {'system': system, 'status': 'partial', 'url': urls[0], 'tried': seen,
                'detail': 'answers a bot wall (403/412) to a plain request: reachable, but only a '
                          'real browser can confirm it'}
    # Nothing answered: that says nothing bad about the school, only that we could not look.
    return {'system': system, 'status': 'untested', 'url': urls[0], 'tried': seen,
            'detail': 'no candidate answered (%s)' % '; '.join(seen)}


def swimid_entry(code, domain, fetch=None):
    """Is this school's identity provider listed in the SWAMID federation metadata?

    Cached for a week under ~/.cache/unitoolkit: the file is 600 kB and changes rarely.
    """
    fetch = fetch or _default_fetch
    cache = CACHE_DIR / 'swamid-idp.xml'
    xml = ''
    try:
        fresh = cache.exists() and (date.today().toordinal() - date.fromtimestamp(
            cache.stat().st_mtime).toordinal()) < 7
        xml = cache.read_text() if fresh else ''
    except OSError:
        xml = ''
    if not xml:
        code_, body = fetch(SWAMID_URL)
        # Only cache a complete document: a truncated copy reported a member school as absent.
        if code_ == 200 and '<md:EntityDescriptor' in body and body.rstrip().endswith('</md:EntitiesDescriptor>'):
            xml = body
            try:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                cache.write_text(xml)
            except OSError:
                pass
        else:
            return {'status': 'untested', 'detail': 'SWAMID metadata unavailable (%s)' % code_}
    # http as well as https: Chalmers and Umeå publish their entityIDs unencrypted from ADFS.
    # And one level up as well: a department shares the university's provider (sbs.su.se -> su.se).
    parent = '.'.join(domain.split('.')[-2:])
    names = [code, domain] + ([parent] if parent != domain else [])
    hit = None
    for name in names:
        hit = re.search(r'entityID="https?://[^"]*\b%s[^"]*"' % re.escape(name), xml)
        if hit:
            break
    if hit:
        return {'status': 'ok', 'detail': hit.group(0)}
    return {'status': 'fail', 'detail': 'no identity provider for %s in SWAMID metadata' % domain}


def probe_school(school, fetch=None):
    """Probe everything that can be probed without an account. Returns a result dict."""
    key = str(school).lower()
    cfg = dict(SCHOOLS.get(key) or {})
    if not cfg:
        cfg = {'name': key, 'domain': key if '.' in key else key + '.se'}
    cfg.setdefault('code', key if '.' not in key else key.split('.')[0])
    rows = [check_system(s, cfg, fetch=fetch) for s in ('canvas', 'timeedit', 'koha', 'moodle')]
    sw = swimid_entry(key, cfg['domain'], fetch=fetch)
    return {'school': key, 'name': cfg.get('name'), 'domain': cfg['domain'],
            'checked': date.today().isoformat(), 'systems': rows,
            'swamid': sw, 'requires_login_untested': list(REQUIRES_LOGIN)}


def _account_verified(row):
    """A row counts as confirmed with an account when it carries a probe that is not ours."""
    return any(not str(p).startswith('public:') for p in (row.get('probes') or []))


def merge(data, result):
    """Write a probe result into registry data. Pure: returns new data, touches nothing.

    Rows already verified by an account at that school are never downgraded: the probe may add a
    row that is missing, and may refresh the URL of a row it verified, but a row marked as checked
    behind a login keeps its status.
    """
    data = json.loads(json.dumps(data))            # deep copy, no mutation of the caller's dict
    insts = data.setdefault('institutions', [])
    inst = next((i for i in insts if i.get('id') == result['school']), None)
    if inst is None:
        inst = {'id': result['school'], 'name': result.get('name') or result['school'],
                'country': 'SE', 'sso': (result.get('swamid') or {}).get('detail', ''),
                'deployments': []}
        insts.append(inst)
    inst['last_public_probe'] = result['checked']
    if result.get('swamid', {}).get('status') == 'ok':
        inst['sso'] = 'SWAMID (%s)' % result['swamid']['detail'].split('entityID="')[-1].rstrip('"')

    by_system = {d.get('system'): d for d in inst.setdefault('deployments', [])}
    for row in result['systems']:
        system = row['system']
        if row['status'] == 'untested':
            continue                    # nothing was seen, so there is no row to write
        existing = by_system.get(system)
        if existing and _account_verified(existing):
            continue                                   # confirmed with an account: leave it alone
        target = existing or {'id': '%s/%s' % (result['school'], system), 'system': system,
                              'url': row.get('url') or '', 'probes': []}
        target.setdefault('probes', [])
        probe_name = 'public: %s reachability' % system
        if probe_name not in target['probes']:
            target['probes'].append(probe_name)
        if row['status'] in ('ok', 'partial'):
            target['url'] = row['url']
            target['status'] = row['status']
            target['last_verified'] = result['checked']
            if row['status'] == 'partial' and row.get('detail'):
                note_partial = 'Answers a bot wall to plain requests: %s' % row['detail']
                if note_partial not in target.setdefault('gotchas', []):
                    target['gotchas'].append(note_partial)
        elif row['status'] == 'fail' and target.get('status') in (None, 'untested', 'fail'):
            target['url'] = row.get('url') or target.get('url') or ''
            target['status'] = 'fail'
            target['last_verified'] = result['checked']
        target['verified_by'] = 'public probe'
        note = ('Reachability only: the login page was not passed, so no data was read. '
                'A student at this school has to confirm the adapter.')
        gotchas = target.setdefault('gotchas', [])
        if note not in gotchas:
            gotchas.append(note)
        if not existing:
            inst['deployments'].append(target)
            by_system[system] = target
    # Systems behind a login get no rows: a row would claim an adapter exists there. One list per
    # school says what still has to be confirmed by a student who studies there.
    inst['needs_student_confirmation'] = [s for s in REQUIRES_LOGIN if s not in by_system]
    data['last_run'] = result['checked']
    return data


def registry_file():
    from . import registry
    return registry.path()


def load_registry():
    from . import registry
    return registry.load()


def save(data, path=None):
    p = Path(path) if path else registry_file()
    # Two-space indent, matching the file as committed: a re-serialisation must not reformat the
    # whole registry, or every probe buries its own change in a thousand lines of diff.
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    return str(p)
