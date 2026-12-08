"""Tenancy (ADR 0001): control plane, tenant resolution from the Host header.

The control plane is a separate database with its own Alembic history
(`alembic_control/`). It holds tenants and their hostnames, never tenant staff PII.
"""
