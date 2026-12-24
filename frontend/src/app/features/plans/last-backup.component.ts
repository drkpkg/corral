import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { Router } from '@angular/router';

import { LastBackupLevel, Plan } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { CORRAL_UI } from '../../shared/ui';
import { DeletePlanner } from './delete-planner';
import { DeleteRefusalComponent } from './delete-refusal.component';
import { otherLevels } from './last-backup';

/** What a delete plan does about a last backup (ADR 0020), and the same delete with another one. */
@Component({
  selector: 'corral-last-backup',
  imports: [DeleteRefusalComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <corral-card [heading]="t().plans.last.heading">
      <div class="flex flex-col gap-3 text-small">
        @if (last(); as l) {
          <p>{{ text() }}</p>
          @if (l.state === 'take' || l.state === 'reuse') {
            <p>{{ t().plans.last.ifFails }}</p>
            @if (l.pre && l.state === 'take') {
              <p class="text-ink-soft">{{ t().plans.last.pre(l.pre) }}</p>
            }
            <dl class="grid gap-3 sm:grid-cols-2">
              @if (l.target) {
                <div><dt class="text-meta text-muted uppercase">{{ t().plans.last.target }}</dt><dd><code>{{ l.target }}</code></dd></div>
              }
              <div><dt class="text-meta text-muted uppercase">{{ t().plans.last.volumes }}</dt><dd><code>{{ l.volumes.join(', ') || '—' }}</code></dd></div>
            </dl>
            @if (l.lost.length) {
              <corral-alert tone="warning">{{ t().plans.last.lost(l.lost.join(', ')) }}</corral-alert>
            }
          }
          @if (others().length) {
            <div class="flex flex-wrap items-center gap-2 border-t border-line-soft pt-3">
              @for (level of others(); track level) {
                <button corralButton size="sm" type="button" [disabled]="planner.busy()" (click)="change(level)">{{ t().plans.last.choose[level] }}</button>
              }
              <span class="text-meta text-muted">{{ t().plans.last.chooseHint }}</span>
            </div>
          }
        } @else {
          <p>{{ t().plans.last.unknown }}</p>
        }
        <corral-delete-refusal [planner]="planner" (chosen)="change($event)" />
      </div>
    </corral-card>
  `,
})
export class LastBackupComponent {
  private readonly router = inject(Router);
  private readonly auth = inject(AuthService);
  protected readonly planner = new DeletePlanner(inject(ApiService));
  protected readonly t = t;

  readonly plan = input.required<Plan>();

  protected readonly last = computed(() => this.plan().last_backup ?? null);
  protected readonly text = computed(() => {
    const words = t().plans.last;
    const last = this.last();
    switch (last?.state) {
      case 'take':
        return last.asked === 'none' ? words.unknown : words.take[last.asked];
      case 'reuse':
        return words.reuse;
      case 'skipped':
        return last.by === 'manifest' ? words.skippedByManifest : words.skippedByPlan;
      case 'none':
        return words.none;
      default:
        return words.unknown;
    }
  });
  protected readonly others = computed(() => {
    const last = this.last();
    return last && this.plan().status === 'ready' && this.auth.can('operator') ? otherLevels(last) : [];
  });

  protected async change(level: LastBackupLevel): Promise<void> {
    const { stack, last_backup: last } = this.plan();
    const id = await this.planner.plan(stack, level === last?.manifest ? undefined : level);
    if (id) {
      await this.router.navigate(['/plans', id]);
    }
  }
}
