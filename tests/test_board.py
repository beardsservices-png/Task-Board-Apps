"""The board's server: quick-add words, repeating items, login, and what a paired TV may do.
Run: python3 tests/test_board.py   (needs flask, itsdangerous, icalendar, recurring-ical-events)"""
import os, sys, tempfile
from datetime import date
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ['DB_PATH'] = os.path.join(tempfile.mkdtemp(), 't.db')
os.environ['BOARD_PASSWORD'] = 'pw'
os.environ['BOARD_NO_THREADS'] = '1'
sys.path.insert(0, ROOT)
import server as S  # noqa: E402

fails = []
def check(label, ok, detail=''):
    print(('  PASS  ' if ok else '  FAIL  ') + label + ('' if ok else ' -- ' + str(detail)))
    if not ok: fails.append(label)

d = date(2026, 12, 2)  # a Wednesday
q = S.parse_quick('buy 2 brake pads @autozone !', d)
check('buy, qty, store, now', q == {'kind': 'buy', 'priority': 1, 'store': 'AutoZone', 'qty': '2', 'title': 'Brake pads'}, q)
q = S.parse_quick('buy two brake pads at autozone', d)
check('said out loud: "buy two brake pads at AutoZone"', q == {'kind': 'buy', 'priority': 2, 'store': 'AutoZone', 'qty': '2', 'title': 'Brake pads'}, q)
q = S.parse_quick('get a couple of furnace filters from home depot', d)
check('"a couple of ... from Home Depot"', q.get('store') == 'Home Depot' and q.get('qty') == '2' and q['title'] == 'Furnace filters', q)
q = S.parse_quick('meet Dale at the shop', d)
check('"at the shop" is not a store', 'store' not in q and q['kind'] == 'do', q)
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
check('the TV may change an item (priority, date, leaving list)', tv.put(f"/api/items/{r['id']}", json={'priority': 1}).status_code == 200)
check('the TV may write a line to the log', tv.post('/api/tv/log', json={'line': 'voice screen: opening x'}).status_code == 200)
check('the TV may change the look', tv.post('/api/settings', json={'theme': 'lake'}).status_code == 200)
check('the TV may not change the calendar link', tv.post('/api/settings', json={'calendar_url': 'https://x'}).status_code == 403)
check('the TV may not pair another TV', tv.post('/api/tv/approve', json={'code': '1'}).status_code == 403)
check('the TV may not read settings', tv.get('/api/settings').status_code == 403)
dev = c.get('/api/tv/devices').get_json()['devices'][0]
c.post(f"/api/tv/devices/{dev['id']}/revoke")
check('a disconnected TV is out on its next request', tv.get('/api/board').status_code == 401)
imp = {'items': [{'title': 'Old thing', 'source': 'may-board', 'source_id': 'x1', 'review': 1}]}
a, b = c.post('/api/import', json=imp).get_json(), c.post('/api/import', json=imp).get_json()
check('an import sent twice adds once', a['added'] == 1 and b['skipped'] == 1, (a, b))
# ---- weather triggers
q = S.parse_quick('winterize crawlspace door before the freeze #home', d)
check('"before the freeze" sets the freeze trigger', q.get('trigger') == 'freeze' and q['title'] == 'Winterize crawlspace door', q)
q = S.parse_quick('clean gutters next dry day', d)
check('"next dry day" sets the dry trigger', q.get('trigger') == 'dry', q)
wx = {'days': [{'date': '2026-12-03', 'day': 'Thu', 'high': 50, 'low': 36, 'rain': 10, 'sky': ''},
               {'date': '2026-12-04', 'day': 'Fri', 'high': 41, 'low': 28, 'rain': 70, 'sky': ''},
               {'date': '2026-12-05', 'day': 'Sat', 'high': 52, 'low': 33, 'rain': 5, 'sky': ''}]}
h = S.trigger_hits(wx)
check('freeze, rain and a dry Saturday are seen', 'Fri' in h.get('freeze', '') and 'rain' in h and 'Sat' in h.get('dry', ''), h)

# ---- the assistant, with Claude stubbed (no API money spent)
import types, assistant as A  # noqa: E402
os.environ['ANTHROPIC_API_KEY'] = 'test'
class B:  # a content block
    def __init__(self, **k): self.__dict__.update(k)
