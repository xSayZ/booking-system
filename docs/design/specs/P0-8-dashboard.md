# P0-8: Dashboard ("Min sida"): real data only, no dead links

Status: spec for the programmer. Scope is deliberately minimal: remove fake content and dead
links from `frontend/app/pages/dashboard.vue`, keep the existing look. The restyle to tokens
(fonts, colours, `rjl-*` classes) comes in P1-1. No new endpoints.

## User goal
A nurse opens Min sida between shifts and sees, at a glance, **what they have booked next**.
Nothing on the page may be invented: every number, date and link must be real.

## What the API already gives the dashboard
| Endpoint | Gives | Used for |
|---|---|---|
| `GET /api/users/me` (already in `auth` store) | `name`, `is_admin`, `default_location_id` | greeting, admin link, location name |
| `GET /api/bookings` | the user's **confirmed** bookings, all time, sorted by `start_time` (`id, entity_type: 'room'\|'resource', location_id, start_time, end_time, title, ...`) | upcoming list + count |
| `GET /api/locations` | active locations (`id, name, timezone`) | location name under the greeting, time zone for formatting |

Nothing provides attendance, streaks, announcements, room status "today", weekly challenges or
session groupings, so those blocks go.

## Decisions per element (current `dashboard.vue` lines)

### Hardcoded stats and text
| Element | Line | Decision |
|---|---|---|
| Greeting "Hej, {förnamn} 👋" | 6 | **Keep, via i18n, without the emoji** (aesthetics: no decorative emoji). First word of `auth.user.name`; if empty, use the no-name variant. |
| Fixed date "Onsdag 5 mars 2026 — Metodikum, Jönköping" | 7 | **Replace** with today's date, formatted with `Intl.DateTimeFormat(<i18n locale>, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })`, plus ` · <location name>` when `auth.user.defaultLocationId` matches a location from `GET /api/locations`. No match / null / request fails: show the date only. Never hardcode a site or customer name. |
| Stat "Närvaro 84%" (ring) | 13–30 | **Remove.** No attendance data in the API. |
| Stat "Streak 6 veckor" 🔥 | 32–42 | **Remove.** Gamification is banned (aesthetics.md), and there's no data. |
| Stat "Bokningar 23 st totalt i år" | 44–56 | **Remove.** The count is not a task aid; the real "how many coming up" number moves into the upcoming list (see below). |
| → the whole stats row (`grid grid-cols-3`) | 11–58 | Gone. |
| "Rapportera närvaro" card with hardcoded badge "3" | 95–111 | **Remove.** No API; `pendingAttendance` is never filled, so it shows a fake "3" over an empty list. |
| Session variant of a booking (`booking.type === 'session'`, "N resurser i samma session", resource chips, "deltagare") | 123–147, 135, 160 | **Remove.** The API has no sessions or participants; `type` is only ever `room`/`resource`. |
| "SimSupport" card | 179–191 | **Remove.** Legacy pilot feature, links to a non-existent page. |
| "Idag på Metodikum" room status | 193–213 | **Remove.** `todayRooms` is never filled (empty box), and it carries legacy branding. |
| "Veckans utmaning" card (💪, "Vecka 10 · 3–7 mars") | 215–226 | **Remove.** Gamification + hardcoded date. |
| "Nyheter" | 228–237 | **Remove.** No API; `announcements` is never filled (empty box). |
| Inline `style="animation: fadeIn …"` (staggered delays) and the `@keyframes fadeIn` block | 5, 11, 61, 96, 284–287 | **Remove.** Staggered entrance animation is banned and ignores reduced motion. Removing it is not a restyle. |

With the sidebar empty, drop the two-column `grid-cols-[1fr_360px]` wrapper: the page is one
column inside the existing `max-w-[1120px]` container.

### Links and buttons
Existing routes (`frontend/app/pages`): `/`, `/dashboard`, `/admin`, `/admin/rooms`,
`/auth/callback`, `/auth/register`.

