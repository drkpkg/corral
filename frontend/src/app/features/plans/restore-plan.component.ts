import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { RestorePlan, RestorePlanService } from '../../core/api-types';
import { t } from '../../core/i18n';
import { formatAbsolute, formatBytes, formatWhen } from '../../shared/format';
import { BadgeTone, CORRAL_UI } from '../../shared/ui';
import { Phase, RestoreKindPlan, effects, phases, spoolState } from './restore-plan';

const SECRET_TONES: Record<string, BadgeTone> = { differs: 'warning', set: 'danger' };

/** Where Incus spools the archives and what is free there, or '' when nothing is left to import. */
function spoolLine(plan: RestorePlan): string {
  const words = t().plans.restore;
  const spool = plan.spool;
  switch (spoolState(plan)) {
    case 'known':
      return words.spool(formatBytes(spool.needed), spool.volume ?? spool.member, spool.member, formatBytes(spool.free));
    case 'unknown':
      return words.spoolUnknown(formatBytes(spool.needed), spool.member);
    default:
      return '';
  }
}

/**
 * A restore plan, or the plan that deletes what a restore kept (ADR 0020, "Restore"): what it
 * replaces, which secrets it sets, which services it stops, and its actions under the phase each
 * runs in. Applying either one asks first, and says what is lost.
 */
