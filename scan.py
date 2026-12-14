"""Snap a list: a photo of a handwritten (or printed) list -> items for the board, for him to check.

Brian (14 Dec 2026) photographed a notebook list and needed a cloud session to type it in. Now the
phone does it: up to 4 photos (shrunk on the phone first) go to Claude, which reads every line and
sorts it the way the board does (do / buy, store, area, now / soon / someday, quantity). Nothing is
saved here: the phone shows what was read, he fixes or unticks lines, and only then are they added
through the ordinary POST /api/items. Lines it could not read clearly come back marked `unsure`
with its best guess; lines already on the board come back marked `dupe` (unticked by default).
"""
import base64
import re

import assistant

MAX_PHOTOS = 4

TOOL = {
    'name': 'list_items',
    'description': 'Every line read from the photo(s), sorted for the board.',
    'input_schema': {
        'type': 'object',
        'properties': {
            'items': {'type': 'array', 'items': {
                'type': 'object',
                'properties': {
                    'title': {'type': 'string', 'description': 'Short, clean, capitalised: "Razor + shaving cream"'},
                    'kind': {'type': 'string', 'enum': ['buy', 'do']},
                    'qty': {'type': 'string', 'description': 'Only if the line says how many: "2 sets"'},
                    'store': {'type': 'string', 'description': 'Only if the line names a store, or one of the known stores is the obvious place; else empty'},
                    'area': {'type': 'string', 'enum': ['Home', 'Truck', 'Business', 'Bills', 'Personal', 'Family', '']},
                    'priority': {'type': 'integer', 'enum': [1, 2, 3], 'description': '1 now (time-bound, e.g. a gift before a holiday), 2 soon (default), 3 someday (big wants)'},
                    'notes': {'type': 'string', 'description': 'Anything on the line that does not fit the title'},
                    'unsure': {'type': 'boolean', 'description': 'True if the handwriting was hard to read'},
                    'read_as': {'type': 'string', 'description': 'When unsure: the letters as they appear'},
                    'dupe_of': {'type': 'integer', 'description': 'Id of an item already on the board that is the same thing'},
                },
                'required': ['title', 'kind', 'priority'],
            }},
            'note': {'type': 'string', 'description': 'One short sentence for him if something needs saying (e.g. a line was crossed out)'},
        },
        'required': ['items'],
    },
}

PROMPT = """These photos are a list Brian (or someone in his family) wrote. Read EVERY line, including anything
written in a margin or at the top, and call list_items once with all of them, in the order written.

How to sort, the way his board does:
- buy = something to get; do = something to do (pay a bill, call someone, give money, fix something).
  "Car insurance" alone on a shopping list is a bill to pay: do, area Bills, title "Pay car insurance".
- One line with "+" or "and" joining related things stays ONE item ("Spoons + cups"). A line that mixes a
  thing to buy and money to hand over can be split ("lunch stuff + $7 + snack money" ->
  "Lunch stuff" buy, "Give $7 + snack money" do).
- priority: 2 (soon) unless the line is clearly time-bound right now (1) or a big want with no hurry (3:
  gadgets, instruments, a 3D printer). Today is {today}.
- area: Home (house supplies, cleaning, kitchen), Personal (toiletries, his own things), Family (presents,
  kids, school lunches), Bills, Truck, Business. Empty if none fits.
- store: only when the line says one, or when one of his usual stores ({stores}) is the obvious place.
  Do not invent stores.
- Spell things properly ("Q-tips", "Slim Jims") but do not guess beyond the writing: if a word is hard to
  read, give your best reading, unsure=true, and read_as with the letters as written.
- If a line is the same thing as one already on his board (below), set dupe_of to that id.

Already on his board:
{board}"""


def _clean_title(t):
    t = re.sub(r'\s+', ' ', str(t or '')).strip(' ,.-')
    return t[:1].upper() + t[1:]


def read_list(S, conn, photos, client=None):
    """photos: [(media_type, bytes)]. Returns {'items': [...], 'note': str}. Raises RuntimeError in plain words."""
    import anthropic
    if not assistant.enabled():
        raise RuntimeError('Reading a list needs the Claude key on Railway (ANTHROPIC_API_KEY on the Taskboard service).')
    if not photos:
        raise RuntimeError('No photo came through. Try again.')
    board = S.list_items(conn, 'open')
    stores = [r[0] for r in conn.execute("SELECT store FROM items WHERE store IS NOT NULL AND store != '' "
                                         'GROUP BY store ORDER BY COUNT(*) DESC LIMIT 12')] or ['Walmart', "Lowe's", 'Home Depot']
    board_txt = '\n'.join(f"{i['id']}: {i['kind']} {i['title']}" for i in board[:300]) or '(nothing)'
    content = [{'type': 'image', 'source': {'type': 'base64', 'media_type': mt, 'data': base64.b64encode(b).decode()}}
               for mt, b in photos[:MAX_PHOTOS]]
    content.append({'type': 'text', 'text': PROMPT.format(today=S.now_local().strftime('%A %d %B %Y'),
                                                          stores=', '.join(stores), board=board_txt)})
    client = client or assistant._client()
    try:
        # tool_choice stays 'auto': forcing a tool is refused when the model thinks first. The prompt asks for the call.
        r = client.messages.create(model=assistant.MODEL, max_tokens=8000, tools=[TOOL],
                                   messages=[{'role': 'user', 'content': content}])
    except anthropic.AuthenticationError:
        raise RuntimeError('The Claude key on Railway was refused. Check ANTHROPIC_API_KEY on the Taskboard service.')
    except anthropic.RateLimitError:
        raise RuntimeError('Claude is busy right now. Try again in a minute.')
    except anthropic.APIStatusError as e:
        print(f'[scan] Claude said {e.status_code}: {str(e)[:500]}', flush=True)
        raise RuntimeError(f'Claude could not read it ({e.status_code}). Try a clearer or smaller photo.')
    except anthropic.APIConnectionError:
        raise RuntimeError('Could not reach Claude just now.')
    use = next((b for b in r.content if getattr(b, 'type', '') == 'tool_use'), None)
    if use is None:
        raise RuntimeError("Couldn't make out a list in that photo.")
    data = dict(use.input or {})
    ids = {i['id'] for i in board}
    titles = {i['title'].lower(): i['id'] for i in board}
    out = []
    for raw in data.get('items') or []:
        title = _clean_title(raw.get('title'))
        if not title:
            continue
        kind = raw.get('kind') if raw.get('kind') in ('buy', 'do') else 'buy'
        try:
            pr = min(3, max(1, int(raw.get('priority') or 2)))
        except (TypeError, ValueError):
            pr = 2
        dupe = raw.get('dupe_of') if raw.get('dupe_of') in ids else titles.get(title.lower())
        out.append({'title': title[:200], 'kind': kind, 'priority': pr,
                    'qty': str(raw.get('qty') or '').strip()[:30] if kind == 'buy' else '',
                    'store': str(raw.get('store') or '').strip()[:60] if kind == 'buy' else '',
                    'area': raw.get('area') if raw.get('area') in S.AREAS else '',
                    'notes': str(raw.get('notes') or '').strip()[:500],
                    'unsure': bool(raw.get('unsure')), 'read_as': str(raw.get('read_as') or '').strip()[:100],
                    'dupe': dupe, 'dupe_title': next((i['title'] for i in board if i['id'] == dupe), '') if dupe else ''})
    return {'items': out, 'note': str(data.get('note') or '').strip()[:300]}
