import { ChangeDetectionStrategy, Component, OnInit, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { apiErrorMessage } from '../../core/api-error';
import { PathInfo } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { formatAbsolute, formatBytes } from '../../shared/format';
import { CORRAL_UI, ToastService } from '../../shared/ui';
import { CodeEditorComponent } from '../../shared/ui/code-editor.component';
import { PROBE_LIMIT, SHOWN, TreeRow, VIEW_LIMIT, ancestors, asText, crumbs, fileMode, joinPath, treeRows } from './files';

export { joinPath } from './files';

const MODES = ['0644', '0640', '0600', '0755', '0750', '0700'];
const PROBES_AT_ONCE = 4;

interface Opened {
  readonly path: string;
  /** null when the bytes are not text, or were not read (too large). */
  readonly text: string | null;
  readonly reason: string;
}

/** A file's unsaved text, put aside while another file has the editor. */
interface Unsaved {
  /** What the instance held when the file was read. */
  readonly text: string;
  readonly draft: string;
  readonly mode: string;
}

/**
 * Files inside an instance (admins only, ADR 0015), as a tree beside the selected path: a text
 * file opens in the editor, read-only on a stack's instance and saved through the upload on an
 * unmanaged one, whose files no manifest declares. Incus lists a directory's names, not their
 * kinds: an entry is a folder once its stat says so. A small directory's entries are read when it
 * opens; in a large one, an entry is read when it is clicked. Opening a file is a recorded
 * download (domains/instances/files.py).
 *
 * An edit is dropped by its own save, by Discard, or by deleting its file, and by nothing else
 * (docs/design.md, "Forms"). Opening another file puts it aside, and the tree marks the file.
 */
@Component({
  selector: 'corral-instance-files',
  imports: [FormsModule, CodeEditorComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="flex flex-col overflow-hidden rounded-panel border border-line bg-surface">
      <div class="flex flex-wrap items-center gap-3 border-b border-line-soft px-4 py-2.5">
        <nav [attr.aria-label]="t().instance.files.breadcrumb" class="flex min-w-0 flex-1 flex-wrap items-center gap-1 font-mono text-small">
          @for (crumb of crumbs(); track crumb.path; let last = $last) {
            <button type="button" class="rounded-control px-1 hover:bg-sunken" [class.text-ink]="last" [class.font-medium]="last"
                    [class.text-accent]="!last" [attr.aria-current]="last ? 'location' : null" (click)="jump(crumb.path)">{{ crumb.name }}</button>
            @if (!last && crumb.path !== '/') { <span class="text-faint" aria-hidden="true">/</span> }
          }
        </nav>
        <form ngNativeValidate class="flex items-center gap-1.5" (ngSubmit)="jump(typed)">
          <input corralControl name="path" class="w-64 font-mono" autocomplete="off" [attr.aria-label]="t().instance.files.goTo" placeholder="/etc/hosts" [(ngModel)]="typed" />
          <button corralButton size="icon" type="submit" [corralTooltip]="t().instance.files.go" [busy]="jumping()">
            <corral-icon name="chevron-right" />
          </button>
        </form>
      </div>

      @if (error()) {
        <corral-alert tone="warning" class="m-3">
          <span>{{ error() }}</span>
          <button corralButton size="sm" type="button" class="ml-auto" (click)="error.set('')">{{ t().common.close }}</button>
        </corral-alert>
      }

      <div class="grid min-h-96 lg:grid-cols-[20rem_1fr]">
        <ul role="tree" [attr.aria-label]="t().instance.files.tree" class="max-h-[40rem] overflow-auto border-line-soft py-1 max-lg:border-b lg:border-r">
          <li role="treeitem" [attr.aria-expanded]="true" [attr.aria-selected]="selected() === '/'">
            <button type="button" class="flex h-8 w-full items-center gap-1.5 px-2 text-left font-mono text-small hover:bg-sunken"
                    [class.bg-accent-soft]="selected() === '/'" (click)="select('/')">
              <corral-icon name="folder-open" class="text-ink-soft" /> /
            </button>
          </li>
          @for (row of rows(); track row.path + (row.more ?? '')) {
            @if (row.more) {
              <li role="none">
                <button type="button" class="flex h-8 w-full items-center px-2 text-left text-small text-accent hover:bg-sunken"
                        [style.padding-left.rem]="0.5 + (row.depth + 1) * 1" (click)="more(row.path)">{{ t().instance.files.more(row.more) }}</button>
              </li>
            } @else {
              <li role="treeitem" [attr.aria-expanded]="row.kind === 'directory' ? row.expanded : null" [attr.aria-selected]="selected() === row.path">
                <button type="button" class="flex h-8 w-full items-center gap-1.5 pr-2 text-left font-mono text-small hover:bg-sunken"
                        [class.bg-accent-soft]="selected() === row.path" [style.padding-left.rem]="0.5 + (row.depth + 1) * 1" (click)="click(row)">
                  <span class="inline-flex w-4 justify-center text-muted" aria-hidden="true">
                    @if (pending().has(row.path)) {
                      <corral-icon name="refresh" class="corral-spin" />
                    } @else if (row.kind === 'directory') {
                      <corral-icon [name]="row.expanded ? 'chevron-down' : 'chevron-right'" />
                    }
                  </span>
                  <corral-icon [name]="row.kind === 'directory' ? (row.expanded ? 'folder-open' : 'folder') : 'file'"
                               [class.text-accent]="row.kind === 'directory'" [class.text-faint]="row.kind === null" [class.text-ink-soft]="row.kind === 'file' || row.kind === 'symlink'" />
                  <span class="truncate" [class.italic]="row.kind === 'symlink'">{{ row.name }}</span>
                  @if (edited().has(row.path)) {
                    <span class="size-1.5 shrink-0 rounded-full bg-warning" role="img" [attr.aria-label]="t().instance.files.unsaved" [title]="t().instance.files.unsaved"></span>
                  }
                </button>
              </li>
            }
          }
        </ul>

        <div class="flex min-w-0 flex-col gap-3 p-4">
          @if (info(); as i) {
            <div class="flex flex-wrap items-start gap-3">
              <div class="flex min-w-0 flex-1 flex-col">
                <span class="font-mono text-small font-medium break-all">{{ i.path }}</span>
                <span class="text-meta text-muted">
                  {{ kindLabel(i) }}{{ i.type === 'directory' ? ' · ' + t().instance.files.entries(i.entries?.length ?? 0) : ' · ' + size(i.size) }}
                  · {{ t().instance.files.mode(i.mode ?? '?') }} · <span translate="no">uid</span> {{ i.uid ?? '?' }} · <span translate="no">gid</span> {{ i.gid ?? '?' }}{{ i.modified ? ' · ' + absolute(i.modified) : '' }}
                </span>
              </div>
              <div class="flex flex-wrap items-center gap-1.5">
                @if (i.type === 'file') {
                  @if (dirty() && !managed()) {
                    <div class="w-24">
                      <select corralControl class="font-mono" [attr.aria-label]="t().instance.files.saveMode" [ngModel]="saveMode()" (ngModelChange)="saveMode.set($event)">
                        @for (m of modes; track m) { <option [value]="m">{{ m }}</option> }
                      </select>
                    </div>
                    <button corralButton size="icon" type="button" [corralTooltip]="t().instance.files.discardChanges" (click)="draft.set(opened()?.text ?? '')">
                      <corral-icon name="close" />
                    </button>
                    <button corralButton="primary" size="sm" type="button" [busy]="busy()" [disabled]="busy()" (click)="save()">
                      <corral-icon name="save" /> {{ busy() ? t().common.saving : t().common.save }}
                    </button>
                  }
                  <a corralButton size="icon" [href]="downloadUrl(i.path)" download [corralTooltip]="t().common.download">
                    <corral-icon name="download" />
                  </a>
                }
                @if (i.type === 'directory') {
                  <button corralButton size="icon" type="button" [corralTooltip]="t().instance.reread" [busy]="pending().has(i.path)" (click)="reload(i.path)">
                    <corral-icon name="refresh" />
                  </button>
                }
                @if (!managed() && i.path !== '/') {
                  <button corralButton size="icon" type="button" [corralTooltip]="t().common.delete" [disabled]="busy()" (click)="askDelete(i.path)">
                    <corral-icon name="trash" />
                  </button>
                }
              </div>
            </div>

            @if (i.type === 'file') {
              @if (loadingFile()) {
                <div class="corral-skeleton h-64 rounded-card bg-sunken" aria-busy="true"></div>
              } @else if (opened(); as o) {
                @if (o.text !== null) {
                  @for (file of [o]; track file.path) {
                    <corral-code-editor [label]="t().instance.files.contentOf(file.path)" [language]="language(file.path)" [readonly]="managed()"
                                        [ngModel]="draft()" (ngModelChange)="draft.set($event)" />
                  }
                  @if (managed()) {
                    <p class="text-meta text-muted">{{ t().instance.files.readOnly }}</p>
                  }
                } @else {
                  <corral-empty-state [heading]="t().instance.files.notShown" [hint]="o.reason" />
                }
              }
            } @else if (i.type === 'symlink') {
              <p class="text-small text-muted">{{ t().instance.files.symlink }}</p>
            } @else if (!managed()) {
              <form ngNativeValidate class="flex flex-wrap items-start gap-2 rounded-card border border-line-soft p-3" (ngSubmit)="upload(i.path)">
                <corral-field [label]="t().instance.files.uploadHere" controlId="files-upload" [hint]="t().instance.files.uploadHint">
                  <input id="files-upload" name="file" type="file" class="text-small" (change)="pick($event)" />
                </corral-field>
                <corral-field [label]="t().instance.files.modeLabel" controlId="files-mode">
                  <select corralControl id="files-mode" name="mode" class="w-28 font-mono" [(ngModel)]="mode">
                    @for (m of modes; track m) { <option [value]="m">{{ m }}</option> }
                  </select>
                </corral-field>
                <div class="pt-6.5">
                  <button corralButton="primary" type="submit" [busy]="busy()" [disabled]="busy() || !picked()">
                    <corral-icon name="upload" /> {{ t().instance.files.upload }}
                  </button>
                </div>
              </form>
            } @else {
              <p class="text-meta text-muted">{{ t().instance.files.readOnly }}</p>
            }
          } @else {
            <p class="text-small text-muted">{{ t().instance.files.pick }}</p>
          }
        </div>
      </div>
    </section>

    <corral-dialog [heading]="t().instance.files.deleteHeading(confirming())" [open]="!!confirming()" [busy]="busy()" (closed)="confirming.set('')">
      <p class="text-small">{{ t().instance.files.deleteWarning }}</p>
      @if (deleteError()) {
        <corral-alert tone="danger">{{ deleteError() }}</corral-alert>
      }
      <div class="flex justify-end gap-2">
        <button corralButton type="button" [disabled]="busy()" (click)="confirming.set('')">{{ t().common.cancel }}</button>
        <button corralButton="danger" type="button" [busy]="busy()" [disabled]="busy()" (click)="remove(confirming())">{{ t().common.delete }}</button>
      </div>
    </corral-dialog>
  `,
})
export class InstanceFilesComponent implements OnInit {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly t = t;

  readonly project = input.required<string>();
  readonly name = input.required<string>();
  readonly managed = input.required<boolean>();

  private readonly stats = signal<ReadonlyMap<string, PathInfo>>(new Map());
  private readonly expanded = signal<ReadonlySet<string>>(new Set(['/']));
  private readonly shown = signal<ReadonlyMap<string, number>>(new Map());
  protected readonly pending = signal<ReadonlySet<string>>(new Set());
  protected readonly selected = signal('/');
  protected readonly opened = signal<Opened | null>(null);
  protected readonly draft = signal('');
  private readonly unsaved = signal<ReadonlyMap<string, Unsaved>>(new Map());
  protected readonly saveMode = signal('0644');
  protected readonly loadingFile = signal(false);
  protected readonly jumping = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal('');
  /** A refused delete, shown inside its dialog. */
  protected readonly deleteError = signal('');
  protected readonly confirming = signal('');
  protected readonly picked = signal<File | null>(null);
  protected readonly modes = MODES;
  protected typed = '/';
  protected mode = '0644';

  protected readonly rows = computed(() => treeRows(this.stats(), this.expanded(), this.shown()));
  protected readonly info = computed(() => this.stats().get(this.selected()) ?? null);
  protected readonly crumbs = computed(() => crumbs(this.selected()));
  protected readonly dirty = computed(() => {
    const opened = this.opened();
    return !!opened && opened.text !== null && opened.path === this.selected() && this.draft() !== opened.text;
  });

  /** Every path with an edit that is not saved: the open file's, and those put aside. */
  protected readonly edited = computed(() => {
    const paths = new Set(this.unsaved().keys());
    const opened = this.opened();
    if (opened && opened.text !== null && this.draft() !== opened.text) {
      paths.add(opened.path);
    }
    return paths;
  });

  ngOnInit(): void {
    void this.stat('/').then((info) => info && this.probe('/'));
  }

  protected async click(row: TreeRow): Promise<void> {
    const info = this.stats().get(row.path) ?? (await this.stat(row.path));
    if (!info) {
      return;
    }
    if (info.type === 'directory') {
      const open = !this.expanded().has(row.path) || this.selected() !== row.path;
      this.setExpanded(row.path, open);
      if (open) {
        void this.probe(row.path);
      }
    }
    await this.select(row.path);
  }

  protected async select(path: string): Promise<void> {
    this.selected.set(path);
    this.typed = path;
    const info = this.stats().get(path) ?? (await this.stat(path));
    if (info?.type === 'file') {
      await this.openFile(info);
    }
  }

  /** Every directory down to `path` read and expanded, and `path` selected. */
  protected async jump(path: string): Promise<void> {
    const target = path.trim().replace(/(.)\/+$/, '$1') || '/';
    if (!target.startsWith('/')) {
      this.error.set(t().instance.files.absolute);
      return;
    }
    this.jumping.set(true);
    try {
      for (const dir of ancestors(target)) {
        if (!(await this.stat(dir))) {
          return;
        }
        this.setExpanded(dir, true);
        this.reveal(dir, target);
      }
      const info = await this.stat(target);
      if (info?.type === 'directory') {
        this.setExpanded(target, true);
        void this.probe(target);
      }
      if (info) {
        await this.select(target);
      }
    } finally {
      this.jumping.set(false);
    }
  }

  protected more(dir: string): void {
    const next = new Map(this.shown());
    next.set(dir, (next.get(dir) ?? SHOWN) + SHOWN);
    this.shown.set(next);
  }

  protected async reload(dir: string): Promise<void> {
    await this.stat(dir, true);
    void this.probe(dir);
  }

  private async openFile(info: PathInfo): Promise<void> {
    if (this.opened()?.path === info.path) {
      return;
    }
    const kept = this.unsaved().get(info.path);
    if (kept) {
      // Back from memory, not read again: the edit was made on this text.
      this.show({ path: info.path, text: kept.text, reason: '' }, kept.draft, kept.mode);
      return;
    }
    const mode = MODES.includes(fileMode(info.mode)) ? fileMode(info.mode) : '0644';
    if (info.size != null && info.size > VIEW_LIMIT) {
      this.show({ path: info.path, text: null, reason: t().instance.files.tooLarge(formatBytes(info.size)) }, '', mode);
      return;
    }
    this.loadingFile.set(true);
    try {
      const bytes = await this.api.fileContent(this.project(), this.name(), info.path);
      if (this.selected() !== info.path) {
        return;
      }
      const text = asText(bytes);
      this.show({ path: info.path, text, reason: text === null ? t().instance.files.notText : '' }, text ?? '', mode);
    } catch (error) {
      this.show({ path: info.path, text: null, reason: apiErrorMessage(error, t().instance.files.readFailed) }, '', mode);
    } finally {
      this.loadingFile.set(false);
    }
  }

  /** Gives the editor to `next`. The file that had it keeps its unsaved text, put aside. */
  private show(next: Opened, draft: string, mode: string): void {
    const unsaved = new Map(this.unsaved());
    const leaving = this.opened();
    if (leaving && leaving.text !== null && this.draft() !== leaving.text) {
      unsaved.set(leaving.path, { text: leaving.text, draft: this.draft(), mode: this.saveMode() });
    }
    unsaved.delete(next.path);
    this.unsaved.set(unsaved);
    this.opened.set(next);
    this.draft.set(draft);
    this.saveMode.set(mode);
  }

  protected async save(): Promise<void> {
    const opened = this.opened();
    if (!opened || opened.text === null) {
      return;
    }
    const text = this.draft();
    const done = await this.write(
      () => this.api.fileUpload(this.project(), this.name(), opened.path, this.saveMode(), new Blob([text])),
      t().instance.files.saved(opened.path), opened.path);
    if (!done) {
      return;
    }
    if (this.opened()?.path === opened.path) {
      this.opened.set({ ...opened, text });
      return;
    }
    // Another file took the editor while the save ran. What was put aside is now saved.
    const unsaved = new Map(this.unsaved());
    const kept = unsaved.get(opened.path);
    if (kept?.draft === text) {
      unsaved.delete(opened.path);
    } else if (kept) {
      unsaved.set(opened.path, { ...kept, text });
    }
    this.unsaved.set(unsaved);
  }

  protected pick(event: Event): void {
    this.picked.set((event.target as HTMLInputElement).files?.[0] ?? null);
  }

  protected async upload(dir: string): Promise<void> {
    const file = this.picked();
    if (!file) {
      return;
    }
    if (await this.write(() => this.api.fileUpload(this.project(), this.name(), joinPath(dir, file.name), this.mode, file),
      t().instance.files.uploaded(file.name), dir)) {
      this.picked.set(null);
    }
  }

  protected askDelete(path: string): void {
    this.deleteError.set('');
    this.confirming.set(path);
  }

  protected async remove(path: string): Promise<void> {
    const parent = joinPath(path, '..');
    if (await this.write(() => this.api.fileDelete(this.project(), this.name(), path), t().instance.files.deleted(path), parent, this.deleteError)) {
      this.confirming.set('');
      const stats = new Map(this.stats());
      stats.delete(path);
      this.stats.set(stats);
      // Only what was deleted loses its edit: the path itself, and what a directory held.
      const gone = (other: string) => other === path || other.startsWith(`${path}/`);
      this.unsaved.set(new Map([...this.unsaved()].filter(([other]) => !gone(other))));
      if (gone(this.opened()?.path ?? '')) {
        this.opened.set(null);
      }
      await this.select(parent);
    }
  }

  private async write(
    call: () => Promise<{ outcome: string; message: string }>, done: string, then: string, error = this.error,
  ): Promise<boolean> {
    this.busy.set(true);
    error.set('');
    try {
      const result = await call();
      if (result.outcome !== 'succeeded') {
        error.set(result.message);
        return false;
      }
      this.toasts.show(done);
      await this.stat(then, true);
      return true;
    } catch (failure) {
      error.set(apiErrorMessage(failure, t().common.incusRefused));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  /** A path's stat, from the cache unless `fresh`; null (and the error shown) when it cannot be read. */
  private async stat(path: string, fresh = false, quiet = false): Promise<PathInfo | null> {
    const known = this.stats().get(path);
    if (known && !fresh) {
      return known;
    }
    this.setPending(path, true);
    try {
      const info = await this.api.fileStat(this.project(), this.name(), path);
      const stats = new Map(this.stats());
      stats.set(path, info);
      this.stats.set(stats);
      return info;
    } catch (error) {
      if (!quiet) {
        this.error.set(apiErrorMessage(error, t().instance.files.openFailed(path)));
      }
      return null;
    } finally {
      this.setPending(path, false);
    }
  }

  /** The kinds of a small directory's entries, a few reads at a time. */
  private async probe(dir: string): Promise<void> {
    const entries = this.stats().get(dir)?.entries ?? [];
    if (entries.length > PROBE_LIMIT) {
      return;
    }
    const queue = entries.map((e) => joinPath(dir, e)).filter((p) => !this.stats().has(p));
    const worker = async () => {
      for (let path = queue.shift(); path; path = queue.shift()) {
        await this.stat(path, false, true);
      }
    };
    await Promise.all(Array.from({ length: PROBES_AT_ONCE }, worker));
  }

  private setExpanded(path: string, open: boolean): void {
    const next = new Set(this.expanded());
    if (open) {
      next.add(path);
    } else {
      next.delete(path);
    }
    this.expanded.set(next);
  }

  /** A jump past a directory's first entries still shows the way down. */
  private reveal(dir: string, target: string): void {
    const entries = this.stats().get(dir)?.entries ?? [];
    const child = target.slice(dir === '/' ? 1 : dir.length + 1).split('/')[0];
    const index = entries.indexOf(child);
    if (index >= (this.shown().get(dir) ?? SHOWN)) {
      const next = new Map(this.shown());
      next.set(dir, index + 1);
      this.shown.set(next);
    }
  }

  private setPending(path: string, on: boolean): void {
    const next = new Set(this.pending());
    if (on) {
      next.add(path);
    } else {
      next.delete(path);
    }
    this.pending.set(next);
  }

  protected kindLabel(info: PathInfo): string {
    return t().instance.files.kinds[info.type] ?? info.type;
  }

  protected language(path: string): 'yaml' | 'plain' {
    return /\.ya?ml$/i.test(path) ? 'yaml' : 'plain';
  }

  protected downloadUrl(path: string): string {
    return this.api.fileDownloadUrl(this.project(), this.name(), path);
  }

  protected size(bytes: number | null): string {
    return formatBytes(bytes);
  }

  protected absolute(at: string): string {
    return formatAbsolute(at);
  }
}
