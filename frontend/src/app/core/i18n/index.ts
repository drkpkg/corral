import { computed, signal } from '@angular/core';

import * as activity from './messages/activity';
import * as backups from './messages/backups';
import * as common from './messages/common';
import * as dashboard from './messages/dashboard';
import * as format from './messages/format';
import * as images from './messages/images';
import * as instance from './messages/instance';
import * as instances from './messages/instances';
import * as map from './messages/map';
import * as nodes from './messages/nodes';
import * as operations from './messages/operations';
import * as plans from './messages/plans';
import * as settings from './messages/settings';
import * as shell from './messages/shell';
import * as stacks from './messages/stacks';
import * as status from './messages/status';
import * as storage from './messages/storage';
import * as ui from './messages/ui';

/**
 * The panel's languages (ADR 0019). Each area file under messages/ holds `es`, the source, and
 * `en`, typed from it, so a key missing in one language fails the type check. The choice is the
 * browser's: saved in localStorage, defaulting to the browser's own language.
 */
export type Lang = 'es' | 'en';

export const LANGUAGES: readonly { id: Lang; label: string; locale: string }[] = [
  { id: 'es', label: 'Español', locale: 'es-BO' },
  { id: 'en', label: 'English', locale: 'en-US' },
];

const DICTIONARIES = {
  es: {
    common: common.es,
    format: format.es,
    status: status.es,
    shell: shell.es,
    ui: ui.es,
    stacks: stacks.es,
    instance: instance.es,
    instances: instances.es,
    dashboard: dashboard.es,
    map: map.es,
    nodes: nodes.es,
    storage: storage.es,
    backups: backups.es,
    images: images.es,
    settings: settings.es,
    plans: plans.es,
    operations: operations.es,
    activity: activity.es,
  },
  en: {
    common: common.en,
    format: format.en,
    status: status.en,
    shell: shell.en,
    ui: ui.en,
    stacks: stacks.en,
    instance: instance.en,
    instances: instances.en,
    dashboard: dashboard.en,
    map: map.en,
    nodes: nodes.en,
    storage: storage.en,
    backups: backups.en,
    images: images.en,
    settings: settings.en,
    plans: plans.en,
    operations: operations.en,
    activity: activity.en,
  },
};

export type Messages = (typeof DICTIONARIES)['es'];

/** Also read by the terminal and console pages (public/terminal, public/vga). */
export const STORAGE_KEY = 'corral.lang';

function initial(): Lang {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === 'es' || saved === 'en') {
      return saved;
    }
  } catch {
    // Storage can be blocked; the browser's language still decides.
  }
  return globalThis.navigator?.language?.toLowerCase().startsWith('es') ? 'es' : 'en';
}

export const lang = signal<Lang>(initial());

/** The messages of the current language. Templates read `t().area.key`, so a switch re-renders. */
export const t = computed<Messages>(() => DICTIONARIES[lang()]);

/** The Intl locale the formats use. */
export const locale = computed(() => LANGUAGES.find((l) => l.id === lang())!.locale);

export function setLang(next: Lang): void {
  lang.set(next);
  try {
    localStorage.setItem(STORAGE_KEY, next);
  } catch {
    // Not remembered, but still switched.
  }
  if (globalThis.document) {
    document.documentElement.lang = next;
  }
}
