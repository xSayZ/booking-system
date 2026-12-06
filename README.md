# Booking platform (working name TBD)

Multi-tenant SaaS for booking rooms, simulation labs, equipment and training sessions in
Nordic public healthcare.

```bash
cp infra/.env.example infra/.env
docker compose -f infra/docker-compose.dev.yml up
# frontend http://localhost:3000 · API docs http://localhost:8000/api/docs · mail http://localhost:8025
```

| Doc | |
|---|---|
| [CLAUDE.md](CLAUDE.md) | Architecture, rules, commands, and the agent team workflow |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Phased backlog. Phase 0 must be done before any pilot |
| [docs/COMPLIANCE.md](docs/COMPLIANCE.md) | GDPR, NIS2, WCAG/DOS, procurement baseline |
| [docs/adr/](docs/adr/) | Architecture decisions |

**Agent team** (Claude Code): `.claude/agents/` defines `programmer`, `reviewer` and `designer`.
Run `/deliver P0-1` to take a roadmap item through spec → build → review.

**CI/CD:** `.github/workflows/ci.yml` runs on every PR: lint, tests on real Postgres, migration
drift, dependency and secret scanning, image builds. `cd.yml` deploys `main` to staging and
`v*` tags to production (with approval).
