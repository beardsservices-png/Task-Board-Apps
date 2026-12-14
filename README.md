# Action Board

Brian's board of things to do and things to buy, on the phone and on the TV. Calm on purpose:
the back office and the house (pay bills, winterize the crawlspace door, furnace filters), not the
BHS app's jobs and leads.

Live: https://web-production-c790a.up.railway.app (Railway project **Taskboard**, service `web`,
deploys from `main`, SQLite on the volume at `/data`).

**This repo is public.** Nothing personal goes in it. Items live only in the database on the volume.

| | |
|---|---|
| `server.py` | Flask: items, quick-add words, repeats, the TV's board, Google Calendar (read only), login, TV pairing |
| `static/index.html` | The phone (installable) |
| `static/tv.html` | The TV, laid out for 16:9; arrows + OK on the remote |
| `static/whiteboard.html` | The older whiteboard tool, untouched |
| `tv-app/` | The **BHS Board** Android TV app: a full-screen window onto `/tv`, plus the board as the TV's screen saver |
| `static/apps/` | The built app and its laptop installer |
| `tests/test_board.py` | Server checks |

## Arranging the TV
Phone: gear -> **Arrange the TV screen**. Each section (Before you go, Today, To do, To buy, Done this
week, Next 7 days, Big clock) can be shown or hidden, put in column 1-4 or the strip along the bottom,
and made small / medium / large; same column = stacked in list order. Plus the top bar (clock, weather,
next hours), text size, night dimming, and ready-made layouts. A live preview of the TV (the real `/tv`
page in a frame, `?preview=1`) changes as he goes; Save stores it (`settings.tv_layout`) and the TV
picks it up on its next refresh (a minute). Whatever does not fit a section is left off as "+ N more",
measured, never cut in half.

## Railway variables
`BOARD_PASSWORD` turns the login on (the phone signs in once, a year). `BOARD_API_TOKEN` lets a
script or Claude session use the API (`Authorization: Bearer ...`). `BOARD_KEYSTORE_B64` +
`BOARD_KEYSTORE_PASSWORD` are the TV app's kept signing key (never commit it).

## Quick add
`buy 2 brake pads @autozone !` · `pay the propane bill monthly friday` · `winterize crawlspace door #home ~`
`!` now · `~` someday · `^` before I leave · `@store` · `#area` · today / tomorrow / a weekday · weekly / monthly / quarterly / yearly

## The TV
Install from the laptop (PowerShell):

    irm https://web-production-c790a.up.railway.app/apps/install-tv-app.ps1 | iex

The TV shows a 6-digit number; on the phone: gear -> Connect a TV. A TV can read the board and tick
things off, nothing else, and can be disconnected from the phone.

Rebuild the app: `tv-app/build.sh` (JDK + Android SDK platform 35 / build-tools 35; no Gradle). Bump
`versionCode` in `tv-app/AndroidManifest.xml` first.

## Snap a list and phone reminders (14 Dec 2026)

- **📸 beside the mic**: photos of a written list (up to 4, shrunk on the phone) go to `POST /api/scan`
  (`scan.py`): Claude reads every line and sorts it (do/buy, store, area, now/soon/someday, quantity),
  marks hard-to-read lines and anything already on the board. Nothing is saved until he checks the
  list and taps *Add*, which uses the ordinary `POST /api/items`. Needs `ANTHROPIC_API_KEY`.
- **Reminders on this phone** (Settings): Web Push from the board itself (`push.py`, adapted from the BHS
  app). Morning (default 7 am): due today, overdue, and what the weather or the truck's miles brought up.
  Evening (default 7 pm): due tomorrow. Nothing due = nothing sent; each is claimed once a day.
  `GET /api/push/key`, `POST /api/push/subscribe|unsubscribe|settings|test`. The VAPID key is made once
  and kept in `settings` (`vapid_private_pem`): do not delete it, a new key orphans every phone.
  Owner only; the TV cannot sign up. Store lists on arrival still come from the BHS app.

## Plan my day and auto-tidy (14 Dec 2026)

- **🗓 Plan my day** (To do tab, and the 💬 sheet): `POST /api/plan {span: day|morning|afternoon|evening}`
  (`assistant.plan`): Claude orders the Now/Soon items around the hourly weather, one store run per store,
  room to breathe. Kept for today in `settings.day_plan`; the TV's Today panel shows it (`/api/board` `plan`),
  the phone ticks a step's items off. `GET` reads it, `DELETE` clears it. The TV may read, not make, a plan.
- **Auto-tidy** (Settings -> Keep the board tidy, default 6 weeks, 0 = off; `GET|POST /api/tidy`): once a
  day, an open item nobody has touched in that long goes back to *Still true?* (Someday: twice as long).
  Anything with a date, a repeat, a weather trigger or a mileage interval is left alone.
