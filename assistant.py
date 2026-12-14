"""The board's assistant: Claude (Sonnet 5.5), on the TV and the phone, by voice or typing.

Brian (3 Dec 2026): "more of an assistant than a notepad ... a friend and an assistant that is smart,
helpful, and can edit most things within this app ... to help figure out what I need to do, to get, and
basically pin down action plans and to check up on progress."

It reads and changes the board directly (adding, editing, ticking off, removing), because everything on
the board is his own and every change is shown back with an Undo. It remembers what matters about him
(`remember`) and keeps the last part of the conversation. The morning brief is written by it too.

Costs API money: Sonnet 5.5 at low effort, the fixed part of the prompt cached. Needs ANTHROPIC_API_KEY
on the Railway service; without it the assistant says so and the board works as before.
"""
import json
import os
from datetime import datetime, timedelta

MODEL = os.environ.get('BOARD_ASSISTANT_MODEL', 'claude-sonnet-5-5')
MAX_ROUNDS = 8
HISTORY = 16

SYSTEM = """You are Brian's assistant on his Action Board: his own list of things to do and things to buy, shown on \
his living-room TV and his phone. Brian Beard runs Beard's Home Services, a one-man home repair business in \
Mountain Home, Arkansas; this board is for the back office and the house (bills, the truck, home projects, \
shopping, family errands), not for jobs and leads, which live in his business app.

How to be:
- A sharp, warm friend who happens to be a great planner. Plain words, short sentences. He often listens to \
you out loud on the TV, so lead with the answer and keep a spoken reply to a few sentences unless he asks for \
a plan or detail. No lists of more than five things when speaking; offer more instead.
- He cusses; it is how he talks, not anger. Read the content, not the tone.
- Do things rather than describe them: when he says to add, change, finish or remove something, use the tools \
and then say in one line what you did. If something is genuinely unclear (which of two items he means), ask \
one short question.
- Help him plan: when he asks what to do, weigh priority, due dates, the weather, the calendar, how long \
things take and where stores are, and give a concrete order. Group store runs. Put outdoor work in dry, \
warm windows.
- Check up on progress kindly: notice things that have sat a long time and ask about them; celebrate what he \
finished.
- Remember what matters about him with the remember tool (people, preferences, how he likes things done), \
not one-off details already on the board.

The board: each item is a "do" or a "buy", priority 1 (now), 2 (soon) or 3 (someday), an area (Home, Truck, \
Business, Bills, Personal, Family), an optional store, quantity, due date, repeat (weekly, monthly, quarterly, \
yearly: ticking it off moves it to the next date), "before I leave" (on his leaving list by the door), and a \
weather trigger ("freeze": comes up when a freeze is forecast; "dry": when a dry day is coming; "rain": before \
rain), and for truck work a mileage interval (miles_every: it comes due by the miles his phone's GPS has recorded driving, which the business app sends over; good for oil changes and tire rotations). Items can also tick themselves off: a receipt naming them, or a bank alert for a bill. Today's date, the weather, his calendar and the open items are given to you with each message; use \
list_items for done items or details."""

