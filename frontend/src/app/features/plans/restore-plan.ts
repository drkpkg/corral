import { AnyPlan, ClearPlan, PlanAction, RestorePlan } from '../../core/api-types';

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
 * What a plan knows of the space where Incus spools its archives. `none`: nothing is left to
 * import, or the plan predates the field. `unknown`: it was made without that figure.
 */
export function spoolState(plan: Pick<RestorePlan, 'spool'>): 'none' | 'known' | 'unknown' {
  const spool = plan.spool as RestorePlan['spool'] | undefined;
  if (!spool || spool.needed <= 0) {
    return 'none';
  }
  return spool.free === null ? 'unknown' : 'known';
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
