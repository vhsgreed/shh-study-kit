"""Tests for the account-free probe. No network: every case injects a fake fetch."""
import json

import pytest

from unitoolkit import probe

CANVAS_401 = '{"status":"unauthenticated","errors":[{"message":"user authorization required"}]}'
CANVAS_404 = '{"message":"domain not found"}'
CANVAS_500 = '<!DOCTYPE html><html><head><title>Oops</title></head></html>'
TIMEEDIT_HTML = '<html><title>TimeEdit</title><p>schema</p></html>'
KOHA_HTML = '<html><title>Koha online catalog</title></html>'
MOODLE_HTML = '<html><title>Moodle</title><p>login</p></html>'
SWAMID_XML = ('<md:EntitiesDescriptor>'
              '<md:EntityDescriptor entityID="https://swamid2.shh.se/idp/shibboleth">'
              '</md:EntityDescriptor>'
              '<md:EntityDescriptor entityID="https://login.ki.se/idp/shibboleth">'
              '</md:EntityDescriptor></md:EntitiesDescriptor>')


def fake(routes, calls=None):
    """A fetch that answers from a {url: (status, body)} table and records the URLs asked for."""
    def fetch(url, headers=None, timeout=None):
        if calls is not None:
            calls.append((url, headers))
        return routes.get(url, (0, 'URLError: no route'))
    return fetch


def test_canvas_found_at_the_expected_host():
    fetch = fake({'https://ki.instructure.com/api/v1/accounts': (401, CANVAS_401)}, calls := [])
    row = probe.check_system('canvas', {'code': 'ki', 'domain': 'ki.se'}, fetch=fetch)
    assert row['status'] == 'ok'
    assert row['url'] == 'https://ki.instructure.com'
    assert len(calls) == 1, 'stops at the first candidate that answers'
    assert calls[0][0].endswith('/api/v1/accounts'), 'the API decides, not the login page'


def test_canvas_falls_through_to_the_next_host():
    calls = []
    fetch = fake({'https://xx.instructure.com/api/v1/accounts': (404, CANVAS_404),
                  'https://canvas.example.se/api/v1/accounts': (401, CANVAS_401)}, calls)
    row = probe.check_system('canvas', {'code': 'xx', 'domain': 'example.se'}, fetch=fetch)
    assert row['status'] == 'ok'
    assert row['url'] == 'https://canvas.example.se', 'second candidate is tried'
    assert len(calls) == 2, 'stops once one answers'


def test_a_half_configured_subdomain_is_not_a_school():
    """An Instructure subdomain that answers 500 is not a tenant: this was a false ok in the batch."""
    fetch = fake({'https://hhs.instructure.com/api/v1/accounts': (500, CANVAS_500)})
    row = probe.check_system('canvas', {'code': 'hhs', 'domain': 'hhs.se'}, fetch=fetch)
    assert row['status'] == 'untested'


def test_404_everywhere_is_untested_not_a_verdict_on_the_school():
    """Wrong addresses tell us nothing about whether the school has the system."""
    fetch = fake({'https://xx.instructure.com/api/v1/accounts': (404, CANVAS_404),
                  'https://canvas.xx.se/api/v1/accounts': (404, CANVAS_404),
                  'https://xx.se/canvas/api/v1/accounts': (404, CANVAS_404)})
    row = probe.check_system('canvas', {'code': 'xx', 'domain': 'xx.se'}, fetch=fetch)
    assert row['status'] == 'untested'
    assert 'no candidate answered' in row['detail']


def test_a_bot_wall_is_partial_not_a_failure():
    fetch = fake({'https://cloud.timeedit.net/ki/web/': (412, 'precondition failed')})
    row = probe.check_system('timeedit', {'code': 'ki', 'domain': 'ki.se'}, fetch=fetch)
    assert row['status'] == 'partial', 'a 412 means the system is there; a plain request cannot pass'
    assert 'bot wall' in row['detail']