calls = []
script = [
    types.SimpleNamespace(stop_reason='tool_use', content=[B(type='thinking', thinking=''), B(type='tool_use', id='t1', name='add_items',
        input={'items': [{'title': 'Furnace filter 20x25', 'kind': 'buy', 'store': "Lowe's", 'before_leave': True}]})]),
    types.SimpleNamespace(stop_reason='end_turn', content=[B(type='text', text='Added the furnace filter to your Lowe\'s list.')]),
]
class FakeMsgs:
    def create(self, **kw): calls.append(kw); return script[len(calls) - 1]
A._client = lambda: types.SimpleNamespace(beta=types.SimpleNamespace(messages=FakeMsgs()))
r = c.post('/api/assistant', json={'message': 'add a furnace filter from lowes to grab before I leave'}).get_json()
check('the assistant adds through its tool and answers', r.get('reply', '').startswith('Added') and r['changes'][0]['action'] == 'added', r)
check('the item is really on the board', any(i['title'] == 'Furnace filter 20x25' and i['before_leave'] for i in c.get('/api/items').get_json()['items']))
check('it sent the board as context and Sonnet 5.5 with the fallback on', calls[0]['model'] == 'claude-sonnet-5-5' and calls[0].get('fallbacks') == 'default'
      and any(isinstance(m['content'], list) and m['content'] and isinstance(m['content'][0], dict) and 'Open items' in m['content'][0].get('text', '')
              for m in calls[0]['messages']))
check('the tool result went back after the assistant turn', calls[1]['messages'][-1]['content'][0]['type'] == 'tool_result')
c.post('/api/assistant/undo', json={'changes': r['changes']})
check('Undo takes it back off', not any(i['title'] == 'Furnace filter 20x25' for i in c.get('/api/items').get_json()['items']))
check('the conversation is kept', len(c.get('/api/assistant/history').get_json()['turns']) == 2)

# ---- from the BHS app: purchases and miles
os.environ['BOARD_API_TOKEN'] = 'bhs-token'
hb = S.app.test_client()
H = {'Authorization': 'Bearer bhs-token'}
c.post('/api/quick', json={'text': 'buy caulk @lowes'}); c.post('/api/quick', json={'text': 'buy furnace filter 20x25 @lowes'})
c.post('/api/quick', json={'text': 'buy dog food @walmart'}); c.post('/api/quick', json={'text': 'pay entergy electric bill monthly'})
check('the hook refuses without the BHS token', hb.post('/api/hooks/purchase', json={}).status_code in (401, 403))
r = hb.post('/api/hooks/purchase', headers=H, json={'merchant': "LOWE'S HOME CENTERS #1234", 'items': ['GE SILICONE 2 CAULK WHT 10.1OZ', 'HUSKY UTILITY KNIFE'], 'source': 'receipt'}).get_json()
titles = [t['title'] for t in r['ticked']]
check('a Lowe\'s receipt with caulk ticks off the caulk, not the filter or the dog food', titles == ['Caulk'], r)
r = hb.post('/api/hooks/purchase', headers=H, json={'merchant': 'ENTERGY ARKANSAS', 'amount': 142.1, 'source': 'bank alert'}).get_json()
check('an Entergy bank alert ticks the Entergy bill and it moves to next month', [t['title'] for t in r['ticked']] == ['Pay entergy electric bill'] and r['ticked'][0].get('next_due'), r)
r = hb.post('/api/hooks/purchase', headers=H, json={'merchant': 'WALMART SUPERCENTER', 'amount': 60}).get_json()
check('a bank alert alone never ticks a buy item (it cannot say what was bought)', r['ticked'] == [], r)
q = S.parse_quick('oil change every 5000 miles #truck', d)
check('"every 5000 miles" is a mileage interval', q.get('miles_every') == 5000 and q['title'] == 'Oil change', q)
check('"every 5k miles" too', S.parse_quick('rotate tires every 5k miles', d).get('miles_every') == 5000)
hb.post('/api/hooks/miles', headers=H, json={'total': 10000})
oil = c.post('/api/quick', json={'text': 'oil change every 5000 miles #truck'}).get_json()['item']
hb.post('/api/hooks/miles', headers=H, json={'total': 14600})
b = c.get('/api/board').get_json()
o = next(i for i in b['items'] if i['id'] == oil['id'])
check('at 4,600 of 5,000 miles it comes up on the board', o.get('trigger_hit') == '4,600 of 5,000 mi', o.get('trigger_hit'))
c.post(f"/api/items/{oil['id']}/done", json={'done': True})
o = next(i for i in c.get('/api/board').get_json()['items'] if i['id'] == oil['id'])
check('ticking it off restarts the count and it stays on the list quietly', not o.get('trigger_hit') and o['status'] == 'open', o)

