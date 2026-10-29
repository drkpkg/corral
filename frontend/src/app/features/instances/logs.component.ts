import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';

import { apiErrorMessage } from '../../core/api-error';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { CORRAL_UI, ToastService } from '../../shared/ui';
import { atEnd, mergeLog } from './logs';

const POLL_MS = 2000;

/**
 * An instance's logs, live (docs/design.md, "05 · Detalle de instancia"): its console output
 * (a container's init, a VM's serial console) or one of the log files Incus keeps about it. While
 * the instance runs, the page is visible and the reader has not paused, the source is read every
 * 2 s and what is new is appended. The view follows the end unless the reader scrolled up.
 * Polling lives as long as this component, which the Logs tab creates and leaving it destroys.
 */
@Component({
  selector: 'corral-instance-logs',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(document:visibilitychange)': 'seen()' },
  template: `
    <section class="flex flex-col overflow-hidden rounded-panel border border-line bg-surface">
      <div class="flex flex-wrap items-center justify-between gap-3 border-b border-line-soft px-4 py-2.5">
        <div class="flex flex-wrap items-center gap-3">
          <select corralControl class="w-auto" [attr.aria-label]="t().instance.logs.source" [ngModel]="source()" (ngModelChange)="choose($event)">
            <option value="">{{ vm() ? t().instance.logs.serialConsole : t().instance.logs.consoleOutput }}</option>
            @for (log of files(); track log) {
              <option [value]="log">{{ log }}</option>
            }
          </select>
          <span class="flex items-center gap-2 text-small" aria-live="polite">
            <span class="size-2 rounded-full" aria-hidden="true"
                  [class.bg-success]="polling()" [class.corral-skeleton]="polling()" [class.bg-line-strong]="!polling()"></span>
            <span [class.text-ink]="polling()" [class.text-muted]="!polling()">{{ status() }}</span>
          </span>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          @if (running()) {
            <button corralButton size="icon" type="button" [corralTooltip]="live() ? t().instance.logs.pause : t().instance.logs.followLive"
                    [attr.aria-pressed]="live()" (click)="live.set(!live())">
              <corral-icon [name]="live() ? 'pause' : 'play'" />
            </button>
          }
          @if (!polling()) {
            <button corralButton size="icon" type="button" [corralTooltip]="t().instance.reread" [busy]="loading()" [disabled]="loading()" (click)="read()">
              <corral-icon name="refresh" [class.corral-spin]="loading()" />
            </button>
          }
          <button corralButton size="icon" type="button" [corralTooltip]="wrap() ? t().instance.logs.noWrap : t().instance.logs.wrap"
                  [attr.aria-pressed]="wrap()" (click)="wrap.set(!wrap())">
            <corral-icon name="wrap" />
          </button>
          <button corralButton size="icon" type="button" [corralTooltip]="t().common.copy" [disabled]="!text()" (click)="copy()">
            <corral-icon name="copy" />
          </button>
          <button corralButton size="icon" type="button" [corralTooltip]="t().common.download" [disabled]="!text()" (click)="download()">
            <corral-icon name="download" />
          </button>
        </div>
      </div>
      <div class="relative">
        <pre #box tabindex="0" [attr.aria-label]="t().instance.logs.logOf(label())" (scroll)="scrolled()"
             class="h-[32rem] max-h-[70vh] min-h-48 overflow-auto bg-inverse px-4 py-3 font-mono text-small leading-5 text-on-inverse"
             [class.whitespace-pre-wrap]="wrap()" [class.break-all]="wrap()" [class.whitespace-pre]="!wrap()">{{ text() || empty() }}</pre>
        @if (!following() && text()) {
          <button corralButton="primary" size="sm" type="button" class="absolute right-4 bottom-3 shadow-raised" (click)="toEnd()">
            <corral-icon name="arrow-down" /> {{ t().instance.logs.toEnd }}
          </button>
        }
      </div>
      @if (error()) {
        <p class="border-t border-line-soft px-4 py-2 text-meta text-warning">{{ error() }}</p>
      }
    </section>
  `,
})
export class InstanceLogsComponent {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly t = t;

