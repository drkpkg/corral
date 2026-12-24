import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage, apiProblems } from '../../core/api-error';
import { LastBackupLevel, Revision, Stack, StackSecret } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { firstLine, formatWhen } from '../../shared/format';
import { principal } from '../../shared/principal';
import { CORRAL_UI, Pages } from '../../shared/ui';
import { StackBackupsComponent } from '../backups/stack-backups.component';
import { DeletePlanner } from '../plans/delete-planner';
import { DeleteRefusalComponent } from '../plans/delete-refusal.component';
import { deletionNotice } from './deletion';
import { StackRestoresComponent } from './stack-restores.component';

/** A deletion can wait hours for its last backup, so its page asks less often than an operation's. */
const DELETION_POLL_MS = 5000;

@Component({
  selector: 'corral-stack-detail',
  imports: [FormsModule, RouterLink, DeleteRefusalComponent, StackBackupsComponent, StackRestoresComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (stack(); as s) {
      <corral-page-header [heading]="s.name" [eyebrow]="s.project + (s.member ? ' · ' + s.member : '')">
        <corral-status-pill kind="stack" [status]="s.status" />
        @if (auth.can('operator')) {
          <a corralButton [routerLink]="['/stacks', s.name, 'edit']">{{ t().stacks.detail.editManifest }}</a>
          <button corralButton="primary" type="button" (click)="plan()" [disabled]="busy()">
            {{ t().stacks.detail.planRevision(s.latest_revision) }}
          </button>
        }
      </corral-page-header>

      @if (error()) {
        <corral-alert tone="danger" class="mb-4">
          {{ error() }}
          @for (problem of problems(); track $index) {
            <p><code>{{ problem }}</code></p>
          }
        </corral-alert>
      }

      @if (deletion(); as d) {
        <corral-alert class="mb-4" [tone]="d.notice === 'stopped' || d.notice === 'partial' ? 'danger' : 'info'">
          <span>{{ d.text }}</span>
          @if (d.error) {
            <span class="min-w-0 basis-full break-words">{{ firstLine(d.error) }}</span>
          }
          @if (d.operation !== null) {
            <a [routerLink]="['/operations', d.operation]" class="underline">{{ t().stacks.detail.deletion.seeOperation(d.operation) }}</a>
          }
        </corral-alert>
      }

      <div class="grid gap-4 lg:grid-cols-3">
        <div class="flex flex-col gap-4 lg:col-span-2">
          <corral-card [heading]="t().stacks.detail.lastOperation">
            @if (s.last_operation; as op) {
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <a [routerLink]="['/operations', op.id]" class="text-accent hover:underline">
                    {{ t().stacks.detail.operation }} <code>{{ op.id }}</code> · {{ t().stacks.detail.operationKinds[op.kind] }}
                  </a>
                  <p class="text-meta text-muted">{{ when(op.created_at) }} · {{ principal(op.created_by) }}</p>
                </div>
                <corral-status-pill kind="operation" [status]="op.status" />
              </div>
              @if (op.error) {
                <p class="mt-2 text-small text-danger">{{ firstLine(op.error) }}</p>
              }
            } @else {
              <p class="text-small text-muted">{{ t().stacks.detail.neverApplied }}</p>
            }
          </corral-card>

          @if (s.routes?.length) {
            <corral-card [heading]="t().stacks.detail.routes" [padded]="false"
                         [tip]="t().stacks.detail.routesTip">
              <ul class="divide-y divide-line">
                @for (route of s.routes; track route.host) {
                  <li class="flex flex-wrap items-baseline justify-between gap-2 px-5 py-3">
                    <a [href]="route.url" target="_blank" rel="noopener" class="text-accent hover:underline">
                      <code>{{ route.url }}</code>
                    </a>
                    <span class="text-meta text-muted">→ {{ route.service }}:{{ route.port }}</span>
                  </li>
                }
              </ul>
            </corral-card>
          }

          <corral-card [heading]="t().stacks.detail.revisions" [padded]="false">
            <ul class="divide-y divide-line">
              @for (revision of revisionPages.items(); track revision.number) {
                <li class="flex flex-wrap items-baseline justify-between gap-2 px-5 py-3">
                  <div>
                    <code class="text-ink">{{ revision.number }}</code>
                    @if (revision.number === s.applied_revision) {
                      <corral-badge tone="success" class="ml-2">{{ t().stacks.detail.applied }}</corral-badge>
                    }
                    <span class="ml-2 text-small text-ink-soft">{{ revision.message || t().stacks.detail.noMessage }}</span>
                  </div>
                  <span class="text-meta text-muted">{{ revision.author }} · {{ when(revision.created_at) }}</span>
                </li>
              }
            </ul>
            <corral-pager [pages]="revisionPages" [label]="t().stacks.detail.revisionPages" />
          </corral-card>
        </div>

        <div class="flex flex-col gap-4">
          <corral-card [heading]="t().stacks.detail.secrets"
                       [tip]="t().stacks.detail.secretsTip">
            @if (!s.secrets?.length) {
              <p class="text-small text-muted">{{ t().stacks.detail.noSecrets }}</p>
            }
            <ul class="flex flex-col gap-3">
              @for (secret of s.secrets; track secret.name) {
                <li>
                  <div class="flex items-center justify-between gap-2">
                    <code class="text-ink">{{ secret.name }}</code>
                    @if (secret.source === 'generate') {
                      <corral-badge tone="neutral">{{ t().stacks.detail.generated }}</corral-badge>
                    } @else if (secret.set) {
                      <corral-badge tone="success">{{ t().stacks.detail.defined }}</corral-badge>
                    } @else {
                      <corral-badge tone="danger">{{ t().stacks.detail.missing }}</corral-badge>
                    }
                  </div>
                  @if (secret.source === 'provided' && auth.can('operator')) {
                    @if (editing() === secret.name) {
                      <form ngNativeValidate class="mt-2 flex gap-2" (ngSubmit)="setSecret(secret)">
                        <input corralControl type="password" name="value" autocomplete="off"
                               [attr.aria-label]="t().stacks.detail.secretValue(secret.name)" [(ngModel)]="secretValue" />
                        <button corralButton="primary" size="sm" type="submit" [disabled]="!secretValue || busy()">{{ t().common.save }}</button>
                      </form>
                    } @else {
                      <button corralButton="ghost" size="sm" type="button" class="mt-1"
                              (click)="editing.set(secret.name); secretValue = ''">
                        {{ secret.set ? t().stacks.detail.changeValue : t().stacks.detail.setValue }}
                      </button>
                    }
                  }
                </li>
              }
            </ul>
          </corral-card>

          @if (auth.can('operator')) {
            <corral-card [heading]="t().stacks.detail.delete">
              <p class="text-small text-ink-soft">{{ t().stacks.detail.deleteText }}</p>
              <button corralButton="danger" size="sm" type="button" class="mt-3" (click)="planDelete()" [busy]="deletePlanner.busy()" [disabled]="busy() || deletePlanner.busy()">
                {{ t().stacks.detail.planDelete }}
              </button>
              <corral-delete-refusal class="mt-3" [planner]="deletePlanner" (chosen)="planDelete($event)" />
            </corral-card>
          }
        </div>
      </div>

      @if (s.role !== 'ingress') {
        <corral-stack-backups class="mt-4" [stack]="s.name" (changed)="load()" />
        <corral-stack-restores class="mt-4" [stack]="s.name" (changed)="load()" />
      }
    } @else if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    } @else {
      <p class="text-small text-muted">{{ t().common.loading }}</p>
    }
  `,
})
export class StackDetailPage {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  protected readonly auth = inject(AuthService);

  readonly name = input.required<string>();

  protected readonly stack = signal<Stack | null>(null);
  protected readonly deletePlanner = new DeletePlanner(this.api);
  protected readonly deletion = computed(() => {
    const deletion = this.stack()?.deletion;
    const notice = deletionNotice(deletion);
    if (!deletion || !notice) {
      return null;
    }
    const words = t().stacks.detail.deletion;
    const text = { 'backing-up': words.backingUp, destroying: words.destroying, stopped: words.stopped, partial: words.partial }[notice];
    return { notice, text, error: deletion.error, operation: deletion.operation };
  });
  private timer: ReturnType<typeof setTimeout> | undefined;
  private destroyed = false;
  private readError = '';
  protected readonly revisions = signal<Revision[]>([]);
  protected readonly revisionPages = new Pages(this.revisions);
  protected readonly error = signal('');
  protected readonly problems = signal<string[]>([]);
  protected readonly busy = signal(false);
  protected readonly editing = signal('');
  protected secretValue = '';
  protected readonly t = t;
  protected readonly firstLine = firstLine;
  protected readonly principal = principal;

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      this.destroyed = true;
      clearTimeout(this.timer);
    });
  }

  ngOnInit(): void {
    void this.load();
  }

  protected async load(): Promise<void> {
    clearTimeout(this.timer);
    try {
      const [stack, revisions] = await Promise.all([
        this.api.stack(this.name()),
        this.api.revisions(this.name()),
      ]);
      this.stack.set(stack);
      if (this.readError && this.error() === this.readError) {
        this.error.set('');
      }
      this.revisions.set(revisions.revisions);
    } catch (error) {
      if (this.stack()?.deletion?.status === 'running' && (error as { status?: number }).status === 404) {
        await this.router.navigate(['/stacks']);
        return;
      }
      this.readError = apiErrorMessage(error, t().stacks.detail.readFailed);
      this.error.set(this.readError);
    }
    if (!this.destroyed && this.stack()?.deletion?.status === 'running') {
      clearTimeout(this.timer);
      this.timer = setTimeout(() => void this.load(), DELETION_POLL_MS);
    }
  }

  protected async planDelete(level?: LastBackupLevel): Promise<void> {
    const id = await this.deletePlanner.plan(this.name(), level);
    if (id) {
      await this.router.navigate(['/plans', id]);
    }
  }

  protected async plan(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    this.problems.set([]);
    try {
      const plan = await this.api.plan(this.name(), 'apply');
      await this.router.navigate(['/plans', plan.id]);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().stacks.detail.planFailed));
      this.problems.set(apiProblems(error));
    } finally {
      this.busy.set(false);
    }
  }

  protected async setSecret(secret: StackSecret): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await this.api.setSecret(this.name(), secret.name, this.secretValue);
      this.secretValue = '';
      this.editing.set('');
      await this.load();
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().stacks.detail.secretFailed));
    } finally {
      this.busy.set(false);
    }
  }

  protected when(iso: string | null): string {
    return formatWhen(iso);
  }
}
