import { Injectable, WritableSignal, inject, signal } from '@angular/core';

import { apiErrorMessage } from '../../core/api-error';
import { InstanceActionResult } from '../../core/api-types';
import { t } from '../../core/i18n';
import { ToastService } from '../../shared/ui';

/**
 * The actions of one instance page, shared by the page and its tabs. Incus takes one action at a
 * time on an instance, so `running` is one for all of them. The error belongs to the caller:
 * each form and dialog shows its own refusal. The instance is read again after every action and
 * no form is reset here: a form resets after its own success (docs/design.md, "Forms").
 */
@Injectable()
export class InstanceActions {
  private readonly toasts = inject(ToastService);

  /** The id of the action in flight, '' when none. */
  readonly running = signal('');
  /** Set by the page: reads the instance again. */
  reread: () => Promise<void> = () => Promise.resolve();

  async run(
    id: string,
    error: WritableSignal<string>,
    call: () => Promise<Pick<InstanceActionResult, 'outcome' | 'message'>>,
    done: string,
  ): Promise<boolean> {
    this.running.set(id);
    error.set('');
    let ok = false;
    try {
      const result = await call();
      ok = result.outcome === 'succeeded';
      if (ok) {
        this.toasts.show(done);
      } else {
        error.set(result.message || t().common.incusRefused);
      }
    } catch (failure) {
      error.set(apiErrorMessage(failure, t().common.incusRefused));
    }
    await this.reread();
    this.running.set('');
    return ok;
  }
}
