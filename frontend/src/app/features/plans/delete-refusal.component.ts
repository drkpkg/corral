import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import { LastBackupLevel } from '../../core/api-types';
import { t } from '../../core/i18n';
import { CORRAL_UI } from '../../shared/ui';
import { DeletePlanner } from './delete-planner';

/** Why a delete plan was refused, and a button for each lower last backup it could have. */
@Component({
  selector: 'corral-delete-refusal',
  imports: [...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block empty:hidden' },
  template: `
    @if (planner().error()) {
      <corral-alert tone="danger">
        <span>{{ planner().error() }}</span>
        @for (problem of planner().problems(); track $index) {
          <p class="basis-full break-words"><code>{{ problem }}</code></p>
        }
        @if (planner().offers().length) {
          <p class="basis-full">{{ t().plans.last.offers }}</p>
          @for (level of planner().offers(); track level) {
            <button corralButton size="sm" type="button" [disabled]="planner().busy()" (click)="chosen.emit(level)">{{ t().plans.last.choose[level] }}</button>
          }
        }
      </corral-alert>
    }
  `,
})
export class DeleteRefusalComponent {
  protected readonly t = t;
  readonly planner = input.required<DeletePlanner>();
  readonly chosen = output<LastBackupLevel>();
}
