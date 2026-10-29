import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage, apiProblems } from '../../core/api-error';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { HardwareGpu } from '../../core/api-types';
import { Suggest } from '../../shared/yaml-schema';
import schema from '../../../../../schema/stack.v1.json';
import { CORRAL_UI } from '../../shared/ui';
import { CodeEditorComponent } from '../../shared/ui/code-editor.component';
import { starter } from './starter';
import { pciOptions, placementMember, wantsPci } from './gpu-suggestions';

/**
 * Write or edit a manifest. "Validar" asks the schema and nothing is stored; "Guardar y
 * planificar" stores the YAML as a new revision (exactly as written, ADR 0004) and opens its
 * plan, which still has to be read and applied. The editor highlights YAML and completes keys
 * and values from the schema (Ctrl+Space).
 */
@Component({
  selector: 'corral-stack-editor',
  imports: [FormsModule, RouterLink, CodeEditorComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="name() ? t().stacks.editor.editTitle(name()) : t().stacks.list.new"
                        [eyebrow]="name() ? t().stacks.editor.revision(revision() ?? '…') : ''"
                        [description]="t().stacks.editor.description">
      <a corralButton="ghost" [routerLink]="name() ? ['/stacks', name()] : ['/stacks']">{{ t().common.cancel }}</a>
    </corral-page-header>

    <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="saveAndPlan()">
      <corral-field [label]="t().stacks.editor.manifest" controlId="manifest">
        <corral-code-editor controlId="manifest" name="manifest" [label]="t().stacks.editor.manifest" [schema]="schema" [suggest]="suggest"
                            class="min-h-96 max-h-[70vh]" [(ngModel)]="text"
                            (ngModelChange)="problems.set([]); valid.set(false)" />
      </corral-field>

      <corral-field [label]="t().stacks.editor.message" controlId="message">
        <input corralControl id="message" name="message" [(ngModel)]="message" maxlength="500" />
      </corral-field>

      @if (valid()) {
        <corral-alert tone="success">{{ t().stacks.editor.valid }}</corral-alert>
      }
      @if (error()) {
        <corral-alert tone="danger">{{ error() }}</corral-alert>
      }
      @if (problems().length) {
        <ul class="rounded-control border border-danger-border bg-danger-bg px-4 py-3 text-small text-danger" role="alert">
          @for (problem of problems(); track $index) {
            <li><code>{{ problem }}</code></li>
          }
        </ul>
      }

      <div class="flex flex-wrap gap-2">
        <button corralButton type="button" (click)="validate()" [disabled]="busy()">{{ t().stacks.editor.validate }}</button>
        <button corralButton="primary" type="submit" [disabled]="busy()">
          {{ busy() ? t().stacks.editor.working : t().stacks.editor.saveAndPlan }}
        </button>
      </div>
    </form>
  `,
})
export class StackEditorPage {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);

  /** From the route: present when editing. */
  readonly name = input<string>('');

  /** Completion follows the manifest's schema, the single source (ADR 0004). */
  protected readonly schema = schema as Record<string, unknown>;
  /** Each member's GPUs, read once per page when a `pci` is first completed (ADR 0018). */
  private readonly gpus = new Map<string, Promise<HardwareGpu[]>>();
  protected readonly suggest: Suggest = async (context, text) => {
    const member = wantsPci(context) ? placementMember(text) : null;
    if (!member) return [];
    if (!this.gpus.has(member)) {
      this.gpus.set(member, this.api.hardware(member).then((h) => h.gpus ?? [], () => {
        this.gpus.delete(member);      // read again next time
        return [];
      }));
    }
    return pciOptions(await this.gpus.get(member)!, member);
  };
  protected text = starter();
  protected message = '';
  protected readonly revision = signal<number | null>(null);
  protected readonly busy = signal(false);
  protected readonly valid = signal(false);
  protected readonly error = signal('');
  protected readonly problems = signal<string[]>([]);
  protected readonly t = t;

  ngOnInit(): void {
    const name = this.name();
    if (!name) {
      // A draft handed over by another page (the new-instance form), never stored.
      const draft = (history.state as { manifest?: unknown } | null)?.manifest;
      if (typeof draft === 'string') {
        this.text = draft;
      }
      return;
    }
    this.api
      .stack(name)
      .then(async (stack) => {
        const revision = await this.api.revision(name, stack.latest_revision);
        this.text = revision.manifest ?? '';
        this.revision.set(revision.number);
        this.message = '';
      })
      .catch((error) => this.error.set(apiErrorMessage(error, t().stacks.detail.readFailed)));
  }

  protected async validate(): Promise<string | null> {
    this.busy.set(true);
    this.error.set('');
    this.problems.set([]);
    this.valid.set(false);
    try {
      const answer = await this.api.validate(this.text);
      this.valid.set(true);
      return answer.name ?? null;
    } catch (error) {
      const problems = apiProblems(error);
      if (problems.length) {
        this.problems.set(problems);
      } else {
        this.error.set(apiErrorMessage(error, t().stacks.editor.validateFailed));
      }
      return null;
    } finally {
      this.busy.set(false);
    }
  }

  protected async saveAndPlan(): Promise<void> {
    const name = await this.validate();
    if (!name) {
      return;
    }
    if (this.name() && name !== this.name()) {
      this.error.set(t().stacks.editor.nameMismatch(name, this.name()));
      this.valid.set(false);
      return;
    }
    this.busy.set(true);
    try {
      await this.api.putStack(name, this.text, this.message.trim() || null);
      const plan = await this.api.plan(name, 'apply');
      await this.router.navigate(['/plans', plan.id]);
    } catch (error) {
      const problems = apiProblems(error);
      this.problems.set(problems);
      this.error.set(apiErrorMessage(error, t().stacks.editor.saveFailed));
      if (problems.length && /Plan refused/.test(this.error())) {
        // The revision is stored; the plan was refused. The stack page says what is missing.
        this.error.set(t().stacks.editor.planRefused(this.error()));
      }
    } finally {
      this.busy.set(false);
    }
  }
}
