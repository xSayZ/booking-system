# Visual direction

This is the product owner's direction for every screen. It is binding for the designer agent,
and reviews check against it.

> Avoid both generic "on-distribution" SaaS templates and over-decorated "AI slop". Design
> with the calm, authoritative, high-trust restraint of Swedish public-sector design systems,
> specifically **Domstolsverket (Sveriges Domstolar)** and **DIGG's public-sector principles**:
> purposeful, transparent, accessible and unmistakably Scandinavian.

We take the *principles* from these systems, not their logos, crowns or exact palettes. The
product is white-label and must not look like any one agency.

## Typography
- Humanist or neo-grotesque sans-serif built for Swedish diacritics (å ä ö) and long-form
  reading: **Source Sans 3**, **IBM Plex Sans** or **Plus Jakarta Sans**. Use one family
  throughout.
- Build hierarchy through **weight and scale**, with a small set of sizes used consistently.
- **Always use tabular numerals** (`font-variant-numeric: tabular-nums`) for dates, room
  numbers and time slots.
- No decorative display fonts, and no generic defaults such as Arial.
- *Migration:* the pilot uses Figtree with **Source Serif 4** headings. Replace both in P1-1.

## Colour & white-label tokens
All colour goes through semantic custom properties. Components never use raw hex values or
customer-named classes (`rjl-*`). Tenant themes override these tokens and nothing else, and
a theme that fails the contrast rules below is rejected.

| Token | Default | Role |
|---|---|---|
| `--bg-canvas` | `#F8F7F4` | page background (warm Nordic off-white) |
| `--bg-surface` | `#FFFFFF` | cards, panels, inputs |
| `--border-subtle` | (designer sets, ≥ 3:1 where it delimits a control) | 1px structural borders |
| `--text-primary` | `#1A1D1F` | body and headings (deep charcoal, not pure black) |
| `--text-secondary` | (designer sets, ≥ 4.5:1 on both backgrounds) | supporting text |
| `--brand-primary` | tenant accent | primary actions, links |
| `--brand-primary-contrast` | (computed or chosen, ≥ 4.5:1 on brand) | text on brand colour |
| `--status-available` | calm green | free slot |
| `--status-limited` | calm amber | partially booked |
| `--status-booked` | calm red | fully booked |

New tokens may be added if they're semantic, and must be documented in `docs/design/tokens.md`.

## Layout & structure
- Disciplined, airy grid. Desktop content max-width is **1120–1200px**. Use generous spacing and
  crisp **1px** structural borders.
- Predictable, self-explanatory hierarchy. **Every element must earn its place by helping a
  user finish a task.**
- Remove: duplicate navigation paths, decorative emoji, gamification (streaks, badges) and
  empty placeholder boxes (such as the pilot's "Ert foto här" photo slot).

## Accessibility: WCAG 2.1 AA as a floor, and part of the aesthetic
- **≥ 4.5:1** contrast for body and label text. **≥ 3:1** for UI borders and focus rings.
- A prominent keyboard focus outline on `:focus-visible`, never removed.
- Touch targets of at least **44×44px** on mobile.
- Availability is **never shown by colour alone**: always pair it with a label or icon.

## Motion & feedback
- Crisp, quiet and functional: **120–180ms ease-out**, for focus, slot selection and inline
  confirmation.
- Respect `prefers-reduced-motion`.
- No staggered entrance animations, parallax, gradients or background patterns.

## Avoid (generic AI aesthetics)
- Purple or blue SaaS gradients, glassmorphism, heavy drop shadows, noisy textures
- Decorative icons or emoji in headings, and consumer-app gamification
- Low-contrast grey micro-labels that fail AA
- Over-cramped centre columns, or unbalanced multi-column stacks
