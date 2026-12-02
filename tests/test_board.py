"""The board's server: quick-add words, repeating items, login, and what a paired TV may do.
Run: python3 tests/test_board.py   (needs flask, itsdangerous, icalendar, recurring-ical-events)"""
import os, sys, tempfile
from datetime import date
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ['DB_PATH'] = os.path.join(tempfile.mkdtemp(), 't.db')
os.environ['BOARD_PASSWORD'] = 'pw'
sys.path.insert(0, ROOT)
import server as S  # noqa: E402

fails = []
def check(label, ok, detail=''):
    print(('  PASS  ' if ok else '  FAIL  ') + label + ('' if ok else ' -- ' + str(detail)))
    if not ok: fails.append(label)

d = date(2026, 12, 2)  # a Wednesday
q = S.parse_quick('buy 2 brake pads @autozone !', d)
check('buy, qty, store, now', q == {'kind': 'buy', 'priority': 1, 'store': 'AutoZone', 'qty': '2', 'title': 'Brake pads'}, q)
q = S.parse_quick('pay the propane bill monthly friday', d)
check('a bill repeats, is due Friday, files under Bills', q.get('repeat') == 'monthly' and q.get('due_date') == '2026-12-04' and q.get('area') == 'Bills', q)
q = S.parse_quick('winterize crawlspace door #home ~', d)
check('someday + area', q['priority'] == 3 and q['area'] == 'home' and q['title'] == 'Winterize crawlspace door', q)
q = S.parse_quick('furnace filter ^', d)
check('before I leave', q.get('before_leave') == 1, q)
check('monthly on the 31st lands on the last day', S.next_due('2026-01-31', 'monthly', date(2026, 2, 3)) == '2026-02-28')
check('a late repeat skips to the next one in the future', S.next_due('2026-01-05', 'weekly', date(2026, 2, 3)) > '2026-02-03')

c = S.app.test_client()
check('no login, no list', c.get('/api/items').status_code == 401)
check('wrong password refused', c.post('/api/login', json={'password': 'no'}).status_code == 401)
check('a capital first letter and spaces still sign in', S.app.test_client().post('/api/login', json={'password': ' Pw '}).status_code == 200)
check('right password signs in', c.post('/api/login', json={'password': 'pw'}).status_code == 200)
r = c.post('/api/quick', json={'text': 'pay water bill monthly'}).get_json()['item']
done = c.post(f"/api/items/{r['id']}/done", json={'done': True}).get_json()
check('ticking a repeating item moves its date, keeps it open', done.get('next_due') and
      c.get('/api/items').get_json()['items'][0]['status'] == 'open', done)

tv = S.app.test_client()
start = tv.post('/api/pair/start').get_json()
check('a TV gets a 6-digit code', len(start['code']) == 6)
check('not paired before the phone approves', tv.post('/api/pair/poll', json=start).get_json() == {'paired': False})
check('the wrong secret gets nothing', tv.post('/api/pair/poll', json={**start, 'secret': 'x'}).get_json().get('paired') is False)
check('the phone approves the code', c.post('/api/tv/approve', json={'code': start['code'], 'name': 'Den'}).status_code == 200)
check('the TV is paired', tv.post('/api/pair/poll', json=start).get_json() == {'paired': True})
check('the TV reads the board', tv.get('/api/board').status_code == 200)
check('the TV may tick off', tv.post(f"/api/items/{r['id']}/done", json={'done': False}).status_code == 200)
check('the TV may not delete', tv.delete(f"/api/items/{r['id']}").status_code == 403)
check('the TV may not pair another TV', tv.post('/api/tv/approve', json={'code': '1'}).status_code == 403)
check('the TV may not read settings', tv.get('/api/settings').status_code == 403)
dev = c.get('/api/tv/devices').get_json()['devices'][0]
c.post(f"/api/tv/devices/{dev['id']}/revoke")
check('a disconnected TV is out on its next request', tv.get('/api/board').status_code == 401)
imp = {'items': [{'title': 'Old thing', 'source': 'may-board', 'source_id': 'x1', 'review': 1}]}
a, b = c.post('/api/import', json=imp).get_json(), c.post('/api/import', json=imp).get_json()
check('an import sent twice adds once', a['added'] == 1 and b['skipped'] == 1, (a, b))
print('\n' + ('ALL PASS' if not fails else f'{len(fails)} FAILED'))
sys.exit(1 if fails else 0)
