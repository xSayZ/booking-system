"""Tenancy (ADR 0001): control plane, tenant resolution from the Host header, and the
per-tenant database engine registry, credentials and provisioning.

The control plane is a separate database with its own Alembic history
(`alembic_control/`). It holds tenants, their hostnames and where each tenant's database
lives, never tenant staff PII or database passwords.
"""
