import { ChangeDetectionStrategy, Component, booleanAttribute, input } from '@angular/core';

import { LANGUAGES, lang, setLang, t } from '../../core/i18n';

/** The panel's language (ADR 0019): one button per language, each named in its own language. */
@Component({
  selector: 'corral-language-switch',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div role="radiogroup" [attr.aria-label]="t().shell.language" class="inline-flex gap-1">
      @for (option of languages; track option.id) {
        <button type="button" role="radio" [attr.aria-checked]="lang() === option.id" [attr.lang]="option.id"
                [title]="option.label" (click)="setLang(option.id)" [class]="classes(lang() === option.id)">
          {{ option.id.toUpperCase() }}
        </button>
      }
    </div>
  `,
})
export class LanguageSwitchComponent {
  /** The variant for the navy sidebar. */
  readonly onBrand = input(false, { transform: booleanAttribute });

  protected readonly languages = LANGUAGES;
  protected readonly lang = lang;
  protected readonly t = t;
  protected readonly setLang = setLang;

  protected classes(active: boolean): string {
    const base = 'h-7 rounded-control px-2 font-mono text-meta transition-colors duration-[120ms] ';
    if (this.onBrand()) {
      return base + (active ? 'bg-brand-strong text-on-brand' : 'text-on-brand-muted hover:text-on-brand');
    }
    return base + (active ? 'bg-accent-soft text-accent-strong' : 'text-muted hover:text-ink');
  }
}
