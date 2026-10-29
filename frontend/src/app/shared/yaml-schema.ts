/**
 * Completion for a YAML document from its JSON Schema (the manifest's, ADR 0004): where the
 * cursor is, as a path of keys, and what the schema allows there. Pure, so it is tested without
 * an editor. Block-style YAML only, which is what a manifest is written in; inside a flow
 * collection or a block scalar nothing is offered.
 */

export type Segment = string | number;

export interface YamlContext {
  /** The keys from the root to the mapping (or list item) the cursor is in. */
  readonly path: Segment[];
  /** `key` while typing a key, `value` after `key: `. */
  readonly kind: 'key' | 'value';
  /** The key whose value is being typed (kind `value`). */
  readonly key?: string;
  /** The word already typed, which the completion replaces. */
  readonly prefix: string;
  /** Keys already present in the same mapping, offered no more. */
  readonly siblings: string[];
  /** The column keys of that mapping start at. */
  readonly column: number;
  /**
   * The plain scalar values of each mapping from the root to the cursor's (one per depth, the
   * last the cursor's own), which a schema's if/then/else reads: a service's `type` decides
   * which GPU types it may take.
   */
  readonly values: Record<string, string>[];
}

export interface SchemaOption {
  readonly label: string;
  readonly info?: string;
  /** The field's change class (x-corral-change), shown beside it. */
  readonly detail?: string;
  readonly shape: 'object' | 'array' | 'scalar';
  readonly required?: boolean;
  /** The text written for a value, when it is not the label (a quoted string). */
  readonly insert?: string;
}

/** More values where the schema cannot know them, such as a member's GPUs. */
export type Suggest = (context: YamlContext, text: string) => Promise<SchemaOption[]>;

type Schema = Record<string, unknown>;

interface Entry {
  readonly line: number;
  readonly column: number;
  /** A key, or null for a list item's dash. */
  readonly key: string | null;
  /** The key's value, when it is a scalar on the same line. */
  readonly value?: string;
}

