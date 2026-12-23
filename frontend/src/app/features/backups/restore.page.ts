import { ChangeDetectionStrategy, Component, OnInit, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage, apiProblems } from '../../core/api-error';
import { RestoreOptions, RestoreSpool, RestoreTargetVolume } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { formatAbsolute, formatBytes, formatWhen } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';
import {
  SourceVolume,
  VolumeMap,
  complete,
  emptyMap,
  faults,
  fillByName,
  orderTargets,
  refused,
  restoreRequest,
  tooFew,
  tooSmall,
  unknownSpool,
} from './restore-map';

/**
 * Where a backup is restored and which of the stack's volumes each of its volumes replaces
 * (ADR 0020, "Restore"). It only makes the plan: the plan page says what would change, and
 * nothing does until that plan is applied.
 */
@Component({
  selector: 'corral-restore',
  imports: [FormsModule, RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().backups.restore.title" [eyebrow]="eyebrow()">
      <a corralButton="ghost" routerLink="/backups">{{ t().common.cancel }}</a>
    </corral-page-header>

    @if (options(); as o) {
      <corral-card class="mb-4">
        <dl class="grid gap-3 text-small sm:grid-cols-4">
          <div><dt class="text-meta text-muted uppercase">{{ t().backups.restore.source }}</dt><dd><code>{{ o.backup.stack }}</code></dd></div>
          <div>
            <dt class="text-meta text-muted uppercase">{{ t().backups.restore.date }}</dt>
            <dd><time [attr.datetime]="o.backup.created_at" [title]="absolute(o.backup.created_at)">{{ when(o.backup.created_at) }}</time></dd>
          </div>
          <div><dt class="text-meta text-muted uppercase">{{ t().backups.restore.target }}</dt><dd><code>{{ o.backup.target }}</code></dd></div>
          <div><dt class="text-meta text-muted uppercase">{{ t().backups.restore.status }}</dt><dd><corral-status-pill kind="backup" [status]="o.backup.status" /></dd></div>
        </dl>
      </corral-card>

      @if (refused(o)) {
        <corral-alert tone="warning" [heading]="t().backups.restore.refused">
          @if (o.refusal) {
            <span>{{ o.refusal }}</span>
          }
        </corral-alert>
      } @else if (!targets().length) {
        <corral-empty-state [heading]="t().backups.restore.noTargets" />
      } @else {
        <form class="flex max-w-3xl flex-col gap-4 rounded-panel border border-line bg-surface p-5" (ngSubmit)="submit()">
          <corral-field [label]="t().backups.restore.into" controlId="restore-target" [hint]="revisionHint()">
            <select corralControl id="restore-target" name="target" [ngModel]="target()" (ngModelChange)="setTarget($event)">
              <option value="" disabled>{{ t().backups.restore.chooseStack }}</option>
              @for (option of targets(); track option.stack) {
                <option [value]="option.stack">{{ t().backups.restore.stackOption(option.stack, option.same) }}</option>
              }
            </select>
          </corral-field>

          @if (chosen(); as stack) {
            @if (stack.unfinished_restore) {
              <corral-alert tone="warning">
                <span>{{ t().backups.restore.unfinished }}</span>
                <a corralButton size="sm" class="ml-auto" [routerLink]="['/stacks', stack.stack]">{{ t().backups.restore.goToStack }}</a>
              </corral-alert>
            } @else if (stack.open_operation !== null) {
              <corral-alert tone="warning">
                <span>{{ t().backups.restore.operationOpen(stack.open_operation) }}</span>
                <a corralButton size="sm" class="ml-auto" [routerLink]="['/operations', stack.open_operation]">{{ t().backups.restore.seeOperation }}</a>
              </corral-alert>
            }

            @if (few()) {
              <corral-alert tone="warning">{{ t().backups.restore.tooFew(o.backup.volumes.length, stack.volumes.length) }}</corral-alert>
            }

            @if (stack.volumes.length) {
              <div class="overflow-x-auto">
                <table corralTable [dense]="true">
                  <thead>
                    <tr corralTr>
                      <th corralTh>{{ t().backups.restore.backupVolume }}</th>
                      <th corralTh>{{ t().backups.restore.stackVolume }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (volume of o.backup.volumes; track volume.name) {
                      <tr corralTr>
                        <td corralTd>
                          <span class="flex flex-col items-start">
                            <code>{{ volume.name }}</code>
                            <span class="text-meta text-muted">{{ t().backups.restore.archive(volume.size, bytes(volume.bytes)) }}</span>
                          </span>
                        </td>
                        <td corralTd>
                          <select corralControl [name]="'volume-' + volume.name" [invalid]="!!faultText(volume)"
                                  [attr.aria-label]="t().backups.restore.volumeFor(volume.name)"
                                  [ngModel]="map()[volume.name]" (ngModelChange)="choose(volume.name, $event)">
                            <option value="">{{ t().backups.restore.chooseVolume }}</option>
                            @for (choice of stack.volumes; track choice.name) {
                              <option [value]="choice.name" [disabled]="small(volume, choice)">{{ choiceLabel(volume, choice) }}</option>
                            }
                          </select>
                          @if (faultText(volume); as text) {
                            <p class="mt-1 whitespace-normal text-meta text-danger">{{ text }}</p>
                          }
                        </td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            } @else {
              <p class="text-small text-muted">{{ t().backups.restore.noVolumes }}</p>
            }
          }

          @if (error() && !onlySpool()) {
            <corral-alert tone="danger">
              <span>{{ error() }}</span>
              @for (problem of problems(); track $index) {
                <p class="basis-full"><code>{{ problem }}</code></p>
              }
            </corral-alert>
          }

          @if (spool(); as s) {
            <corral-alert tone="warning" [heading]="t().backups.restore.spoolHeading">
              <span>{{ spoolText(s) }}</span>
              <span class="basis-full">{{ t().backups.restore.spoolRisk }}</span>
              <label class="flex basis-full items-center gap-2 text-ink">
                <input type="checkbox" name="accept-spool" [ngModel]="accept()" (ngModelChange)="accept.set($event)" />
                {{ t().backups.restore.acceptSpool }}
              </label>
            </corral-alert>
          }

          @if (auth.can('operator')) {
            <p class="text-small text-muted">{{ t().backups.restore.nothingYet }}</p>
            <div class="flex flex-wrap justify-end gap-2" corralFormActions>
              <button corralButton type="button" [disabled]="!canFill()" (click)="fill()">{{ t().backups.restore.fill }}</button>
              <button corralButton="primary" type="submit" [busy]="planning()" [disabled]="!canPlan()">
                {{ planning() ? t().backups.restore.planning : t().backups.restore.plan }}
              </button>
            </div>
          }
        </form>
      }
    } @else if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    } @else {
      <p class="text-small text-muted">{{ t().common.loading }}</p>
    }
  `,
})
export class RestorePage implements OnInit {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;
  protected readonly small = tooSmall;
  protected readonly refused = refused;

  /** The backup's id. */
  readonly id = input.required<string>();

  protected readonly options = signal<RestoreOptions | null>(null);
  protected readonly target = signal('');
  protected readonly map = signal<VolumeMap>({});
  protected readonly planning = signal(false);
  protected readonly error = signal('');
  protected readonly problems = signal<string[]>([]);
  /** The last refusal read no free space where Incus spools the archives: the form offers to go on. */
  protected readonly spool = signal<RestoreSpool | null>(null);
  protected readonly accept = signal(false);
  /** That is all the refusal said, so the form's own words stand in for the API's. */
  protected readonly onlySpool = computed(() => this.spool() !== null && this.problems().length === 1);

  private readonly sources = computed<SourceVolume[]>(() => this.options()?.backup.volumes ?? []);
  protected readonly targets = computed(() => orderTargets(this.options()?.targets ?? []));
  protected readonly chosen = computed(() => this.targets().find((option) => option.stack === this.target()) ?? null);
  private readonly volumes = computed(() => this.chosen()?.volumes ?? []);
  private readonly faults = computed(() => faults(this.sources(), this.volumes(), this.map()));
  protected readonly few = computed(() => !!this.chosen() && tooFew(this.sources(), this.volumes()));

  protected readonly eyebrow = computed(() => {
    const backup = this.options()?.backup;
    return backup ? t().backups.restore.eyebrow(backup.stack, formatWhen(backup.created_at)) : '';
  });
  protected readonly revisionHint = computed(() => {
    const stack = this.chosen();
    if (!stack) {
      return '';
    }
    return stack.applied ? t().backups.restore.revisionApplied(stack.revision) : t().backups.restore.revisionLatest(stack.revision);
  });
  protected readonly canFill = computed(() => {
    const filled = fillByName(this.sources(), this.volumes(), this.map());
    return this.sources().some((source) => filled[source.name] !== this.map()[source.name]);
  });
  protected readonly canPlan = computed(
    () => !this.planning() && !this.chosen()?.unfinished_restore && complete(this.sources(), this.volumes(), this.map()),
  );

  async ngOnInit(): Promise<void> {
    try {
      const options = await this.api.restoreOptions(this.id());
      this.options.set(options);
      this.map.set(emptyMap(options.backup.volumes));
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().backups.restore.readFailed));
    }
  }

  /** Another stack has other volumes, so the rows start over. */
  protected setTarget(stack: string): void {
    this.target.set(stack);
    this.map.set(emptyMap(this.sources()));
    // Another stack may be on another member, with another place to spool.
    this.spool.set(null);
    this.accept.set(false);
    this.clearError();
  }

  protected choose(source: string, volume: string): void {
    this.map.update((map) => ({ ...map, [source]: volume }));
  }

  protected fill(): void {
    this.map.set(fillByName(this.sources(), this.volumes(), this.map()));
  }

  protected async submit(): Promise<void> {
    const stack = this.chosen();
    if (!stack || !this.canPlan()) {
      return;
    }
    this.planning.set(true);
    this.clearError();
    try {
      const request = restoreRequest(this.id(), this.sources(), this.map(), this.spool() !== null && this.accept());
      const plan = await this.api.restorePlan(stack.stack, request);
      await this.router.navigate(['/plans', plan.id]);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().backups.restore.planFailed));
      this.problems.set(apiProblems(error));
      this.spool.set(unknownSpool(error));
    } finally {
      this.planning.set(false);
    }
  }

  protected choiceLabel(source: SourceVolume, choice: RestoreTargetVolume): string {
    const words = t().backups.restore;
    return tooSmall(source, choice)
      ? words.smallOption(choice.name, choice.size, source.size)
      : words.volumeOption(choice.name, choice.size);
  }

  /** A row that is only not set yet has nothing wrong to show. */
  protected faultText(source: SourceVolume): string {
    const words = t().backups.restore.faults;
    switch (this.faults()[source.name]) {
      case 'gone':
        return words.gone;
      case 'small':
        return words.small(source.size);
      case 'shared':
        return words.shared;
      default:
        return '';
    }
  }

  protected spoolText(spool: RestoreSpool): string {
    const words = t().backups.restore;
    const needed = formatBytes(spool.needed);
    return spool.volume ? words.spoolOnVolume(spool.member, spool.volume, needed) : words.spoolOnDisk(spool.member, needed);
  }

  protected bytes(value: number | null): string {
    return formatBytes(value);
  }

  protected when(at: string): string {
    return formatWhen(at);
  }

  protected absolute(at: string): string {
    return formatAbsolute(at);
  }

  private clearError(): void {
    this.error.set('');
    this.problems.set([]);
  }
}
