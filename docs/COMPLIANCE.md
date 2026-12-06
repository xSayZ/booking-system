# Compliance baseline: Nordic public healthcare

This is an engineering checklist, not legal advice. Confirm the details with the customer's DPO
and procurement team.

## Data classification
- **In scope:** staff personal data (name, work email, phone, department/*verksamhet*) and
  booking metadata (who booked which room and when).
- **Out of scope by design: patient data.** Booking titles and notes are free text, so the UI
  must warn "Ange inte patientuppgifter" (don't enter patient details). Adding patient data
  would bring in Patientdatalagen and GDPR art. 9 and require a new architecture review.

## GDPR
- The customer (region) is the **controller** and we are the **processor**. Sign a
  *personuppgiftsbiträdesavtal* (DPA) with each tenant.
- Hosting and backups in the EU/EEA. Prefer Swedish providers, since many regions require it.
  List all sub-processors (hosting, email, error tracking) and avoid US-owned providers
  where the customer requires it (Schrems II / CLOUD Act concerns are common in procurement).
- **Isolation:** each customer's data lives in its own database with its own credentials
  (ADR 0001). That makes export, deletion at contract end (exit plan) and per-customer
  restore single-database operations. Use this in procurement answers.
- Data minimisation: other users' contact details aren't exposed unless needed.
- Data-subject rights: export and erase (roadmap P2-1). Define a retention period for bookings.
- No personal data in logs. Logs and backups follow the same retention.

## Security
- Information-security expectations follow MSB's guidance. Customers may be in scope for
  **NIS2** (Cybersäkerhetslagen) and will push requirements down to suppliers: incident
  reporting within 24h, access control, MFA for admins, and a vulnerability-management process.
- Strong authentication for admins (TOTP minimum; SITHS/Freja/SSO preferred, roadmap P1-4).
- Audit log of admin actions (P1-5). Encryption in transit (TLS everywhere, including SMTP)
  and at rest (managed DB).

## Accessibility
- **DOS law (lag 2018:1937)**: public-sector digital services must meet **WCAG 2.1 AA** and
  publish an accessibility statement. Buyers will require this of us.

## Procurement (LOU)
Expect requirements for: data location, DPA, accessibility, exit plan (data export in an open
format), uptime SLA and support hours in Swedish.