def test_a_wrong_page_at_200_is_a_failure():
    fetch = fake({'https://opac.xx.se': (200, '<html>This domain is for sale</html>')})
    row = probe.check_system('koha', {'code': 'xx', 'domain': 'xx.se'}, fetch=fetch)
    assert row['status'] == 'fail' and 'not koha' in row['detail']


def test_truncated_swamid_metadata_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, 'CACHE_DIR', tmp_path)
    fetch = fake({probe.SWAMID_URL: (200, SWAMID_XML[:40])})
    assert probe.swimid_entry('ki', 'ki.se', fetch=fetch)['status'] == 'untested'
    assert not (tmp_path / 'swamid-idp.xml').exists(), 'a partial file must not survive as a cache'


def test_no_route_at_all_is_untested_rather_than_fail():
    fetch = fake({})
    row = probe.check_system('koha', {'code': 'xx', 'domain': 'xx.se'}, fetch=fetch)
    assert row['status'] == 'untested', 'nothing was reached, so we cannot say the school is wrong'


def test_timeedit_sends_origin_because_the_cdn_answers_412_otherwise():
    calls = []
    fetch = fake({'https://cloud.timeedit.net/ki/web/': (200, TIMEEDIT_HTML)}, calls)
    row = probe.check_system('timeedit', {'code': 'ki', 'domain': 'ki.se',
                                          'timeedit_org': 'ki'}, fetch=fetch)
    assert row['status'] == 'ok'
    assert calls[0][1]['Origin'] == 'https://cloud.timeedit.net'


def test_koha_fingerprint_rejects_a_parking_page():
    fetch = fake({'https://opac.xx.se': (200, '<html>This domain is for sale</html>'),
                  'https://koha.xx.se': (200, KOHA_HTML)})
    row = probe.check_system('koha', {'code': 'xx', 'domain': 'xx.se'}, fetch=fetch)
    assert row['status'] == 'ok' and row['url'] == 'https://koha.xx.se'


def test_swamid_membership_found_and_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, 'CACHE_DIR', tmp_path)
    fetch = fake({probe.SWAMID_URL: (200, SWAMID_XML)})
    assert probe.swimid_entry('ki', 'ki.se', fetch=fetch)['status'] == 'ok'
    missing = probe.swimid_entry('rkh', 'rkh.se', fetch=fetch)
    assert missing['status'] == 'fail'
    assert (tmp_path / 'swamid-idp.xml').exists(), 'metadata is cached for the week'


def test_swamid_accepts_http_entity_ids_and_the_parent_domain(tmp_path, monkeypatch):
    """Chalmers and Umeå publish http:// entityIDs; a department inherits the university's."""
    monkeypatch.setattr(probe, 'CACHE_DIR', tmp_path)
    xml = ('<md:EntitiesDescriptor>'
           '<md:EntityDescriptor entityID="http://idp.chalmers.se/adfs/services/trust">'
           '</md:EntityDescriptor>'
           '<md:EntityDescriptor entityID="https://idp3.it.su.se/idp/shibboleth">'
           '</md:EntityDescriptor></md:EntitiesDescriptor>')
    fetch = fake({probe.SWAMID_URL: (200, xml)})
    assert probe.swimid_entry('chalmers', 'chalmers.se', fetch=fetch)['status'] == 'ok'
    assert probe.swimid_entry('sbs', 'sbs.su.se', fetch=fetch)['status'] == 'ok', 'parent domain'
    assert probe.swimid_entry('zz', 'zz.se', fetch=fetch)['status'] == 'fail'


def test_swamid_cache_is_used_without_asking_again(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, 'CACHE_DIR', tmp_path)
    (tmp_path / 'swamid-idp.xml').write_text(SWAMID_XML)
    calls = []
    fetch = fake({}, calls)
    assert probe.swimid_entry('ki', 'ki.se', fetch=fetch)['status'] == 'ok'
    assert calls == [], 'a fresh cache means no download'


