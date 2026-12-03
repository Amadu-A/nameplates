/** Версии входных данных не позволяют принять или скачать устаревший результат. */
export class DraftState {
  constructor() { this.revision = 0; this.result = null; }
  change() { this.revision++; this.result = null; return this.revision; }
  accept(revision, result) {
    if (revision !== this.revision) return false;
    this.result = result;
    return true;
  }
  current(revision) { return revision === this.revision; }
}
