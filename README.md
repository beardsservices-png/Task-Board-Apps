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
