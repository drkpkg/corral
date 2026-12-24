import { Component, forwardRef, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';

import { PathInfo } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { CodeEditorComponent } from '../../shared/ui/code-editor.component';
import { ancestors, asText, crumbs, fileMode, joinPath, treeRows } from './files';
import { InstanceFilesComponent } from './files.component';

describe('joinPath', () => {
  it('goes down and up', () => {
    expect(joinPath('/', 'etc')).toBe('/etc');
    expect(joinPath('/etc/app', 'config.ini')).toBe('/etc/app/config.ini');
    expect(joinPath('/etc/app', '..')).toBe('/etc');
    expect(joinPath('/etc', '..')).toBe('/');
    expect(joinPath('/', '..')).toBe('/');
  });
});

describe('crumbs and ancestors', () => {
  it('walks from the root down', () => {
    expect(crumbs('/etc/app/x.ini').map((c) => c.path)).toEqual(['/', '/etc', '/etc/app', '/etc/app/x.ini']);
    expect(crumbs('/')).toEqual([{ name: '/', path: '/' }]);
    expect(ancestors('/etc/app/x.ini')).toEqual(['/', '/etc', '/etc/app']);
  });
});

describe('treeRows', () => {
  const dir = (entries: string[]): PathInfo => ({ path: '', type: 'directory' as const, mode: null, uid: null, gid: null, modified: null, size: null, entries });
  const file: PathInfo = { path: '', type: 'file' as const, mode: null, uid: null, gid: null, modified: null, size: 1 };

  it('shows an expanded directory\'s entries, unknown kinds as unknown, and nothing under a closed one', () => {
    const stats = new Map<string, PathInfo>([['/', dir(['etc', 'hosts', 'srv'])], ['/etc', dir(['app'])], ['/hosts', file], ['/srv', dir(['x'])]]);
    const rows = treeRows(stats, new Set(['/', '/etc']));
    expect(rows.map((r) => [r.path, r.depth, r.kind, r.expanded])).toEqual([
      ['/etc', 0, 'directory', true],
      ['/etc/app', 1, null, false],
      ['/hosts', 0, 'file', false],
      ['/srv', 0, 'directory', false],
    ]);
  });

  it('offers the rest of a long directory in one row', () => {
    const stats = new Map<string, PathInfo>([['/', dir(['a', 'b', 'c'])]]);
    const rows = treeRows(stats, new Set(['/']), new Map([['/', 2]]));
    expect(rows.map((r) => r.path)).toEqual(['/a', '/b', '/']);
    expect(rows[2].more).toBe(1);
  });
});

describe('asText and fileMode', () => {
  it('reads UTF-8 text and refuses bytes that are not', () => {
    expect(asText(new TextEncoder().encode('año\n').buffer as ArrayBuffer)).toBe('año\n');
    expect(asText(new Uint8Array([0x61, 0, 0x62]).buffer)).toBeNull();
    expect(asText(new Uint8Array([0xff, 0xfe, 0x41]).buffer)).toBeNull();
  });

  it('gives four octal digits', () => {
    expect(fileMode('644')).toBe('0644');
    expect(fileMode('0755')).toBe('0755');
    expect(fileMode(null)).toBe('0644');
  });
});

/** The editor's contract (ngModel) without CodeMirror, which needs a browser's layout. */
@Component({
  selector: 'corral-code-editor',
  template: '<textarea [value]="value()" (input)="typed($event)"></textarea>',
  providers: [{ provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => PlainEditor), multi: true }],
})
class PlainEditor implements ControlValueAccessor {
  readonly label = input('');
  readonly language = input('');
  readonly readonly = input(false);
  protected readonly value = signal('');
  private change: (value: string) => void = () => undefined;

  writeValue(value: string | null): void {
    this.value.set(value ?? '');
  }

  registerOnChange(change: (value: string) => void): void {
    this.change = change;
  }

  registerOnTouched(): void {}

  protected typed(event: Event): void {
    this.change((event.target as HTMLTextAreaElement).value);
  }
}

