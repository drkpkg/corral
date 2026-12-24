import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { Stack } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { firstLine } from '../../shared/format';
import { CORRAL_UI, Pages } from '../../shared/ui';
import { scheduleStatus } from '../backups/schedule';

@Component({
  selector: 'corral-stack-list',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().stacks.list.title">
      @if (auth.can('operator') && stacks()?.length !== 0) {
        <a corralButton="primary" routerLink="/stacks/new">{{ t().stacks.list.new }}</a>
      }
    </corral-page-header>

    @if (error()) {
      <corral-alert tone="danger" class="mb-4">{{ error() }}</corral-alert>
    }

    <corral-card [padded]="false">
      @if (stacks(); as list) {
        @if (list.length === 0) {
          <corral-empty-state [heading]="t().stacks.list.empty">
            @if (auth.can('operator')) {
              <a corralButton="primary" routerLink="/stacks/new">{{ t().stacks.list.new }}</a>
            }
          </corral-empty-state>
        } @else {
          <div class="overflow-x-auto">
            <table corralTable>
              <thead>
                <tr corralTr>
                  <th corralTh>{{ t().common.name }}</th>
                  <th corralTh>{{ t().common.status }}</th>
                  <th corralTh>{{ t().stacks.list.revision }}</th>
                  <th corralTh>{{ t().common.project }}</th>
                  <th corralTh>{{ t().stacks.list.member }}</th>
                  <th corralTh>{{ t().stacks.list.backups }}</th>
                </tr>
              </thead>
              <tbody>
                @for (stack of pages.items(); track stack.id) {
                  <tr corralTr>
                    <td corralTd>
                      <a [routerLink]="['/stacks', stack.name]" class="text-accent hover:underline">
                        <code>{{ stack.name }}</code>
                      </a>
                    </td>
                    <td corralTd><corral-status-pill kind="stack" [status]="stack.status" /></td>
                    <td corralTd>
                      <code>{{ stack.applied_revision ?? '—' }} / {{ stack.latest_revision }}</code>
                      @if (stack.applied_revision !== stack.latest_revision) {
                        <corral-badge tone="warning" class="ml-2">{{ t().stacks.list.unapplied }}</corral-badge>
                      }
                    </td>
                    <td corralTd><code>{{ stack.project }}</code></td>
                    <td corralTd><code>{{ stack.member ?? '—' }}</code></td>
                    <td corralTd>
                      @if (stack.backups; as backups) {
                        <span class="flex flex-col items-start gap-1">
                          <corral-status-pill kind="schedule" [status]="scheduleStatus(backups)" />
                          @if (backups.attention; as attention) {
                            <a [routerLink]="['/stacks', stack.name]" class="max-w-80 text-meta break-words whitespace-normal hover:underline" [class]="attention.kind === 'copy-left' ? 'text-warning' : 'text-danger'">{{ firstLine(attention.reason) }}</a>
                          }
                        </span>
                      } @else {
                        —
                      }
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          <corral-pager [pages]="pages" [label]="t().stacks.list.pages" />
        }
      } @else {
        <p class="px-5 py-4 text-small text-muted">{{ t().common.loading }}</p>
      }
    </corral-card>
  `,
})
export class StackListPage {
  private readonly api = inject(ApiService);
  protected readonly auth = inject(AuthService);
  protected readonly stacks = signal<Stack[] | null>(null);
  protected readonly pages = new Pages(computed(() => this.stacks() ?? []));
  protected readonly error = signal('');
  protected readonly t = t;
  protected readonly firstLine = firstLine;
  protected readonly scheduleStatus = scheduleStatus;

  constructor() {
    this.api
      .stacks()
      .then((answer) => this.stacks.set(answer.stacks))
      .catch((error) => this.error.set(apiErrorMessage(error, t().stacks.list.readFailed)));
  }
}
