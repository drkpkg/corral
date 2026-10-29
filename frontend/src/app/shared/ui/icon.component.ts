import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/** Stroke icons on a 20×20 grid, drawn in `currentColor`. */
export const ICONS = {
  play: 'M6 4l10 6-10 6z',
  stop: 'M5 5h10v10H5z',
  restart: 'M16 10a6 6 0 1 1-1.8-4.3M16 3v4h-4',
  freeze: 'M10 2v16M3 6l14 8M3 14l14-8M8 3l2 2 2-2M8 17l2-2 2 2',
  unfreeze: 'M6 4l10 6-10 6z',
  terminal: 'M3 4h14v12H3zM6 8l3 2-3 2M11 13h3',
  screen: 'M3 4h14v9H3zM7 17h6M10 13v4',
  refresh: 'M16 10a6 6 0 1 1-1.8-4.3M16 3v4h-4',
  copy: 'M7 7h9v10H7zM4 13V3h9',
  download: 'M10 3v10M6 9l4 4 4-4M4 17h12',
  upload: 'M10 13V3M6 7l4-4 4 4M4 17h12',
  trash: 'M4 6h12M8 6V4h4v2M6 6l1 11h6l1-11',
  edit: 'M13 3l4 4-9 9H4v-4zM11 5l4 4',
  save: 'M4 3h10l3 3v11H4zM7 3v4h6V3M7 17v-5h7v5',
  close: 'M5 5l10 10M15 5L5 15',
  folder: 'M3 5h5l2 2h7v9H3z',
  'folder-open': 'M3 5h5l2 2h6v2M3 5v11h12l3-7H6l-3 7',
  file: 'M5 2h7l4 4v12H5zM12 2v4h4',
  'chevron-left': 'M12 4l-6 6 6 6',
  'chevron-right': 'M8 4l6 6-6 6',
  'chevron-down': 'M4 8l6 6 6-6',
  pause: 'M6 4h3v12H6zM11 4h3v12h-3z',
  more: 'M5 10h.01M10 10h.01M15 10h.01',
  'arrow-down': 'M10 3v14M5 12l5 5 5-5',
  'arrow-up': 'M10 17V3M5 8l5-5 5 5',
  wrap: 'M3 5h14M3 10h11a3 3 0 0 1 0 6h-4M12 14l-2 2 2 2M3 15h4',
  power: 'M10 2v7M6 5a7 7 0 1 0 8 0',
} as const;

export type IconName = keyof typeof ICONS;

@Component({
  selector: 'corral-icon',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'inline-flex shrink-0', 'aria-hidden': 'true' },
  template: `
    <svg viewBox="0 0 20 20" class="size-4" fill="none" stroke="currentColor" stroke-width="1.6"
         stroke-linecap="round" stroke-linejoin="round"><path [attr.d]="path()" /></svg>
  `,
})
export class IconComponent {
  readonly name = input.required<IconName>();
  protected readonly path = computed(() => ICONS[this.name()]);
}
