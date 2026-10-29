import { Injectable, effect, inject, signal } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterStateSnapshot, TitleStrategy } from '@angular/router';

import { Messages, t } from './i18n';

/** The document's title in the current language: a route's `title` is a key of `shell.titles`. */
@Injectable()
export class CorralTitleStrategy extends TitleStrategy {
  private readonly title = inject(Title);
  private readonly page = signal<string | undefined>(undefined);

  constructor() {
    super();
    effect(() => {
      const key = this.page() as keyof Messages['shell']['titles'] | undefined;
      const name = key ? t().shell.titles[key] : undefined;
      this.title.setTitle(name ? `${name} · corral` : 'corral');
    });
  }

  override updateTitle(snapshot: RouterStateSnapshot): void {
    this.page.set(this.buildTitle(snapshot));
  }
}
