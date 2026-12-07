# ADR 0005: Double-booking guard in the database

**Status:** Accepted · **Date:** 2026-12-07 · Programmer decision (P0-10), for lead review

## Context
`create_booking` and `admin_modify_booking` prevent double bookings with a Redis lock plus an
overlap query. The lock key is the exact slot (`entity`, `start`, `end`), so two *different*
windows that overlap (08–10 and 09–11) never shared a lock, and before P0-10 an admin move
committed after releasing it. A lock expiring mid-request (10 s timeout), a Redis failover
that loses the lock, or any future code path that writes bookings directly would all allow
two confirmed bookings of one room at the same time.

## Decision
**A Postgres exclusion constraint is the backstop; the lock and overlap check stay** (they
give the common case a clean 409 without a failed transaction).

```sql
ALTER TABLE bookings ADD CONSTRAINT bookings_confirmed_no_overlap EXCLUDE USING gist
  (entity_type WITH =, entity_id WITH =, tstzrange(start_time, end_time) WITH &&)
  WHERE (status = 'confirmed')
```

- Ranges are half-open `[start, end)`: back-to-back slots don't conflict. Cancelled bookings
  don't count. The constraint is declared on the model (`Booking.__table_args__`) too.
- The engine maps a violation of exactly this constraint (SQLSTATE `23P01` + constraint name)
  to the same 409 as the overlap check. It logs the entity ID only; the error's DETAIL holds
  row values and is never logged. Any other integrity error still propagates.
- **`btree_gist`** (needed for `=` on uuid/enum in a GiST index) is created by the tenant
  migration `0002_booking_overlap_guard`, running as the tenant role. That works because
  `btree_gist` is a *trusted* extension (PG 13+) and the tenant role owns its database, so
  provisioning needs no change and `migrate --all` works for existing tenants. The
  migration marks an extension it created with a comment; its downgrade drops only that one.
  Managed clusters must have `btree_gist` available (allow-listed); otherwise the migration
  fails with a clear message before changing anything.
- The migration refuses (counts only, no row data) if a tenant already has overlapping
  confirmed bookings; the operator cancels one of each pair and reruns.

### Pooled resources
`resources.booking_mode`/`pool_size` exist, but no code reads them: the engine has always
allowed one confirmed booking per entity and time, pooled or not (`unit_id` is never set).
The constraint therefore covers every entity, which matches today's behaviour. It can't see
`resources.booking_mode` (a constraint only sees its own row), so it can't be scoped to
individual resources without a column on `bookings`. **When quantity booking is built**, its
migration must replace this constraint, expand/contract: e.g. add `unit_id` to the key (one
constraint per physical unit, with the engine picking a free unit) or exclude pooled
bookings from it and enforce the count under a per-entity lock; then drop this one.

## Consequences
- **+** Double booking is impossible whatever the lock does, including overlapping windows.
- **−** Adding the constraint takes an `ACCESS EXCLUSIVE` lock on `bookings` while its index
  builds (fine at today's sizes). During a rollout, an old app version that loses a race gets
  an unhandled integrity error (500) instead of a double booking.
- **−** Pooled quantity booking needs a constraint change first (see above).
