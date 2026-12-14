"""Brian's Action Board: things to do and things to buy, on the phone and on the TV.

Brian (2 Dec 2026): "an action plan ... things I need to buy, things I need to do with priorities ...
for the TV, that I can have on in the background while I do things, or just before I'm about to
leave." And: "not the business stress parts ... more for the backend of the business, pay bills,
winterize the crawlspace door, etc."

So this is its own app, apart from the BHS app: no jobs, no leads, no alarms. One list, two kinds
(do / buy), each item with a priority (1 now, 2 soon, 3 someday), an area, an optional store, a due
date, a repeat (pay the bill every month, winterize every fall) and a "before I leave" flag.

Pages: /  (the phone)   /tv  (the TV, also what the BHS Board Android TV app opens)

THIS REPO IS PUBLIC. Nothing personal goes in it: items live only in the database on the Railway
volume ($DATA_DIR, default /data).

Login: BOARD_PASSWORD (a Railway variable) turns it on; the phone signs in once (a year's cookie).
A TV never types a password: it shows a 6-digit code and the phone approves it (Settings -> Connect
a TV). A TV's cookie reaches only the board's own routes and can be cut off from the phone.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time as _time
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Flask, g, jsonify, request, send_from_directory
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

import assistant
import push
import scan

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, 'static')
DATA_DIR = os.environ.get('DATA_DIR', '/data')
DB_PATH = os.environ.get('DB_PATH', os.path.join(DATA_DIR, 'tasks.db'))
TZ = ZoneInfo(os.environ.get('BOARD_TZ', 'America/Chicago'))
HOME = (float(os.environ.get('HOME_LAT', '36.4652')), float(os.environ.get('HOME_LON', '-92.3166')))

COOKIE = 'board_session'
COOKIE_AGE = 365 * 24 * 3600
KINDS = ('do', 'buy')
AREAS = ('Home', 'Truck', 'Business', 'Bills', 'Personal', 'Family')
PRIORITY = {1: 'Now', 2: 'Soon', 3: 'Someday'}
REPEATS = ('', 'weekly', 'monthly', 'quarterly', 'yearly')
TRIGGERS = ('', 'freeze', 'dry', 'rain')     # weather that brings an item up by itself
PAIR_TTL = 10 * 60

app = Flask(__name__, static_folder=None)


# --------------------------------------------------------------------------- database

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = get_db()
    # The May 2026 board kept one JSON blob here; it is left as it was.
    conn.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY DEFAULT 1, data TEXT NOT NULL, '
                 'updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)')
    conn.execute('''CREATE TABLE IF NOT EXISTS items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL DEFAULT 'do',
        title TEXT NOT NULL,
        notes TEXT,
        priority INTEGER NOT NULL DEFAULT 2,
        area TEXT,
        store TEXT,
        qty TEXT,
        due_date TEXT,
        repeat TEXT NOT NULL DEFAULT '',
        before_leave INTEGER NOT NULL DEFAULT 0,
        est_mins INTEGER,
        status TEXT NOT NULL DEFAULT 'open',
        review INTEGER NOT NULL DEFAULT 0,
        done_at TEXT,
        last_done TEXT,
        source TEXT NOT NULL DEFAULT 'app',
        source_id TEXT,
        created_at TEXT,
        updated_at TEXT)''')
    cols = {r[1] for r in conn.execute('PRAGMA table_info(items)')}
    if 'trigger' not in cols:
        conn.execute("ALTER TABLE items ADD COLUMN trigger TEXT NOT NULL DEFAULT ''")
    if 'miles_every' not in cols:       # truck maintenance by the miles the BHS app's GPS records
        conn.execute('ALTER TABLE items ADD COLUMN miles_every INTEGER')
        conn.execute('ALTER TABLE items ADD COLUMN miles_last REAL')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_items_status ON items(status)')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_items_source ON items(source, source_id) '
                 'WHERE source_id IS NOT NULL')
    conn.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)')
    push.ensure_schema(conn)
    conn.execute('CREATE TABLE IF NOT EXISTS pics (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, file TEXT NOT NULL, '
                 'created_at TEXT)')
    conn.execute('''CREATE TABLE IF NOT EXISTS tv_devices (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created_at TEXT, last_seen TEXT,
        revoked INTEGER NOT NULL DEFAULT 0)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS tv_pairings (
        pair_id TEXT PRIMARY KEY, code TEXT NOT NULL, secret_hash TEXT NOT NULL, created_at REAL NOT NULL,
        device_id INTEGER)''')
    assistant.ensure_tables(conn)
    conn.commit()
    conn.close()


def now_local():
    return datetime.now(TZ)


def stamp():
    return now_local().isoformat(timespec='seconds')


# --------------------------------------------------------------------------- login

def _password():
    return (os.environ.get('BOARD_PASSWORD') or '').strip()


def login_on():
    return bool(_password())


def _signer():
    pw = _password()
    if not pw:
        return None
    key = hashlib.sha256(('board|' + (os.environ.get('BOARD_SECRET') or '') + '|' + pw).encode()).digest()
    return URLSafeTimedSerializer(key, salt='board-login-v1')


def set_login(resp, payload):
    s = _signer()
    if s:
        resp.set_cookie(COOKIE, s.dumps(payload), max_age=COOKIE_AGE, httponly=True, samesite='Lax',
                        secure=request.headers.get('X-Forwarded-Proto', request.scheme) == 'https', path='/')
    return resp


def who():
    """{'role': 'owner'} | {'role': 'tv', 'id', 'name'} | None."""
    if not login_on():
        return {'role': 'owner'}
    s = _signer()
    try:
        payload = s.loads(request.cookies.get(COOKIE) or '', max_age=COOKIE_AGE)
    except (BadSignature, SignatureExpired):
        payload = None
    if isinstance(payload, dict):
        if payload.get('u') == 'owner':
            return {'role': 'owner'}
        if payload.get('u') == 'tv':
            conn = get_db()
            try:
                row = conn.execute('SELECT * FROM tv_devices WHERE id = ? AND revoked = 0',
                                   (int(payload.get('id') or 0),)).fetchone()
                if row:
                    if (row['last_seen'] or '')[:16] != stamp()[:16]:
                        conn.execute('UPDATE tv_devices SET last_seen = ? WHERE id = ?', (stamp(), row['id']))
                        conn.commit()
                    return {'role': 'tv', 'id': row['id'], 'name': row['name']}
            finally:
                conn.close()
    token = (os.environ.get('BOARD_API_TOKEN') or '').strip()       # scripts and Claude sessions
    sent = request.headers.get('Authorization', '')
    if token and sent.lower().startswith('bearer ') and hmac.compare_digest(sent[7:].strip(), token):
        return {'role': 'owner'}
    return None


OPEN_API = ('/api/login', '/api/logout', '/api/me', '/api/pair/start', '/api/pair/poll', '/api/diag')
# What a paired TV may call. It can read the board and tick things off; it cannot delete,
# change settings or connect another TV.
TV_ALLOWED = (('GET', '/api/board'), ('GET', '/api/items'), ('POST', '/api/items'), ('POST', '/api/quick'), ('GET', '/api/pics'),
              ('POST', '/api/assistant'), ('POST', '/api/assistant/undo'), ('GET', '/api/assistant/history'),
              ('GET', '/api/brief'), ('POST', '/api/tv/log'), ('GET', '/api/plan'))
TV_DONE = re.compile(r'^/api/items/\d+/(done|undo-repeat)$')
TV_EDIT = re.compile(r'^/api/items/\d+$')     # the TV may change an item (priority, date, leaving list), not delete it
TV_PIC = re.compile(r'^/api/pics/\d+/(file|show)$')


@app.before_request
def gate():
    path = request.path
    if not path.startswith('/api/') or path in OPEN_API or request.method == 'OPTIONS':
        return None
    p = who()
    if not p:
        r = jsonify({'error': 'login required'})
        r.status_code = 401
        r.headers['X-Login-Required'] = '1'
        return r
    if p['role'] == 'tv' and not ((request.method, path) in TV_ALLOWED
                                  or (request.method == 'POST' and TV_DONE.match(path))
                                  or TV_PIC.match(path)
                                  or (request.method == 'PUT' and TV_EDIT.match(path))
                                  or (request.method == 'POST' and path == '/api/settings')):
        return bad('The TV can only show the board and tick things off. Do that on the phone.', 403)
    g.who = p
    return None


@app.after_request
def no_store(resp):
    if request.path.startswith('/api/'):
        resp.headers['Cache-Control'] = 'no-store'
    return resp


def bad(msg, code=400):
    r = jsonify({'error': msg})
    r.status_code = code
    return r


_fails = {}


@app.route('/api/login', methods=['POST'])
def login():
    if not login_on():
        return jsonify({'ok': True, 'login': False})
    ip = request.headers.get('X-Forwarded-For', request.remote_addr or '').split(',')[0].strip()
    n, t = _fails.get(ip, (0, 0))
    if n >= 10 and _time.time() - t < 600:
        return bad('Too many wrong tries. Wait ten minutes.', 429)
    # Phones capitalize the first letter and copying brings spaces: neither should lock him out.
    pw = str((request.get_json(silent=True) or {}).get('password') or '').strip().lower()
    if pw and hmac.compare_digest(pw.encode(), _password().lower().encode()):
        _fails.pop(ip, None)
        return set_login(jsonify({'ok': True}), {'u': 'owner'})
    _fails[ip] = (n + 1, _time.time())
    _time.sleep(1)
    return bad('That password is not right.', 401)


@app.route('/api/logout', methods=['POST'])
def logout():
    r = jsonify({'ok': True})
    r.delete_cookie(COOKIE, path='/')
    return r


@app.route('/api/me')
def me():
    p = who()
    return jsonify({'login': login_on(), 'signed_in': bool(p), 'role': p and p['role'],
                    'tv': p.get('name') if p and p['role'] == 'tv' else None})


# --------------------------------------------------------------------------- items

STORE_WORDS = {
    'autozone': 'AutoZone', 'oreilly': "O'Reilly", "o'reilly": "O'Reilly", 'napa': 'NAPA',
    'lowes': "Lowe's", "lowe's": "Lowe's", 'homedepot': 'Home Depot', 'hd': 'Home Depot', 'depot': 'Home Depot',
    'walmart': 'Walmart', 'amazon': 'Amazon', 'ace': 'Ace', 'harps': "Harp's", "harp's": "Harp's",
    'tractorsupply': 'Tractor Supply', 'tsc': 'Tractor Supply', 'rockauto': 'RockAuto',
    'dollargeneral': 'Dollar General', 'dg': 'Dollar General', 'aldi': 'Aldi', 'sams': "Sam's Club",
}


SPOKEN_STORES = {
    'autozone': 'AutoZone', 'auto zone': 'AutoZone', "o'reilly": "O'Reilly", 'oreilly': "O'Reilly", "o'reilly's": "O'Reilly",
    'oreillys': "O'Reilly", 'napa': 'NAPA', "lowe's": "Lowe's", 'lowes': "Lowe's", 'home depot': 'Home Depot',
    'walmart': 'Walmart', 'wal-mart': 'Walmart', 'amazon': 'Amazon', 'ace': 'Ace', 'ace hardware': 'Ace',
    "harp's": "Harp's", 'harps': "Harp's", 'tractor supply': 'Tractor Supply', 'rockauto': 'RockAuto', 'rock auto': 'RockAuto',
    'dollar general': 'Dollar General', 'aldi': 'Aldi', "sam's": "Sam's Club", "sam's club": "Sam's Club", 'sams club': "Sam's Club",
    'harbor freight': 'Harbor Freight', 'menards': 'Menards', 'atwoods': 'Atwoods', "atwood's": 'Atwoods',
}
NUMBER_WORDS = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8,
                'nine': 9, 'ten': 10, 'twelve': 12, 'a couple': 2, 'couple': 2, 'a dozen': 12, 'dozen': 12}


def clean(data, partial=False):
    out = {}
    if 'kind' in data or not partial:
        k = str(data.get('kind') or 'do').strip().lower()
        if k not in KINDS:
            raise ValueError('kind is "do" or "buy"')
        out['kind'] = k
    if 'title' in data or not partial:
        t = re.sub(r'\s+', ' ', str(data.get('title') or '')).strip()
        if not t:
            raise ValueError('Say what it is')
        out['title'] = t[:200]
    if 'priority' in data or not partial:
        try:
            out['priority'] = min(3, max(1, int(data.get('priority') or 2)))
        except (TypeError, ValueError):
            raise ValueError('priority is 1 (now), 2 (soon) or 3 (someday)')
    if 'area' in data:
        a = str(data.get('area') or '').strip()
        out['area'] = next((x for x in AREAS if x.lower() == a.lower()), a[:30].title() or None)
    if 'store' in data:
        s = str(data.get('store') or '').strip()
        out['store'] = STORE_WORDS.get(s.lower().replace(' ', ''), s[:60]) or None
    for key, n in (('notes', 3000), ('qty', 30)):
        if key in data:
            out[key] = str(data.get(key) or '').strip()[:n] or None
    if 'due_date' in data:
        v = str(data.get('due_date') or '').strip()[:10]
        if v:
            try:
                date.fromisoformat(v)
            except ValueError:
                raise ValueError('due_date is YYYY-MM-DD')
        out['due_date'] = v or None
    if 'repeat' in data:
        r = str(data.get('repeat') or '').strip().lower()
        if r not in REPEATS:
            raise ValueError('repeat is weekly, monthly, quarterly or yearly')
        out['repeat'] = r
    if 'miles_every' in data:
        try:
            m = int(float(data.get('miles_every'))) if data.get('miles_every') not in (None, '') else None
        except (TypeError, ValueError):
            raise ValueError('miles_every is a number of miles')
        out['miles_every'] = m if m and m > 0 else None
    if 'trigger' in data:
        t = str(data.get('trigger') or '').strip().lower()
        if t not in TRIGGERS:
            raise ValueError('trigger is freeze, dry or rain')
        out['trigger'] = t
    if 'est_mins' in data:
        try:
            out['est_mins'] = max(0, int(data.get('est_mins'))) if data.get('est_mins') not in (None, '') else None
        except (TypeError, ValueError):
            raise ValueError('est_mins is a number of minutes')
    for flag in ('before_leave', 'review'):
        if flag in data:
            out[flag] = 1 if data.get(flag) in (True, 1, '1', 'true', 'yes') else 0
    return out


_BUY = re.compile(r'^(buy|get|pick up|grab|order|need)\b[:,]?\s*', re.I)
_DO = re.compile(r'^(do|todo|to do|task)\b[:,]?\s*', re.I)
_DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']


def parse_quick(text, today=None):
    """One line typed or said -> an item. Small and predictable:
      "buy 2 brake pads @autozone !"         buy, qty 2, AutoZone, now
      "pay the propane bill monthly friday"  do, repeats monthly, due Friday
      "winterize crawlspace door #home ~"    do, Home, someday
      !  now     ~ or someday  someday     ^ or "before I leave"  on the leaving list
      #area   @store   today / tomorrow / a weekday   weekly / monthly / yearly
    """
    today = today or now_local().date()
    t = ' ' + re.sub(r'\s+', ' ', str(text or '')).strip() + ' '
    item = {'kind': 'do', 'priority': 2}

    def take(pattern, flags=re.I):
        nonlocal t
        m = re.search(pattern, t, flags)
        if m:
            t = t[:m.start()] + ' ' + t[m.end():]
        return m

    # Said out loud: "... at AutoZone", "from Home Depot" (a store it knows), "two" -> 2.
    spoken = r"\s(?:at|from)\s+(the\s+)?(" + '|'.join(sorted({re.escape(k) for k in SPOKEN_STORES}, key=len, reverse=True)) + r")(?=\s|$)"
    m = re.search(spoken, t, re.I)
    if m and '@' not in t:
        item['store'] = SPOKEN_STORES[m.group(2).lower()]
        item['kind'] = 'buy'
        t = t[:m.start()] + ' ' + t[m.end():]
    m = take(r'\s@([\w\'.-]+)')
    if m:
        raw = m.group(1)
        item['store'] = STORE_WORDS.get(raw.lower().replace('.', ''), raw.replace('_', ' ').replace('-', ' ').title())
        item['kind'] = 'buy'
    m = take(r'\s#(\w+)')
    if m:
        item['area'] = m.group(1)
    if take(r'\s!{1,3}(?=\s)') or take(r'\b(urgent|asap)\b'):
        item['priority'] = 1
    if take(r'\s~(?=\s)') or take(r'\bsomeday\b'):
        item['priority'] = 3
    if take(r'\s\^(?=\s)') or take(r'\bbefore i (leave|go)\b'):
        item['before_leave'] = 1
    m = take(r'\bevery\s+([\d,]+)\s*(k\b|thousand\s+)?\s*(mi|miles)\b')
    if m:
        n = int(m.group(1).replace(',', ''))
        item['miles_every'] = n * 1000 if (m.group(2) or (n < 100)) else n
    m = take(r'\b(every week|weekly|every month|monthly|every quarter|quarterly|every year|yearly|annually)\b')
    if m:
        w = m.group(1).lower()
        item['repeat'] = ('weekly' if 'week' in w else 'monthly' if 'month' in w
                          else 'quarterly' if 'quarter' in w else 'yearly')
    if take(r'\b(before (the |a )?(first )?(freeze|frost)|when it freezes|freeze)\b'):
        item['trigger'] = 'freeze'
    elif take(r'\b(next |on a |when it.s )?(dry (day|weekend|spell)|when it.s dry)\b'):
        item['trigger'] = 'dry'
    elif take(r'\b(before (the |it )?rains?|before rain)\b'):
        item['trigger'] = 'rain'
    if take(r'\btoday\b'):
        item['due_date'] = today.isoformat()
    elif take(r'\btomorrow\b'):
        item['due_date'] = (today + timedelta(days=1)).isoformat()
    else:
        m = take(r'\b(by |on |this |next )?(' + '|'.join(_DAYS) + r')\b')
        if m:
            ahead = (_DAYS.index(m.group(2).lower()) - today.weekday()) % 7 or 7
            if (m.group(1) or '').strip().lower() == 'next' and ahead < 7:
                ahead += 7
            item['due_date'] = (today + timedelta(days=ahead)).isoformat()
    t = t.strip()
    if _BUY.match(t):
        item['kind'] = 'buy'
        t = _BUY.sub('', t, count=1)
    elif _DO.match(t):
        t = _DO.sub('', t, count=1)
    if item['kind'] == 'buy':
        m = re.match(r'^(\d+(?:\.\d+)?)\s*(?:x\s+)?(.+)$', t, re.I)
        if m:
            item['qty'], t = m.group(1), m.group(2)
        else:
            m = re.match(r'^(a couple of|a couple|couple of|a dozen|dozen|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\s+(.+)$', t, re.I)
            if m:
                w = m.group(1).lower().replace(' of', '')
                item['qty'], t = str(NUMBER_WORDS.get(w, 1)), m.group(2)
    title = re.sub(r'\s+', ' ', t).strip(' ,.-')
    item['title'] = title[:1].upper() + title[1:]
    if 'area' not in item and re.search(r'\b(pay|bill|bills|invoice|renew|tax|taxes|insurance)\b', title, re.I):
        item['area'] = 'Bills'
    return item


def next_due(due, repeat, today):
    """The next date a repeating item comes round, after it was done today."""
    base = date.fromisoformat(due) if due else today
    step = {'weekly': 7}.get(repeat)
    while True:
        if step:
            base = base + timedelta(days=step)
        else:
            months = {'monthly': 1, 'quarterly': 3, 'yearly': 12}[repeat]
            y, m = divmod(base.month - 1 + months, 12)
            y, m = base.year + y, m + 1
            for d in (base.day, 30, 29, 28):
                try:
                    base = date(y, m, d)
                    break
                except ValueError:
                    continue
        if base > today:
            return base.isoformat()


ORDER = "priority, CASE WHEN due_date IS NULL THEN 1 ELSE 0 END, due_date, id"


def list_items(conn, status='open'):
    if status == 'done':
        return rows(conn.execute("SELECT * FROM items WHERE status = 'done' ORDER BY done_at DESC LIMIT 200"))
    if status == 'all':
        return rows(conn.execute(f'SELECT * FROM items ORDER BY status, {ORDER} LIMIT 1000'))
    return rows(conn.execute(f"SELECT * FROM items WHERE status = 'open' ORDER BY {ORDER}"))


def add_item(conn, values, source='app', source_id=None):
    vals = clean(values)
    vals.update(source=source, created_at=stamp(), updated_at=stamp())
    if vals.get('miles_every'):
        vals['miles_last'] = miles_total(conn)
    if source_id:
        vals['source_id'] = str(source_id)
    cur = conn.execute(f"INSERT INTO items ({', '.join(vals)}) VALUES ({','.join('?' * len(vals))})",
                       list(vals.values()))
    conn.commit()
    return dict(conn.execute('SELECT * FROM items WHERE id = ?', (cur.lastrowid,)).fetchone())


def mark_done(conn, iid, done=True):
    row = conn.execute('SELECT * FROM items WHERE id = ?', (iid,)).fetchone()
    if not row:
        return None
    today = now_local().date()
    if done and row['miles_every'] and row['status'] == 'open':
        # Done at today's miles; it comes back by itself after the next stretch.
        was = row['miles_last']
        conn.execute('UPDATE items SET miles_last = ?, last_done = ?, updated_at = ? WHERE id = ?',
                     (miles_total(conn), stamp(), stamp(), iid))
        conn.commit()
        return {'miles': True, 'was_miles': was, 'next_in': row['miles_every']}
    if done and row['repeat'] and row['status'] == 'open':
        # A repeating item does not leave the list: it moves to its next date.
        nd = next_due(row['due_date'], row['repeat'], today)
        conn.execute('UPDATE items SET due_date = ?, last_done = ?, updated_at = ? WHERE id = ?',
                     (nd, stamp(), stamp(), iid))
        conn.commit()
        return {'repeat': row['repeat'], 'next_due': nd, 'was_due': row['due_date']}
    conn.execute('UPDATE items SET status = ?, done_at = ?, updated_at = ? WHERE id = ?',
                 ('done' if done else 'open', stamp() if done else None, stamp(), iid))
    conn.commit()
    return {}


@app.route('/api/items', methods=['GET'])
def items_get():
    status = request.args.get('status', 'open')
    conn = get_db()
    try:
        stores = [r[0] for r in conn.execute("SELECT store FROM items WHERE store IS NOT NULL AND store != '' "
                                             'GROUP BY store ORDER BY COUNT(*) DESC LIMIT 20')]
        return jsonify({'items': list_items(conn, status if status in ('open', 'done', 'all') else 'open'),
                        'theme': setting(conn, 'theme', 'graphite'),
                        'areas': list(AREAS), 'repeats': list(REPEATS), 'stores': stores})
    finally:
        conn.close()


@app.route('/api/items', methods=['POST'])
def items_add():
    conn = get_db()
    try:
        return jsonify({'ok': True, 'item': add_item(conn, request.get_json(silent=True) or {},
                                                     source='tv' if g.who['role'] == 'tv' else 'app')})
    except ValueError as e:
        return bad(str(e))
    finally:
        conn.close()


@app.route('/api/quick', methods=['POST'])
def items_quick():
    data = request.get_json(silent=True) or {}
    item = parse_quick(data.get('text'))
    for k in ('kind', 'priority', 'area', 'store', 'before_leave', 'due_date', 'repeat'):
        if data.get(k) not in (None, ''):
            item[k] = data[k]
    conn = get_db()
    try:
        return jsonify({'ok': True, 'item': add_item(conn, item)})
    except ValueError as e:
        return bad(str(e))
    finally:
        conn.close()


@app.route('/api/items/<int:iid>', methods=['PUT'])
def items_edit(iid):
    try:
        vals = clean(request.get_json(silent=True) or {}, partial=True)
    except ValueError as e:
        return bad(str(e))
    if not vals:
        return bad('Nothing to change')
    vals['updated_at'] = stamp()
    conn = get_db()
    try:
        cur = conn.execute(f"UPDATE items SET {', '.join(k + ' = ?' for k in vals)} WHERE id = ?",
                           list(vals.values()) + [iid])
        conn.commit()
        if not cur.rowcount:
            return bad('No such item', 404)
        return jsonify({'ok': True, 'item': dict(conn.execute('SELECT * FROM items WHERE id = ?', (iid,)).fetchone())})
    finally:
        conn.close()


@app.route('/api/items/<int:iid>/done', methods=['POST'])
def items_done(iid):
    done = (request.get_json(silent=True) or {}).get('done', True) not in (False, 0, '0', 'false')
    conn = get_db()
    try:
        out = mark_done(conn, iid, done)
        if out is None:
            return bad('No such item', 404)
        return jsonify({'ok': True, 'done': done, **out})
    finally:
        conn.close()


@app.route('/api/items/<int:iid>/undo-repeat', methods=['POST'])
def items_undo_repeat(iid):
    """Undo a tick on a repeating item: put its date back."""
    d = request.get_json(silent=True) or {}
    was = d.get('was_due')
    conn = get_db()
    try:
        if 'was_miles' in d:
            conn.execute('UPDATE items SET miles_last = ?, updated_at = ? WHERE id = ?', (d['was_miles'], stamp(), iid))
        else:
            conn.execute('UPDATE items SET due_date = ?, updated_at = ? WHERE id = ?', (was or None, stamp(), iid))
        conn.commit()
        return jsonify({'ok': True})
    finally:
        conn.close()


@app.route('/api/items/<int:iid>', methods=['DELETE'])
def items_delete(iid):
    conn = get_db()
    try:
        conn.execute('DELETE FROM items WHERE id = ?', (iid,))
        conn.commit()
        return jsonify({'ok': True})
    finally:
        conn.close()


@app.route('/api/import', methods=['POST'])
def items_import():
    """A batch of items from elsewhere (the May board, a Keep export). Each carries a source and a
    source_id, so sending the same batch twice adds nothing."""
    data = request.get_json(silent=True) or {}
    added, skipped, errors = 0, 0, []
    conn = get_db()
    try:
        for it in data.get('items') or []:
            src, sid = str(it.get('source') or 'import')[:30], it.get('source_id')
            if sid and conn.execute('SELECT 1 FROM items WHERE source = ? AND source_id = ?', (src, str(sid))).fetchone():
                skipped += 1
                continue
            try:
                add_item(conn, it, source=src, source_id=sid)
                added += 1
            except ValueError as e:
                errors.append(f"{it.get('title')!r}: {e}")
        return jsonify({'added': added, 'skipped': skipped, 'errors': errors[:20]})
    finally:
        conn.close()


# --------------------------------------------------------------------------- the TV's one answer

_wx = {'at': 0, 'data': None}
_wx_lock = threading.Lock()
WMO = {0: 'Clear', 1: 'Mostly clear', 2: 'Partly cloudy', 3: 'Cloudy', 45: 'Fog', 48: 'Fog',
       51: 'Light drizzle', 53: 'Drizzle', 55: 'Drizzle', 56: 'Freezing drizzle', 57: 'Freezing drizzle',
       61: 'Light rain', 63: 'Rain', 65: 'Heavy rain', 66: 'Freezing rain', 67: 'Freezing rain',
       71: 'Light snow', 73: 'Snow', 75: 'Heavy snow', 77: 'Snow', 80: 'Showers', 81: 'Showers',
       82: 'Heavy showers', 85: 'Snow showers', 86: 'Snow showers', 95: 'Storms', 96: 'Storms', 99: 'Storms'}


def weather():
    """Open-Meteo: free, no key. Cached 15 minutes; the last good answer if it cannot be reached."""
    with _wx_lock:
        if _wx['data'] and _time.time() - _wx['at'] < 900:
            return _wx['data']
    url = ('https://api.open-meteo.com/v1/forecast?latitude=%.4f&longitude=%.4f'
           '&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m'
           '&hourly=temperature_2m,precipitation_probability,weather_code'
           '&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code,sunset'
           '&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=America%%2FChicago&forecast_days=7') % HOME
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            raw = json.loads(r.read().decode())
        cur, d, h = raw['current'], raw['daily'], raw['hourly']
        now_h = now_local().strftime('%Y-%m-%dT%H:00')
        i0 = h['time'].index(now_h) if now_h in h['time'] else 0
        data = {
            'temp': round(cur['temperature_2m']), 'feels': round(cur['apparent_temperature']),
            'sky': WMO.get(cur['weather_code'], ''), 'wind': round(cur['wind_speed_10m']),
            'high': round(d['temperature_2m_max'][0]), 'low': round(d['temperature_2m_min'][0]),
            'rain': d['precipitation_probability_max'][0], 'sunset': (d.get('sunset') or [''])[0][11:16],
            'days': [{'date': d['time'][k], 'day': datetime.fromisoformat(d['time'][k]).strftime('%a'),
                      'high': round(d['temperature_2m_max'][k]), 'low': round(d['temperature_2m_min'][k]),
                      'rain': d['precipitation_probability_max'][k], 'sky': WMO.get(d['weather_code'][k], '')}
                     for k in range(len(d['time']))],
            'tomorrow': {'high': round(d['temperature_2m_max'][1]), 'low': round(d['temperature_2m_min'][1]),
                         'rain': d['precipitation_probability_max'][1], 'sky': WMO.get(d['weather_code'][1], '')},
            'hours': [{'t': h['time'][i][11:16], 'temp': round(h['temperature_2m'][i]),
                       'rain': h['precipitation_probability'][i], 'sky': WMO.get(h['weather_code'][i], '')}
                      for i in range(i0, min(i0 + 15, len(h['time'])), 3)],
        }
    except Exception:
        return _wx['data']
    with _wx_lock:
        _wx['data'], _wx['at'] = data, _time.time()
    return data


def trigger_hits(w):
    """Which weather triggers are on right now, with the reason in words."""
    hits = {}
    days = (w or {}).get('days') or []
    for d in days[:3]:
        if d['low'] is not None and d['low'] <= 32:
            hits['freeze'] = f"Freeze {('tonight' if d is days[0] else d['day'])} ({d['low']}°)"
            break
    for d in days[1:3]:
        if d['rain'] is not None and d['rain'] >= 60:
            hits['rain'] = f"Rain {('tomorrow' if d is days[1] else d['day'])} ({d['rain']}%)"
            break
    dry = [d for d in days[:5] if (d['rain'] or 0) < 25 and (d['high'] or 0) >= 40]
    if dry:
        weekend = [d for d in dry if d['day'] in ('Sat', 'Sun')]
        d = (weekend or dry)[0]
        hits['dry'] = f"Dry {('today' if d is days[0] else d['day'])}, {d['high']}°"
    return hits


def board_items(conn, w=None):
    """Open items on the board (not the review pile), each with trigger_hit when the weather or the
    truck's miles brought it up. One rule for the TV and for the phone reminders."""
    items = [i for i in list_items(conn, 'open') if not i['review']]
    hits = trigger_hits(w if w is not None else weather())
    mt = miles_total(conn)
    for i in items:
        if i.get('trigger') and i['trigger'] in hits:
            i['trigger_hit'] = hits[i['trigger']]
        ms = miles_status(i, mt)
        if ms:
            i['trigger_hit'] = ms
    return items


