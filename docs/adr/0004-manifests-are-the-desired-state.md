# ADR 0004

A stack's manifest is its desired state, and every edit is a revision.

## Context

In OSaaS, what a deployment *is* lives in code:

- the names (`services.derived_names`, `_base_name`);
- the devices (`_instance_devices`);
- the environment (`_odoo_environment`);
- the routes (`caddy_client`);
- the probes (a curl to `/web/login`);
- the database grants (`database_provisioning.py`);
- the backup set (`_backup_volumes`).

Changing any of these for one client means changing the platform. corral must let an operator
edit a service when needed.

## Decision

- A **Stack** is a YAML document with `apiVersion: corral/v1` (format: `docs/manifest.md`).
- The **JSON Schema is the single source** (`schema/stack.v1.json`):
  - the backend validates with it;
  - the panel's TypeScript types and editor hints are generated from it;
  - `make verify` fails if the generated files are stale.

  This is OSaaS ADR 0013 made structural: the contract is generated, not compared afterwards.
- Every accepted edit is a new **`StackRevision`**: an immutable row holding the YAML exactly as
  written, its normalised form, the author and a message. The stack points at its *applied*
  revision and, separately, at its *latest* one.
- A revision is **validated before it is stored**. Validation covers the schema, references
  (a mount names a declared volume, an env value names a declared secret) and the derived
  names (ADR 0009).
- **Secrets are never written in a manifest.** A manifest declares a secret and how it comes to
  exist (`generate`, or `provided`, set through the panel). The value is stored encrypted and
  is not part of the revision. A generated secret is created once and never rotated by an apply.
  OSaaS's re-provisioning rotated a DB password on every retry and locked the app out
  (2026-09-30).
- Edits can come from the panel (a schema-aware YAML editor with a diff against the applied
  revision) or the CLI. Both go through the same endpoint.
- **Templates come later** (PLAN.md phase 6). A template is a parametrised manifest that renders
  into a Stack. Once rendered, the stack's manifest is ordinary and fully editable, and the
  link to its template is informational only.

## Consequences

- Rollback is "apply revision N-1", but only for configuration. Data written by the newer
  revision (a schema migration inside a database) is not rolled back. The plan says so when
  images change.
- The schema's version (`corral/v1`) only changes with a migration that rewrites stored
  revisions. There is never a second live format.
