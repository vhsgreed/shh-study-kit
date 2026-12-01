"""Tests for the media gallery reader: parsing and flavor choice, no network."""
import json
import re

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