@app.route('/api/board')
def board():
    conn = get_db()
    try:
        done_today = rows(conn.execute(
            "SELECT id, kind, title FROM items WHERE (status = 'done' AND substr(done_at, 1, 10) = ?) "
            'OR substr(last_done, 1, 10) = ? ORDER BY COALESCE(done_at, last_done) DESC LIMIT 30',
            (now_local().date().isoformat(),) * 2))
        review = conn.execute("SELECT COUNT(*) FROM items WHERE status = 'open' AND review = 1").fetchone()[0]
        cal_url = setting(conn, 'calendar_url', '')
        cal_ignore = setting(conn, 'calendar_ignore', CAL_IGNORE_DEFAULT)
        layout = tv_layout(conn)
        theme = setting(conn, 'theme', 'graphite')
        week_ago = (now_local() - timedelta(days=7)).isoformat(timespec='seconds')
        done_week = rows(conn.execute(
            "SELECT id, kind, title, COALESCE(done_at, last_done) AS at FROM items "
            "WHERE (status = 'done' AND done_at >= ?) OR last_done >= ? "
            'ORDER BY COALESCE(done_at, last_done) DESC LIMIT 100', (week_ago, week_ago)))
    finally:
        conn.close()
    events, cal_err = calendar_events(cal_url, cal_ignore) if cal_url else (None, None)
    w = weather()
    conn2 = get_db()
    try:
        items = board_items(conn2, w)
        plan_now = assistant.todays_plan(sys.modules[__name__], conn2)
    finally:
        conn2.close()
    return jsonify({'now': stamp(), 'today': now_local().date().isoformat(), 'weather': w,
                    'assistant': assistant.enabled(), 'plan': plan_now,
                    'calendar': events, 'calendar_error': cal_err, 'calendar_linked': bool(cal_url),
                    'items': items, 'done_today': done_today, 'done_week': done_week, 'layout': layout, 'theme': theme, 'review_waiting': review,
                    'tv': g.who.get('name') if g.who['role'] == 'tv' else None})


