import { AnyPlan, ClearPlan, PlanAction, RestorePlan, RestoreSpool } from '../../core/api-types';

export type RestoreKindPlan = RestorePlan | ClearPlan;

export function isRestoreKind(plan: AnyPlan): plan is RestoreKindPlan {
  return plan.kind === 'restore' || plan.kind === 'restore-clear';
}

/** What applying a restore changes, by name: what its confirmation has to say. */
export interface RestoreEffects {
  /** Volumes whose current data stops being used; it is kept aside. */
  replaced: string[];
  created: string[];
  /** Secrets whose current value is overwritten. */
  secrets: string[];
  /** Services that are down while the volumes change. */
  stopped: string[];
}

export function effects(plan: RestorePlan): RestoreEffects {
  return {
    replaced: plan.volumes.filter((volume) => volume.mode === 'replace').map((volume) => volume.name),
    created: plan.volumes.filter((volume) => volume.mode === 'create').map((volume) => volume.name),
    secrets: plan.secrets.filter((secret) => secret.state === 'set').map((secret) => secret.name),
    stopped: plan.services.filter((service) => service.stop).map((service) => service.service),
  };
}

/**
 * The space where Incus spools the plan's archives, when it was read. null: nothing is left to
 * import, the plan predates the field, or nobody could read it, which one of the plan's own notes
 * says.
 */
export function readSpool(plan: Pick<RestorePlan, 'spool'>): (RestoreSpool & { free: number }) | null {
  const spool = plan.spool as RestoreSpool | undefined;
  return spool && spool.needed > 0 && spool.free !== null ? { ...spool, free: spool.free } : null;
}

export interface NumberedAction {
  number: number;
  action: PlanAction;
}

/** `import` runs while the stack does, `swap` with its services stopped; null has no heading. */
export interface Phase {
  phase: 'import' | 'swap' | null;
  actions: NumberedAction[];
}

/**
 * A plan's actions under the phase each runs in, numbered in the order they run. A phase with
 * no action is left out. An action whose phase is not `import` is shown with the swap, so one
 * the panel was not taught is never listed as harmless.
 */
export function phases(plan: RestoreKindPlan): Phase[] {
  const numbered = plan.actions.map((action, index) => ({ number: index + 1, action }));
  if (plan.kind === 'restore-clear') {
    return numbered.length ? [{ phase: null, actions: numbered }] : [];
  }
  const importing = numbered.filter((_, index) => plan.actions[index].phase === 'import');
  const swapping = numbered.filter((_, index) => plan.actions[index].phase !== 'import');
  const found: Phase[] = [{ phase: 'import', actions: importing }, { phase: 'swap', actions: swapping }];
  return found.filter((phase) => phase.actions.length > 0);
}