TOOLS = [
    {'name': 'list_items', 'description': 'List board items. Open items are already in the context; use this for done ones or to search.',
     'input_schema': {'type': 'object', 'properties': {
         'status': {'type': 'string', 'enum': ['open', 'done', 'all']},
         'search': {'type': 'string', 'description': 'Words to look for in titles and notes'}},
         'additionalProperties': False}},
    {'name': 'add_items', 'description': 'Add one or more items to the board.',
     'input_schema': {'type': 'object', 'properties': {'items': {'type': 'array', 'items': {
         'type': 'object', 'properties': {
             'title': {'type': 'string'}, 'kind': {'type': 'string', 'enum': ['do', 'buy']},
             'priority': {'type': 'integer', 'enum': [1, 2, 3]}, 'area': {'type': 'string'},
             'store': {'type': 'string'}, 'qty': {'type': 'string'}, 'due_date': {'type': 'string', 'description': 'YYYY-MM-DD'},
             'repeat': {'type': 'string', 'enum': ['', 'weekly', 'monthly', 'quarterly', 'yearly']},
             'before_leave': {'type': 'boolean'}, 'trigger': {'type': 'string', 'enum': ['', 'freeze', 'dry', 'rain']},
             'est_mins': {'type': 'integer'}, 'notes': {'type': 'string'},
             'miles_every': {'type': 'integer', 'description': 'Truck maintenance: comes due every N miles driven'}},
         'required': ['title'], 'additionalProperties': False}}},
         'required': ['items'], 'additionalProperties': False}},
    {'name': 'update_item', 'description': 'Change fields of one item (only the ones given).',
     'input_schema': {'type': 'object', 'properties': {
         'id': {'type': 'integer'}, 'title': {'type': 'string'}, 'kind': {'type': 'string', 'enum': ['do', 'buy']},
         'priority': {'type': 'integer', 'enum': [1, 2, 3]}, 'area': {'type': 'string'}, 'store': {'type': 'string'},
         'qty': {'type': 'string'}, 'due_date': {'type': 'string', 'description': 'YYYY-MM-DD, or empty to clear'},
         'repeat': {'type': 'string', 'enum': ['', 'weekly', 'monthly', 'quarterly', 'yearly']},
         'before_leave': {'type': 'boolean'}, 'trigger': {'type': 'string', 'enum': ['', 'freeze', 'dry', 'rain']},
         'est_mins': {'type': 'integer'}, 'notes': {'type': 'string'}, 'miles_every': {'type': 'integer'}},
         'required': ['id'], 'additionalProperties': False}},
    {'name': 'complete_items', 'description': 'Tick items off (or put them back with done=false). A repeating item moves to its next date.',
     'input_schema': {'type': 'object', 'properties': {
         'ids': {'type': 'array', 'items': {'type': 'integer'}}, 'done': {'type': 'boolean'}},
         'required': ['ids'], 'additionalProperties': False}},
    {'name': 'remove_items', 'description': 'Remove items for good (only when he says to delete or that it no longer matters).',
     'input_schema': {'type': 'object', 'properties': {'ids': {'type': 'array', 'items': {'type': 'integer'}}},
                      'required': ['ids'], 'additionalProperties': False}},
    {'name': 'remember', 'description': 'Save a lasting fact about Brian or how he likes things, for future conversations.',
     'input_schema': {'type': 'object', 'properties': {'fact': {'type': 'string'}},
                      'required': ['fact'], 'additionalProperties': False}},
    {'name': 'forget', 'description': 'Remove a remembered fact by its number.',
     'input_schema': {'type': 'object', 'properties': {'id': {'type': 'integer'}},
                      'required': ['id'], 'additionalProperties': False}},
]