# --------------------------------------------------------------------------- Google Calendar (read only)
# The calendar's "secret address in iCal format" (Google Calendar -> Settings -> the calendar ->
# Integrate calendar). Read only, no Google sign-in, nothing written back. Kept in the database,
# never in this public repo.

def setting(conn, key, default=None):
    row = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
    return row[0] if row else default


def set_setting(conn, key, value):
    conn.execute('INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                 (key, value))
    conn.commit()


_cal = {'url': None, 'at': 0, 'events': None, 'error': None}
_cal_lock = threading.Lock()
CAL_IGNORE_DEFAULT = 'unavailable, blocked time, busy'


def calendar_events(url, ignore, days=7):
    """Events from now to `days` ahead, cached 10 minutes. (events, error)."""
    with _cal_lock:
        if _cal['url'] == url and _time.time() - _cal['at'] < 600:
            return _cal['events'], _cal['error']
    events, err = [], None
    try:
        import icalendar
        import recurring_ical_events
        req = urllib.request.Request(url.replace('webcal://', 'https://'), headers={'User-Agent': 'ActionBoard/1'})
        with urllib.request.urlopen(req, timeout=8) as r:
            cal = icalendar.Calendar.from_ical(r.read())
        start = datetime(now_local().year, now_local().month, now_local().day, tzinfo=TZ)
        skip = [w.strip().lower() for w in (ignore or '').split(',') if w.strip()]
        for ev in recurring_ical_events.of(cal).between(start, start + timedelta(days=days + 1)):
            title = str(ev.get('SUMMARY') or '').strip()
            if not title or any(w in title.lower() for w in skip):
                continue
            s, e = ev.get('DTSTART').dt, ev.get('DTEND').dt if ev.get('DTEND') else None
            all_day = not isinstance(s, datetime)
            if all_day:
                sd = s
                st = None
            else:
                st = (s if s.tzinfo else s.replace(tzinfo=TZ)).astimezone(TZ)
                sd = st.date()
                if e is not None and isinstance(e, datetime):
                    en = (e if e.tzinfo else e.replace(tzinfo=TZ)).astimezone(TZ)
                    if en < now_local():
                        continue
            events.append({'date': sd.isoformat(), 'time': st.strftime('%-I:%M %p') if st else None,
                           'sort': st.isoformat() if st else sd.isoformat(), 'title': title[:120],
                           'where': str(ev.get('LOCATION') or '').strip()[:120] or None, 'all_day': all_day})
        events.sort(key=lambda x: (x['date'], not x['all_day'], x['sort']))
    except Exception as ex:
        err = f'Could not read the calendar ({ex.__class__.__name__})'
        events = _cal['events'] if _cal['url'] == url else None
    with _cal_lock:
        _cal.update(url=url, at=_time.time(), events=events, error=err)
    return events, err


# The TV screen, arranged by Brian on the phone (Settings -> Arrange the TV). Each panel: shown or not,
# which column (1-4) or the bottom strip, and a size (1 small, 2 medium, 3 large). Panels in one column
# stack in list order.
THEMES = ('graphite', 'workshop', 'lake', 'forest', 'blueprint', 'sunrise')
PANELS = ('clock', 'leave', 'today', 'todo', 'buy', 'done', 'week')
DEFAULT_LAYOUT = {
    'header': {'clock': True, 'weather': True, 'hours': True},
    'text': 'normal', 'night': True,
    'motion': {'float': True, 'lava': True, 'shuffle': False, 'speed': 'normal'},
    'panels': [
        {'id': 'leave', 'on': True, 'col': 1, 'size': 2},
        {'id': 'today', 'on': True, 'col': 1, 'size': 2},
        {'id': 'todo', 'on': True, 'col': 2, 'size': 3},
        {'id': 'buy', 'on': True, 'col': 3, 'size': 2},
        {'id': 'done', 'on': False, 'col': 3, 'size': 1},
        {'id': 'week', 'on': False, 'col': 'bottom', 'size': 2},
        {'id': 'clock', 'on': False, 'col': 1, 'size': 2},
    ],
}


def clean_layout(raw):
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raise ValueError('layout is an object')
    h = raw.get('header') or {}
    out = {'header': {k: bool(h.get(k, True)) for k in ('clock', 'weather', 'hours')},
           'text': raw.get('text') if raw.get('text') in ('small', 'normal', 'large', 'huge') else 'normal',
           'night': bool(raw.get('night', True)), 'panels': []}
    m = raw.get('motion') if isinstance(raw.get('motion'), dict) else DEFAULT_LAYOUT['motion']
    out['motion'] = {k: bool(m.get(k, DEFAULT_LAYOUT['motion'][k])) for k in ('float', 'lava', 'shuffle')}
    out['motion']['speed'] = m.get('speed') if m.get('speed') in ('slow', 'normal', 'fast') else 'normal'
    seen = set()
    for p in raw.get('panels') or []:
        pid = p.get('id')
        if pid not in PANELS or pid in seen:
            continue
        seen.add(pid)
        col = p.get('col')
        col = 'bottom' if col == 'bottom' else min(4, max(1, int(col or 1)))
        out['panels'].append({'id': pid, 'on': bool(p.get('on')), 'col': col,
                              'size': min(3, max(1, int(p.get('size') or 2)))})
    for p in DEFAULT_LAYOUT['panels']:
        if p['id'] not in seen:
            out['panels'].append(dict(p, on=False))
    return out


def tv_layout(conn):
    try:
        return clean_layout(setting(conn, 'tv_layout') or DEFAULT_LAYOUT)
    except (ValueError, TypeError):
        return clean_layout(DEFAULT_LAYOUT)


@app.route('/api/settings', methods=['GET', 'POST'])
def settings_route():
    if g.who['role'] == 'tv':
        # From the couch: the look and the layout only; the calendar link stays on the phone.
        data = request.get_json(silent=True) or {}
        if request.method != 'POST' or set(data) - {'theme', 'tv_layout'}:
            return bad('Change that on the phone', 403)
    elif g.who['role'] != 'owner':
        return bad('Phone only', 403)
    conn = get_db()
    try:
        if request.method == 'POST':
            data = request.get_json(silent=True) or {}
            if 'calendar_url' in data:
                u = str(data.get('calendar_url') or '').strip()
                if u and not re.match(r'^(https|webcal)://', u, re.I):
                    return bad('Paste the address that starts with https://calendar.google.com/...')
                set_setting(conn, 'calendar_url', u)
                _cal['at'] = 0
            if 'tv_layout' in data:
                try:
                    lay = DEFAULT_LAYOUT if data['tv_layout'] in (None, 'default') else data['tv_layout']
                    set_setting(conn, 'tv_layout', json.dumps(clean_layout(lay)))
                except (ValueError, TypeError) as e:
                    return bad(f'That layout could not be read ({e})')
            if 'theme' in data:
                if data['theme'] not in THEMES:
                    return bad('Unknown theme')
                set_setting(conn, 'theme', data['theme'])
            if 'calendar_ignore' in data:
                set_setting(conn, 'calendar_ignore', str(data.get('calendar_ignore') or '')[:300])
                _cal['at'] = 0
        url = setting(conn, 'calendar_url', '')
        return jsonify({'theme': setting(conn, 'theme', 'graphite'), 'themes': list(THEMES), 'tv_layout': tv_layout(conn), 'default_layout': DEFAULT_LAYOUT,
                        'calendar_linked': bool(url),
                        'calendar_hint': (url[:38] + '...') if url else '',
                        'calendar_ignore': setting(conn, 'calendar_ignore', CAL_IGNORE_DEFAULT)})
    finally:
        conn.close()


# --------------------------------------------------------------------------- connecting a TV

def _h(s):
    return hashlib.sha256(('board-tv|' + s).encode()).hexdigest()


@app.route('/api/pair/start', methods=['POST'])
def pair_start():
    if not login_on():
        return jsonify({'open': True})        # no login yet: the TV just shows the board
    conn = get_db()
    try:
        conn.execute('DELETE FROM tv_pairings WHERE created_at < ?', (_time.time() - PAIR_TTL,))
        if conn.execute('SELECT COUNT(*) FROM tv_pairings WHERE device_id IS NULL').fetchone()[0] >= 30:
            conn.commit()
            return bad('Too many TVs waiting for a code. Try again in a few minutes.', 429)
        taken = {r[0] for r in conn.execute('SELECT code FROM tv_pairings')}
        code = next(c for c in (f'{secrets.randbelow(1000000):06d}' for _ in range(100)) if c not in taken)
        pair_id, secret = secrets.token_urlsafe(12), secrets.token_urlsafe(24)
        conn.execute('INSERT INTO tv_pairings (pair_id, code, secret_hash, created_at) VALUES (?, ?, ?, ?)',
                     (pair_id, code, _h(secret), _time.time()))
        conn.commit()
        return jsonify({'pair_id': pair_id, 'secret': secret, 'code': code, 'expires_in': PAIR_TTL})
    finally:
        conn.close()


@app.route('/api/pair/poll', methods=['POST'])
def pair_poll():
    data = request.get_json(silent=True) or {}
    conn = get_db()
    try:
        row = conn.execute('SELECT * FROM tv_pairings WHERE pair_id = ?', (str(data.get('pair_id') or ''),)).fetchone()
        if (not row or _time.time() - row['created_at'] > PAIR_TTL
                or not hmac.compare_digest(row['secret_hash'], _h(str(data.get('secret') or '')))):
            return jsonify({'paired': False, 'expired': True})
        if not row['device_id']:
            return jsonify({'paired': False})
        conn.execute('DELETE FROM tv_pairings WHERE pair_id = ?', (row['pair_id'],))
        conn.commit()
        return set_login(jsonify({'paired': True}), {'u': 'tv', 'id': row['device_id']})
    finally:
        conn.close()


# ---- a read-only check of the TV, run from the laptop (static/apps/tv-check.ps1), sends its report here.
# Open only with a short code made for that one check (POST /api/diag/code, owner), good for 48 hours.
DIAG_DIR = os.path.join(DATA_DIR, 'diag')


@app.route('/api/diag/code', methods=['POST'])
def diag_code():
    if g.who['role'] != 'owner':
        return bad('Owner only', 403)
    code = secrets.token_hex(4)
    conn = get_db()
    try:
        set_setting(conn, 'diag_code', code)
        set_setting(conn, 'diag_until', str(_time.time() + 48 * 3600))
    finally:
        conn.close()
    return jsonify({'code': code, 'valid_hours': 48})


@app.route('/api/diag', methods=['GET', 'POST'])
def diag():
    if request.method == 'GET':
        p = who()
        if not p or p['role'] != 'owner':
            return bad('Owner only', 403)
        os.makedirs(DIAG_DIR, exist_ok=True)
        names = sorted(os.listdir(DIAG_DIR))[-10:]
        latest = open(os.path.join(DIAG_DIR, names[-1]), encoding='utf-8').read() if names else ''
        return jsonify({'reports': names, 'latest': latest})
    d = request.get_json(silent=True) or {}
    conn = get_db()
    try:
        code, until = setting(conn, 'diag_code', ''), float(setting(conn, 'diag_until', '0') or 0)
    finally:
        conn.close()
    if not code or _time.time() > until or not hmac.compare_digest(str(d.get('code') or ''), code):
        return bad('That check code is not valid (ask Claude for a new one).', 403)
    text = str(d.get('text') or '')[:400000]
    os.makedirs(DIAG_DIR, exist_ok=True)
    name = now_local().strftime('%Y%m%d-%H%M%S') + '.txt'
    with open(os.path.join(DIAG_DIR, name), 'w', encoding='utf-8') as f:
        f.write(text)
    for old in sorted(os.listdir(DIAG_DIR))[:-10]:
        try:
            os.remove(os.path.join(DIAG_DIR, old))
        except OSError:
            pass
    print(f'[diag] TV check received: {name}, {len(text)} characters', flush=True)
    return jsonify({'ok': True, 'saved': name})


@app.route('/api/tv/log', methods=['POST'])
def tv_log():
    """One line from the TV app (voice and window steps), printed to the Railway log as [tv] ..."""
    line = str((request.get_json(silent=True) or {}).get('line') or '')[:400].replace('\n', ' ')
    print(f"[tv] {g.who.get('name') or g.who['role']}: {line}", flush=True)
    return jsonify({'ok': True})


@app.route('/api/tv/approve', methods=['POST'])
def tv_approve():
    data = request.get_json(silent=True) or {}
    code = re.sub(r'\D', '', str(data.get('code') or ''))
    conn = get_db()
    try:
        row = conn.execute('SELECT * FROM tv_pairings WHERE code = ? AND device_id IS NULL AND created_at > ?',
                           (code, _time.time() - PAIR_TTL)).fetchone()
        if not row:
            return bad('That code is not on a TV right now. Check the number, or reopen the TV app for a new one.', 404)
        cur = conn.execute('INSERT INTO tv_devices (name, created_at) VALUES (?, ?)',
                           ((str(data.get('name') or '').strip() or 'TV')[:40], stamp()))
        conn.execute('UPDATE tv_pairings SET device_id = ? WHERE pair_id = ?', (cur.lastrowid, row['pair_id']))
        conn.commit()
        return jsonify({'ok': True, 'device_id': cur.lastrowid})
    finally:
        conn.close()


@app.route('/api/tv/devices')
def tv_devices():
    conn = get_db()
    try:
        return jsonify({'devices': rows(conn.execute(
            'SELECT id, name, created_at, last_seen FROM tv_devices WHERE revoked = 0 ORDER BY id'))})
    finally:
        conn.close()


@app.route('/api/tv/devices/<int:did>/revoke', methods=['POST'])
def tv_revoke(did):
    conn = get_db()
    try:
        conn.execute('UPDATE tv_devices SET revoked = 1 WHERE id = ?', (did,))
        conn.commit()
        return jsonify({'ok': True})
    finally:
        conn.close()


# --------------------------------------------------------------------------- from the BHS app (api/board_link.py there)
# The BHS app sends what it already knows; the board decides what that means. Bearer BOARD_API_TOKEN only.

def miles_total(conn):
    try:
        return float(setting(conn, 'miles_total', '0') or 0)
    except ValueError:
        return 0.0


def miles_status(i, total):
    """'4,850 of 5,000 mi' once an item is within 10% of due, else None."""
    if not i.get('miles_every'):
        return None
    since = max(0.0, total - (i.get('miles_last') or 0))
    if since < i['miles_every'] * 0.9:
        return None
    return f"{since:,.0f} of {i['miles_every']:,} mi"


def _wordset(s):
    s = re.sub(r"[^a-z0-9 ]", ' ', (s or '').lower().replace("'", ''))
    stop = {'the', 'and', 'for', 'with', 'pack', 'each', 'inch', 'ft', 'pc', 'pcs', 'buy', 'get', 'new'}
    return {w.rstrip('s') for w in s.split() if len(w) > 2 and w not in stop}


def _bearer_only():
    tok = (os.environ.get('BOARD_API_TOKEN') or '').strip()
    sent = request.headers.get('Authorization', '')
    return bool(tok) and sent.lower().startswith('bearer ') and hmac.compare_digest(sent[7:].strip(), tok)


@app.route('/api/hooks/purchase', methods=['POST'])
def hook_purchase():
    """A receipt (store + item names) ticks off buy items it names; a bank alert (merchant) ticks off a
    bill that names the merchant. Conservative: a word has to match, never just the store."""
    if not _bearer_only():
        return bad('BHS app token only', 403)
    d = request.get_json(silent=True) or {}
    merchant, items = str(d.get('merchant') or ''), [str(x) for x in (d.get('items') or [])][:80]
    mwords = _wordset(merchant.replace('-', ''))
    conn = get_db()
    ticked = []
    try:
        for it in list_items(conn, 'open'):
            title_w = _wordset(it['title'])
            if not title_w:
                continue
            hit = False
            if it['kind'] == 'buy' and items:
                store_ok = not it.get('store') or bool(_wordset(it['store'].replace('-', '')) & mwords)
                for line in items:
                    lw = _wordset(line)
                    if store_ok and lw and (title_w <= lw or len(title_w & lw) >= max(1, min(2, len(title_w)))):
                        hit = True
                        break
            elif it['kind'] == 'do' and not items and mwords:
                is_bill = (it.get('area') or '').lower() == 'bills' or re.search(r'\b(pay|bill)\b', it['title'], re.I)
                hit = bool(is_bill and (title_w & mwords))
            if hit:
                r = mark_done(conn, it['id'], True) or {}
                note = f"Ticked by your {d.get('source') or 'purchase'}: {merchant}".strip()
                conn.execute("UPDATE items SET notes = TRIM(COALESCE(notes, '') || ' ' || ?) WHERE id = ?",
                             (f"[{now_local():%b %-d}] {note}", it['id']))
                conn.commit()
                ticked.append({'id': it['id'], 'title': it['title'], **{k: v for k, v in r.items() if k == 'next_due'}})
        return jsonify({'ticked': ticked})
    finally:
        conn.close()


@app.route('/api/hooks/miles', methods=['POST'])
def hook_miles():
    if not _bearer_only():
        return bad('BHS app token only', 403)
    d = request.get_json(silent=True) or {}
    try:
        total = float(d.get('total'))
    except (TypeError, ValueError):
        return bad('total is a number of miles')
    conn = get_db()
    try:
        set_setting(conn, 'miles_total', str(round(total, 1)))
        set_setting(conn, 'miles_as_of', str(d.get('as_of') or stamp()))
        # Items made before the first figure arrived start counting from it.
        conn.execute('UPDATE items SET miles_last = ? WHERE miles_every IS NOT NULL AND miles_last IS NULL', (total,))
        conn.commit()
        return jsonify({'ok': True})
    finally:
        conn.close()


# --------------------------------------------------------------------------- the assistant
@app.route('/api/assistant', methods=['POST'])
def assistant_ask():
    data = request.get_json(silent=True) or {}
    msg = str(data.get('message') or '').strip()[:2000]
    if not msg:
        return bad('Say something first')
    conn = get_db()
    try:
        out = assistant.ask(sys.modules[__name__], conn, msg, source='TV' if g.who['role'] == 'tv' else 'phone')
        return jsonify(out)
    except RuntimeError as e:
        return bad(str(e), 503)
    finally:
        conn.close()


@app.route('/api/assistant/undo', methods=['POST'])
def assistant_undo():
    conn = get_db()
    try:
        assistant.undo(sys.modules[__name__], conn, (request.get_json(silent=True) or {}).get('changes') or [])
        return jsonify({'ok': True})
    finally:
        conn.close()


@app.route('/api/assistant/history')
def assistant_history():
    conn = get_db()
    try:
        return jsonify({'enabled': assistant.enabled(), 'turns': rows(conn.execute(
            "SELECT role, text, at FROM chat WHERE kind = 'chat' ORDER BY id DESC LIMIT 40"))[::-1]})
    finally:
        conn.close()


@app.route('/api/brief')
def morning_brief():
    conn = get_db()
    try:
        return jsonify({'brief': assistant.brief(sys.modules[__name__], conn)})
    except RuntimeError as e:
        return bad(str(e), 503)
    finally:
        conn.close()


# --------------------------------------------------------------------------- pictures for the floating window
# Sent from the phone ("Send a picture to the TV"), shown in the TV's floating window over the PS5 (/pip).
# Kept on the volume, behind the login (they are his). The phone shrinks them before sending.
PICS = os.path.join(DATA_DIR, 'pics')
PIC_TYPES = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp'}


@app.route('/api/pics', methods=['GET'])
def pics_list():
    conn = get_db()
    try:
        return jsonify({'pics': rows(conn.execute('SELECT id, title, created_at FROM pics ORDER BY id DESC LIMIT 200')),
                        'showing': setting(conn, 'pip_pic')})
    finally:
        conn.close()


@app.route('/api/pics', methods=['POST'])
def pics_add():
    f = request.files.get('file')
    if not f or f.mimetype not in PIC_TYPES:
        return bad('Send a JPG, PNG or WebP picture')
    data = f.read(12 * 1024 * 1024 + 1)
    if len(data) > 12 * 1024 * 1024:
        return bad('That picture is over 12 MB')
    os.makedirs(PICS, exist_ok=True)
    name = secrets.token_hex(8) + PIC_TYPES[f.mimetype]
    with open(os.path.join(PICS, name), 'wb') as out:
        out.write(data)
    title = (request.form.get('title') or '').strip()[:80] or None
    conn = get_db()
    try:
        cur = conn.execute('INSERT INTO pics (title, file, created_at) VALUES (?, ?, ?)', (title, name, stamp()))
        set_setting(conn, 'pip_pic', str(cur.lastrowid))       # the window jumps to the newest
        conn.commit()
        return jsonify({'ok': True, 'id': cur.lastrowid})
    finally:
        conn.close()


@app.route('/api/pics/<int:pid>/file')
def pics_file(pid):
    conn = get_db()
    try:
        row = conn.execute('SELECT file FROM pics WHERE id = ?', (pid,)).fetchone()
    finally:
        conn.close()
    if not row:
        return bad('No such picture', 404)
    r = send_from_directory(PICS, row['file'])
    r.headers['Cache-Control'] = 'private, max-age=86400'
    return r


@app.route('/api/pics/<int:pid>/show', methods=['POST'])
def pics_show(pid):
    conn = get_db()
    try:
        set_setting(conn, 'pip_pic', str(pid))
        return jsonify({'ok': True})
    finally:
        conn.close()


@app.route('/api/pics/<int:pid>', methods=['DELETE'])
def pics_delete(pid):
    conn = get_db()
    try:
        row = conn.execute('SELECT file FROM pics WHERE id = ?', (pid,)).fetchone()
        if row:
            conn.execute('DELETE FROM pics WHERE id = ?', (pid,))
            conn.commit()
            try:
                os.remove(os.path.join(PICS, row['file']))
            except OSError:
                pass
        return jsonify({'ok': True})
    finally:
        conn.close()


# --------------------------------------------------------------------------- pages

@app.route('/health')
def health():
    return jsonify({'status': 'ok'})


@app.route('/')
def page_phone():
    return _page('index.html')


@app.route('/tv')
def page_tv():
    return _page('tv.html')


@app.route('/pip')
def page_pip():
    return _page('pip.html')


@app.route('/mc/')
def page_mc():
    return _page('mc/index.html')


def _page(name):
    r = send_from_directory(STATIC, name)
    r.headers['Cache-Control'] = 'no-cache'
    return r


@app.route('/<path:path>')
def static_files(path):
    full = os.path.join(STATIC, path)
    if os.path.isfile(full):
        r = send_from_directory(STATIC, path)
        if path in ('sw.js', 'manifest.json') or path.endswith('.html'):
            r.headers['Cache-Control'] = 'no-cache'
        return r
    if path.startswith('static/') and os.path.isfile(os.path.join(STATIC, path[7:])):
        return send_from_directory(STATIC, path[7:])      # the May board's old links
    return bad('Not found', 404)


# --------------------------------------------------------------------------- snap a list

SCAN_TYPES = ('image/jpeg', 'image/png', 'image/webp', 'image/gif')


@app.route('/api/scan', methods=['POST'])
def scan_list():
    """Photos of a list -> what was read, for the phone to show. Saves nothing."""
    if g.who['role'] != 'owner':
        return bad('Only the phone can do that', 403)
    photos = []
    for f in request.files.getlist('photo')[:scan.MAX_PHOTOS]:
        if f.mimetype not in SCAN_TYPES:
            return bad('Send a photo (JPG, PNG or WebP)')
        data = f.read(5 * 1024 * 1024 + 1)
        if len(data) > 5 * 1024 * 1024:
            return bad('That photo is too big. Try again (the phone shrinks it first).')
        photos.append((f.mimetype, data))
    conn = get_db()
    try:
        return jsonify({'ok': True, **scan.read_list(sys.modules[__name__], conn, photos)})
    except RuntimeError as e:
        return bad(str(e), 503)
    finally:
        conn.close()


# --------------------------------------------------------------------------- reminders on the phone

@app.route('/api/push/key')
def push_key():
    conn = get_db()
    try:
        return jsonify({'key': push.public_key_b64(conn), 'phones': push.count(conn),
                        **{k: setting(conn, k, v) for k, v in push.DEFAULTS.items()}})
    finally:
        conn.close()


@app.route('/api/push/subscribe', methods=['POST'])
def push_subscribe():
    data = request.get_json(silent=True) or {}
    conn = get_db()
    try:
        push.subscribe(conn, data.get('subscription'), (request.headers.get('User-Agent') or '')[:200], stamp())
        return jsonify({'ok': True, 'phones': push.count(conn)})
    except ValueError as e:
        return bad(str(e))
    finally:
        conn.close()


@app.route('/api/push/unsubscribe', methods=['POST'])
def push_unsubscribe():
    conn = get_db()
    try:
        push.unsubscribe(conn, (request.get_json(silent=True) or {}).get('endpoint') or '')
        return jsonify({'ok': True, 'phones': push.count(conn)})
    finally:
        conn.close()


@app.route('/api/push/settings', methods=['POST'])
def push_settings():
    data = request.get_json(silent=True) or {}
    conn = get_db()
    try:
        for when in ('morning', 'evening'):
            if f'push_{when}' in data:
                set_setting(conn, f'push_{when}', '1' if data[f'push_{when}'] in (True, 1, '1') else '0')
            if f'push_{when}_hour' in data:
                try:
                    h = int(data[f'push_{when}_hour'])
                except (TypeError, ValueError):
                    return bad('The hour is 0 to 23')
                if not 0 <= h <= 23:
                    return bad('The hour is 0 to 23')
                set_setting(conn, f'push_{when}_hour', str(h))
        conn.commit()
        return jsonify({'ok': True, **{k: setting(conn, k, v) for k, v in push.DEFAULTS.items()}})
    finally:
        conn.close()


@app.route('/api/push/test', methods=['POST'])
def push_test():
    """Sends right now what the morning reminder would say (or a plain test if nothing is due)."""
    conn = get_db()
    try:
        if not push.count(conn):
            return bad('No phone is signed up for reminders yet', 409)
        msg = push.digest(board_items(conn), now_local().date(), 'morning') or ('Reminders are on', 'This is what one looks like. Nothing is due today.')
        sent, dropped = push.send_now(conn, msg[0], msg[1], url='/', tag='board-test')
        if not sent:
            return bad("The phone's push service didn't take it. Turn reminders off and on again on this phone.", 502)
        return jsonify({'ok': True, 'sent': sent})
    finally:
        conn.close()


# --------------------------------------------------------------------------- plan my day off

@app.route('/api/plan', methods=['GET', 'POST', 'DELETE'])
def day_plan():
    S = sys.modules[__name__]
    conn = get_db()
    try:
        if request.method == 'GET':
            return jsonify({'plan': assistant.todays_plan(S, conn)})
        if request.method == 'DELETE':
            set_setting(conn, 'day_plan', '')
            return jsonify({'ok': True})
        span = str((request.get_json(silent=True) or {}).get('span') or 'day')
        try:
            return jsonify({'ok': True, 'plan': assistant.plan(S, conn, span)})
        except RuntimeError as e:
            return bad(str(e), 503)
    finally:
        conn.close()


# --------------------------------------------------------------------------- auto-tidy
# Brian (14 Dec 2026): the May pile showed what happens to a list nobody prunes. Once a day, an item
# nobody has touched in N weeks (default 6; someday items twice that) goes back to "Still true?" by
# itself. Left alone: anything with a date, a repeat, a weather trigger or a mileage interval, because
# those come back when they matter. Keeping it puts it back with a fresh clock.

TIDY_DEFAULT = '6'


def tidy_stale(conn, now=None):
    weeks = int(setting(conn, 'tidy_weeks', TIDY_DEFAULT) or 0)
    if weeks <= 0:
        return 0
    now = now or now_local()
    cut = (now - timedelta(weeks=weeks)).isoformat(timespec='seconds')
    cut3 = (now - timedelta(weeks=weeks * 2)).isoformat(timespec='seconds')
    cur = conn.execute(
        "UPDATE items SET review = 1 WHERE status = 'open' AND review = 0 "
        "AND COALESCE(due_date, '') = '' AND COALESCE(repeat, '') = '' AND COALESCE(trigger, '') = '' "
        "AND COALESCE(miles_every, 0) = 0 AND COALESCE(updated_at, created_at, '') != '' "
        "AND COALESCE(updated_at, created_at) < CASE WHEN priority = 3 THEN ? ELSE ? END", (cut3, cut))
    conn.commit()
    return cur.rowcount


def daily_tidy():
    conn = get_db()
    try:
        if push.claim(conn, 'tidy_last', now_local().date().isoformat()):
            n = tidy_stale(conn)
            if n:
                print(f'[tidy] {n} untouched item(s) back to Still true?', flush=True)
    finally:
        conn.close()


@app.route('/api/tidy', methods=['GET', 'POST'])
def tidy_settings():
    conn = get_db()
    try:
        if request.method == 'POST':
            try:
                w = int((request.get_json(silent=True) or {}).get('weeks'))
            except (TypeError, ValueError):
                return bad('weeks is a number (0 = off)')
            if not 0 <= w <= 52:
                return bad('weeks is 0 to 52')
            set_setting(conn, 'tidy_weeks', str(w))
        return jsonify({'weeks': int(setting(conn, 'tidy_weeks', TIDY_DEFAULT) or 0)})
    finally:
        conn.close()


init_db()
push.start(sys.modules[__name__], also=(daily_tidy,))

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