def test_full_probe_reports_login_systems_as_untested(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, 'CACHE_DIR', tmp_path)
    fetch = fake({'https://ki.instructure.com/api/v1/accounts': (401, CANVAS_401),
                  'https://cloud.timeedit.net/ki/web/': (200, TIMEEDIT_HTML),
                  probe.SWAMID_URL: (200, SWAMID_XML)})
    res = probe.probe_school('ki', fetch=fetch)
    by = {r['system']: r['status'] for r in res['systems']}
    assert by['canvas'] == 'ok' and by['timeedit'] == 'ok'
    assert by['koha'] == 'untested' and by['moodle'] == 'untested'
    assert 'ladok' in res['requires_login_untested']
    only_seen = probe.merge({'schema': 'unitoolkit-registry/1', 'institutions': []}, res)
    ki = next(i for i in only_seen['institutions'] if i['id'] == 'ki')
    assert [d['system'] for d in ki['deployments']] == ['canvas', 'timeedit'], 'only what was seen'


def test_merge_adds_rows_and_marks_them_public_probe(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, 'CACHE_DIR', tmp_path)
    fetch = fake({'https://ki.instructure.com/api/v1/accounts': (401, CANVAS_401),
                  probe.SWAMID_URL: (200, SWAMID_XML)})
    res = probe.probe_school('ki', fetch=fetch)
    data = probe.merge({'schema': 'unitoolkit-registry/1', 'institutions': []}, res)
    inst = next(i for i in data['institutions'] if i['id'] == 'ki')
    canvas = next(d for d in inst['deployments'] if d['system'] == 'canvas')
    assert canvas['status'] == 'ok' and canvas['verified_by'] == 'public probe'
    assert any('Reachability only' in g for g in canvas['gotchas'])
    assert 'ladok' in inst['needs_student_confirmation']
    assert not [d for d in inst['deployments'] if d['system'] == 'ladok'], 'no phantom rows'
    assert data['last_run'] == res['checked']


def test_merge_never_downgrades_a_row_confirmed_with_an_account():
    res = {'school': 'shh', 'name': 'Sophiahemmet', 'domain': 'shh.se', 'checked': '2026-12-04',
           'systems': [{'system': 'canvas', 'status': 'fail', 'url': 'https://x', 'tried': []}],
           'swamid': {'status': 'ok', 'detail': 'entityID="https://swamid2.shh.se/idp/shibboleth"'}}
    data = {'schema': 'unitoolkit-registry/1', 'institutions': [{
        'id': 'shh', 'name': 'Sophiahemmet Högskola', 'deployments': [
            {'id': 'shh/canvas', 'system': 'canvas', 'status': 'ok', 'last_verified': '2026-11-30',
             'probes': ['canvas upcoming'], 'gotchas': ['real gotcha']}]}]}
    out = probe.merge(data, res)
    canvas = next(d for d in out['institutions'][0]['deployments'] if d['system'] == 'canvas')
    assert canvas['status'] == 'ok', 'a probe without an account cannot overrule an account test'
    assert canvas['last_verified'] == '2026-11-30'
    assert data['institutions'][0]['deployments'][0]['status'] == 'ok', 'input left untouched'


def test_merge_is_pure():
    data = {'schema': 'unitoolkit-registry/1', 'institutions': []}
    before = json.dumps(data)
    res = {'school': 'zz', 'name': 'ZZ', 'domain': 'zz.se', 'checked': '2026-12-04',
           'systems': [{'system': 'canvas', 'status': 'untested', 'url': '', 'tried': []}],
           'swamid': {'status': 'untested', 'detail': 'unavailable'}}
    probe.merge(data, res)
    assert json.dumps(data) == before


def test_tool_is_registered_and_reachable():
    from unitoolkit.tools import TOOLS
    assert 'probe' in TOOLS
    assert TOOLS['probe']['inputSchema']['required'] == ['school']
    assert TOOLS['probe']['annotations']['readOnlyHint'] is False
