import { ChangeDetectionStrategy, Component, inject, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { apiErrorMessage } from '../../core/api-error';
import { BackupTarget, TargetField, TargetKind } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { CORRAL_UI, ToastService } from '../../shared/ui';
import { FormValues, initialValues, kindLabel, mustFill, settingsBody, trimSlashes } from './targets';

/** Creates or edits one target; the fields of each kind are the ones the API lists. */
@Component({
  selector: 'corral-target-form',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-dialog [heading]="target() ? t().backups.editHeading(target()!.name) : t().backups.add"
                   [open]="isOpen()" [busy]="saving()" (closed)="isOpen.set(false)">
      @if (isOpen()) {
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="save()">
          @if (target()) {
            <p class="text-small text-muted">{{ t().backups.encryptFixed }}</p>
          } @else {
            <corral-field [label]="t().common.name" controlId="target-name" [hint]="t().backups.nameHint" [required]="true">
              <input corralControl id="target-name" name="targetName" class="font-mono" required autocomplete="off"
                     maxlength="30" pattern="[a-z][a-z0-9\\-]*" [(ngModel)]="name" />
            </corral-field>
            <corral-field [label]="t().backups.kind" controlId="target-kind" [hint]="kindHint()">
              <select corralControl id="target-kind" name="kind" [ngModel]="kind" (ngModelChange)="selectKind($event)">
                @for (option of kinds(); track option.kind) {
                  <option [value]="option.kind">{{ kindLabel(option.kind) }}</option>
                }
              </select>
            </corral-field>
            <corral-field [label]="t().backups.prefix" controlId="target-prefix" [hint]="t().backups.prefixHint"
                          [required]="true">
              <input corralControl id="target-prefix" name="prefix" class="font-mono" required autocomplete="off"
                     maxlength="200" [(ngModel)]="prefix" />
            </corral-field>
          }

          @for (field of fields(); track kind + '/' + field.name) {
            @if (field.type === 'boolean') {
              <label class="flex items-center gap-2 text-small">
                <input type="checkbox" [name]="'setting-' + field.name" [(ngModel)]="values[field.name]" />
                {{ label(field) }}
              </label>
            } @else {
              <corral-field [label]="label(field)" [controlId]="'setting-' + field.name" [hint]="hint(field)"
                            [required]="required(field)">
                @switch (field.type) {
                  @case ('pem') {
                    <textarea corralControl rows="4" class="font-mono text-small" translate="no" spellcheck="false"
                              [id]="'setting-' + field.name" [name]="'setting-' + field.name"
                              [required]="required(field)" [(ngModel)]="values[field.name]"></textarea>
                  }
                  @case ('number') {
                    <input corralControl type="number" [id]="'setting-' + field.name" [name]="'setting-' + field.name"
                           [required]="required(field)" [(ngModel)]="values[field.name]" />
                  }
                  @default {
                    <input corralControl class="font-mono" [type]="field.secret ? 'password' : 'text'"
                           [attr.autocomplete]="field.secret ? 'new-password' : 'off'"
                           [id]="'setting-' + field.name" [name]="'setting-' + field.name"
                           [required]="required(field)" [(ngModel)]="values[field.name]" />
                  }
                }
              </corral-field>
            }
          }

          @if (!target()) {
            <label class="flex items-center gap-2 text-small">
              <input type="checkbox" name="encrypted" [(ngModel)]="encrypted" />
              {{ t().backups.encrypt }}
            </label>
            @if (!encrypted) {
              <corral-alert tone="warning">{{ t().backups.unencryptedWarning }}</corral-alert>
            }
          }

          @if (error()) {
            <corral-alert tone="danger">{{ error() }}</corral-alert>
          }
          <div class="flex justify-end gap-2" corralFormActions>
            <button corralButton type="button" [disabled]="saving()" (click)="isOpen.set(false)">{{ t().common.cancel }}</button>
            <button corralButton="primary" type="submit" [busy]="saving()" [disabled]="saving()">
              {{ saving() ? t().backups.testing : target() ? t().common.save : t().backups.create }}
            </button>
          </div>
        </form>
      }
    </corral-dialog>
  `,
})
export class TargetFormComponent {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly t = t;
  protected readonly kindLabel = kindLabel;

  readonly saved = output<void>();
  /** A failure that arrived after the dialog was closed. */
  readonly failed = output<string>();
  readonly saving = signal(false);

  protected readonly isOpen = signal(false);
  protected readonly target = signal<BackupTarget | null>(null);
  protected readonly kinds = signal<readonly TargetKind[]>([]);
  protected readonly fields = signal<readonly TargetField[]>([]);
  protected readonly error = signal('');

  protected name = '';
  protected kind = '';
  protected prefix = '';
  protected encrypted = true;
  protected values: FormValues = {};

  open(kinds: readonly TargetKind[], target: BackupTarget | null = null): void {
    this.kinds.set(kinds);
    this.target.set(target);
    this.error.set('');
    this.name = target?.name ?? '';
    this.prefix = target?.prefix ?? '';
    this.encrypted = target?.encrypted ?? true;
    this.selectKind(target?.kind ?? kinds[0]?.kind ?? '');
    this.isOpen.set(true);
  }

  protected selectKind(kind: string): void {
    this.kind = kind;
    const fields = this.kinds().find((k) => k.kind === kind)?.fields ?? [];
    this.values = initialValues(fields, this.target()?.settings);
    this.fields.set(fields);
  }

  protected kindHint(): string {
    return t().backups.kindHints[this.kind] ?? '';
  }

  protected label(field: TargetField): string {
    return t().backups.fields[field.name] ?? field.name;
  }

  protected hint(field: TargetField): string {
    return field.secret && this.target()?.secrets_set.includes(field.name)
      ? t().backups.keepSecret
      : (t().backups.fieldHints[field.name] ?? '');
  }

  protected required(field: TargetField): boolean {
    return mustFill(field, this.target());
  }

  protected async save(): Promise<void> {
    const target = this.target();
    const name = target?.name ?? this.name.trim();
    const settings = settingsBody(this.fields(), this.values);
    this.saving.set(true);
    this.error.set('');
    try {
      if (target) {
        await this.api.updateBackupTarget(name, settings);
      } else {
        await this.api.createBackupTarget({ name, kind: this.kind, prefix: trimSlashes(this.prefix.trim()), encrypted: this.encrypted, settings });
      }
      this.isOpen.set(false);
      this.toasts.show(target ? t().backups.saved(name) : t().backups.created(name));
      this.saved.emit();
    } catch (error) {
      const message = apiErrorMessage(error, target ? t().backups.saveFailed : t().backups.createFailed);
      if (this.isOpen()) {
        this.error.set(message);
      } else {
        this.failed.emit(message);
      }
    } finally {
      this.saving.set(false);
    }
  }
}
