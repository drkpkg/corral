import { setLang } from '../../core/i18n';
import { present } from './status-pill.component';

describe('the status vocabulary', () => {
  beforeEach(() => setLang('es'));

  it('maps what Incus and the backend send to one label, colour and shape', () => {
    expect(present('instance', 'Running')).toEqual({ tone: 'success', label: 'En ejecución', shape: 'dot' });
    expect(present('instance', 'Stopped')).toEqual({ tone: 'neutral', label: 'Detenida', shape: 'square' });
    expect(present('instance', 'Frozen').label).toBe('Congelada');
    expect(present('member', 'Evacuated').label).toBe('Evacuado');
    expect(present('operation', 'running').shape).toBe('spin');
  });

  it('never shows unknown as stopped or as an error', () => {
    const unknown = present('instance', null);
    expect(unknown).toEqual({ tone: 'unknown', label: 'Sin datos', shape: 'ring' });
    expect(unknown.tone).not.toBe(present('instance', 'Stopped').tone);
    expect(unknown.shape).not.toBe(present('instance', 'Error').shape);
    expect(present('operation', 'unknown').tone).toBe('unknown');
  });

  it('knows a stack that is being restored, and a restore, from an operation', () => {
    expect(present('stack', 'restoring')).toEqual({ tone: 'info', label: 'Restaurando…', shape: 'spin' });
    expect(present('restore', 'completed')).toEqual({ tone: 'success', label: 'Completada', shape: 'check' });
    expect(present('restore', 'unknown').tone).toBe('unknown');
  });

  it('shows a status it was not taught as it came', () => {
    expect(present('stack', 'migrating').label).toBe('migrating');
  });

  it('follows the language', () => {
    setLang('en');
    expect(present('instance', 'Running').label).toBe('Running');
    expect(present('member', null).label).toBe('No data');
    setLang('es');
  });
});
