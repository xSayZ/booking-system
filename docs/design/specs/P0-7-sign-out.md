# P0-7: Sign-out control ("Logga ut")

Status: spec for the programmer. Scope is deliberately minimal: the control fits into the
existing layouts with no restyle. The full migration of these layouts to tokens comes in P1-1.

## User goal
A nurse on a shared ward computer finishes booking and must end the session before the next
person uses the machine. Signing out should take one click from any page, on desktop and phone,
and it should be clear that it worked.

## Primary flow
1. The user is on a page that uses `layouts/default.vue` or `layouts/admin.vue`.
2. The user activates **Logga ut** (click, tap, or Enter/Space when focused).
3. The button goes to its pending state: disabled, label "Loggar ut …", `aria-busy="true"`.
   This stops a double submit.
4. The page calls `useAuthStore().logout()` (already implemented). It sends POST `/api/auth/logout`,
   clears the store whether the call succeeds or fails, and runs `navigateTo('/')`.
5. The user lands on **`/`** (`pages/index.vue`, layout `auth`), which is the login page. It shows
   "Välkommen till …" and the e-mail field.

No confirmation dialog. Signing out can't be undone, but it isn't destructive, and a confirm
step adds friction on shared machines, which is the opposite of what we want.

## States
| State | Behaviour |
|---|---|
| Idle | Button shows "Logga ut". |
| Pending | `disabled` + `aria-busy="true"`, label "Loggar ut …". No spinner animation. |
| Success | Navigate to `/`. Focus moves to the page `<h1>` (see Focus). |
| Error | *Amended in P0-8 (supersedes "clears the store whether the call succeeds or fails" in step 4):* **401** is treated as success (clear locally, go to `/`). **5xx or network error**: stay signed in and on the page, re-enable the button (it is the retry), and show `auth.signOutFailed` ("Utloggningen misslyckades och du är fortfarande inloggad. Försök igen.") in a `role="alert"` region next to the button, since the server session may still be alive on a shared computer. |
| No permission / signed out | Never rendered: both layouts are used only behind the `auth` middleware. Still use `v-if="auth.isAuthenticated"` as a guard. |
| Empty / loading | Not applicable. |

## Placement

### `layouts/default.vue` (staff)
Right-hand cluster of the top `<nav>`, **after** the user pill (`<div class="flex items-center gap-5">`,
line ~38). One element, no duplicate in a menu.

Desktop 1280px:
```
+-----------------------------------------------------------------------------------+
| [#] Product   Min sida  Boka lokal  Boka utrustning  Schema  Mina bokningar        |
|                                                     (AB) Anna Berg   [ Logga ut ]  |
+-----------------------------------------------------------------------------------+
  (both on one row; the name pill and button are right-aligned)
```
Mobile 375px: the layout has no mobile menu yet (the nav links overflow, which is an existing
issue outside P0-7). For now: below `sm` (640px), hide the name text in the pill (keep the
initials avatar, which already carries the name via `aria-hidden` + `sr-only` name, see A11y).
Keep the **"Logga ut" text visible** at every width. Never show it as an icon only.
```
+-----------------------------------+
| [#] Product        (AB) [Logga ut]|
| Min sida  Boka lokal  ... (overflow, existing) |
+-----------------------------------+
```

Styling: reuse the nav-link styling of the same layout so nothing new is introduced:
`text-[0.88rem] font-medium text-[#555] px-[14px] py-[7px] rounded-[8px] hover:bg-surface hover:text-[#1C1C1C]`
plus `border border-border` so it reads as a button and not as a nav link. Minimum size
`min-h-[44px]` on mobile (`min-h-[44px] sm:min-h-0` is fine. On desktop the 7px padding stays).
Transition `duration-150 ease-out`, and `motion-reduce:transition-none`.

### `layouts/admin.vue` (coordinators)
**Sidebar footer**, directly below the existing "Användarvyn" link (line ~135–148), in the same
`border-t` block. The sidebar is always visible at `lg+` and opens with the hamburger below `lg`,
so a single element covers both breakpoints. The topbar is already overfull at 375px, so don't
put it there.

Desktop 1280px:
```
+--------------+---------------------------------------------------+
| Product ADMIN| [search]  Alla Jönköping ...        (bell) (AB) Anna |
+--------------+---------------------------------------------------+
| BOKNINGAR    |                                                   |
|  ...         |   main content                                    |
| SYSTEM       |                                                   |
|  ...         |                                                   |
|--------------|                                                   |
| [Användarvyn]|                                                   |
| [ Logga ut  ]|                                                   |
+--------------+                                                   |
```
Mobile 375px: same position inside the opened sidebar drawer (hamburger, then the footer).

Styling: match the "Användarvyn" card's frame without the icon tile:
`m-2 mt-0 w-[calc(100%-1rem)] min-h-[44px] rounded-[6px] border border-white/10 bg-transparent
px-3 text-left text-[0.75rem] font-semibold text-white/75 hover:bg-white/[0.09] hover:border-white/20`.
An optional leading 13px "log-out" stroke icon (door + arrow) with `aria-hidden="true"` is fine.
The text label stays.

