import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { DialogComponent } from './dialog.component';

@Component({
  imports: [DialogComponent],
  template: `<corral-dialog heading="Delete" [open]="open()" [busy]="busy()" (closed)="closed()">body</corral-dialog>`,
})
class Host {
  readonly open = signal(true);
  readonly busy = signal(false);
  closes = 0;

  /** As every owner does: it closes when the dialog says it was dismissed. */
  closed(): void {
    this.closes += 1;
    this.open.set(false);
  }
}

describe('corral-dialog', () => {
  let fixture: ComponentFixture<Host>;
  let dialog: HTMLDialogElement;

  beforeEach(async () => {
    // jsdom has no modal dialogs: the two calls only set `open`, as far as this component looks.
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    dialog = fixture.nativeElement.querySelector('dialog');
  });

  /** Escape, as the browser sends it: `cancel` first, and `close` unless that was prevented. */
  function escape(): boolean {
    const cancel = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(cancel);
    if (!cancel.defaultPrevented) {
      dialog.close();
    }
    return cancel.defaultPrevented;
  }

  it('closes on Escape and on the backdrop while idle, and tells its owner', async () => {
    expect(dialog.open).toBe(true);
    expect(escape()).toBe(false);
    await fixture.whenStable();
    expect(fixture.componentInstance.closes).toBe(1);
    expect(dialog.open).toBe(false);

    fixture.componentInstance.open.set(true);
    await fixture.whenStable();
    dialog.click();
    await fixture.whenStable();
    expect(fixture.componentInstance.closes).toBe(2);
    expect(dialog.open).toBe(false);
  });

  it('stays open while busy: Escape and the backdrop do nothing', async () => {
    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    expect(dialog.getAttribute('aria-busy')).toBe('true');
    expect(dialog.getAttribute('closedby')).toBe('none');

    expect(escape()).toBe(true);
    dialog.click();
    await fixture.whenStable();
    expect(dialog.open).toBe(true);
    expect(fixture.componentInstance.closes).toBe(0);
  });

  it('shows itself again when the browser closes it while busy, and can still close afterwards', async () => {
    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    // A second Escape in a row closes a dialog without a `cancel` to prevent.
    dialog.close();
    await fixture.whenStable();
    expect(dialog.open).toBe(true);
    expect(fixture.componentInstance.closes).toBe(0);
    expect(fixture.componentInstance.open()).toBe(true);

    fixture.componentInstance.busy.set(false);
    await fixture.whenStable();
    expect(dialog.hasAttribute('closedby')).toBe(false);
    expect(escape()).toBe(false);
    await fixture.whenStable();
    expect(fixture.componentInstance.closes).toBe(1);
    expect(dialog.open).toBe(false);
  });
});
