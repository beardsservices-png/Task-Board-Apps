"""Reminders on the phone (Web Push), straight from the board.

Brian (14 Dec 2026) picked "phone reminders": the board showed things but never told him. The
phone's browser hands the board a subscription (an endpoint at Google's push service plus two
keys) when he taps *Reminders on this phone* in Settings. To remind him, the server encrypts the
message for that phone (RFC 8291, aes128gcm) and posts it, signed with the board's own key
(VAPID, RFC 8292). sw.js shows it and opens the board on tap.

Adapted from the BHS app's api/web_push.py (same maths, checked there against the RFC's worked
example). Written on `cryptography` alone, posting with urllib: no extra HTTP library.

What is sent (`digest`): a morning list of what is due today or overdue, plus anything the
weather or the truck's miles brought up; an evening heads-up of what is due tomorrow. A day with
nothing to say sends nothing. Each is claimed once a day in `settings`, so a restart in the
middle of the hour cannot send it twice.
"""
import base64
import json
import os
import struct
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SETTING_PRIVATE = 'vapid_private_pem'     # do not delete: a new key orphans every phone
RECORD_SIZE = 4096
DEFAULTS = {'push_morning': '1', 'push_morning_hour': '7', 'push_evening': '1', 'push_evening_hour': '19'}