# ---- the TV check's report
check('a report with no code is refused', S.app.test_client().post('/api/diag', json={'text': 'x'}).status_code == 403)
dc = hb.post('/api/diag/code', headers=H).get_json()['code']
check('a report with the code is kept', S.app.test_client().post('/api/diag', json={'code': dc, 'text': 'TV report'}).status_code == 200)
check('the owner can read it back', hb.get('/api/diag', headers=H).get_json()['latest'] == 'TV report')
check('nobody else can read it', S.app.test_client().get('/api/diag').status_code == 403)

# ---- snap a list (Claude stubbed: this pins the plumbing, not how well it reads handwriting)
import io, scan as SC  # noqa: E402
os.environ.setdefault('ANTHROPIC_API_KEY', 'test')
existing = c.post('/api/items', json={'kind': 'buy', 'title': 'Paper towels', 'store': 'Walmart'}).get_json()['item']
seen = {}
class ScanMsgs:
    def create(self, **kw):
        seen.update(kw)
        return types.SimpleNamespace(content=[B(type='tool_use', id='s1', name='list_items', input={'items': [
            {'title': 'trash bags', 'kind': 'buy', 'priority': 2, 'area': 'Home', 'store': 'Walmart'},
            {'title': 'Pay car insurance', 'kind': 'do', 'priority': 2, 'area': 'Bills', 'store': 'Walmart', 'qty': '3'},
            {'title': 'Paper towels', 'kind': 'buy', 'priority': 2},
            {'title': 'Monica pay', 'kind': 'do', 'priority': 9, 'area': 'Nowhere', 'unsure': True, 'read_as': 'monica pay'},
            {'title': '  ', 'kind': 'buy', 'priority': 2}], 'note': 'One line was crossed out.'})])
SC.assistant._client = lambda: types.SimpleNamespace(messages=ScanMsgs())
jpg = (io.BytesIO(b'\xff\xd8\xff fake'), 'list.jpg', 'image/jpeg')
r = c.post('/api/scan', data={'photo': jpg}, content_type='multipart/form-data')
j = r.get_json()
check('a photo of a list comes back as items', r.status_code == 200 and len(j['items']) == 4, j)
it = {i['title']: i for i in j['items']}
check('titles are tidied', 'Trash bags' in it, list(it))
check('a to-do carries no store or quantity', it['Pay car insurance']['store'] == '' and it['Pay car insurance']['qty'] == '', it['Pay car insurance'])
check('something already on the board is flagged', it['Paper towels']['dupe'] == existing['id'], it['Paper towels'])
check('a bad priority / area is made safe, unsure kept', it['Monica pay']['priority'] == 3 and it['Monica pay']['area'] == '' and it['Monica pay']['unsure'], it['Monica pay'])
check('the note comes through', j['note'] == 'One line was crossed out.')
check('the photo went to Claude with the board as context and the tool', seen['tools'][0]['name'] == 'list_items'
      and seen['messages'][0]['content'][0]['type'] == 'image' and 'Paper towels' in seen['messages'][0]['content'][-1]['text'])
check('scanning saves nothing by itself', not any(i['title'] == 'Trash bags' for i in c.get('/api/items').get_json()['items']))
check('not a photo is refused', c.post('/api/scan', data={'photo': (io.BytesIO(b'x'), 'a.txt', 'text/plain')}, content_type='multipart/form-data').status_code == 400)
check('the TV may not scan', tv.post('/api/scan', data={'photo': (io.BytesIO(b'\xff\xd8'), 'l.jpg', 'image/jpeg')}, content_type='multipart/form-data').status_code in (401, 403))

