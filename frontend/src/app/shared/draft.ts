/**
 * What a form holds, next to what the server last sent (docs/design.md, "Forms"). A read replaces
 * the form's values only while nothing was typed. `saved()` marks the form's own save, so the
 * next read shows what the server kept. A poll, another action and a refused save leave what was
 * typed. `T` is plain form data: strings, numbers, booleans and lists of them, in a fixed order.
 */
export class Draft<T> {
  value: T;
  private base: string;

  constructor(initial: T) {
    this.base = JSON.stringify(initial);
    this.value = JSON.parse(this.base) as T;
  }

  get dirty(): boolean {
    return JSON.stringify(this.value) !== this.base;
  }

  /** What the server holds now, from any read. */
  read(server: T): void {
    const dirty = this.dirty;
    this.base = JSON.stringify(server);
    if (!dirty) {
      this.value = JSON.parse(this.base) as T;
    }
  }

  saved(): void {
    this.base = JSON.stringify(this.value);
  }

  /** Back to what the server holds, at the user's request. */
  discard(): void {
    this.value = JSON.parse(this.base) as T;
  }
}
