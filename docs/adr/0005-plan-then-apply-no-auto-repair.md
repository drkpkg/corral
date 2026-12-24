# ADR 0005

Plan, then apply. The reconciler reports drift and never repairs it.

## Context

Declarative systems tempt you to reconcile continuously. In OSaaS, every automatic destructive
path ended up behind a guard because it fired on uncertain information:

- rollback deleting a correctly built container after a lost report;
- a restore that nearly wrote production's volume;
- 16 abandoned jobs, including a restore over a hand-repaired database.

The OSaaS reconciler only reports.

## Decision

- **Plan** reads the revision to apply and what Incus reports for the stack (by label, ADR 0009),
  and produces an ordered list of actions. Each action is one of `create`, `update-live`,
  `restart`, `replace` or `delete`, with its change class (ADR 0006). The plan is stored with a
  hash of its inputs.
- **Apply** takes a plan id. It is refused if the revision or the observed state has changed since
  the plan was made (the hash no longer matches). Nobody applies a plan they did not read.
- An applied plan becomes an `Operation` with one `OperationStep` per action, run on RQ.
- **Drift** is a recurring sweep that runs the plan for every stack and stores the result, without
  applying it. A stack whose plan is not empty shows as drifted, with the plan as the
  explanation. The operator decides.
- **Unknown is not zero.** Anything that could not be read is shown as unknown. A plan built
  on an unknown is refused, never computed as "missing → create".

## Rules carried over from OSaaS operations

1. **One dispatcher** sets a step to RUNNING, clears its previous result and records the Incus
   operation it waits for. Handlers never do it themselves.
2. **Timeouts are per action type**, and each one is stated in the action's definition.
3. **A step that timed out never authorises a delete or a rollback.** The same goes for a step
   whose recorded Incus operation has vanished (404): the step is unknown until the object is
   observed (ADR 0002).
4. **A skipped step means the operation is not `completed`.**
5. **Steps converge.** Running an action twice reaches the same state. "Already running" is
   success for a start, and a generated secret is read, not regenerated.
6. **An operation names its stack**, and settles the stack's status on success as well as on
   failure.
7. **One operation per stack at a time.** Cluster-level work (adding or removing a member, pool
   changes) is serialised with `FOR UPDATE` on the cluster row.
8. **Delete is backup, verify, destroy**, for any stack that declares backups, and a name is free
   again only when nothing it names is left. It is a chain of operations that all hold the stack. The
   destroy begins by looking for the last backup on its target (ADR 0020, "As built: step 5").
