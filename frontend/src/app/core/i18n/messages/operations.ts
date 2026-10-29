/** An operation (features/operations). */
export const es = {
  heading: (id: number) => `Operación ${id}`,
  eyebrowDelete: (stack: string) => `borrado de ${stack}`,
  eyebrowApply: (stack: string) => `aplicar ${stack}`,
  goToStack: 'Ir al stack',
  madeBy: (who: string) => `Hecha por ${who}`,
  finished: (when: string) => `terminó ${when}`,
  progress: 'Progreso',
  progressOf: (id: number) => `Progreso de la operación ${id}`,
  progressLabel: (done: number, total: number, percent: number) => `${done} de ${total} pasos · ${percent} %`,
  now: (step: string) => `Ahora: ${step}`,
  failed: 'La operación falló.',
  unknownResult: 'Resultado desconocido.',
  unknownExplained:
    'Desconocido no es fallido: algo no se pudo confirmar a tiempo. Planifica de nuevo desde el stack: el plan propone solo lo que falta.',
  resume: 'Reanudar',
  resumeHint: 'Si el worker murió, retoma donde quedó.',
  readFailed: 'No se pudo leer la operación.',
  resumeFailed: 'No se pudo reanudar.',
};

export const en: typeof es = {
  heading: (id) => `Operation ${id}`,
  eyebrowDelete: (stack) => `delete ${stack}`,
  eyebrowApply: (stack) => `apply ${stack}`,
  goToStack: 'Go to stack',
  madeBy: (who) => `Made by ${who}`,
  finished: (when) => `finished ${when}`,
  progress: 'Progress',
  progressOf: (id) => `Progress of operation ${id}`,
  progressLabel: (done, total, percent) => `${done} of ${total} steps · ${percent} %`,
  now: (step) => `Now: ${step}`,
  failed: 'The operation failed.',
  unknownResult: 'Unknown result.',
  unknownExplained:
    'Unknown is not failed: something could not be confirmed in time. Plan again from the stack: the plan proposes only what is missing.',
  resume: 'Resume',
  resumeHint: 'If the worker died, picks up where it left off.',
  readFailed: 'Could not read the operation.',
  resumeFailed: 'Could not resume.',
};