  readonly project = input.required<string>();
  readonly name = input.required<string>();
  readonly vm = input(false);
  readonly running = input(false);

  /** '' is the console; otherwise one of the instance's log files (`lxc.log`, `qemu.log`). */
  protected readonly source = signal('');
  protected readonly files = signal<string[]>([]);
  protected readonly text = signal('');
  protected readonly error = signal('');
  protected readonly loading = signal(false);
  protected readonly live = signal(true);
  protected readonly wrap = signal(true);
  protected readonly following = signal(true);
  protected readonly visible = signal(typeof document === 'undefined' || !document.hidden);
  protected readonly polling = computed(() => this.live() && this.running() && this.visible());
  protected readonly label = computed(() => this.source() || (this.vm() ? t().instance.logs.serialConsoleLower : t().instance.logs.consoleOutputLower));
  protected readonly status = computed(() => {
    const m = t().instance.logs;
    return this.polling() ? m.live : !this.running() ? m.stopped : this.visible() ? m.paused : m.pausedHidden;
  });
  protected readonly empty = computed(() => (this.loading() ? t().instance.logs.reading : t().instance.logs.noOutput));

  private readonly box = viewChild.required<ElementRef<HTMLPreElement>>('box');
  private timer: ReturnType<typeof setTimeout> | null = null;
  /** Bumped on every stop, so a poll loop that was waiting on a read ends instead of rescheduling. */
  private loop = 0;
  /** Bumped on every change of source, so a read in flight for the old one is dropped. */
  private generation = 0;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.stop());
    void this.listFiles();
    // A change of source or of whether to poll starts over: one read now, then every 2 s.
    effect(() => {
      this.source();
      const polling = this.polling();
      untracked(() => {
        this.stop();
        const loop = this.loop;
        void this.read().then(() => polling && this.schedule(loop));
      });
    });
  }

  protected seen(): void {
    this.visible.set(!document.hidden);
  }

  protected choose(source: string): void {
    this.generation += 1;
    this.text.set('');
    this.error.set('');
    this.following.set(true);
    this.source.set(source);
  }

  async read(): Promise<void> {
    const generation = this.generation;
    const source = this.source();
    this.loading.set(true);
    try {
      const { log } = source
        ? await this.api.instanceLog(this.project(), this.name(), source)
        : await this.api.instanceConsole(this.project(), this.name());
      if (generation !== this.generation) {
        return;
      }
      this.error.set('');
      const merged = mergeLog(this.text(), log);
      if (merged !== this.text()) {
        this.text.set(merged);
        if (this.following()) {
          requestAnimationFrame(() => this.toEnd());
        }
      }
    } catch (error) {
      if (generation === this.generation) {
        this.error.set(apiErrorMessage(error, t().instance.logs.readFailed));
      }
    } finally {
      this.loading.set(false);
    }
  }

  private schedule(loop: number): void {
    if (loop !== this.loop) {
      return;
    }
    this.timer = setTimeout(async () => {
      await this.read();
      this.schedule(loop);
    }, POLL_MS);
  }

  private stop(): void {
    this.loop += 1;
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
  }

  private async listFiles(): Promise<void> {
    try {
      this.files.set((await this.api.instanceLogs(this.project(), this.name())).logs);
    } catch {
      this.files.set([]);
    }
  }

  protected scrolled(): void {
    this.following.set(atEnd(this.box().nativeElement));
  }

  protected toEnd(): void {
    const box = this.box().nativeElement;
    box.scrollTop = box.scrollHeight;
    this.following.set(true);
  }

  protected async copy(): Promise<void> {
    await navigator.clipboard.writeText(this.text());
    this.toasts.show(t().instance.logs.copied, 'info');
  }

  protected download(): void {
    const url = URL.createObjectURL(new Blob([this.text()], { type: 'text/plain' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `${this.name()}-${this.source() || 'console'}.log`.replace(/\.log\.log$/, '.log');
    link.click();
    setTimeout(() => URL.revokeObjectURL(url));
  }
}
