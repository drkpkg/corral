import { ChangeDetectionStrategy, Component, computed, input, model } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { RestoreSpool } from '../../core/api-types';
import { t } from '../../core/i18n';
import { formatBytes } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';

/**
 * Nobody can read how much room is left where Incus writes the archives before it extracts them.
 * A restore and a verification go on only when the user accepts it.
 */
@Component({
  selector: 'corral-spool-notice',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <corral-alert tone="warning" [heading]="t().backups.restore.spoolHeading">
      <span>{{ text() }}</span>
      <span class="basis-full">{{ risk() }}</span>
      <label class="flex basis-full items-center gap-2 text-ink">
        <input type="checkbox" name="accept-spool" [ngModel]="accepted()" (ngModelChange)="accepted.set($event)" [ngModelOptions]="{ standalone: true }" />
        {{ acceptLabel() }}
      </label>
    </corral-alert>
  `,
})
export class SpoolNoticeComponent {
  protected readonly t = t;

  readonly spool = input.required<RestoreSpool>();
  /** What happens when it does not fit. */
  readonly risk = input.required<string>();
  readonly acceptLabel = input.required<string>();
  readonly accepted = model(false);

  protected readonly text = computed(() => {
    const words = t().backups.restore;
    const { member, volume, needed } = this.spool();
    return volume ? words.spoolOnVolume(member, volume, formatBytes(needed)) : words.spoolOnDisk(member, formatBytes(needed));
  });
}
