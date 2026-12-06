## What & why
<!-- Roadmap item (e.g. P0-1) and a one-paragraph summary -->

## Checklist
- [ ] Tenant comes only from host resolution; DB access only via tenant `get_db`; migrations are expand/contract (ADR 0001)
- [ ] New/changed endpoints declare a role (ADR 0002)
- [ ] Tests added; fixed known bugs have their `xfail` marker removed
- [ ] Model changes have a reversible migration
- [ ] UI strings in `sv.json` + `en.json`; keyboard/contrast checked (WCAG 2.1 AA)
- [ ] No personal data in logs; no patient data fields introduced
- [ ] Reviewer agent verdict: <!-- APPROVE / link to review notes -->