describe('the files tab', () => {
  const dir = (path: string, entries: string[]): PathInfo => ({ path, type: 'directory', mode: '0755', uid: '0', gid: '0', modified: null, size: null, entries });
  const file = (path: string): PathInfo => ({ path, type: 'file', mode: '0644', uid: '0', gid: '0', modified: null, size: 8 });
  const tree = new Map<string, PathInfo>([
    ['/', dir('/', ['etc', 'tmp'])], ['/etc', dir('/etc', ['app.conf', 'other.conf'])], ['/tmp', dir('/tmp', ['old'])],
    ['/tmp/old', dir('/tmp/old', [])], ['/etc/app.conf', file('/etc/app.conf')], ['/etc/other.conf', file('/etc/other.conf')],
  ]);
  const content: Record<string, string> = { '/etc/app.conf': 'port=80', '/etc/other.conf': 'debug=no' };
  const api = {
    fileStat: vi.fn(async (_project: string, _name: string, path: string) => tree.get(path)!),
    fileContent: vi.fn(async (_project: string, _name: string, path: string) => {
      const encoded = new TextEncoder().encode(content[path]);
      return encoded.buffer.slice(encoded.byteOffset, encoded.byteOffset + encoded.byteLength);
    }),
    fileDelete: vi.fn(async () => ({ outcome: 'succeeded', message: '' })),
    fileUpload: vi.fn(),
    fileDownloadUrl: () => '/download',
  };
  let fixture: ComponentFixture<InstanceFilesComponent>;
  let page: HTMLElement;

  beforeEach(async () => {
    vi.clearAllMocks();
    // jsdom has no modal dialogs.
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: api }] });
    TestBed.overrideComponent(InstanceFilesComponent, { remove: { imports: [CodeEditorComponent] }, add: { imports: [PlainEditor] } });
    fixture = TestBed.createComponent(InstanceFilesComponent);
    fixture.componentRef.setInput('project', 'default');
    fixture.componentRef.setInput('name', 'web');
    fixture.componentRef.setInput('managed', false);
    page = fixture.nativeElement;
    await settle();
  });

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  function row(name: string): HTMLElement {
    return [...page.querySelectorAll<HTMLElement>('li[role=treeitem]')].find((item) => item.textContent?.trim() === name)!;
  }

  async function open(...names: string[]): Promise<void> {
    for (const name of names) {
      row(name).querySelector('button')!.click();
      await settle();
    }
  }

  function editor(): HTMLTextAreaElement {
    return page.querySelector('textarea') as HTMLTextAreaElement;
  }

  async function type(text: string): Promise<void> {
    editor().value = text;
    editor().dispatchEvent(new Event('input'));
    await settle();
  }

  it('keeps an unsaved edit while another file is open, and marks it in the tree', async () => {
    await open('etc', 'app.conf');
    expect(editor().value).toBe('port=80');
    await type('port=8080');

    await open('other.conf');
    expect(editor().value).toBe('debug=no');
    expect(row('app.conf').querySelector('[role=img]')?.getAttribute('aria-label')).toBe(t().instance.files.unsaved);
    expect(row('other.conf').querySelector('[role=img]')).toBeNull();

    await open('app.conf');
    expect(editor().value).toBe('port=8080');
    expect(api.fileContent).toHaveBeenCalledTimes(2);
  });

  it('keeps an unsaved edit when something else is deleted, and drops it with its own file', async () => {
    await open('etc', 'app.conf');
    await type('port=8080');
    await open('tmp', 'old');
    const trash = [...page.querySelectorAll('button')].find((b) => b.querySelector('corral-icon[name=trash]'))!;
    trash.click();
    await settle();
    (page.querySelector('dialog button[corralButton=danger]') as HTMLButtonElement).click();
    await settle();
    expect(api.fileDelete).toHaveBeenCalledWith('default', 'web', '/tmp/old');

    await open('app.conf');
    expect(editor().value).toBe('port=8080');
    expect(api.fileContent).toHaveBeenCalledTimes(1);

    [...page.querySelectorAll('button')].find((b) => b.querySelector('corral-icon[name=trash]'))!.click();
    await settle();
    (page.querySelector('dialog button[corralButton=danger]') as HTMLButtonElement).click();
    await settle();
    expect(api.fileDelete).toHaveBeenLastCalledWith('default', 'web', '/etc/app.conf');
    expect(editor()).toBeNull();
    expect(page.querySelector('li[role=treeitem] [role=img]')).toBeNull();
  });

  it('takes the mark off a file whose save ended after another file was opened', async () => {
    let saved: (result: { outcome: string; message: string }) => void = () => undefined;
    api.fileUpload.mockReturnValueOnce(new Promise((resolve) => (saved = resolve)));
    await open('etc', 'app.conf');
    await type('port=8080');
    (page.querySelector('button[corralButton=primary]') as HTMLButtonElement).click();
    await open('other.conf');
    expect(row('app.conf').querySelector('[role=img]')).not.toBeNull();

    saved({ outcome: 'succeeded', message: '' });
    await settle();
    expect(row('app.conf').querySelector('[role=img]')).toBeNull();
  });
});
