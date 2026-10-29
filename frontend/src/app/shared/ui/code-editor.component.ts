import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  OnInit,
  effect,
  forwardRef,
  inject,
  input,
} from '@angular/core';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import {
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  Completion,
  CompletionContext,
  CompletionResult,
  completionKeymap,
  insertCompletionText,
  startCompletion,
} from '@codemirror/autocomplete';
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
import { yaml } from '@codemirror/lang-yaml';
import { bracketMatching, indentOnInput, indentUnit, syntaxHighlighting } from '@codemirror/language';
import { Compartment, EditorState } from '@codemirror/state';
import {
  drawSelection,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
} from '@codemirror/view';
import { classHighlighter } from '@lezer/highlight';

import { t } from '../../core/i18n';
import { SchemaOption, Suggest, schemaOptions, yamlContext } from '../yaml-schema';

type Schema = Record<string, unknown>;

/**
 * A YAML (or plain text) editor (CodeMirror 6), bound with ngModel. With a `schema`, it completes the keys and
 * values that schema allows where the cursor is (shared/yaml-schema.ts); Ctrl+Space asks.
 *
 * The editor lives in a shadow root. CodeMirror injects its structural CSS through style-mod,
 * which in a document writes a style element (refused by the panel's style-src 'self') but in
 * a shadow root uses a constructed stylesheet, which CSP does not govern. The shadow root links
 * the panel's own stylesheets ('self'), where every colour is a token (`.corral-code-root` in
 * styles.css); highlighting is classHighlighter's `tok-*` classes.
 */
@Component({
  selector: 'corral-code-editor',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: '',
  host: { class: 'corral-code block' },
  providers: [{ provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => CodeEditorComponent), multi: true }],
})
export class CodeEditorComponent implements ControlValueAccessor, OnInit {
  /** The JSON Schema completion follows; none, no completion. */
  readonly schema = input<Schema | null>(null);
  /** Values the schema alone cannot offer, read when they are asked for. */
  readonly suggest = input<Suggest | null>(null);
  /** The accessible name of the editing surface (a <label for> cannot reach a contenteditable). */
  readonly label = input.required<string>();
  readonly controlId = input<string>('');
  readonly readonly = input(false);
  /** `plain` for a file that is not YAML: no highlighting, the rest of the editor alike. */
  readonly language = input<'yaml' | 'plain'>('yaml');

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly editable = new Compartment();
  private view: EditorView | null = null;
  private pending = '';
  private disabled = false;
  private writing = false;
  private onChange: (value: string) => void = () => {};
  private onTouched: () => void = () => {};

  constructor() {
    inject(DestroyRef).onDestroy(() => this.view?.destroy());
    effect(() => {
      const locked = this.readonly();
      this.view?.dispatch({ effects: this.editable.reconfigure(this.locks(locked || this.disabled)) });
    });
  }

  ngOnInit(): void {
    const schema = this.schema();
    const shadow = this.host.nativeElement.attachShadow({ mode: 'open' });
    for (const link of document.querySelectorAll('link[rel="stylesheet"]')) {
      shadow.append(link.cloneNode());
    }
    const parent = document.createElement('div');
    parent.className = 'corral-code-root';
    shadow.append(parent);
    this.view = new EditorView({
      root: shadow,
      parent,
      state: EditorState.create({
        doc: this.pending,
        extensions: [
          lineNumbers(),
          highlightActiveLineGutter(),
          highlightActiveLine(),
          drawSelection(),
          history(),
          indentOnInput(),
          bracketMatching(),
          closeBrackets(),
          EditorState.tabSize.of(2),
          indentUnit.of('  '),
          this.language() === 'yaml' ? yaml() : [],
          syntaxHighlighting(classHighlighter),
          autocompletion({ override: schema ? [schemaSource(schema, this.suggest())] : [], icons: false }),
          keymap.of([...closeBracketsKeymap, ...completionKeymap, ...defaultKeymap, ...historyKeymap, indentWithTab]),
          EditorView.contentAttributes.of({
            'aria-label': this.label(),
            ...(this.controlId() ? { id: this.controlId() } : {}),
            spellcheck: 'false',
          }),
          EditorView.domEventHandlers({ blur: () => this.onTouched() }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged && !this.writing) {
              this.onChange(update.state.doc.toString());
            }
          }),
          this.editable.of(this.locks(this.readonly() || this.disabled)),
        ],
      }),
    });
  }

  writeValue(value: string | null): void {
    const text = value ?? '';
    if (!this.view) {
      this.pending = text;
      return;
    }
    if (text === this.view.state.doc.toString()) {
      return;
    }
    this.writing = true;
    this.view.dispatch({ changes: { from: 0, to: this.view.state.doc.length, insert: text } });
    this.writing = false;
  }

  registerOnChange(fn: (value: string) => void): void {
    this.onChange = fn;
  }

  registerOnTouched(fn: () => void): void {
    this.onTouched = fn;
  }

  setDisabledState(disabled: boolean): void {
    this.disabled = disabled;
    this.view?.dispatch({ effects: this.editable.reconfigure(this.locks(disabled || this.readonly())) });
  }

  private locks(locked: boolean) {
    return [EditorState.readOnly.of(locked), EditorView.editable.of(!locked)];
  }
}

/** Completion from the schema at the cursor. Typing a word opens it; Ctrl+Space opens it anywhere. */
function schemaSource(schema: Schema, suggest: Suggest | null) {
  return async (context: CompletionContext): Promise<CompletionResult | null> => {
    const text = context.state.doc.toString();
    const where = yamlContext(text, context.pos);
    if (!where || (!context.explicit && where.prefix === '')) {
      return null;
    }
    const more = suggest ? await suggest(where, text).catch(() => []) : [];
    const options = [...schemaOptions(schema, where), ...more];
    if (!options.length) {
      return null;
    }
    return {
      from: context.pos - where.prefix.length,
      validFor: /^[\w-]*$/,
      options: options.map((option) => toCompletion(option, where.kind, where.column)),
    };
  };
}

function toCompletion(option: SchemaOption, kind: 'key' | 'value', column: number): Completion {
  const base = {
    label: option.label,
    detail: option.required ? `${option.detail ?? ''} · ${t().ui.required}`.replace(/^ · /, '') : option.detail,
    info: option.info,
    type: kind === 'key' ? 'property' : 'enum',
    boost: option.required ? 1 : 0,
  };
  if (kind === 'value') {
    return option.insert ? { ...base, apply: option.insert } : base;
  }
  const inner = ' '.repeat(column + 2);
  const text =
    option.shape === 'object'
      ? `${option.label}:\n${inner}`
      : option.shape === 'array'
        ? `${option.label}:\n${inner}- `
        : `${option.label}: `;
  return {
    ...base,
    apply: (view, _completion, from, to) => {
      view.dispatch(insertCompletionText(view.state, text, from, to));
      if (option.shape === 'scalar') {
        // A value with an enum or a boolean: offer it right away.
        startCompletion(view);
      }
    },
  };
}
