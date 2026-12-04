"""Tests for the media gallery reader: parsing and flavor choice, no network."""
import json
import re

import pytest

from unitoolkit import mediagallery as mg


CHANNEL_HTML = '''<a href="https://kaf-canvas-328.kaltura.nordu.net/media/Omvprocessenintro/0_0gwdccey/865673">
Omvprocessenintro
1 of 2</a><a href="https://kaf-canvas-328.kaltura.nordu.net/media/Nutritions+f%C3%B6rel%C3%A4sning+1FOM1+2025/0_5ux6g6fe/865673">
Nutritions föreläsning 1FOM1 2025
2 of 2</a>'''


def test_entries_parses_entry_id_title_and_dedupes():
    links = json.dumps([
        {'href': 'https://kaf-canvas-328.kaltura.nordu.net/media/Omvprocessenintro/0_0gwdccey/865673',
         'text': 'Omvprocessenintro\n1 of 2'},
        {'href': 'https://kaf-canvas-328.kaltura.nordu.net/media/Omvprocessenintro/0_0gwdccey/865673#bottom',
         'text': 'Omvprocessenintro'},
        {'href': 'https://kaf-canvas-328.kaltura.nordu.net/media/Other/0_abc12345/987',
         'text': 'Other lecture\n3 of 3'},
    ])

    class FakePage:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def goto(self, *a, **k): pass
        def eval(self, expr): return links

    orig_page, orig_url = mg._page, mg.gallery_url
    mg._page = lambda: FakePage()
    mg.gallery_url = lambda course_id: 'https://kaf/channel/2417/865673'
    try:
        items = mg.entries(2417)
    finally:
        mg._page, mg.gallery_url = orig_page, orig_url
    assert [i['entry_id'] for i in items] == ['0_0gwdccey', '0_abc12345']
    assert items[0]['title'] == 'Omvprocessenintro'
    assert items[1]['title'] == 'Other lecture'


def test_pick_prefers_a_ready_mp4_and_honours_quality():
    flavors = [
        {'id': 'a', 'status': 2, 'fileExt': 'mp4', 'height': 360, 'size': 100},
        {'id': 'b', 'status': 2, 'fileExt': 'mp4', 'height': 720, 'size': 300},
        {'id': 'c', 'status': 2, 'fileExt': 'mp4', 'height': 1080, 'size': 900},
        {'id': 'd', 'status': 4, 'fileExt': 'mp4', 'height': 240, 'size': 10},   # not ready
        {'id': 'e', 'status': 2, 'fileExt': 'wmv', 'height': 240, 'size': 5},    # wrong container
    ]
    assert mg._pick(flavors, 'small')['id'] == 'a'
    assert mg._pick(flavors, 'smallest')['id'] == 'a'
    assert mg._pick(flavors, 'best')['id'] == 'c'
    try:
        mg._pick([{'id': 'x', 'status': 4, 'fileExt': 'mp4'}], 'small')
    except mg.GalleryError:
        pass
    else:
        raise AssertionError('expected GalleryError when nothing is ready')


def test_ks_regex_finds_embedded_token():
    ks = 'djJ8MzI4f' + 'A' * 490
    html = '{"inAppMessaging":{"ks":"%s"},"partnerId":328}' % ks
    m = re.search(r'ks["\']?\s*[:=]\s*["\']([A-Za-z0-9_\-]{60,})', html)
    assert m and m.group(1) == ks

def _fake_download(monkeypatch, api, tmp_path):
    """Drive download() with a stubbed Kaltura API and a stubbed file transfer."""
    monkeypatch.setattr(mg, 'entries', lambda cid: [
        {'entry_id': '0_cuhcodyn', 'title': 'Läkemedelsanvändning del 2 HT26',
         'url': 'https://kaf/media/x/0_cuhcodyn/865673'}])
    monkeypatch.setattr(mg, '_ks_from', lambda url: 'ks-token')
    monkeypatch.setattr(mg, '_api', api)

    class Body:
        def read(self, n=-1):
            return b'' if getattr(self, 'done', False) else (setattr(self, 'done', True) or b'x' * 32)
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    monkeypatch.setattr(mg.urllib.request, 'urlopen', lambda *a, **k: Body())
    return mg.download(2417, 'del 2', out=str(tmp_path))


def test_an_error_string_is_retried_and_the_second_answer_used(monkeypatch, tmp_path):
    """Kaltura answered 'ENTRY_ID_NOT_FOUND' once and the correct object on the next try."""
    calls = {'baseEntry': 0}

    def api(ks, **params):
        if params.get('service') == 'baseEntry':
            calls['baseEntry'] += 1
            if calls['baseEntry'] == 1:
                return 'ENTRY_ID_NOT_FOUND'
            return {'name': 'Läkemedelsanvändning del 2 HT26', 'msDuration': 3682000}
        if params.get('action') == 'getByEntryId':
            return [{'id': '1', 'status': 2, 'fileExt': 'mp4', 'size': 10, 'height': 360,
                     'width': 640}]
        return 'https://cdn/kaltura/file.mp4'

    out = _fake_download(monkeypatch, api, tmp_path)
    assert out['bytes'] == 32 and out['duration_s'] == 3682


def test_a_persistent_error_string_raises_gallery_error_not_attribute_error(monkeypatch, tmp_path):
    def api(ks, **params):
        return 'SERVICE_FORBIDDEN'

    with pytest.raises(mg.GalleryError) as exc:
        _fake_download(monkeypatch, api, tmp_path)
    assert 'SERVICE_FORBIDDEN' in str(exc.value)