# ---- reminders on the phone (push service stubbed; the encryption itself is the BHS app's, checked there against RFC 8291)
import push as P  # noqa: E402
from datetime import datetime as _dt  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec as _ec  # noqa: E402
from cryptography.hazmat.primitives import serialization as _ser  # noqa: E402
ua = _ec.generate_private_key(_ec.SECP256R1())
ua_pub = P.b64u(ua.public_key().public_bytes(_ser.Encoding.X962, _ser.PublicFormat.UncompressedPoint))
sub = {'endpoint': 'https://push.example/abc', 'keys': {'p256dh': ua_pub, 'auth': P.b64u(os.urandom(16))}}
k = c.get('/api/push/key').get_json()
check('the phone gets a key to sign up with', len(P.b64u_decode(k['key'])) == 65 and k['phones'] == 0, k)
check('the key stays the same (a new one would orphan phones)', c.get('/api/push/key').get_json()['key'] == k['key'])
check('the test button says no phone yet', c.post('/api/push/test').status_code == 409)
check('a phone signs up', c.post('/api/push/subscribe', json={'subscription': sub}).get_json()['phones'] == 1)
check('the same phone twice is still one', c.post('/api/push/subscribe', json={'subscription': sub}).get_json()['phones'] == 1)
check('rubbish is not a subscription', c.post('/api/push/subscribe', json={'subscription': {'endpoint': 'http://x'}}).status_code == 400)
check('the TV may not sign up for reminders', tv.post('/api/push/subscribe', json={'subscription': sub}).status_code in (401, 403))
today = S.now_local().date()
items_t = [{'title': 'Pay car insurance', 'due_date': today.isoformat()},
           {'title': 'Wrap presents', 'due_date': date.fromordinal(today.toordinal() + 1).isoformat()},
           {'title': 'Old bill', 'due_date': date.fromordinal(today.toordinal() - 3).isoformat()},
           {'title': 'Winterize the crawlspace door', 'trigger_hit': 'Freeze tonight (25°)'},
           {'title': 'Someday thing'}]
m = P.digest(items_t, today, 'morning')
check('morning: due today, overdue and the weather, in words', m and 'Due today: Pay car insurance' in m[1] and 'Overdue: Old bill' in m[1]
      and 'Freeze tonight (25°): Winterize the crawlspace door' in m[1] and m[0] == '3 things on your board today', m)
e = P.digest(items_t, today, 'evening')
check("evening: tomorrow's", e == ('Tomorrow', 'Wrap presents'), e)
check('nothing due = nothing sent', P.digest([{'title': 'x'}], today, 'morning') is None and P.digest([], today, 'evening') is None)
posted = []
def fake_post(url, body, headers):
    posted.append((url, body, headers)); return 201
conn = S.get_db()
try:
    sent = P.send_now(conn, 'T', 'B', post=fake_post)
finally:
    conn.close()
check('a reminder is encrypted for the phone and signed', sent == (1, 0) and posted[0][2]['Content-Encoding'] == 'aes128gcm'
      and posted[0][2]['Authorization'].startswith('vapid t=') and b'"title"' not in posted[0][1], posted[:1])
conn = S.get_db()
try:
    gone = P.send_now(conn, 'T', 'B', post=lambda u, b, h: 410)
    check('a phone the push service says is gone is dropped', gone == (0, 1) and P.count(conn) == 0)
finally:
    conn.close()
c.post('/api/push/subscribe', json={'subscription': sub})
c.post('/api/items', json={'kind': 'do', 'title': 'Due thing', 'due_date': today.isoformat()})
check('the hours can be changed', c.post('/api/push/settings', json={'push_morning_hour': 8}).get_json()['push_morning_hour'] == '8')
check('a silly hour is refused', c.post('/api/push/settings', json={'push_morning_hour': 30}).status_code == 400)
P._post = lambda u, b, h: 201
S.weather = lambda: None
at = lambda h: _dt.combine(today, _dt.min.time()).replace(hour=h, tzinfo=S.TZ)
check('7am: not yet (he set 8)', P.tick(S, at(7)) is None)
check('8am: the morning reminder goes', P.tick(S, at(8)) == 'morning')
check('...once a day, however often the clock is checked', P.tick(S, at(9)) is None)
check('noon: past the window, nothing', P.tick(S, at(12)) is None)