const KEY = /^([A-Za-z0-9_.\-/"']+?)\s*:(?:\s|$)/;
const BLOCK_SCALAR = /^[|>][-+0-9]*\s*(#.*)?$/;

/** The entries (keys and list dashes) of one line, with their columns. */
function lineEntries(text: string, line: number): { entries: Entry[]; rest: string; column: number } {
  const entries: Entry[] = [];
  let column = text.length - text.trimStart().length;
  let rest = text.slice(column);
  while (rest.startsWith('- ') || rest === '-') {
    entries.push({ line, column, key: null });
    const after = rest.slice(1);
    const gap = after.length - after.trimStart().length;
    column += 1 + gap;
    rest = after.trimStart();
  }
  const match = KEY.exec(rest);
  if (match) {
    rest = rest.slice(match[0].length).trim();
    entries.push({ line, column, key: unquote(match[1]), value: scalar(rest) });
  }
  return { entries, rest, column };
}

/** A plain or quoted scalar without its comment; undefined for anything else. */
function scalar(rest: string): string | undefined {
  const text = rest.replace(/\s+#.*$/, '');
  if (!text || /^[[{|>&*!]/.test(text)) {
    return undefined;
  }
  return unquote(text);
}

function unquote(key: string): string {
  return /^(["']).*\1$/.test(key) ? key.slice(1, -1) : key;
}

function isNoise(text: string): boolean {
  const trimmed = text.trim();
  return trimmed === '' || trimmed.startsWith('#') || trimmed === '---';
}

/** Where `offset` is in `text`, or null where nothing should be offered. */
export function yamlContext(text: string, offset: number): YamlContext | null {
  const lines = text.split('\n');
  let cursorLine = 0;
  let consumed = 0;
  while (cursorLine < lines.length - 1 && consumed + lines[cursorLine].length < offset) {
    consumed += lines[cursorLine].length + 1;
    cursorLine += 1;
  }
  const before = lines[cursorLine].slice(0, offset - consumed);
  if (before.includes('#') || /[{[]/.test(before)) {
    return null;
  }

  // Every key and dash in the document, skipping block scalars' bodies.
  const entries: Entry[] = [];
  let block: number | null = null;
  for (let i = 0; i < lines.length; i++) {
    if (i === cursorLine) {
      if (block !== null && lines[i].length - lines[i].trimStart().length > block) {
        return null;
      }
      block = null;
      continue;
    }
    const indent = lines[i].length - lines[i].trimStart().length;
    if (block !== null) {
      if (isNoise(lines[i]) || indent > block) {
        continue;
      }
      block = null;
    }
    if (isNoise(lines[i])) {
      continue;
    }
    const { entries: found, rest } = lineEntries(lines[i], i);
    entries.push(...found);
    const last = found.at(-1);
    if (last?.key != null && BLOCK_SCALAR.test(rest)) {
      block = last.column;
    }
  }

  // The cursor's own line: its dashes are parents, then a key being typed or a value.
  const own = lineEntries(before, cursorLine);
  let kind: 'key' | 'value' = 'key';
  let key: string | undefined;
  let prefix: string;
  let column = own.column;
  const keyed = own.entries.at(-1);
  if (keyed?.key != null) {
    kind = 'value';
    key = keyed.key;
    prefix = own.rest;
    column = keyed.column;
    if (/["']/.test(prefix) || prefix.includes(' ')) {
      return null;
    }
  } else {
    prefix = own.rest;
    if (!/^[A-Za-z0-9_-]*$/.test(prefix)) {
      return null;
    }
  }
  const dashes = own.entries.filter((e) => e.key === null);

  // Parents: walking back from the cursor, the nearest entry left of the current column.
  const above = entries.filter((e) => e.line < cursorLine).concat(dashes);
  const parents: Entry[] = [];
  let target = column;
  for (let i = above.length - 1; i >= 0 && target > 0; i--) {
    if (above[i].column < target) {
      parents.unshift(above[i]);
      target = above[i].column;
    }
  }
  const path: Segment[] = parents.map((e) => (e.key === null ? 0 : e.key));

  // A dash on the cursor's line starts a new list item: the keys above belong to another one.
  const mapping = mappingAround(dashes.length ? entries.filter((e) => e.line > cursorLine) : entries, cursorLine, column);
  const siblings = mapping.flatMap((e) => (e.key === null ? [] : [e.key]));
  const values = parents.map((p) => (p.key === null ? {} : valuesOf([p, ...mappingAround(entries, p.line, p.column)])));
  values.push(valuesOf(mapping));
  return { path, kind, key, prefix, siblings, column, values };
}

function valuesOf(entries: Entry[]): Record<string, string> {
  return Object.fromEntries(entries.flatMap((e) => (e.key !== null && e.value !== undefined ? [[e.key, e.value]] : [])));
}

/**
 * The keys at `column` in the mapping that holds `line` (that line's own left out): the run of
 * entries around it that stays at or right of `column`. A dash at `column` starts another list
 * item, so it ends the run.
 */
function mappingAround(entries: Entry[], line: number, column: number): Entry[] {
  const keys: Entry[] = [];
  const ends = (e: Entry) => e.column < column || (e.column === column && e.key === null);
  const above = entries.filter((e) => e.line < line);
  for (let i = above.length - 1; i >= 0; i--) {
    const e = above[i];
    if (e.column === column && e.key !== null) {
      keys.push(e);
    }
    if (ends(e)) {
      break;
    }
  }
  for (const e of entries.filter((e) => e.line > line)) {
    if (ends(e)) {
      break;
    }
    if (e.column === column && e.key !== null) {
      keys.push(e);
    }
  }
  return keys;
}

/**
 * A node with its $ref followed and its oneOf/anyOf/allOf spread into flat alternatives. An
 * if/then/else in allOf takes the branch `values` (the mapping's scalars) decide, and neither
 * while the value it reads is not written yet.
 */
function flatten(root: Schema, node: unknown, values: Record<string, string> = {}, seen = new Set<unknown>()): Schema[] {
  if (!node || typeof node !== 'object' || seen.has(node)) {
    return [];
  }
  seen.add(node);
  let schema = node as Schema;
  if (typeof schema['$ref'] === 'string') {
    const target = resolveRef(root, schema['$ref'] as string);
    const { $ref: _ref, ...rest } = schema;
    void _ref;
    return flatten(root, target, values, seen).map((t) => merge(t, rest));
  }
  const all = (schema['allOf'] as unknown[] | undefined) ?? [];
  for (const part of all) {
    let branch: unknown = part;
    if (part && typeof part === 'object' && 'if' in part) {
      const verdict = holds((part as Schema)['if'] as Schema, values);
      branch = verdict === null ? undefined : (part as Schema)[verdict ? 'then' : 'else'];
    }
    for (const flat of flatten(root, branch, values, seen)) {
      schema = merge(schema, flat);
    }
  }
  const branches = [
    ...((schema['oneOf'] as unknown[] | undefined) ?? []),
    ...((schema['anyOf'] as unknown[] | undefined) ?? []),
  ];
  if (!branches.length) {
    return [schema];
  }
  const { oneOf: _o, anyOf: _a, ...base } = schema;
  void _o;
  void _a;
  return branches.flatMap((branch) => flatten(root, branch, values, new Set(seen)).map((b) => merge(base, b)));
}

/** Whether `condition` holds for the mapping's scalars; null while a value it reads is absent. */
function holds(condition: Schema, values: Record<string, string>): boolean | null {
  if (((condition['required'] as string[] | undefined) ?? []).some((key) => !(key in values))) {
    return false;
  }
  for (const [key, property] of Object.entries((condition['properties'] as Record<string, Schema> | undefined) ?? {})) {
    if (!(key in values)) {
      return null;
    }
    if ('const' in property && String(property['const']) !== values[key]) {
      return false;
    }
    if (Array.isArray(property['enum']) && !property['enum'].map(String).includes(values[key])) {
      return false;
    }
  }
  return true;
}

/** `false`, alone or merged in by a branch: the schema allows no value here (a VM's gpu.gid). */
function forbidden(property: unknown): boolean {
  return property === false || (((property as Schema | null)?.['allOf'] as unknown[] | undefined) ?? []).includes(false);
}

/** Both apply: a property both name is the allOf of the two (a branch narrows an enum). */
function merge(a: Schema, b: Schema): Schema {
  const left = (a['properties'] as Schema) ?? {};
  const right = (b['properties'] as Schema) ?? {};
  const properties: Schema = { ...left, ...right };
  for (const name of Object.keys(left)) {
    if (name in right && left[name] !== right[name]) {
      properties[name] = { allOf: [left[name], right[name]] };
    }
  }
  const required = [...((a['required'] as string[]) ?? []), ...((b['required'] as string[]) ?? [])];
  return { ...a, ...b, properties, required };
}

function resolveRef(root: Schema, ref: string): unknown {
  if (!ref.startsWith('#/')) {
    return undefined;
  }
  return ref
    .slice(2)
    .split('/')
    .reduce<unknown>((node, part) => (node as Schema | undefined)?.[part.replace(/~1/g, '/').replace(/~0/g, '~')], root);
}

/** The alternatives the schema allows at `path`. */
export function schemasAt(root: Schema, path: Segment[], values: Record<string, string>[] = []): Schema[] {
  let current = flatten(root, root, values[0]);
  for (const [depth, segment] of path.entries()) {
    const here = values[depth + 1];
    current = current.flatMap((schema) => {
      if (typeof segment === 'number') {
        return flatten(root, schema['items'], here);
      }
      const properties = (schema['properties'] as Schema | undefined) ?? {};
      if (segment in properties) {
        return flatten(root, properties[segment], here);
      }
      const additional = schema['additionalProperties'];
      return additional && typeof additional === 'object' ? flatten(root, additional, here) : [];
    });
  }
  return current;
}

function shapeOf(root: Schema, node: unknown): SchemaOption['shape'] {
  const types = new Set(
    flatten(root, node).map((s) => s['type'] ?? (s['properties'] ? 'object' : s['items'] ? 'array' : undefined)),
  );
  if (types.size === 1 && types.has('object')) {
    return 'object';
  }
  if (types.size === 1 && types.has('array')) {
    return 'array';
  }
  return 'scalar';
}

/** What may be written at `context`: the keys still missing, or a value's enum and booleans. */
export function schemaOptions(root: Schema, context: YamlContext): SchemaOption[] {
  if (context.kind === 'key') {
    const options = new Map<string, SchemaOption>();
    for (const schema of schemasAt(root, context.path, context.values)) {
      const required = new Set((schema['required'] as string[] | undefined) ?? []);
      for (const [name, property] of Object.entries((schema['properties'] as Schema | undefined) ?? {})) {
        if (context.siblings.includes(name) || options.has(name) || forbidden(property)) {
          continue;
        }
        const flat = flatten(root, property);
        const description = flat.map((s) => s['description']).find((d) => typeof d === 'string');
        const change = (property as Schema)['x-corral-change'];
        options.set(name, {
          label: name,
          info: description as string | undefined,
          detail: typeof change === 'string' ? change : undefined,
          shape: shapeOf(root, property),
          required: required.has(name),
        });
      }
    }
    return [...options.values()].sort((a, b) => Number(!!b.required) - Number(!!a.required) || a.label.localeCompare(b.label));
  }
  const values = new Map<string, SchemaOption>();
  for (const schema of schemasAt(root, [...context.path, context.key!], context.values)) {
    const description = typeof schema['description'] === 'string' ? (schema['description'] as string) : undefined;
    const add = (value: unknown) => {
      const label = typeof value === 'string' ? value : JSON.stringify(value);
      const isDefault = schema['default'] === value;
      values.set(label, { label, info: description, detail: isDefault ? 'por defecto' : undefined, shape: 'scalar' });
    };
    (schema['enum'] as unknown[] | undefined)?.forEach(add);
    if ('const' in schema) {
      add(schema['const']);
    }
    if (schema['type'] === 'boolean') {
      add(true);
      add(false);
    }
  }
  return [...values.values()];
}
