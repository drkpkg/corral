import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { ActivityEvent, LiveEvent, Stack } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { EventsService } from '../../core/events.service';
import { t } from '../../core/i18n';
import { firstLine, formatAbsolute, formatWhen } from '../../shared/format';
import { principal } from '../../shared/principal';
import { CORRAL_UI, Pages } from '../../shared/ui';
import { stackOf } from './stack-link';

/**
 * ActivityTimeline (docs/design.md): what was done, newest first: direct actions on instances
 * (ADR 0015) and stack operations. Each event: a severity icon, the actor, the origin, and the
 * time, relative, with the absolute date in its tooltip.
 */
@Component({
  selector: 'corral-activity',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().activity.title">
      <button corralButton type="button" (click)="load()" [busy]="loading()">{{ loading() ? t().common.refreshing : t().common.refresh }}</button>
    </corral-page-header>
    @if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    }
    <section class="rounded-panel border border-line bg-surface">
      <div class="flex flex-wrap items-center gap-2 border-b border-line-soft px-5 py-3" role="radiogroup" [attr.aria-label]="t().activity.whatToShow">
        @for (option of options; track option) {
          <button type="button" role="radio" [attr.aria-checked]="show() === option" (click)="show.set(option); pages.go(0)"
                  class="h-8 rounded-full border px-3 text-small"
                  [class.border-accent-border]="show() === option" [class.bg-accent-soft]="show() === option"
                  [class.text-accent-strong]="show() === option" [class.border-line]="show() !== option">
            {{ t().activity.filters[option] }}
          </button>
        }
      </div>
      @if (show() === 'incus') {
        <p class="border-b border-line-soft px-5 py-2.5 text-meta" [class.text-muted]="live.status()?.status !== 'unknown'" [class.text-unknown]="live.status()?.status === 'unknown'">
          @switch (live.status()?.status) {
            @case ('connected') { {{ t().activity.liveConnected }} }
            @case ('unknown') { {{ t().activity.liveUnknown(statusReason()) }} }
            @default { {{ t().activity.liveConnecting }} }
          }
        </p>
        <ol class="divide-y divide-line-soft">
          @for (event of livePages.items(); track $index) {
            <li class="flex items-start gap-3 px-5 py-3">
              <span class="mt-1 grid size-5 shrink-0 place-items-center rounded-full bg-info-bg text-info" aria-hidden="true">
                <span class="size-2 rounded-full bg-current"></span>
              </span>
              <div class="flex min-w-0 flex-1 flex-col">
                <span class="text-small">
                  <strong class="font-semibold">{{ liveTitle(event.action) }}</strong>
                  @if (event.entity === 'instances' && event.project && event.name) {
                    <a [routerLink]="['/instances', event.project, event.name]" class="ml-1 font-mono text-accent hover:underline">{{ event.name }}</a>
                  } @else if (event.name) {
                    <span class="ml-1 font-mono">{{ event.name }}</span>
                  }
                  <span class="text-muted"> {{ t().common.by(event.by ?? '—') }}</span>
                </span>
                <span class="text-meta text-muted">
                  <span class="font-mono">{{ event.action }}</span>{{ event.member ? ' · ' + event.member : '' }}{{ event.project ? ' · ' + t().activity.inProject(event.project) : '' }}{{ contextText(event.context) }}
                </span>
              </div>
              <time class="shrink-0 text-meta text-muted" [attr.datetime]="event.at" [title]="absolute(event.at)">{{ when(event.at) }}</time>
            </li>
          } @empty {
            <li class="px-5 py-8 text-center text-small text-muted">{{ t().activity.noEvents }}</li>
          }
        </ol>
        <corral-pager [pages]="livePages" [label]="t().activity.livePages" />
      } @else {
      <ol class="divide-y divide-line-soft">
        @for (event of pages.items(); track $index) {
          <li class="flex items-start gap-3 px-5 py-3">
            <span class="mt-1 grid size-5 shrink-0 place-items-center rounded-full" [class]="dot(event)" aria-hidden="true">
              <span class="size-2 rounded-full bg-current"></span>
            </span>
            <div class="flex min-w-0 flex-1 flex-col">
              <span class="text-small">
                <strong class="font-semibold">{{ title(event) }}</strong>
                @if (event.kind === 'instance') {
                  <a [routerLink]="['/instances', event.project, event.instance]" class="ml-1 font-mono text-accent hover:underline">{{ event.instance }}</a>
                } @else if (event.kind === 'member') {
                  <a [routerLink]="['/nodes', event.member]" class="ml-1 font-mono text-accent hover:underline">{{ event.member }}</a>
                } @else if (event.stack) {
                  @let stack = stackOf(event, stacks());
                  @if (stack && stack.status !== 'deleted') {
                    <a [routerLink]="['/stacks', event.stack]" class="ml-1 font-mono text-accent hover:underline">{{ event.stack }}</a>
                  } @else {
                    <code class="ml-1">{{ event.stack }}</code>
                    @if (stack) { <corral-badge class="ml-1">{{ t().activity.stackDeleted }}</corral-badge> }
                  }
                }
                <span class="text-muted"> {{ t().common.by(actor(event)) }}</span>
              </span>
              <span class="text-meta text-muted">{{ origin(event) }}</span>
            </div>
            <time class="shrink-0 text-meta text-muted" [attr.datetime]="event.at" [title]="absolute(event.at)">{{ when(event.at) }}</time>
          </li>
        } @empty {
          <li class="px-5 py-8 text-center text-small text-muted">{{ t().activity.noActivity }}</li>
        }
      </ol>
      <corral-pager [pages]="pages" [label]="t().activity.pages" />
      }
    </section>
  `,
})
export class ActivityPage {
  private readonly api = inject(ApiService);
  protected readonly events = signal<ActivityEvent[]>([]);
  /** Empty when they could not be read: the names then have no link. */
  protected readonly stacks = signal<Stack[]>([]);
  protected readonly stackOf = stackOf;
  protected readonly loading = signal(false);
  protected readonly error = signal('');
  protected readonly live = inject(EventsService);
  protected readonly show = signal<'all' | 'instance' | 'operation' | 'member' | 'incus'>('all');
  protected readonly options = ['all', 'instance', 'operation', 'member', 'incus'] as const;
  protected readonly t = t;
  protected readonly liveEvents = computed(() =>
    this.live.items().filter((i): i is Extract<LiveEvent, { kind: 'event' }> => i.kind === 'event').reverse(),
  );
  protected readonly statusReason = computed(() => {
    const status = this.live.status();
    return status?.status === 'unknown' ? (status.reason ?? '') : '';
  });
  protected readonly visible = computed(() =>
    this.events().filter((e) => this.show() === 'all' || e.kind === this.show()),
  );
  protected readonly pages = new Pages(this.visible);
  protected readonly livePages = new Pages(this.liveEvents);

  constructor() {
    inject(DestroyRef).onDestroy(this.live.acquire());
    void this.load();
  }

  protected liveTitle(action: string): string {
    const titles: Record<string, string> = t().activity.liveActions;
    return titles[action] ?? action;
  }

  protected contextText(context: Record<string, string>): string {
    return Object.entries(context).map(([k, v]) => ` · ${k} ${v}`).join('');
  }

  protected async load(): Promise<void> {
    this.loading.set(true);
    try {
      const [activity, stacks] = await Promise.all([
        this.api.activity(200),
        this.api.allStacks().catch(() => ({ stacks: [] })),
      ]);
      this.stacks.set(stacks.stacks);
      this.events.set(activity.events);
      this.error.set('');
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().activity.readFailed));
    } finally {
      this.loading.set(false);
    }
  }

  protected title(event: ActivityEvent): string {
    const words = t().activity;
    if (event.kind === 'operation') {
      return words.operationKinds[event.operation_kind!];
    }
    if (event.kind === 'member') {
      const titles: Record<string, string> = words.memberActions;
      return titles[event.action ?? ''] ?? event.action ?? '';
    }
    if (event.action === 'terminal') {
      return event.message === 'closed' ? words.terminalClosed : words.terminalOpened;
    }
    if (event.action === 'vga') {
      return event.message === 'closed' ? words.screenClosed : words.screenOpened;
    }
    const titles: Record<string, string> = words.actions;
    return titles[event.action ?? ''] ?? event.action ?? '';
  }

  protected actor(event: ActivityEvent): string {
    return event.kind === 'operation' ? principal(event.created_by ?? '—') : (event.principal ?? '—');
  }

  protected origin(event: ActivityEvent): string {
    const words = t().activity;
    if (event.kind === 'operation') {
      const statuses: Record<string, string> = words.operationStatus;
      const status = statuses[event.status ?? ''] ?? event.status;
      return `${words.operation(event.id, status)}${event.error ? ' · ' + firstLine(event.error) : ''}`;
    }
    const outcomes: Record<string, string> = words.outcome;
    const outcome = outcomes[event.outcome ?? ''] ?? event.outcome;
    const detail = event.detail ? ` · ${event.detail}` : '';
    const message = event.outcome !== 'succeeded' && event.message ? ` · ${event.message}` : '';
    return `${outcome}${detail}${message}`;
  }

  protected dot(event: ActivityEvent): string {
    const state = event.kind === 'operation' ? event.status : event.outcome;
    if (state === 'failed' || state === 'refused') {
      return 'bg-danger-bg text-danger';
    }
    if (state === 'unknown') {
      return 'bg-unknown-bg text-unknown border border-dashed border-unknown-border';
    }
    if (state === 'running' || state === 'pending') {
      return 'bg-info-bg text-info';
    }
    return 'bg-success-bg text-success';
  }

  protected when(at: string): string {
    return formatWhen(at);
  }

  protected absolute(at: string): string {
    return formatAbsolute(at);
  }
}