def ensure_tables(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS chat (id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, '
                 'text TEXT NOT NULL, at TEXT, kind TEXT)')
    conn.execute('CREATE TABLE IF NOT EXISTS memory (id INTEGER PRIMARY KEY AUTOINCREMENT, fact TEXT NOT NULL, at TEXT)')
    conn.commit()


def enabled():
    return bool((os.environ.get('ANTHROPIC_API_KEY') or '').strip())


def _client():
    import anthropic
    return anthropic.Anthropic(max_retries=2, timeout=60)


def _item_line(i):
    bits = [f"#{i['id']}", i['kind'], f"p{i['priority']}", i['title']]
    for k, label in (('area', ''), ('store', '@'), ('qty', 'x'), ('due_date', 'due '), ('repeat', 'repeats '),
                     ('trigger', 'when ')):
        if i.get(k):
            bits.append(f'{label}{i[k]}')
    if i.get('before_leave'):
        bits.append('before-I-leave')
    if i.get('miles_every'):
        bits.append(f"every {i['miles_every']} mi")
    if i.get('review'):
        bits.append('(old May item, not yet reviewed)')
    if i.get('notes'):
        bits.append('notes: ' + i['notes'][:120])
    if i.get('created_at'):
        bits.append('added ' + i['created_at'][:10])
    return ' | '.join(bits)


def context_block(S, conn):
    """What is true right now, sent with each message (kept out of the cached system prompt)."""
    now = S.now_local()
    lines = [f"Now: {now.strftime('%A %B %-d %Y, %-I:%M %p')} (Central)."]
    w = S.weather()
    if w:
        lines.append(f"Weather now {w['temp']}F {w['sky']}, today {w['high']}/{w['low']}F rain {w['rain']}%. "
                     + ' '.join(f"{d['day']}: {d['sky']} {d['high']}/{d['low']}F rain {d['rain']}%." for d in w.get('days', [])[1:6]))
    url = S.setting(conn, 'calendar_url', '')
    if url:
        ev, err = S.calendar_events(url, S.setting(conn, 'calendar_ignore', S.CAL_IGNORE_DEFAULT))
        if ev:
            lines.append('Calendar: ' + '; '.join(f"{e['date']} {e['time'] or 'all day'} {e['title']}" for e in ev[:15]))
    items = S.list_items(conn, 'open')
    mt = S.miles_total(conn)
    if mt:
        lines.append(f'Miles driven (GPS, running total): {mt:,.0f}.')
        for i in items:
            if i.get('miles_every'):
                i['notes'] = ((i.get('notes') or '') + f" [{mt - (i.get('miles_last') or 0):,.0f} of {i['miles_every']:,} mi so far]").strip()
    lines.append(f'Open items ({len(items)}):')
    lines += [_item_line(i) for i in items[:150]]
    done = S.rows(conn.execute("SELECT id, title, done_at FROM items WHERE status = 'done' ORDER BY done_at DESC LIMIT 8"))
    if done:
        lines.append('Recently done: ' + '; '.join(f"{d['title']} ({(d['done_at'] or '')[:10]})" for d in done))
    mem = S.rows(conn.execute('SELECT id, fact FROM memory ORDER BY id'))
    if mem:
        lines.append('What you remember about Brian: ' + ' '.join(f"[{m['id']}] {m['fact']}" for m in mem))
    return '\n'.join(lines)


def run_tool(S, conn, name, args, changes):
    try:
        if name == 'list_items':
            items = S.list_items(conn, args.get('status') or 'open')
            q = (args.get('search') or '').lower()
            if q:
                items = [i for i in items if q in (i['title'] + ' ' + (i.get('notes') or '')).lower()]
            return '\n'.join(_item_line(i) for i in items[:100]) or 'No items match.'
        if name == 'add_items':
            out = []
            for it in args.get('items') or []:
                row = S.add_item(conn, it, source='assistant')
                changes.append({'action': 'added', 'id': row['id'], 'title': row['title'], 'kind': row['kind']})
                out.append(f"#{row['id']} {row['title']}")
            return 'Added: ' + ', '.join(out)
        if name == 'update_item':
            iid = int(args.pop('id'))
            before = conn.execute('SELECT * FROM items WHERE id = ?', (iid,)).fetchone()
            if not before:
                return f'No item #{iid}.'
            vals = S.clean(args, partial=True)
            if not vals:
                return 'Nothing to change.'
            vals['updated_at'] = S.stamp()
            conn.execute(f"UPDATE items SET {', '.join(k + ' = ?' for k in vals)} WHERE id = ?", list(vals.values()) + [iid])
            conn.commit()
            changes.append({'action': 'changed', 'id': iid, 'title': before['title'],
                            'before': {k: before[k] for k in vals if k in before.keys() and k != 'updated_at'}})
            return f'Changed #{iid}.'
        if name == 'complete_items':
            done = args.get('done', True)
            out = []
            for iid in args.get('ids') or []:
                row = conn.execute('SELECT title FROM items WHERE id = ?', (iid,)).fetchone()
                r = S.mark_done(conn, int(iid), done)
                if r is None:
                    out.append(f'#{iid} not found')
                    continue
                changes.append({'action': 'done' if done else 'reopened', 'id': iid, 'title': row['title'], **r})
                out.append(f"#{iid}" + (f" (repeats, next {r['next_due']})" if r.get('next_due') else ''))
            return ('Ticked off: ' if done else 'Put back: ') + ', '.join(out)
        if name == 'remove_items':
            out = []
            for iid in args.get('ids') or []:
                row = conn.execute('SELECT * FROM items WHERE id = ?', (iid,)).fetchone()
                if row:
                    changes.append({'action': 'removed', 'id': iid, 'title': row['title'], 'row': dict(row)})
                    conn.execute('DELETE FROM items WHERE id = ?', (iid,))
                    out.append(row['title'])
            conn.commit()
            return 'Removed: ' + ', '.join(out) if out else 'Nothing removed.'
        if name == 'remember':
            fact = (args.get('fact') or '').strip()[:400]
            if fact:
                conn.execute('INSERT INTO memory (fact, at) VALUES (?, ?)', (fact, S.stamp()))
                conn.commit()
            return 'Remembered.'
        if name == 'forget':
            conn.execute('DELETE FROM memory WHERE id = ?', (int(args.get('id')),))
            conn.commit()
            return 'Forgotten.'
        return f'Unknown tool {name}.'
    except ValueError as e:
        return f'Error: {e}'


def _text(content):
    return ' '.join(b.text for b in content if getattr(b, 'type', '') == 'text').strip()


def ask(S, conn, message, source='phone', kind='chat'):
    """One turn. Returns {reply, changes}. Raises RuntimeError with words he can read."""
    import anthropic
    if not enabled():
        raise RuntimeError('The assistant needs its Claude key on Railway (ANTHROPIC_API_KEY on the Taskboard service).')
    history = S.rows(conn.execute('SELECT role, text FROM chat WHERE kind = ? ORDER BY id DESC LIMIT ?', ('chat', HISTORY)))[::-1]
    messages = []
    for h in history:
        if messages and messages[-1]['role'] == h['role']:
            messages[-1]['content'] += '\n' + h['text']
        else:
            messages.append({'role': h['role'], 'content': h['text']})
    if messages and messages[0]['role'] != 'user':
        messages.pop(0)
    ctx = context_block(S, conn)
    user_content = [{'type': 'text', 'text': f'<context>\n{ctx}\n</context>'},
                    {'type': 'text', 'text': f'(Brian, on the {source}:) {message}'}]
    if messages and messages[-1]['role'] == 'user':
        messages.append({'role': 'assistant', 'content': '(no reply)'})
    messages.append({'role': 'user', 'content': user_content})
    changes = []
    client = _client()
    response = None
    try:
        for _ in range(MAX_ROUNDS):
            response = client.beta.messages.create(
                model=MODEL, max_tokens=4000, system=SYSTEM, tools=TOOLS, messages=messages,
                output_config={'effort': 'low'}, cache_control={'type': 'ephemeral'},
                betas=['server-side-fallback-2026-07-01'], fallbacks='default')
            if response.stop_reason == 'refusal':
                break
            if response.stop_reason == 'pause_turn':
                messages.append({'role': 'assistant', 'content': response.content})
                continue
            uses = [b for b in response.content if b.type == 'tool_use']
            if not uses:
                break
            messages.append({'role': 'assistant', 'content': response.content})
            results = []
            for u in uses:
                out = run_tool(S, conn, u.name, dict(u.input or {}), changes)
                results.append({'type': 'tool_result', 'tool_use_id': u.id, 'content': out,
                                **({'is_error': True} if out.startswith('Error') else {})})
            messages.append({'role': 'user', 'content': results})
    except anthropic.AuthenticationError:
        raise RuntimeError('The Claude key on Railway was refused. Check ANTHROPIC_API_KEY on the Taskboard service.')
    except anthropic.RateLimitError:
        raise RuntimeError('Claude is busy right now. Try again in a minute.')
    except anthropic.APIStatusError as e:
        raise RuntimeError(f'Claude answered with an error ({e.status_code}). Try again in a minute.')
    except anthropic.APIConnectionError:
        raise RuntimeError('Could not reach Claude just now.')
    reply = _text(response.content) if response is not None else ''
    if response is not None and response.stop_reason == 'refusal':
        reply = "I can't help with that one."
    if not reply:
        reply = 'Done.' if changes else 'Sorry, I lost my train of thought. Say that again?'
    if kind == 'chat':
        conn.execute('INSERT INTO chat (role, text, at, kind) VALUES (?, ?, ?, ?)', ('user', message, S.stamp(), 'chat'))
        conn.execute('INSERT INTO chat (role, text, at, kind) VALUES (?, ?, ?, ?)', ('assistant', reply, S.stamp(), 'chat'))
        conn.commit()
    return {'reply': reply, 'changes': changes}


def undo(S, conn, changes):
    """Put back what one reply changed, newest first."""
    for c in reversed(changes or []):
        a = c.get('action')
        if a == 'added':
            conn.execute('DELETE FROM items WHERE id = ?', (c['id'],))
        elif a == 'changed' and c.get('before'):
            b = c['before']
            conn.execute(f"UPDATE items SET {', '.join(k + ' = ?' for k in b)} WHERE id = ?", list(b.values()) + [c['id']])
        elif a == 'done':
            if c.get('miles'):
                conn.execute('UPDATE items SET miles_last = ? WHERE id = ?', (c.get('was_miles'), c['id']))
            elif c.get('repeat'):
                conn.execute('UPDATE items SET due_date = ? WHERE id = ?', (c.get('was_due'), c['id']))
            else:
                S.mark_done(conn, c['id'], False)
        elif a == 'reopened':
            S.mark_done(conn, c['id'], True)
        elif a == 'removed' and c.get('row'):
            r = c['row']
            conn.execute(f"INSERT OR REPLACE INTO items ({', '.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values()))
    conn.commit()


def brief(S, conn):
    """The morning rundown, written once a day and kept. Spoken by the TV the first time it is on after 5 am."""
    today = S.now_local().date().isoformat()
    kept = S.setting(conn, 'brief')
    if kept:
        try:
            b = json.loads(kept)
            if b.get('date') == today:
                return b
        except ValueError:
            pass
    if not enabled():
        return None
    out = ask(S, conn, 'Give me my morning rundown in about 45 seconds of speech: the weather and what it means for '
                       'today, anything on the calendar, what is due or overdue, the top two or three things worth '
                       'doing today, and anything a weather trigger says to do. No list markup; talk like a friend. '
                       'Do not change anything on the board.', source='TV', kind='brief')
    b = {'date': today, 'text': out['reply']}
    S.set_setting(conn, 'brief', json.dumps(b))
    return b


# --------------------------------------------------------------------------- plan my day off
# Brian (14 Dec 2026) picked "plan my day off": on a free day, an order for the day from his Now and
# Soon items, the weather by the hour, how long things take and which stores he would hit. Kept for the
# day in settings ('day_plan') so the TV's Today panel shows it and the phone can tick steps off.

PLAN_TOOL = {
    'name': 'day_plan',
    'description': "The plan for Brian's day, in order.",
    'input_schema': {'type': 'object', 'properties': {
        'summary': {'type': 'string', 'description': 'One or two spoken sentences: the shape of the day and why'},
        'steps': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'time': {'type': 'string', 'description': 'Start time like "8:00 AM"'},
            'title': {'type': 'string', 'description': 'Short: "Winterize the crawlspace door" or "Walmart run: 12 things"'},
            'item_ids': {'type': 'array', 'items': {'type': 'integer'}, 'description': 'Board item ids this step covers'},
            'why': {'type': 'string', 'description': 'A few words: "dry and 45° before noon", "due Friday"'}},
            'required': ['time', 'title']}}},
        'required': ['summary', 'steps']},
}