## Element and keyboard
- A native **`<button type="button">`**. Never `<a>`/`<NuxtLink>`: it performs an action (POST),
  not navigation. No `role` override is needed.
- `@click="onSignOut"` → `pending = true; await auth.logout()`. The store's `logout()` is not
  changed by this spec.
- Reachable with Tab in DOM order: in `default.vue` it comes after the user pill. In `admin.vue`
  it comes after "Användarvyn", so it's the last focusable item in the sidebar.
- Enter and Space activate it (native button).
- **Focus ring** (there is no global `:focus-visible` style today, so add it on the element):
  - default layout: `focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1A1D1F]` (16.9:1 on white)
  - admin sidebar: `focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white` (16.5:1 on `#1C1F26`)
- **Focus after redirect:** the SPA route change leaves focus on `<body>`. On `pages/index.vue`,
  move focus to the visible `<h1>` on mount (`tabindex="-1"` on the h1, then `focus()`), so screen
  reader users hear where they are. This is a template-level change in index.vue and is allowed.

## Copy (i18n)
Both layouts hardcode Swedish today. Add `const { t } = useI18n()` and use these keys in
`frontend/i18n/locales/sv.json` and `en.json`, under the existing `auth` object:

| Key | sv | en |
|---|---|---|
| `auth.signOut` | Logga ut | Sign out |
| `auth.signingOut` | Loggar ut … | Signing out… |

(The other hardcoded strings in the layouts move to i18n in P1-1. They are not part of this item.)

## Accessibility notes (WCAG 2.1 AA)
- 1.4.3 Contrast: default `#555` on white is 7.5:1. Admin `white/75` on `#1C1F26` is about 9.7:1. Both pass.
- 2.4.7 Focus visible: explicit `focus-visible` outline as above. Never `outline-none`.
- 2.5.5 / aesthetics.md tap targets: at least 44×44px on mobile, for both placements.
- 4.1.2 Name, role, value: a native button with a visible text label. Its accessible name is
  "Logga ut" / "Sign out". `aria-busy` + `disabled` while pending.
- 2.4.3 Focus order: DOM order as described. On redirect, focus goes to the login `<h1>`.
- 1.4.4 / 1.4.10 at 200% zoom: the label must not truncate (`whitespace-nowrap`). In default.vue
  the name text hides below `sm` so the button keeps its room.
- 2.3.3 / aesthetics.md motion: colour transition only, 150ms ease-out, removed under
  `prefers-reduced-motion`.
- Pill note (existing, minor): both user pills are non-interactive `<div>`s with
  `cursor-pointer`, which suggests an action that doesn't exist. Remove `cursor-pointer` while
  touching these lines. Keep the pill otherwise as is.

## Related fix: error text colour in `pages/index.vue`
`text-[#D94F4F]` at 0.78rem is 4.05:1 on white and 3.78:1 on canvas, so it fails 1.4.3.
**No error/danger token exists** (there is no `docs/design/tokens.md` yet). The only reds are
`rjl-red` / `rjl-red-dark`, which are legacy, customer-named brand classes that aesthetics.md
forbids, and they are the brand accent, not an error semantic.

Use **`#B42318`**: 6.57:1 on `#FFFFFF`, 6.29:1 on `#FAFAF8`, 6.14:1 on `#F8F7F4`.
- index.vue:58 and :94: `text-[#D94F4F]` → `text-[#B42318]`
- index.vue:54 and :89 (input error border): `border-[#D94F4F]` → `border-[#B42318]` and
  `rgba(217,79,79,0.1)` → `rgba(180,35,24,0.1)`, so border and text match. The old border passed
  3:1, so this change is for consistency.
- Also add `id` + `aria-describedby` on the password error (line 58), the same way the
  rate-limit message does it (line 94).
- The same `#D94F4F` text failure exists in `pages/auth/register.vue:80` (and :247 border). Apply the
  same value there.
- P1-1: this becomes the semantic token `--text-error: #B42318`, documented in
  `docs/design/tokens.md`. Tenant themes may override it only with a value that keeps ≥ 4.5:1 on
  `--bg-surface` and `--bg-canvas`.

## Components
- Reused: the existing nav-link styling (default.vue) and the sidebar footer card (admin.vue).
- New: none. Both instances are small enough to stay inline. If a third layout needs one,
  extract a `SignOutButton.vue` with a `variant="light|dark"` prop.

## API needs
None. POST `/api/auth/logout` and `useAuthStore().logout()` already exist. Optional, for the
programmer to decide: if `logout()` navigated to `/?signedOut=1`, the login page could show a
`role="status"` message "Du är utloggad." / "You are signed out." (`auth.signedOut`). That
would confirm the sign-out on a shared machine. It's a store change, so it isn't required by
this spec.