@Component({
  selector: 'corral-restore-plan',
  imports: [FormsModule, RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex flex-col gap-4' },
  template: `
    @if (restore(); as p) {
      @if (p.continues) {
        <corral-alert tone="info">{{ t().plans.restore.continues(p.continues) }}</corral-alert>
      }

      <corral-card [heading]="t().plans.restore.backup">
        <dl class="grid gap-3 text-small sm:grid-cols-4">
          <div>
            <dt class="text-meta text-muted uppercase">{{ t().plans.restore.source }}</dt>
            <dd class="flex flex-wrap items-center gap-2">
              <a [routerLink]="['/stacks', p.backup.stack]" class="font-mono text-accent hover:underline">{{ p.backup.stack }}</a>
              <corral-badge [tone]="p.backup.same_stack ? 'neutral' : 'warning'">
                {{ p.backup.same_stack ? t().plans.restore.sameStack : t().plans.restore.otherStack }}
              </corral-badge>
            </dd>
          </div>
          <div>
            <dt class="text-meta text-muted uppercase">{{ t().plans.restore.date }}</dt>
            <dd>{{ when(p.backup.created_at) }} · {{ t().plans.restore.backupRevision(p.backup.revision) }}</dd>
          </div>
          <div><dt class="text-meta text-muted uppercase">{{ t().plans.restore.target }}</dt><dd><code>{{ p.backup.target }}</code></dd></div>
          <div><dt class="text-meta text-muted uppercase">{{ t().plans.restore.status }}</dt><dd><corral-status-pill kind="backup" [status]="p.backup.status" /></dd></div>
        </dl>
      </corral-card>

      <corral-card [heading]="t().plans.restore.volumes" [padded]="false">
        <div class="overflow-x-auto">
          <table corralTable [dense]="true">
            <thead>
              <tr corralTr>
                <th corralTh>{{ t().plans.restore.toVolume }}</th>
                <th corralTh>{{ t().plans.restore.effect }}</th>
                <th corralTh>{{ t().plans.restore.fromBackup }}</th>
                <th corralTh>{{ t().plans.restore.incusName }}</th>
                <th corralTh class="text-right">{{ t().plans.restore.size }}</th>
                <th corralTh>{{ t().plans.restore.keptAs }}</th>
              </tr>
            </thead>
            <tbody>
              @for (volume of p.volumes; track volume.to) {
                <tr corralTr>
                  <td corralTd class="font-mono font-medium">{{ volume.to }}</td>
                  <td corralTd>
                    <span class="flex flex-wrap items-center gap-1">
                      <corral-badge [tone]="volume.mode === 'replace' ? 'warning' : 'info'">{{ modeLabel(volume.mode) }}</corral-badge>
                      @if (volume.imported) {
                        <corral-badge tone="success">{{ t().plans.restore.imported }}</corral-badge>
                      }
                    </span>
                  </td>
                  <td corralTd>
                    <span class="flex flex-col items-start">
                      <code>{{ volume.from }}</code>
                      <span class="text-meta text-muted">{{ t().plans.restore.archive(volume.backup_size, bytes(volume.bytes)) }}</span>
                    </span>
                  </td>
                  <td corralTd>
                    <span class="flex flex-col items-start">
                      <code>{{ volume.name }}</code>
                      <span class="text-meta text-muted">{{ t().plans.restore.inPool(volume.pool) }}</span>
                    </span>
                  </td>
                  <td corralTd class="text-right">{{ volume.size }}</td>
                  <td corralTd class="font-mono">{{ volume.kept ?? '—' }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      </corral-card>

      <div class="grid gap-4 lg:grid-cols-3">
        <corral-card [heading]="t().plans.restore.secrets" [tip]="t().plans.restore.secretsTip">
          @if (p.secrets.length) {
            <ul class="flex flex-col gap-2">
              @for (secret of p.secrets; track secret.name) {
                <li class="flex flex-wrap items-center justify-between gap-2">
                  <code class="text-ink">{{ secret.name }}</code>
                  <corral-badge [tone]="secretTone(secret.state)">{{ secretLabel(secret.state) }}</corral-badge>
                </li>
              }
            </ul>
          } @else {
            <p class="text-small text-muted">{{ t().plans.restore.noSecrets }}</p>
          }
        </corral-card>

        <corral-card [heading]="t().plans.restore.services" [padded]="false" class="lg:col-span-2">
          @if (p.services.length) {
            <div class="overflow-x-auto">
              <table corralTable [dense]="true">
                <thead>
                  <tr corralTr>
                    <th corralTh>{{ t().plans.restore.service }}</th>
                    <th corralTh>{{ t().plans.restore.instance }}</th>
                    <th corralTh>{{ t().plans.restore.now }}</th>
                    <th corralTh>{{ t().plans.restore.during }}</th>
                    <th corralTh>{{ t().plans.restore.probe }}</th>
                  </tr>
                </thead>
                <tbody>
                  @for (service of p.services; track service.instance) {
                    <tr corralTr>
                      <td corralTd class="font-mono font-medium">{{ service.service }}</td>
                      <td corralTd class="font-mono">{{ service.instance }}</td>
                      <td corralTd><corral-status-pill kind="instance" [status]="service.status" /></td>
                      <td corralTd [class.text-danger]="service.stop">{{ cycle(service) }}</td>
                      <td corralTd>{{ service.probe ?? t().plans.restore.noProbe }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          } @else {
            <p class="px-5 py-4 text-small text-muted">{{ t().plans.restore.noServices }}</p>
          }
        </corral-card>
      </div>
    }

    @if (clear(); as p) {
      <corral-card [heading]="t().plans.clear.volumes" [padded]="false">
        <div class="overflow-x-auto">
          <table corralTable [dense]="true">
            <thead>
              <tr corralTr>
                <th corralTh>{{ t().plans.clear.name }}</th>
                <th corralTh>{{ t().plans.clear.role }}</th>
                <th corralTh>{{ t().plans.clear.what }}</th>
                <th corralTh class="text-right">{{ t().plans.clear.size }}</th>
              </tr>
            </thead>
            <tbody>
              @for (volume of p.volumes; track volume.name) {
                <tr corralTr>
                  <td corralTd>
                    <span class="flex flex-col items-start">
                      <code class="font-medium">{{ volume.name }}</code>
                      <span class="text-meta text-muted">{{ t().plans.restore.inPool(volume.pool) }}</span>
                    </span>
                  </td>
                  <td corralTd class="font-mono">{{ volume.role }}</td>
                  <td corralTd>{{ kindLabel(volume.kind) }}</td>
                  <td corralTd class="text-right">{{ volume.size }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="border-t border-line px-5 py-3 text-small text-muted">{{ t().plans.clear.ofRestore(p.restore) }}</p>
      </corral-card>
    }

    <corral-card [heading]="t().plans.actions" [padded]="false">
      @for (phase of phases(); track phase.phase) {
        @if (phase.phase) {
          <h3 class="border-y border-line bg-sunken px-5 py-2 text-meta font-medium text-muted uppercase first:border-t-0">{{ phaseLabel(phase) }}</h3>
        }
        <ol class="divide-y divide-line">
          @for (item of phase.actions; track item.number) {
            <li class="flex items-baseline gap-3 px-5 py-2.5" [class.text-danger]="item.action.summary.trim().startsWith('-')">
              <span class="w-6 shrink-0 text-right text-meta text-muted">{{ item.number }}</span>
              <code class="whitespace-pre-wrap">{{ item.action.summary.trim() }}</code>
              <span class="ml-auto shrink-0 text-meta text-muted">{{ t().plans.upTo(item.action.timeout) }}</span>
            </li>
          }
        </ol>
      } @empty {
        <p class="px-5 py-4 text-small text-ink-soft">{{ restore() ? t().plans.restore.noActions : t().plans.clear.noActions }}</p>
      }
      @for (line of spaceLines(); track $index) {
        <p class="border-t border-line px-5 py-3 text-small text-ink-soft">{{ line }}</p>
      }
      @for (note of plan().notes; track $index) {
        <p class="border-t border-line px-5 py-3 text-small text-muted">{{ t().plans.note(note) }}</p>
      }
    </corral-card>

    @if (error() && !confirming()) {
      <corral-alert tone="danger">
        <span>{{ error() }}</span>
        @for (problem of problems(); track $index) {
          <p class="basis-full"><code>{{ problem }}</code></p>
        }
      </corral-alert>
    }

    @if (canApply()) {
      <div class="flex flex-wrap items-center gap-3">
        <button corralButton="danger" type="button" [disabled]="busy()" (click)="open()">
          {{ restore() ? t().plans.restore.apply : t().plans.clear.apply }}
        </button>
      </div>
    }

    <corral-dialog [heading]="confirmHeading()" [open]="confirming()" [busy]="busy()" (closed)="confirming.set(false)">
      @if (confirming()) {
        <ul class="flex flex-col gap-2 text-small">
          @for (line of lost(); track $index) {
            <li>{{ line }}</li>
          }
        </ul>
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="confirm()">
          <corral-field [label]="t().common.typeToConfirm(plan().stack)" controlId="confirm-restore-plan">
            <input corralControl id="confirm-restore-plan" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="confirmation" />
          </corral-field>
          @if (attempted() && error()) {
            <corral-alert tone="danger">
              <span>{{ error() }}</span>
              @for (problem of problems(); track $index) {
                <p class="basis-full"><code>{{ problem }}</code></p>
              }
            </corral-alert>
          }
          <div class="flex justify-end gap-2">
            <button corralButton type="button" [disabled]="busy()" (click)="confirming.set(false)">{{ t().common.cancel }}</button>
            <button corralButton="danger" type="submit" [busy]="busy()"
                    [disabled]="busy() || !canApply() || confirmation !== plan().stack">
              {{ confirmLabel() }}
            </button>
          </div>
        </form>
      }
    </corral-dialog>
  `,
})
export class RestorePlanComponent {
  protected readonly t = t;

  readonly plan = input.required<RestoreKindPlan>();
  /** The plan is ready and the reader may apply it. */
  readonly canApply = input(false);
  readonly busy = input(false);
  /** Why the last apply was refused, as the API sent it. */
  readonly error = input('');
  readonly problems = input<string[]>([]);
  /** Confirmed: apply this plan. */
  readonly apply = output<void>();

  protected readonly confirming = signal(false);
  /** An apply was asked for since the dialog opened, so `error` is about it. */
  protected readonly attempted = signal(false);
  protected confirmation = '';

  protected readonly restore = computed(() => {
    const plan = this.plan();
    return plan.kind === 'restore' ? plan : null;
  });
  protected readonly clear = computed(() => {
    const plan = this.plan();
    return plan.kind === 'restore-clear' ? plan : null;
  });
  protected readonly phases = computed(() => phases(this.plan()));

  protected readonly spaceLines = computed(() => {
    const restore = this.restore();
    if (restore?.space.length) {
      const lines = restore.space.map((s) => t().plans.restore.space(formatBytes(s.needed), s.pool, s.member, formatBytes(s.free)));
      const spool = spoolLine(restore);
      return spool ? [...lines, spool] : lines;
    }
    const books = Object.entries(this.plan().books ?? {}).map(([pool, amount]) => t().plans.booksIn(formatBytes(amount), pool));
    return books.length ? [t().plans.books(books.join(', '))] : [];
  });

  /** What the confirmation says is replaced, overwritten, stopped or deleted. */
  protected readonly lost = computed(() => {
    const clear = this.clear();
    if (clear) {
      return [t().plans.clear.deletes(clear.volumes.map((volume) => volume.name).join(', '))];
    }
    const restore = this.restore()!;
    const words = t().plans.restore;
    const found = effects(restore);
    const lines: string[] = [];
    if (found.replaced.length) {
      lines.push(words.replaces(found.replaced.join(', '), formatAbsolute(restore.backup.created_at)), words.keeps);
    }
    if (found.created.length) {
      lines.push(words.creates(found.created.join(', ')));
    }
    if (found.secrets.length) {
      lines.push(words.setsSecrets(found.secrets.join(', ')));
    }
    if (found.stopped.length) {
      lines.push(words.stops(found.stopped.join(', ')));
    }
    return lines;
  });

  protected readonly confirmHeading = computed(() =>
    this.restore() ? t().plans.restore.confirmHeading(this.plan().stack) : t().plans.clear.confirmHeading(this.plan().stack),
  );
  protected readonly confirmLabel = computed(() => {
    if (this.busy()) {
      return t().plans.restore.starting;
    }
    return this.restore() ? t().plans.restore.confirm : t().plans.clear.confirm;
  });

  protected open(): void {
    this.confirmation = '';
    this.attempted.set(false);
    this.confirming.set(true);
  }

  protected confirm(): void {
    if (this.confirmation !== this.plan().stack || !this.canApply()) {
      return;
    }
    this.attempted.set(true);
    this.apply.emit();
  }

  /** A restore that stops no service, as into a stack with no instances, only has an order. */
  protected phaseLabel(phase: Phase): string {
    const words = t().plans.restore;
    if (phase.phase === 'import') {
      return words.whileRunning;
    }
    return this.restore()?.services.some((service) => service.stop) ? words.whileStopped : words.afterImport;
  }

  protected modeLabel(mode: string): string {
    return (t().plans.restore.modes as Record<string, string>)[mode] ?? mode;
  }

  protected kindLabel(kind: string): string {
    return (t().plans.clear.kinds as Record<string, string>)[kind] ?? kind;
  }

  /** A state the panel was not taught shows as it came. */
  protected secretLabel(state: string): string {
    return (t().plans.restore.secretStates as Record<string, string>)[state] ?? state;
  }

  protected secretTone(state: string): BadgeTone {
    return SECRET_TONES[state] ?? 'neutral';
  }

  protected cycle(service: RestorePlanService): string {
    const words = t().plans.restore.cycles;
    if (service.stop) {
      return service.start ? words.both : words.stop;
    }
    return service.start ? words.start : words.none;
  }

  protected bytes(value: number | null): string {
    return formatBytes(value);
  }

  protected when(at: string): string {
    return formatWhen(at);
  }
}
