import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { MemberDetail } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { MonitorService } from '../../core/monitor.service';
import { NodePage } from './node.page';

function member(over: Partial<MemberDetail> = {}): MemberDetail {
  return {
    name: 'gb', description: 'rack 1', roles: ['database'], failure_domain: 'default', groups: ['default'],
    status: 'Online', message: null, architecture: 'x86_64', url: 'https://192.0.2.10:8443', scheduler: 'all',
    available_groups: ['default', 'gpu'], settable_roles: ['event-hub'], history: [], ...over,
  };
}

describe('the node page', () => {
  const api = { member: vi.fn(), hardware: vi.fn(), memberState: vi.fn(), updateMember: vi.fn() };
  const monitor = { acquire: () => () => undefined, latest: () => null, samples: () => [], stale: () => false, sampleAt: () => null };
  let fixture: ComponentFixture<NodePage>;
  let page: HTMLElement;

  beforeEach(async () => {
    vi.resetAllMocks();
    // jsdom has no modal dialogs.
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    api.member.mockResolvedValue(member());
    api.hardware.mockResolvedValue({ status: 'unknown', reason: 'not read' });
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiService, useValue: api },
        { provide: AuthService, useValue: { can: () => true } },
        { provide: MonitorService, useValue: monitor },
      ],
    });
    fixture = TestBed.createComponent(NodePage);
    fixture.componentRef.setInput('name', 'gb');
    page = fixture.nativeElement;
    await settle();
    (page.querySelector('#tab-config') as HTMLButtonElement).click();
    await settle();
  });

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  function field(id: string): HTMLInputElement {
    return page.querySelector(`#${id}`) as HTMLInputElement;
  }

  async function type(id: string, value: string): Promise<void> {
    field(id).value = value;
    field(id).dispatchEvent(new Event('input'));
    await settle();
  }

  /** Opens the evacuate dialog, types the name and sends it. */
  async function evacuate(): Promise<void> {
    (page.querySelector('corral-page-header button') as HTMLButtonElement).click();
    await settle();
    await type('confirm-evacuate', 'gb');
    (field('confirm-evacuate').form!.querySelector('button[type=submit]') as HTMLButtonElement).click();
  }

  it('keeps what was typed in the config through an evacuate, refused or accepted, and a restore', async () => {
    await type('description', 'rack 2, top');
    await type('failure-domain', 'room-b');

    api.memberState.mockResolvedValueOnce({ outcome: 'failed', message: 'Instances are running' });
    await evacuate();
    await settle();
    expect(api.member).toHaveBeenCalledTimes(2);
    expect(field('description').value).toBe('rack 2, top');
    expect(field('failure-domain').value).toBe('room-b');

    api.memberState.mockResolvedValueOnce({ outcome: 'succeeded', message: 'Evacuated' });
    api.member.mockResolvedValue(member({ status: 'Evacuated' }));
    (field('confirm-evacuate').form!.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle();
    expect(page.querySelector('dialog')!.open).toBe(false);
    expect(field('description').value).toBe('rack 2, top');

    api.memberState.mockResolvedValueOnce({ outcome: 'succeeded', message: 'Restored' });
    (page.querySelector('corral-page-header button') as HTMLButtonElement).click();
    await settle();
    expect(api.memberState).toHaveBeenLastCalledWith('gb', 'restore', {});
    expect(field('description').value).toBe('rack 2, top');
    expect(field('failure-domain').value).toBe('room-b');
  });

  it('follows the member while nothing was typed, and again after its own save', async () => {
    api.memberState.mockResolvedValueOnce({ outcome: 'failed', message: 'no' });
    api.member.mockResolvedValue(member({ description: 'rack 9' }));
    await evacuate();
    await settle();
    expect(field('description').value).toBe('rack 9');

    await type('description', 'rack 3');
    api.updateMember.mockRejectedValueOnce({ status: 422, error: { title: 'Refused', detail: 'too long' } });
    (field('description').form!.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle();
    expect(field('description').value).toBe('rack 3');

    api.updateMember.mockResolvedValueOnce(member());
    api.member.mockResolvedValue(member({ description: 'rack 3 (kept)' }));
    (field('description').form!.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle();
    expect(api.updateMember).toHaveBeenLastCalledWith('gb', expect.objectContaining({ description: 'rack 3' }));
    expect(field('description').value).toBe('rack 3 (kept)');
  });

  it('discards back to what the member holds', async () => {
    await type('description', 'typed');
    const discard = field('description').form!.querySelector('button[type=button]') as HTMLButtonElement;
    expect(discard.disabled).toBe(false);
    discard.click();
    await settle();
    expect(field('description').value).toBe('rack 1');
    expect(discard.disabled).toBe(true);
  });

  it('keeps the evacuate dialog busy until the member was read again', async () => {
    api.memberState.mockResolvedValueOnce({ outcome: 'succeeded', message: 'Evacuated' });
    let answer: (m: MemberDetail) => void = () => undefined;
    api.member.mockReturnValueOnce(new Promise<MemberDetail>((resolve) => (answer = resolve)));
    await evacuate();
    await settle();

    const submit = field('confirm-evacuate').form!.querySelector('button[type=submit]') as HTMLButtonElement;
    expect(api.member).toHaveBeenCalledTimes(2);
    expect(page.querySelector('dialog')!.open).toBe(true);
    expect(page.querySelector('dialog')!.getAttribute('aria-busy')).toBe('true');
    expect(submit.disabled).toBe(true);
    submit.click();
    await settle();
    expect(api.memberState).toHaveBeenCalledTimes(1);

    answer(member({ status: 'Evacuated' }));
    await settle();
    expect(page.querySelector('dialog')!.open).toBe(false);
  });

  it('says so when a change gets no answer, in the dialog that asked', async () => {
    api.memberState.mockRejectedValueOnce({ status: 0, error: new ProgressEvent('error') });
    await evacuate();
    await settle();
    expect(page.querySelector('dialog')!.open).toBe(true);
    expect(page.querySelector('dialog [role=alert]')!.textContent).toContain(t().common.noAnswer);
  });
});
