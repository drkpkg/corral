import { ChangeDetectionStrategy, Component, booleanAttribute, input } from '@angular/core';

let nextMask = 0;

/**
 * The corral mark (docs/design.md, "Marca"): an orange hexagonal C, the enclosure, in front of a
 * navy one, around a container. `onBrand` is the variant for the navy sidebar. The same geometry
 * is in public/favicon.svg.
 */
@Component({
  selector: 'corral-logo',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <svg viewBox="0 0 64 64" class="size-full" aria-hidden="true">
      <mask [attr.id]="mask">
        <rect width="64" height="64" fill="#fff" />
        <path [attr.d]="front" fill="none" stroke="#000" stroke-width="10" />
      </mask>
      <path [attr.d]="back" [attr.mask]="'url(#' + mask + ')'" fill="none" stroke-width="9"
            [class]="onBrand() ? 'stroke-on-brand' : 'stroke-brand'" />
      <path [attr.d]="front" fill="none" stroke-width="7" class="stroke-mark" />
      <path d="M37 20l8.7 5-8.7 5-8.7-5z" [class]="onBrand() ? 'fill-on-brand' : 'fill-brand-strong'" />
      <path d="M28.3 25l8.7 5v10l-8.7-5z" [class]="onBrand() ? 'fill-on-brand-muted' : 'fill-brand'" />
      <path d="M45.7 25 37 30v10l8.7-5z" [class]="onBrand() ? 'fill-on-brand/85' : 'fill-brand-mid'" />
    </svg>
  `,
  host: { class: 'block shrink-0' },
})
export class LogoComponent {
  readonly onBrand = input(false, { transform: booleanAttribute });

  protected readonly mask = `corral-logo-gap-${nextMask++}`;
  protected readonly front = 'M51.4 17.3 35.9 8.4 17.7 18.9v21l18.2 10.5 15.5-8.9';
  protected readonly back = 'M29.5 12.6 11.3 23.1v21l18.2 10.5 9.1-5.2';
}