| Link | Line | Decision |
|---|---|---|
| "Boka lokal" → `/book/rooms` | 62 | **Remove** (route doesn't exist). |
| "Boka utrustning" → `/book/resources` | 66 | **Remove** (route doesn't exist). |
| "Visa schema" → `/schedule` | 70 | **Remove** (route doesn't exist). |
| "Veckans utmaning" `<button>` (no handler) | 74–77 | **Remove** (gamification, does nothing). |
| "Adminpanel" → `/admin`, `v-if="auth.user?.isAdmin"` | 78–86 | **Keep** (route exists). Label via i18n. Keep it in its own row under the greeting, left-aligned (drop `ml-auto` now that it's alone). |
| "Visa alla" → `/bookings` | 117 | **Remove** (route doesn't exist). Replaced by the "Visar 5 av N" line, see below. |
| "Öppna SimSupport" `<a href="/simsupport">` | 186 | Removed with its card. |

Do not point any of these at `/dashboard` or `/` as a stand-in: a link that goes nowhere useful
is worse than no link.

## Primary flow
1. The user lands on `/dashboard` (behind the `auth` middleware).
2. They see the greeting, today's date (and their default location, if any).
3. They read their next bookings (max 5) with date, time, name and type.
4. Admins can go to the admin panel from the link under the greeting.

## States (upcoming bookings section)
| State | Behaviour |
|---|---|
| Loading | Section heading is shown; body shows the text "Hämtar dina bokningar …" in a `role="status"` element. No spinner animation, no skeleton shimmer. |
| Success, 1–5 upcoming | List as today (date block, title, time, type pill). |
| Success, > 5 upcoming | First 5, then a line "Visar 5 av {total} kommande bokningar." (plain text, no link: there is no "my bookings" page yet). |
| Empty (0 upcoming) | "Du har inga kommande bokningar." No call-to-action, because no booking page exists yet (see API/route needs). |
| Error | `role="alert"` text "Det gick inte att hämta dina bokningar." and a **"Försök igen"** button that re-runs the request (back to Loading). Don't `console.error` booking data (no personal data in logs; logging the error object without the payload is fine). |
| No permission / signed out | Handled by the `auth` middleware (redirect to `/`). A 401 during load follows `useApi`'s existing redirect. |

"Upcoming" = `start_time` later than now (as today). The `total` above is the count of upcoming
bookings, not all bookings.

The location lookup (`GET /api/locations`) fails silently: date only, and times are formatted
in the browser's time zone.

## Booking row content
- **Title**: `booking.title`; if empty, the type label ("Lokal" / "Utrustning"). Never show the
  raw `entity_type` value.
- **Date block / time**: format with the active i18n locale (today it's hardcoded `sv-SE`) and,
  when the booking's `location_id` matches a fetched location with a `timezone`, pass
  `timeZone: location.timezone` so the times match the slots built in P0-5. Add `tabular-nums`
  to the day number and the time range.
- **Type pill**: keep the existing classes; text via i18n (it already carries the meaning in
  text, not colour alone).
- The weekday under the date block should be the short form (`weekday: 'short'`) so it fits the
  40px column at 200% zoom.

## Layout

Desktop 1280px (single column inside `max-w-[1120px]`):
```
+------------------------------------------------------------------+
| Hej, Anna!                                              (h1)      |
| måndag 7 december 2026 · Vårdcentrum Norr                         |
|                                                                   |
| [ Adminpanel ]   (admins only)                                    |
|                                                                   |
| +---------------------------------------------------------------+ |
| | Kommande bokningar                                    (h2)    | |
| |---------------------------------------------------------------| |
| |  9    Simuleringsövning A          08:00–10:00      [Lokal]   | |
| |  dec                                                          | |
| |  ons                                                          | |
| |---------------------------------------------------------------| |
| | 11    Utrustning                   13:00–14:00  [Utrustning]  | |
| |  ...                                                          | |
| |---------------------------------------------------------------| |
| | Visar 5 av 8 kommande bokningar.                              | |
| +---------------------------------------------------------------+ |
+------------------------------------------------------------------+
```

Mobile 375px: same single column. The container's `px-8` is kept (no restyle); the row keeps
its flex layout, the title wraps (`min-w-0` is already set), the type pill stays on the right.
```
+-----------------------------------+
| Hej, Anna!                        |
| måndag 7 december 2026 ·          |
| Vårdcentrum Norr                  |
| [ Adminpanel ]                    |
| +-------------------------------+ |
| | Kommande bokningar            | |
| | 9   Simuleringsövning A [Lokal]| |
| | dec 08:00–10:00               | |
| +-------------------------------+ |
+-----------------------------------+
```
Empty state (both breakpoints): the card with heading and one line of text inside the body
padding (`px-6 py-4`).

## Components
- **Reused**: the existing card markup on the page; nothing new.
- **New**: none.
- **Types** (for the typecheck part of P0-8): a `Booking` interface matching `BookingResponse`
  and a `Location` interface matching `LocationResponse`; the view-model row type for the list
  no longer needs `participants`, `resourceCount` or `resources`.

## Copy (new i18n keys)
Add under `dashboard` in `frontend/i18n/locales/sv.json` and `en.json`. Use `{name}`,
`{shown}`, `{total}` as named interpolation.

| Key | sv | en |
|---|---|---|
| `dashboard.greeting` | Hej, {name}! | Hi, {name}! |
| `dashboard.greetingNoName` | Hej! | Hi! |
| `dashboard.adminPanel` | Adminpanel | Admin panel |
| `dashboard.upcoming.title` | Kommande bokningar | Upcoming bookings |
| `dashboard.upcoming.loading` | Hämtar dina bokningar … | Loading your bookings… |
| `dashboard.upcoming.empty` | Du har inga kommande bokningar. | You have no upcoming bookings. |
| `dashboard.upcoming.error` | Det gick inte att hämta dina bokningar. | We couldn't load your bookings. |
| `dashboard.upcoming.retry` | Försök igen | Try again |
| `dashboard.upcoming.showing` | Visar {shown} av {total} kommande bokningar. | Showing {shown} of {total} upcoming bookings. |
| `dashboard.type.room` | Lokal | Room |
| `dashboard.type.resource` | Utrustning | Equipment |

The date line has no key: it's built from `Intl.DateTimeFormat` plus ` · ` and the location
name (data, not copy). Map the i18n locale to a BCP 47 tag for `Intl` (`sv` → `sv-SE`,
`en` → `en-GB`).

## Accessibility notes
- One `<h1>` (greeting), one `<h2>` ("Kommande bokningar"). The removed cards take their
  headings with them; no skipped levels remain.
- Booking list as `<ul>`/`<li>` (one item per booking) so screen readers announce the count.
- The date block is three stacked fragments ("9 / dec / ons"); give the `<li>` date a
  visually-hidden full date (e.g. `sr-only` "onsdag 9 december 2026") and mark the stacked
  fragments `aria-hidden="true"`, so it isn't read as "9 dec ons".
- Loading text in `role="status"`, error in `role="alert"`; "Försök igen" is a real
  `<button type="button">`, keyboard reachable, with a visible `focus-visible` outline and
  `min-h-[44px]` on mobile (same pattern as the sign-out button in `layouts/default.vue`).
- The "Adminpanel" link keeps its text label; add a `focus-visible` outline (the current link
  has none). Its icon is decorative: `aria-hidden="true"`.
- No entrance animation remains, so reduced motion needs nothing more on this page.
- Known contrast issues of the legacy styling (`text-[#999]` on white is about 2.8:1) are
  **not** fixed here: they're part of the P1-1 restyle. Exception: the new state texts
  (loading, empty, error, "Visar …") must not use `#999`; use the page's `text-[#555]`
  (about 7.5:1 on white).

## API / route needs (not in this item)
- No booking page exists (`/book/...`), so the dashboard has no "Boka" action and the empty
  state has no call-to-action. Once the booking flow exists, add one primary "Boka" action
  under the greeting and a link in the empty state.
- No "my bookings" page (`/bookings`), so there's no "Visa alla". Add it back when the page exists.
- Booking rows fall back to "Lokal"/"Utrustning" when `title` is empty because
  `BookingResponse` has no entity name. A later item could add `entity_name` to the response
  (or the frontend could resolve it via `GET /api/rooms/{id}` / `GET /api/resources/{id}`, one
  call per row, which is not worth it here).
- Attendance, announcements and "today's room status" would each need new endpoints; out of
  scope and not planned.

## Related dead links outside this page (flag for the lead)
These have the same problem but aren't on `dashboard.vue`:
- `layouts/default.vue` `navLinks`: `/book/rooms`, `/book/resources`, `/schedule`, `/bookings`
  don't exist; only `/dashboard` does.
- `layouts/admin.vue` sidebar: every `AdminNavItem` except `/admin/rooms` points to a missing
  route, and the badges (12, 4, 2) are hardcoded.
If they trigger NUXT_B4025 or the lead wants P0-8 to cover them, the same rule applies: remove
the item (or hide it) until its page exists; don't redirect to a stand-in page.