# ---- auto-tidy: untouched items go back to "Still true?" by themselves
conn = S.get_db()
try:
    mk = lambda t, **kw: S.add_item(conn, {'kind': 'do', 'title': t, **kw})
    old = '2026-09-01T09:00:00-05:00'
    a1, a2, a3, a4, a5 = mk('Stale soon thing'), mk('Stale with a date', due_date='2027-01-05'), mk('Stale repeat', repeat='monthly'), mk('Stale someday', priority=3), mk('Fresh thing')
    a6 = mk('Someday, very old', priority=3)
    conn.execute('UPDATE items SET updated_at = ? WHERE id IN (?, ?, ?)', (old, a1['id'], a2['id'], a3['id']))
    conn.execute('UPDATE items SET updated_at = ? WHERE id = ?', ('2026-10-20T09:00:00-05:00', a4['id']))
    conn.execute('UPDATE items SET updated_at = ? WHERE id = ?', ('2026-06-01T09:00:00-05:00', a6['id']))
    conn.commit()
    n = S.tidy_stale(conn, now=S.datetime(2026, 12, 14, 9, tzinfo=S.TZ))
    rv = {r['id'] for r in conn.execute('SELECT id FROM items WHERE review = 1')}
    check('an untouched item goes back to Still true?', a1['id'] in rv)
    check('dated, repeating and fresh items are left alone', not ({a2['id'], a3['id'], a5['id']} & rv))
    check('someday gets twice as long (8 weeks: no; 28 weeks: yes)', a4['id'] not in rv and a6['id'] in rv)
    S.set_setting(conn, 'tidy_weeks', '0')
    conn.execute('UPDATE items SET review = 0'); conn.commit()
    check('off means off', S.tidy_stale(conn, now=S.datetime(2026, 12, 14, 9, tzinfo=S.TZ)) == 0)
finally:
    conn.close()
check('the tidy setting can be changed', c.post('/api/tidy', json={'weeks': 8}).get_json()['weeks'] == 8)
check('a silly setting is refused', c.post('/api/tidy', json={'weeks': 'x'}).status_code == 400)
kept = c.put(f"/api/items/{a1['id']}", json={'review': 0}).get_json()['item']
check('keeping one restarts its clock', kept['review'] == 0 and kept['updated_at'] > old)

# ---- plan my day (Claude stubbed)
pid = c.post('/api/items', json={'kind': 'do', 'title': 'Winterize the crawlspace door', 'priority': 1}).get_json()['item']['id']
class PlanMsgs:
    def create(self, **kw):
        seen.clear(); seen.update(kw)
        return types.SimpleNamespace(content=[B(type='tool_use', id='p1', name='day_plan', input={
            'summary': 'Outside work while it is warm, then Walmart.',
            'steps': [{'time': '10:00 AM', 'title': 'Winterize the crawlspace door', 'item_ids': [pid, 999999], 'why': '45° and dry'},
                      {'time': '1:00 PM', 'title': 'Walmart run', 'item_ids': []}, {'time': '', 'title': ''}]})])
A._client = lambda: types.SimpleNamespace(messages=PlanMsgs())
check('no plan before one is made', c.get('/api/plan').get_json()['plan'] is None)
r = c.post('/api/plan', json={'span': 'morning'})
pl = r.get_json().get('plan') or {}
check('a plan comes back in order, bad ids and empty steps dropped', r.status_code == 200 and len(pl['steps']) == 2
      and pl['steps'][0]['item_ids'] == [pid], pl)
check('Claude got the board, the weather words and the span', 'the morning' in seen['messages'][0]['content'][1]['text'] and 'Open items' in seen['messages'][0]['content'][0]['text'])
check('the plan is kept for today and on the TV\'s board', c.get('/api/plan').get_json()['plan']['summary'].startswith('Outside')
      and c.get('/api/board').get_json()['plan']['steps'][1]['title'] == 'Walmart run')
c.delete('/api/plan')
check('it can be cleared', c.get('/api/plan').get_json()['plan'] is None)

print('\n' + ('ALL PASS' if not fails else f'{len(fails)} FAILED'))
sys.exit(1 if fails else 0)