def b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64u_decode(text):
    text = str(text)
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def ensure_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS push_subs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, endpoint TEXT UNIQUE NOT NULL, p256dh TEXT NOT NULL,
        auth TEXT NOT NULL, device TEXT, created_at TEXT, last_ok TEXT, fails INTEGER DEFAULT 0)''')
    conn.commit()


def _setting(conn, key):
    row = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
    return row[0] if row else DEFAULTS.get(key)


def private_key(conn):
    pem = os.environ.get('VAPID_PRIVATE_KEY', '').strip() or _setting(conn, SETTING_PRIVATE)
    if not pem:
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode('ascii')
        conn.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)', (SETTING_PRIVATE, pem))
        conn.commit()
        pem = _setting(conn, SETTING_PRIVATE)
    return serialization.load_pem_private_key(pem.encode('ascii'), password=None)


def _raw_public(key):
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key_b64(conn):
    return b64u(_raw_public(private_key(conn)))


def _subject():
    host = os.environ.get('RAILWAY_PUBLIC_DOMAIN', '').strip()
    return f'https://{host}' if host else 'https://localhost'


def vapid_header(key, endpoint, now=None):
    parts = urlsplit(endpoint)
    claims = {'aud': f'{parts.scheme}://{parts.netloc}', 'exp': int((now or time.time()) + 12 * 3600), 'sub': _subject()}
    signing = (b64u(json.dumps({'typ': 'JWT', 'alg': 'ES256'}, separators=(',', ':')).encode())
               + '.' + b64u(json.dumps(claims, separators=(',', ':')).encode()))
    r, s = decode_dss_signature(key.sign(signing.encode('ascii'), ec.ECDSA(hashes.SHA256())))
    return f'vapid t={signing}.{b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))}, k={b64u(_raw_public(key))}'


def _hmac(key, data):
    h = hmac.HMAC(key, hashes.SHA256())
    h.update(data)
    return h.finalize()


def encrypt(payload, p256dh, auth, salt=None, sender_key=None):
    ua_public = b64u_decode(p256dh)
    auth_secret = b64u_decode(auth)
    sender_key = sender_key or ec.generate_private_key(ec.SECP256R1())
    as_public = _raw_public(sender_key)
    shared = sender_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hmac(_hmac(auth_secret, shared), b'WebPush: info\x00' + ua_public + as_public + b'\x01')[:32]
    salt = salt or os.urandom(16)
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b'Content-Encoding: aes128gcm\x00\x01')[:16]
    nonce = _hmac(prk, b'Content-Encoding: nonce\x00\x01')[:12]
    return salt + struct.pack('!IB', RECORD_SIZE, len(as_public)) + as_public + AESGCM(cek).encrypt(nonce, payload + b'\x02', None)


def subscribe(conn, sub, device=None, at=None):
    keys = (sub or {}).get('keys') or {}
    endpoint, p256dh, auth = (sub or {}).get('endpoint'), keys.get('p256dh'), keys.get('auth')
    if not (endpoint and p256dh and auth) or not str(endpoint).startswith('https://'):
        raise ValueError('That is not a push subscription')
    conn.execute('''INSERT INTO push_subs (endpoint, p256dh, auth, device, created_at) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(endpoint) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth,
                    device = excluded.device, fails = 0''', (endpoint, p256dh, auth, (device or '')[:200], at))
    conn.commit()


def unsubscribe(conn, endpoint):
    conn.execute('DELETE FROM push_subs WHERE endpoint = ?', (endpoint,))
    conn.commit()


def count(conn):
    return conn.execute('SELECT COUNT(*) FROM push_subs').fetchone()[0]


def _post(url, body, headers):
    req = urllib.request.Request(url, data=body, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def send_now(conn, title, body, url='/', tag=None, post=None):
    """Send to every subscribed phone. Returns (sent, dropped). `post` is for tests."""
    post = post or _post
    key = private_key(conn)
    payload = json.dumps({'title': title, 'body': body, 'url': url or '/', 'tag': tag}).encode('utf-8')
    sent = dropped = 0
    for sid, endpoint, p256dh, auth in conn.execute('SELECT id, endpoint, p256dh, auth FROM push_subs').fetchall():
        try:
            status = post(endpoint, encrypt(payload, p256dh, auth), {
                'Content-Encoding': 'aes128gcm', 'Content-Type': 'application/octet-stream',
                'TTL': '43200', 'Urgency': 'normal', 'Authorization': vapid_header(key, endpoint)})
        except Exception as e:
            print(f'[push] send failed: {e}', flush=True)
            status = None
        if status in (404, 410):          # the phone unsubscribed or the browser was reset
            conn.execute('DELETE FROM push_subs WHERE id = ?', (sid,))
            dropped += 1
        elif status and 200 <= status < 300:
            conn.execute('UPDATE push_subs SET last_ok = ?, fails = 0 WHERE id = ?', (time.strftime('%Y-%m-%dT%H:%M:%S'), sid))
            sent += 1
        else:
            print(f'[push] push service answered {status}', flush=True)
            conn.execute('UPDATE push_subs SET fails = fails + 1 WHERE id = ?', (sid,))
    conn.commit()
    return sent, dropped


# ------------------------------------------------------------------ what to say

def _short(titles, n=4):
    titles = list(titles)
    out = ', '.join(titles[:n])
    return out + (f' + {len(titles) - n} more' if len(titles) > n else '')


def digest(items, today, when='morning', hits=None):
    """(title, body) or None. `items` are open, non-review items, each possibly with trigger_hit."""
    tomorrow = (today.fromordinal(today.toordinal() + 1)).isoformat()
    today_s = today.isoformat()
    if when == 'evening':
        due = [i['title'] for i in items if i.get('due_date') == tomorrow]
        if not due:
            return None
        return ('Tomorrow', _short(due))
    lines = []
    over = [i['title'] for i in items if i.get('due_date') and i['due_date'] < today_s]
    due = [i['title'] for i in items if i.get('due_date') == today_s]
    brought = [i for i in items if i.get('trigger_hit') and i.get('due_date') != today_s
               and not (i.get('due_date') and i['due_date'] < today_s)]
    if due:
        lines.append('Due today: ' + _short(due))
    if over:
        lines.append('Overdue: ' + _short(over))
    for i in brought[:3]:
        lines.append(f"{i['trigger_hit']}: {i['title']}")
    if not lines:
        return None
    n = len(due) + len(over) + len(brought[:3])
    return (f'{n} thing{"s" if n != 1 else ""} on your board today', '\n'.join(lines))


def claim(conn, key, value):
    """True once per value: the guard that makes a send happen once a day, even across restarts."""
    cur = conn.execute('UPDATE settings SET value = ? WHERE key = ? AND value != ?', (value, key, value))
    if cur.rowcount == 0:
        cur = conn.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)', (key, value))
    conn.commit()
    return cur.rowcount == 1


def tick(S, now=None):
    """One look at the clock: send the morning or evening reminder if it is time. Never raises."""
    try:
        now = now or S.now_local()
        conn = S.get_db()
        try:
            if not count(conn):
                return None
            for when in ('morning', 'evening'):
                if _setting(conn, f'push_{when}') != '1':
                    continue
                hour = int(_setting(conn, f'push_{when}_hour') or DEFAULTS[f'push_{when}_hour'])
                if not (hour <= now.hour < hour + 3):      # late restart: still sends within 3 hours, never after
                    continue
                if not claim(conn, f'push_{when}_last', now.date().isoformat()):
                    continue
                msg = digest(S.board_items(conn), now.date(), when)
                if msg:
                    send_now(conn, msg[0], msg[1], url='/', tag=f'board-{when}')
                    return when
        finally:
            conn.close()
    except Exception as e:
        print(f'[push] reminder failed: {e}', flush=True)
    return None


def start(S, also=()):
    """A thread that looks every 5 minutes. One gunicorn worker; the daily claim covers the rest.
    `also`: other once-a-day jobs (each guards itself), e.g. the board's auto-tidy."""
    if os.environ.get('BOARD_NO_THREADS'):
        return

    def loop():
        time.sleep(30)
        while True:
            tick(S)
            for job in also:
                try:
                    job()
                except Exception as e:
                    print(f'[board] daily job failed: {e}', flush=True)
            time.sleep(300)
    threading.Thread(target=loop, daemon=True, name='board-reminders').start()