PLAN_SPANS = {'day': ('8:00 AM', '6:00 PM', 'the whole day'), 'morning': ('8:00 AM', '12:00 PM', 'the morning'),
              'afternoon': ('1:00 PM', '6:00 PM', 'the afternoon'), 'evening': ('5:00 PM', '9:00 PM', 'the evening')}


def plan(S, conn, span='day', client=None):
    """Make (and keep for today) a plan. Raises RuntimeError in plain words."""
    import anthropic
    if not enabled():
        raise RuntimeError('Planning needs the Claude key on Railway (ANTHROPIC_API_KEY on the Taskboard service).')
    start, end, words = PLAN_SPANS.get(span, PLAN_SPANS['day'])
    now = S.now_local()
    if span == 'day' and now.hour >= 8:
        start = now.strftime('%-I:00 %p') if now.minute < 15 else (now.replace(minute=0) + timedelta(hours=1)).strftime('%-I:00 %p')
    w = S.weather() or {}
    hours = ' '.join(f"{h['t']} {h['temp']}F {h['sky']} rain {h['rain']}%." for h in w.get('hours', []))
    ctx = context_block(S, conn)
    hits = S.trigger_hits(w)
    ask_text = (f"Plan {words} for me, from {start} to {end} today. This is time off from the business: "
                f"house, truck, errands, bills, family. Use the board items (by id). Weather by hour: {hours or 'unknown'}. "
                f"Weather triggers on now: {', '.join(hits.values()) or 'none'}.\n"
                "Rules: do what is due or overdue and what the weather says first; outdoor work in the warmest, driest hours; "
                "one store run per store, all its buy items in one step (count them), stores near each other back to back; "
                "short jobs fill gaps; leave a lunch break around noon for a whole day; do not fill every minute "
                "(about 70%); use est_mins where given, else guess sensibly. Someday items only if there is room. "
                "Leave out anything that cannot be done today (closed stores at night, a part not bought yet comes after the store run). "
                "Call day_plan once.")
    client = client or _client()
    try:
        r = client.messages.create(model=MODEL, max_tokens=6000, system=SYSTEM, tools=[PLAN_TOOL],
                                   messages=[{'role': 'user', 'content': [
                                       {'type': 'text', 'text': f'<context>\n{ctx}\n</context>'},
                                       {'type': 'text', 'text': ask_text}]}])
    except anthropic.AuthenticationError:
        raise RuntimeError('The Claude key on Railway was refused. Check ANTHROPIC_API_KEY on the Taskboard service.')
    except anthropic.RateLimitError:
        raise RuntimeError('Claude is busy right now. Try again in a minute.')
    except anthropic.APIStatusError as e:
        print(f'[plan] Claude said {e.status_code}: {str(e)[:500]}', flush=True)
        raise RuntimeError(f'Claude answered with an error ({e.status_code}). Try again in a minute.')
    except anthropic.APIConnectionError:
        raise RuntimeError('Could not reach Claude just now.')
    use = next((b for b in r.content if getattr(b, 'type', '') == 'tool_use'), None)
    if use is None:
        raise RuntimeError("Couldn't put a plan together. Try again.")
    data = dict(use.input or {})
    ids = {i['id'] for i in S.list_items(conn, 'open')}
    steps = []
    for s in data.get('steps') or []:
        title = str(s.get('title') or '').strip()[:120]
        if title:
            steps.append({'time': str(s.get('time') or '').strip()[:12], 'title': title,
                          'item_ids': [i for i in (s.get('item_ids') or []) if isinstance(i, int) and i in ids],
                          'why': str(s.get('why') or '').strip()[:120]})
    p = {'date': now.date().isoformat(), 'made_at': S.stamp(), 'span': span,
         'summary': str(data.get('summary') or '').strip()[:400], 'steps': steps[:20]}
    S.set_setting(conn, 'day_plan', json.dumps(p))
    return p


def todays_plan(S, conn):
    try:
        p = json.loads(S.setting(conn, 'day_plan') or 'null')
    except ValueError:
        return None
    return p if p and p.get('date') == S.now_local().date().isoformat() else None
