/**
 * The canonical tool vocabulary.
 *
 * PACT's gates are written against Claude Code's tool names and argument
 * shapes, so the canonical vocabulary is Claude Code's. An unmapped name is
 * passed through unchanged rather than dropped: the gates treat an unknown
 * name as unclassified, and `pact doctor` is where that gets reported. A name
 * silently dropped here would be a gate silently not running.
 */

import { types as utilTypes } from 'node:util';

export const CANONICAL_TOOLS = Object.freeze({
  bash: 'Bash',
  pwsh: 'Bash',
  // A DSH terminal command is a shell command: terminal_send types text into a
  // live PTY whose process is a shell. Canonicalising it as Bash is what lets
  // the vendored Bash gates (merge_guard_pre, git_commit_check) see it at all.
  terminal_send: 'Bash',
  read: 'Read',
  read_image: 'Read',
  write: 'Write',
  edit: 'Edit',
  str_replace_editor: 'Edit',
  apply_patch: 'Edit',
  glob: 'Glob',
  grep: 'Grep',
  // Outbound reads: the gates classify these by canonical name (bootstrap_gate's
  // read-only set names WebFetch/WebSearch), and the catalog rows declare them.
  web_fetch: 'WebFetch',
  web_search: 'WebSearch',
  subagent: 'Agent',
  subagent_fork: 'Agent',
  spawn_teammate: 'Agent',
  pact_agent: 'Agent',
  team_task_create: 'TaskCreate',
  team_task_update: 'TaskUpdate',
  // The bridge's own metadata tool is the DSH spelling of
  // TaskUpdate(metadata={...}). Mapping it to TaskUpdate is what makes the
  // write-time task_lifecycle_gate (matcher TaskCreate|TaskUpdate) run for a
  // metadata write and read tool_input.metadata, exactly as on Claude Code.
  pact_task_metadata: 'TaskUpdate',
  team_task_list: 'TaskList',
  team_task_get: 'TaskGet',
  // P4/G-09: DSH has no host TaskStop tool, but the bridge registers its own
  // stop_agent (resolve -> interrupt + tombstone + roster removal). Mapping it
  // to TaskStop is what lets the vendored pause/refresh/wrap-up flows' spelling
  // reach the bridge, and the catalog row binds the claim.
  stop_agent: 'TaskStop',
  send_message: 'SendMessage',
  skill: 'Skill',
  ask_user_question: 'AskUserQuestion',
  todo_write: 'TodoWrite',
  exit_plan_mode: 'ExitPlanMode',
  run_code: 'RunCode',
});

/**
 * Declared runtime aliases (F-07 / A07 + A09).
 *
 * These are native tool names the bridge canonicalises even though they are
 * absent from the observed SDK snapshot. They are exported as one explicit
 * table so the catalog/validator can require exact equality with the
 * declared aliases instead of drifting. Only these three names belong here.
 */
export const TOOL_ALIASES = Object.freeze({
  pwsh: 'Bash',
  str_replace_editor: 'Edit',
  apply_patch: 'Edit',
});

/**
 * DSH's native skill tool takes the skill's short name in `name`; pinned
 * hooks identify the hook-kind skill by args.skill ("PACT:pin-memory" etc.).
 * Only these two hook skills are mapped; all other skills/prompt text stay
 * untouched. Native args are never mutated (A06).
 */
export const SKILL_HOOK_ALIASES = Object.freeze({
  'pact-pin-memory': 'PACT:pin-memory',
  'pact-prune-memory': 'PACT:prune-memory',
});

/**
 * The canonical tool names, as a flat list.
 *
 * The Python event-coverage check has to verify that every hook matcher names a
 * tool this bridge can actually canonicalise, and it reads that vocabulary from
 * here instead of carrying a second copy that would drift.
 */
export const CANONICAL_TOOL_NAMES = Object.freeze(Object.values(CANONICAL_TOOLS));

/** Translate one DSH tool name into the canonical vocabulary. */
export function canonicalize(name) {
  if (typeof name !== 'string' || name === '') return 'Unknown';
  return CANONICAL_TOOLS[name] ?? name;
}

// Installed rc.4 dsh-fs-patch parse.ts grammar relevant to target discovery.
// It trims headers with Unicode White_Space (not JavaScript's whitespace set:
// notably NEL U+0085 is White_Space but is not JS \s/trim whitespace), and its
// fixed prefixes include the single required space after the colon. Extra
// spaces/tabs after that prefix are part of operation.path, not padding.
const PATCH_BEGIN = '*** Begin Patch';
const PATCH_END = '*** End Patch';
const PATCH_EOF = '*** End of File';
const PATCH_ADD_PREFIX = '*** Add File: ';
const PATCH_DELETE_PREFIX = '*** Delete File: ';
const PATCH_UPDATE_PREFIX = '*** Update File: ';
const PATCH_UNICODE_WHITE_SPACE = /\p{White_Space}/u;
// Rename/Copy are not installed fs-patch operations; retain the adapter's
// conservative refusal for those legacy spellings as well as installed Move.
const PATCH_MOVE_OR_LEGACY_RENAME = /^\*\*\* (?:Move to|Rename|Copy)(?::|\p{White_Space}|$)/iu;

function patchTrimEnd(value) {
  let end = value.length;
  while (end > 0 && PATCH_UNICODE_WHITE_SPACE.test(value.charAt(end - 1))) end--;
  return value.slice(0, end);
}

function patchTrim(value) {
  let start = 0;
  while (start < value.length && PATCH_UNICODE_WHITE_SPACE.test(value.charAt(start))) start++;
  return patchTrimEnd(value.slice(start));
}

function updateHunkEmpty(hunk) {
  return hunk.oldLines === 0 && hunk.newLines === 0;
}

function limitedPatch(reason, targetCount = 0) {
  return { kind: 'limited', reason, targetCount };
}

/**
 * Own argument keys of the installed apply_patch tool. Its declared DTO is
 * ApplyPatchArgs extends FsEscalationArgs: input is the patch text and the two
 * escalation fields are optional host policy inputs. They are legitimate on
 * the wire but never contribute to patch target discovery or file_path
 * projection.
 */
const INSTALLED_APPLY_PATCH_KEYS = new Set(['input', 'sandbox_permissions', 'justification']);

/** Installed fs tools all take file_path themselves; path is never an alias for them. */
const INSTALLED_FILE_PATH_NATIVES = new Set(['read', 'read_image', 'write', 'edit', 'str_replace_editor', 'apply_patch']);

/**
 * Inspect an apply_patch payload and decide whether the pinned single-path
 * trackers can be told exactly one target with no ambiguity.
 *
 * Only the installed DTO object is authoritative: { input: string } plus the
 * optional sandbox_permissions / justification escalation fields. Any other
 * own key (including patch or a forged file_path / tracking alias) is a
 * conflicting native payload and is refused as limited, with no target. The
 * returned plan is hook-facing metadata only; native args/value are never
 * changed. Only a single Add File or Update File target in input is trackable.
 * Zero/multiple targets, Delete, Move/Rename/Copy, malformed grammar or
 * ambiguous headers produce a bounded limited plan with no file_path.
 */
export function inspectPatchTargets(native, args) {
  if (native !== 'apply_patch') {
    return limitedPatch('not_apply_patch', 0);
  }
  // Read only own data descriptors: never invoke an accessor, never accept an
  // array/custom prototype, and never trust an inherited payload field.
  let ownKeys;
  try {
    if (args === null || typeof args !== 'object' || Array.isArray(args)) {
      return limitedPatch('unsupported_native_payload', 0);
    }
    const proto = Object.getPrototypeOf(args);
    if (proto !== Object.prototype && proto !== null) {
      return limitedPatch('unsupported_native_payload', 0);
    }
    ownKeys = Reflect.ownKeys(args);
  } catch {
    return limitedPatch('unsupported_native_payload', 0);
  }
  if (ownKeys.some((key) => typeof key !== 'string' || !INSTALLED_APPLY_PATCH_KEYS.has(key))) {
    return limitedPatch('conflicting_native_fields', 0);
  }
  let inputDescriptor;
  try {
    inputDescriptor = ownKeys.includes('input')
      ? Object.getOwnPropertyDescriptor(args, 'input') : undefined;
  } catch {
    return limitedPatch('unsupported_native_payload', 0);
  }
  if (!inputDescriptor
    || !Object.prototype.hasOwnProperty.call(inputDescriptor, 'value')
    || inputDescriptor.enumerable !== true
    || typeof inputDescriptor.value !== 'string') {
    return limitedPatch('unsupported_native_payload', 0);
  }
  for (const escalationKey of ['sandbox_permissions', 'justification']) {
    if (!ownKeys.includes(escalationKey)) continue;
    let descriptor;
    try {
      descriptor = Object.getOwnPropertyDescriptor(args, escalationKey);
    } catch {
      return limitedPatch('unsupported_native_payload', 0);
    }
    if (!descriptor || !Object.prototype.hasOwnProperty.call(descriptor, 'value')
      || descriptor.enumerable !== true
      || (descriptor.value !== undefined && typeof descriptor.value !== 'string')) {
      return limitedPatch('unsupported_native_payload', 0);
    }
  }
  const text = inputDescriptor.value;
  if (text.includes('\u0000')) return limitedPatch('malformed_patch', 0);
  const lines = text.split(/\r?\n/);
  // Conservative canonical envelope: no heredoc wrapper, no outer whitespace,
  // no whitespace-indented Begin/End. Only a final newline's empty tail is
  // tolerated. Wrappers/outer whitespace stay limited and are warned/enforced
  // as untracked rather than being claimed as parsed.
  while (lines.length && lines[lines.length - 1] === '') lines.pop();
  if (lines.length < 2 || lines[0] !== PATCH_BEGIN
    || lines[lines.length - 1] !== PATCH_END) {
    return limitedPatch('malformed_patch', 0);
  }
  const body = lines.slice(1, -1);
  const targets = [];
  let hasMoveOrRename = false;
  let hasDelete = false;
  let hasAmbiguousHeader = false;
  let contentOutsideTarget = false;
  let hasMalformedSyntax = false;
  let current = null;
  for (const line of body) {
    // Installed trims any header-like line with Unicode White_Space before
    // recognizing metadata. Inspect the Unicode-trimmed line so an indented
    // or NEL-hidden Add/Update/Delete/Move can never be mistaken for content.
    // Only unindented canonical lines are eligible for the safe subset; any
    // leading Unicode whitespace on metadata is conservatively limited.
    const unicodeTrimmed = patchTrim(line);
    if (unicodeTrimmed.startsWith('***')) {
      if (!line.startsWith('***')) {
        hasAmbiguousHeader = true;
        current = null;
        continue;
      }
      // With no leading whitespace, installed trim(line) and trimEnd(line)
      // agree; trailing Unicode White_Space is padding removed by installed.
      const header = patchTrimEnd(line);
      if (header === PATCH_EOF) {
        const lastHunk = current?.kind === 'update' && current.hunks.length
          ? current.hunks[current.hunks.length - 1]
          : null;
        if (!lastHunk) {
          hasAmbiguousHeader = true;
          continue;
        }
        if (updateHunkEmpty(lastHunk)) {
          hasMalformedSyntax = true;
          continue;
        }
        if (lastHunk.isEndOfFile) {
          // Installed readUpdate accepts at most one End of File marker per
          // hunk; a second marker after an already-anchored hunk is a parse
          // error, never another EOF anchor. Keep the whole patch limited.
          hasMalformedSyntax = true;
          continue;
        }
        lastHunk.isEndOfFile = true;
        continue;
      }
      let operation = null;
      let prefix = '';
      if (header.startsWith(PATCH_ADD_PREFIX)) {
        operation = 'add'; prefix = PATCH_ADD_PREFIX;
      } else if (header.startsWith(PATCH_DELETE_PREFIX)) {
        operation = 'delete'; prefix = PATCH_DELETE_PREFIX;
      } else if (header.startsWith(PATCH_UPDATE_PREFIX)) {
        operation = 'update'; prefix = PATCH_UPDATE_PREFIX;
      }
      if (operation) {
        // Installed slices the destination exactly from its trimmed header:
        // extra spaces/tabs after the fixed prefix remain path characters.
        const targetPath = header.slice(prefix.length);
        if (!targetPath || targetPath.includes('\u0000') || /[\r\n]/.test(targetPath)) {
          return limitedPatch('invalid_target_path', targets.length + 1);
        }
        if (operation === 'delete') hasDelete = true;
        const target = operation === 'update'
          ? { kind: 'update', path: targetPath, hunks: [] }
          : { kind: operation, path: targetPath };
        targets.push(target);
        current = target;
        continue;
      }
      // An installed prefix whose path was only trailing whitespace loses its
      // required space under installed trim and is not a valid operation.
      if (line.startsWith(PATCH_ADD_PREFIX) || line.startsWith(PATCH_UPDATE_PREFIX)
        || line.startsWith(PATCH_DELETE_PREFIX)) {
        return limitedPatch('invalid_target_path', targets.length + 1);
      }
      if (PATCH_MOVE_OR_LEGACY_RENAME.test(header)) {
        hasMoveOrRename = true;
        continue;
      }
      // Unknown metadata (Mode/Environment/Rename variants/indented or
      // malformed *** lines) cannot be assigned to a tracked path safely.
      hasAmbiguousHeader = true;
      current = null;
      continue;
    }
    if (!current) {
      contentOutsideTarget = true;
      continue;
    }
    if (current.kind === 'delete') {
      // Delete is already refused as limited; no target projection can arise.
      continue;
    }
    if (current.kind === 'add') {
      // Installed Add accepts only lines whose original text starts with '+'.
      if (!line.startsWith('+')) hasMalformedSyntax = true;
      continue;
    }
    // Update grammar mirrors installed readUpdate for the canonical subset.
    const trimmedText = patchTrimEnd(line);
    const marker = trimmedText === '@@' || trimmedText.startsWith('@@ ');
    const previous = current.hunks.length ? current.hunks[current.hunks.length - 1] : null;
    if (previous?.isEndOfFile) {
      if (trimmedText === '') continue;
      if (!marker) {
        hasMalformedSyntax = true;
        continue;
      }
    }
    if (marker) {
      if (previous && updateHunkEmpty(previous)) {
        hasMalformedSyntax = true;
        continue;
      }
      current.hunks.push({ oldLines: 0, newLines: 0, isEndOfFile: false });
      continue;
    }
    const first = line.charAt(0);
    if (line !== '' && first !== ' ' && first !== '+' && first !== '-') {
      hasMalformedSyntax = true;
      continue;
    }
    let hunk = previous;
    if (!hunk) {
      hunk = { oldLines: 0, newLines: 0, isEndOfFile: false };
      current.hunks.push(hunk);
    }
    if (first === '+') hunk.newLines++;
    else if (first === '-') hunk.oldLines++;
    else { hunk.oldLines++; hunk.newLines++; }
  }
  const targetCount = targets.length;
  if (hasDelete) return limitedPatch('delete_not_supported', targetCount);
  if (hasMoveOrRename) return limitedPatch('move_rename_or_copy_not_supported', targetCount);
  if (hasAmbiguousHeader) return limitedPatch('ambiguous_headers', targetCount);
  if (contentOutsideTarget) return limitedPatch('content_outside_target', targetCount);
  if (hasMalformedSyntax) return limitedPatch('malformed_patch', targetCount);
  if (targetCount === 0) return limitedPatch('no_target', 0);
  if (targetCount > 1) return limitedPatch('multiple_targets', targetCount);
  const only = targets[0];
  if (only.kind === 'update') {
    const lastHunk = only.hunks.length ? only.hunks[only.hunks.length - 1] : null;
    if (!lastHunk || updateHunkEmpty(lastHunk)) return limitedPatch('malformed_patch', 1);
  }
  return { kind: 'single', file_path: only.path, targetCount: 1 };
}

/** Tools whose target is a single file. */
const FILE_TOOLS = new Set(['Edit', 'Read', 'Write']);

/** Tools whose canonical frame is a PACT task write. */
const TASK_WRITE_TOOLS = new Set(['TaskCreate', 'TaskUpdate']);

/**
 * DSH's team_task_update action -> Claude's TaskUpdate status.
 *
 * DSH names the transition as an action; the vendored task gates read Claude's
 * status: task_lifecycle_gate.py:1824 (TaskUpdate-with-completed transition),
 * :2196 (completion rules), :2543 (write-time rules), :3134 (claim extends the
 * owner's background-work records), and handoff_ordering_gate.py:164.
 *
 * DECLARED (G-41), not a mapped transition: DSH's store also moves the status
 * on release (to pending) and on reassign (to in_progress when an owner is
 * supplied, pending when it is omitted). The map deliberately omits those
 * transitions, and the only vendored read site that keys on an in_progress
 * transition is task_lifecycle_gate.py:3110-3136 (background-work record
 * extension), so a frame for one of those actions carries no status and the
 * gate stays silent for it. That is the declared omission, not a claim that the
 * host leaves the status alone -- it does not.
 */
const ACTION_STATUS = Object.freeze({
  claim: 'in_progress',
  complete: 'completed',
  reopen: 'pending',
  delete: 'deleted',
});

/** The update actions whose blocked_by list the DSH store applies (G-42). */
const BLOCKER_LIST_ACTIONS = new Set(['set_dependencies']);

/** The create-shaped native write whose blocked_by list the store applies. */
const BLOCKER_LIST_NATIVE = new Set(['team_task_create']);

/** The update actions whose owner the DSH store applies (G-40 ruling A). */
const OWNER_ACTIONS = new Set(['reassign']);

/** The create-shaped native write where PACT's owner wiring is canonical. */
const OWNER_NATIVE = new Set(['team_task_create']);

/**
 * Add the camelCase keys the vendored task gates read, and keep the native ones.
 *
 * G-36: team_task_create / team_task_update / pact_task_metadata are
 * canonicalised to TaskCreate / TaskUpdate, but their arguments keep DSH's
 * snake_case spelling. Every write-time task gate reads tool_input["taskId"]
 * (task_lifecycle_gate.py:1187, 1665, 1808, 1934, 2197, 2565, 2609, 3136;
 * handoff_ordering_gate.py:180, 446), tool_input["status"] (task_lifecycle_gate
 * .py:1824, 2196, 2543, 3134; handoff_ordering_gate.py:164) and
 * tool_input["addBlockedBy"] (task_lifecycle_gate.py:1796-1819, 2015;
 * shared/dispatch_helpers.py:244-327), so without the aliases the gates never
 * see a DSH task write at all. The native keys are deliberately kept: DSH
 * executes the call from them, and the hook frame is built from the same
 * object, so adding a key here changes the frame -- never the model-facing call.
 *
 * PRECEDENCE (S1): the DSH-native field is authoritative, because the host
 * executes from it. An alias is written FROM the native field even when a
 * camelCase key is already present, and an alias is REMOVED when the native
 * write cannot produce what it would assert -- a stray status carrying a
 * transition no action performs, or an addBlockedBy that no qualifying write
 * carries. The frame never describes a call the host did not make.
 *
 * blocked_by is aliased ONLY where DSH applies it: team_task_create, and
 * team_task_update with action=set_dependencies. The store discards the list on
 * every other update, and aliasing it there presented the owner+addBlockedBy
 * composite that shared/dispatch_helpers.py:324-327 reads as terminal dispatch
 * wiring -- which made handoff_ordering_gate.py's dispatch-variety DENY
 * reachable for a write that never wired a dependency (B1/G-42). For a
 * set_dependencies list, DSH's value is COMPLETE while Claude's addBlockedBy is
 * a delta; the bridge reports it as the supplied set because it is the only
 * blocker signal DSH carries.
 *
 * Returns a NEW object; the caller's arguments are never mutated.
 */
function normalizeTaskArguments(args, native) {
  // Installed team_task_create accepts ONLY subject, description, blocked_by and
  // write_scopes, and creates an UNOWNED pending task. Project those installed
  // fields instead of cloning extras: a forged owner/status/task id or a
  // camelCase addBlockedBy/blockedBy alias must never describe a write the host
  // did not make. addBlockedBy is derived solely from the native blocked_by.
  if (native === 'team_task_create') {
    const out = {};
    for (const key of ['subject', 'description', 'blocked_by', 'write_scopes']) {
      if (Object.prototype.hasOwnProperty.call(args, key)) out[key] = args[key];
    }
    if (Array.isArray(args.blocked_by)) out.addBlockedBy = args.blocked_by;
    return out;
  }
  // Installed team_task_update carries task_id/expected_revision/action plus the
  // action-specific edit/set_dependencies/reassign fields. Only actual installed
  // keys travel; a raw or injected status/taskId/addBlockedBy/blockedBy/extras
  // cannot spoof a transition, owner or dependency list. The canonical aliases
  // below are derived only from those authoritative fields.
  if (native === 'team_task_update') {
    const out = {};
    for (const key of ['task_id', 'expected_revision', 'action', 'subject', 'description', 'blocked_by', 'write_scopes']) {
      if (Object.prototype.hasOwnProperty.call(args, key)) out[key] = args[key];
    }
    if (typeof args.task_id === 'string') out.taskId = args.task_id;
    if (typeof args.action === 'string' && Object.prototype.hasOwnProperty.call(ACTION_STATUS, args.action)) {
      const status = ACTION_STATUS[args.action];
      if (typeof status === 'string') out.status = status;
    }
    if (BLOCKER_LIST_ACTIONS.has(args.action) && Array.isArray(args.blocked_by)) {
      out.addBlockedBy = args.blocked_by;
    }
    if (OWNER_ACTIONS.has(args.action) && Object.prototype.hasOwnProperty.call(args, 'owner')) {
      out.owner = args.owner;
    }
    return out;
  }
  // The bridge-owned metadata tool accepts task_id, metadata and replace only.
  // It is surfaced as TaskUpdate metadata compatibility, never as an owner,
  // status transition or blocker write.
  if (native === 'pact_task_metadata') {
    const out = {};
    for (const key of ['task_id', 'metadata', 'replace']) {
      if (Object.prototype.hasOwnProperty.call(args, key)) out[key] = args[key];
    }
    if (typeof args.task_id === 'string') out.taskId = args.task_id;
    return out;
  }
  // Legacy/upstream-shaped TaskCreate/TaskUpdate input (no installed native
  // name): keep the original alias projection.
  const out = { ...args };
  if (typeof args.task_id === 'string') {
    out.taskId = args.task_id;
  } else {
    delete out.taskId;
  }
  delete out.status;
  if (typeof args.action === 'string' && Object.prototype.hasOwnProperty.call(ACTION_STATUS, args.action)) {
    const status = ACTION_STATUS[args.action];
    if (typeof status === 'string') out.status = status;
  }
  const appliesBlockers =
    BLOCKER_LIST_NATIVE.has(native) || BLOCKER_LIST_ACTIONS.has(args.action);
  if (appliesBlockers && Array.isArray(args.blocked_by)) {
    out.addBlockedBy = args.blocked_by;
  } else {
    delete out.addBlockedBy;
  }
  const appliesOwner = OWNER_NATIVE.has(native) || OWNER_ACTIONS.has(args.action);
  if (!appliesOwner) delete out.owner;
  return out;
}

/**
 * Normalise call arguments so a gate always finds what it reads.
 *
 * DSH's file tools do not agree on the key: edit/write/read use file_path and
 * str_replace_editor uses path. A gate that reads only one spelling declines to
 * fire on the other, which is indistinguishable from the gate passing.
 *
 * A terminal command is the same class of problem: DSH's terminal_send types
 * its command line as `text` into a PTY that submits it, while every vendored
 * Bash gate reads tool_input.command. Synthesise the command from the NATIVE
 * tool name -- never from the presence of a `text` field -- so a Bash call can
 * never be mistaken for a terminal command.
 */
/**
 * Read an honest plain-JSON record from its own descriptors without invoking
 * getters/setters. Admission requires Object.prototype or null prototype and
 * only own enumerable string-key data properties; arrays, custom prototypes,
 * class instances, accessors, symbol keys and non-enumerable properties are
 * rejected wholesale. The returned Map holds descriptor values, so callers
 * never read the original object through ordinary property access.
 * Never throws on hostile input: descriptor/prototype traps fail closed.
 */
function readPlainJsonFields(value) {
  try {
    if (value === null || typeof value !== 'object'
      || utilTypes.isProxy(value) || Array.isArray(value)) return null;
    const proto = Object.getPrototypeOf(value);
    if (proto !== Object.prototype && proto !== null) return null;
    const fields = new Map();
    for (const key of Reflect.ownKeys(value)) {
      if (typeof key !== 'string') return null;
      const descriptor = Object.getOwnPropertyDescriptor(value, key);
      if (!descriptor
        || !Object.prototype.hasOwnProperty.call(descriptor, 'value')
        || descriptor.enumerable !== true) return null;
      fields.set(key, descriptor.value);
    }
    return fields;
  } catch {
    return null;
  }
}

/**
 * Snapshot a strict plain-JSON record into a fresh ordinary object. Own
 * prototype-named keys (for example __proto__ or constructor) are installed
 * with defineProperty so they remain ordinary own data fields. Returns null
 * when the raw record is malformed or carries accessor/inherited surprises.
 */
function snapshotPlainJsonRecord(value) {
  const fields = readPlainJsonFields(value);
  if (!fields) return null;
  const out = {};
  for (const [key, fieldValue] of fields) {
    Object.defineProperty(out, key, {
      value: fieldValue, enumerable: true, writable: true, configurable: true,
    });
  }
  return out;
}

/**
 * Read a strict JSON string array through own descriptors only. Sparse arrays,
 * accessor elements, extra properties, symbols and proxies are rejected without
 * invoking any getter; frozen/null-prototype plain arrays are accepted.
 */
function readPlainJsonStringArray(value) {
  const snapshot = snapshotPlainJsonArray(value);
  if (!snapshot) return null;
  for (const item of snapshot) {
    if (typeof item !== 'string') return null;
  }
  return snapshot;
}

/**
 * Snapshot a dense plain-JSON array through own data descriptors only, reading
 * each index exactly once into a fresh ordinary array. Proxies, custom
 * prototypes, sparse holes, accessors, extra properties and symbols fail
 * closed without running user code; frozen/null-prototype plain arrays work.
 */
function snapshotPlainJsonArray(value) {
  try {
    if (value === null || typeof value !== 'object'
      || utilTypes.isProxy(value) || !Array.isArray(value)) return null;
    const proto = Object.getPrototypeOf(value);
    if (proto !== Array.prototype && proto !== null) return null;
    const lengthDescriptor = Object.getOwnPropertyDescriptor(value, 'length');
    if (!lengthDescriptor || !Object.prototype.hasOwnProperty.call(lengthDescriptor, 'value')) return null;
    const length = lengthDescriptor.value;
    if (!Number.isSafeInteger(length) || length < 0 || length > 0xffffffff) return null;
    const ownKeys = Reflect.ownKeys(value);
    if (ownKeys.length !== length + 1 || ownKeys.some((key) => typeof key !== 'string')) return null;
    const out = [];
    for (let index = 0; index < length; index++) {
      const descriptor = Object.getOwnPropertyDescriptor(value, String(index));
      if (!descriptor
        || !Object.prototype.hasOwnProperty.call(descriptor, 'value')
        || descriptor.enumerable !== true) return null;
      out.push(descriptor.value);
    }
    return out;
  } catch {
    return null;
  }
}

export function normalizeArguments(canonical, rawArgs, native) {
  // Malformed arguments fail closed to an empty hook-facing snapshot. A raw
  // array/custom prototype/accessor/symbol/non-enumerable record is never
  // spread (which would invoke getters or copy inherited/exotic fields), and
  // an invalid raw record can never masquerade as installed terminal input.
  const args = snapshotPlainJsonRecord(rawArgs) ?? {};
  if (canonical === 'SendMessage' && native === 'send_message') {
    // Installed send_message addresses its recipient as 'agent'; pinned hooks
    // (acceptance_stall_gate) read 'to'. Project ONLY from the authoritative
    // native string, after deleting any forged/injected 'to'. Keep native
    // agent/message and every other actual argument unchanged.
    delete args.to;
    if (typeof args.agent === 'string' && args.agent.trim().length > 0) {
      args.to = args.agent;
    }
  }
  if (canonical === 'TaskStop' && native === 'stop_agent') {
    // The bridge's stop_agent takes {agent}; pinned TaskStop consumers
    // (acceptance_stall_gate.stop_target) read task_id/shell_id. Derive only
    // from the native agent name (which the bridge itself trims), removing any
    // forged address fields first; native agent stays untouched.
    delete args.task_id;
    delete args.shell_id;
    if (typeof args.agent === 'string' && args.agent.trim().length > 0) {
      args.task_id = args.agent.trim();
    }
  }
  if (canonical === 'Skill' && native === 'skill') {
    // Installed skill takes only name; args.skill is never model input. Delete
    // any forged skill first, then derive it solely from the actual short name.
    delete args.skill;
    if (typeof args.name === 'string'
      && Object.prototype.hasOwnProperty.call(SKILL_HOOK_ALIASES, args.name)) {
      args.skill = SKILL_HOOK_ALIASES[args.name];
    }
  }
  if (native === 'str_replace_editor') {
    // Installed str_replace_editor addresses its target only through path; a
    // raw file_path is not an installed field and never wins. Blank/non-string
    // path values produce no hook-facing target.
    delete args.file_path;
    if (typeof args.path === 'string' && args.path.trim().length > 0) {
      args.file_path = args.path;
    }
  }
  // Legacy/upstream-shaped file tools may still spell the path 'path'. Installed
  // fs tools require file_path themselves, and apply_patch is handled below, so
  // none of them may gain a synthesized file_path from an uninstalled alias.
  if (FILE_TOOLS.has(canonical) && !INSTALLED_FILE_PATH_NATIVES.has(native)
    && typeof args.file_path !== 'string' && typeof args.path === 'string') {
    args.file_path = args.path;
  }
  if (native === 'apply_patch') {
    // The hook-facing target is projected only from the installed input DTO.
    // Always drop any raw/injected file_path first, including for limited plans.
    delete args.file_path;
    if (canonical === 'Edit') {
      const plan = inspectPatchTargets(native, rawArgs);
      if (plan.kind === 'single') args.file_path = plan.file_path;
    }
  }
  // terminal_send's text is the command the PTY will execute, including when
  // submit === false: the staged text is a pending execution and the next
  // submit runs it, so it must be gate-visible now. Installed terminal_send has
  // no command argument: delete any forged one before deriving from text.
  if (native === 'terminal_send' && canonical === 'Bash') {
    delete args.command;
    if (typeof args.text === 'string') args.command = args.text;
  }
  if (canonical === 'AskUserQuestion') {
    // Installed input spells the mode multi_select; the vendored merge guard
    // reads camelCase multiSelect. Project every question into a fresh
    // hook-facing record, never mutating the model-facing native arguments.
    // Only a proven single-select question may carry a raw click; malformed or
    // conflicting mode fields fail closed as multi-select.
    if (Object.prototype.hasOwnProperty.call(args, 'questions')) {
      const projectedQuestions = projectHookQuestions(args.questions);
      if (!projectedQuestions) return {};
      args.questions = projectedQuestions;
    }
  }
  if (TASK_WRITE_TOOLS.has(canonical)) return normalizeTaskArguments(args, native);
  return args;
}

/** The single file a call targets, when it targets exactly one. */
export function filePathOf(args) {
  return args && typeof args.file_path === 'string' ? args.file_path : undefined;
}

/**
 * Normalise a tool result into the shape the vendored hooks read.
 *
 * DSH's ask_user_question returns { answers: [{ id, selected: [...] }] }, while
 * PACT's merge_guard_post.py reads tool_response.answers as a dict keyed by
 * question text. Flatten the answer ids back to question text here, before the
 * event reaches the Python adapter -- which passes dict(event.tool.result)
 * through as the hook frame's tool_response. Only the pact.event.v1 payload for
 * the hooks changes; the model-facing DSH result is untouched.
 *
 * The same rule applies to a terminal command's result: synthesise the Bash
 * success shape only for a foreground run that returned a viewport.
 */
const INSTALLED_TASK_VIEW_REQUIRED_KEYS = [
  'id', 'revision', 'subject', 'description', 'status',
  'blockedBy', 'writeScopes', 'ready', 'writeScopeWarnings',
];
const INSTALLED_TASK_VIEW_ALLOWED_KEYS = new Set([...INSTALLED_TASK_VIEW_REQUIRED_KEYS, 'owner']);
const INSTALLED_TASK_STATUSES = new Set(['pending', 'in_progress', 'completed', 'deleted']);

/**
 * Truthfully project the installed rc.4 team-task NamedTaskView (a flat plain
 * record) into the pinned {task} response shape. Only fields the installed
 * schema actually defines are copied, with exact types. No metadata, blocks,
 * timestamps, updatedFields or statusChange are invented: the installed
 * producer emits none of those. Returns null for anything malformed, exotic,
 * accessor-bearing or outside the installed closed schema.
 */
function installedTaskViewProjection(value) {
  const fields = readPlainJsonFields(value);
  if (!fields || !hasOnlyFields(fields, INSTALLED_TASK_VIEW_ALLOWED_KEYS)) return null;
  for (const key of INSTALLED_TASK_VIEW_REQUIRED_KEYS) {
    if (!fields.has(key)) return null;
  }
  const id = fields.get('id');
  const revision = fields.get('revision');
  const subject = fields.get('subject');
  const description = fields.get('description');
  const status = fields.get('status');
  const ready = fields.get('ready');
  if (typeof id !== 'string' || id.trim().length === 0) return null;
  if (!Number.isSafeInteger(revision) || revision < 0) return null;
  if (typeof subject !== 'string' || typeof description !== 'string') return null;
  if (typeof status !== 'string' || !INSTALLED_TASK_STATUSES.has(status)) return null;
  if (typeof ready !== 'boolean') return null;
  if (fields.has('owner') && typeof fields.get('owner') !== 'string') return null;
  const blockedBy = readPlainJsonStringArray(fields.get('blockedBy'));
  const writeScopes = readPlainJsonStringArray(fields.get('writeScopes'));
  const writeScopeWarnings = readPlainJsonStringArray(fields.get('writeScopeWarnings'));
  if (!blockedBy || !writeScopes || !writeScopeWarnings) return null;
  const task = {
    id, revision, subject, description, status,
    blockedBy, writeScopes, ready, writeScopeWarnings,
  };
  if (fields.has('owner')) task.owner = fields.get('owner');
  return task;
}

export function normalizeToolResult(canonical, input, value, native) {
  try {
    if (canonical === 'AskUserQuestion') {
      const answers = answersByQuestion(input, value);
      if (answers) return { answers };
    }
    // Installed team_task_create returns a flat TaskView; pinned
    // task_lifecycle_gate reads tool_response.task.id and task details. Project
    // only a strict descriptor-only installed record; malformed/exotic/accessor
    // results stay honestly wrapped with no fabricated task or id.
    if (canonical === 'TaskCreate' && native === 'team_task_create') {
      const task = installedTaskViewProjection(value);
      if (task) return { task };
      return { value };
    }
    // TaskUpdate is deliberately NOT projected: installed team_task_update
    // returns a flat TaskView with no metadata/updatedFields/statusChange.
    // Presenting such a metadata-less task as tool_response.task would shadow
    // pinned task_lifecycle_gate's disk fallback and drop stored metadata. The
    // existing {value} wrapper leaves the pinned gate's intentional defaults
    // and disk read intact.
    // A terminal_send result describes a wait outcome, not a Bash response.
    // Only an installed foreground DTO proving an exited-zero/signal-free
    // session AND original trustable raw arguments with own string text and
    // submit omitted or own literal true are an affirmative Bash success.
    if (canonical === 'Bash' && native === 'terminal_send') {
      const viewport = installedTerminalSuccessViewport(value, input);
      if (viewport !== null) return { stdout: viewport, stderr: '', interrupted: false };
      return { value };
    }
    // Native shell completed-success admission is descriptor-only too. For
    // native bash two strict plain-JSON forms are accepted:
    //   1. the installed host's nested foreground DTO
    //      {kind:'foreground', cwd, exitCode:0, signal:null, timedOut:false,
    //       aborted:false, timeoutMs, stdout:{text,truncated[,spillPath]},
    //       stderr:{text,truncated[,spillPath]}[,sandbox]}
    //   2. the closed legacy synthetic flat success
    //      {stdout:string, stderr:string, exitCode:0[, interrupted:false]} —
    //      only those own data fields, for native bash only. Any other key,
    //      including a reported error or genuine interruption, is not an
    //      affirmative success and stays honestly wrapped. Any own 'stopped'
    //      field on the rich DTO (even a string such as 'user' or
    //      'tool call aborted') is a non-affirmative outcome and stays raw.
    // Installed pwsh emits the same strict foreground DTO (with its sandbox
    // projection, which has no remote field), so native pwsh admits only that
    // closed installed form. Inherited, accessor, symbol-keyed, non-enumerable,
    // exotic-prototype or malformed records never flatten and never execute a
    // getter; uncertain results keep the raw { value } wrapper so approval
    // tokens are not retired. terminal_send has its own closed five-field
    // foreground schema, which rejects a 'stopped' field as an unknown key.
    if (canonical === 'Bash' && (native === 'bash' || native === 'pwsh')) {
      const normalized = normalizeNativeShellSuccess(value, native);
      if (normalized) return normalized;
    }
    return { value };
  } catch {
    return { value };
  }
}

const INSTALLED_BASH_KEYS = new Set([
  'kind', 'cwd', 'exitCode', 'signal', 'timedOut', 'aborted', 'timeoutMs',
  'stdout', 'stderr', 'stopped', 'sandbox',
]);
const INSTALLED_STREAM_KEYS = new Set(['text', 'truncated', 'spillPath']);
const INSTALLED_BASH_SANDBOX_KEYS = new Set([
  'mode', 'denied', 'enforcement', 'runnerFailed', 'remote',
]);
const INSTALLED_PWSH_SANDBOX_KEYS = new Set([
  'mode', 'denied', 'enforcement', 'runnerFailed',
]);

function hasOnlyFields(fields, allowed) {
  for (const key of fields.keys()) if (!allowed.has(key)) return false;
  return true;
}

/** Return the descriptor map for a strict installed output stream, else null. */
function installedOutputStream(value) {
  const fields = readPlainJsonFields(value);
  if (!fields || !hasOnlyFields(fields, INSTALLED_STREAM_KEYS)) return null;
  if (typeof fields.get('text') !== 'string' || typeof fields.get('truncated') !== 'boolean') return null;
  if (fields.has('spillPath') && typeof fields.get('spillPath') !== 'string') return null;
  return fields;
}

function isInstalledSandbox(value, allowedKeys) {
  const fields = readPlainJsonFields(value);
  if (!fields || !hasOnlyFields(fields, allowedKeys)) return false;
  if (typeof fields.get('mode') !== 'string' || typeof fields.get('denied') !== 'boolean') return false;
  if (fields.has('enforcement') && typeof fields.get('enforcement') !== 'string') return false;
  for (const key of ['runnerFailed', 'remote']) {
    if (fields.has(key) && typeof fields.get(key) !== 'boolean') return false;
  }
  return true;
}

/** Map an already-descriptor-read installed foreground DTO to flat, else null. */
function installedForegroundShellSuccess(fields, native) {
  const sandboxKeys = native === 'pwsh' ? INSTALLED_PWSH_SANDBOX_KEYS : INSTALLED_BASH_SANDBOX_KEYS;
  if (!fields || !hasOnlyFields(fields, INSTALLED_BASH_KEYS)) return null;
  if (fields.get('kind') !== 'foreground') return null;
  if (typeof fields.get('cwd') !== 'string') return null;
  const exitCode = fields.get('exitCode');
  if (typeof exitCode !== 'number' || exitCode !== 0 || !Number.isFinite(exitCode)) return null;
  if (fields.get('signal') !== null) return null;
  if (fields.get('timedOut') !== false || fields.get('aborted') !== false) return null;
  const timeoutMs = fields.get('timeoutMs');
  if (typeof timeoutMs !== 'number' || !Number.isFinite(timeoutMs) || timeoutMs < 0) return null;
  const stdout = installedOutputStream(fields.get('stdout'));
  const stderr = installedOutputStream(fields.get('stderr'));
  if (!stdout || !stderr) return null;
  // 'stopped' is only emitted when the host stopped the foreground command
  // (user stop, tool-call abort). Its presence is never affirmative success,
  // regardless of value or type, so fail closed to the raw result wrapper.
  if (fields.has('stopped')) return null;
  if (fields.has('sandbox') && !isInstalledSandbox(fields.get('sandbox'), sandboxKeys)) return null;
  return { stdout: stdout.get('text'), stderr: stderr.get('text'), interrupted: false };
}

const LEGACY_BASH_SUCCESS_KEYS = new Set([
  'stdout', 'stderr', 'exitCode', 'interrupted',
]);

function normalizeNativeShellSuccess(value, native) {
  const fields = readPlainJsonFields(value);
  if (!fields) return null;
  const installed = installedForegroundShellSuccess(fields, native);
  if (installed) return installed;
  // The synthetic flat fixture is an accepted legacy shape for native bash
  // only; installed pwsh has no such result form. This is a closed affirmative
  // success shape: reported errors, interruptions and unknown host fields can
  // never masquerade as a completed command or retire an approval token.
  if (native !== 'bash' || fields.has('kind')) return null;
  if (!hasOnlyFields(fields, LEGACY_BASH_SUCCESS_KEYS)) return null;
  if (typeof fields.get('stdout') !== 'string' || typeof fields.get('stderr') !== 'string') return null;
  const exitCode = fields.get('exitCode');
  if (typeof exitCode !== 'number' || !Number.isFinite(exitCode) || exitCode !== 0) return null;
  // interrupted is optional for the legacy fixture, but if present must be
  // exactly own false (not undefined, truthy, or a string).
  if (fields.has('interrupted') && fields.get('interrupted') !== false) return null;
  return { stdout: fields.get('stdout'), stderr: fields.get('stderr'), interrupted: false };
}

const INSTALLED_TERMINAL_FOREGROUND_KEYS = Object.freeze([
  'kind', 'viewport', 'waitReason', 'sessionStatus', 'truncated',
]);
const INSTALLED_TERMINAL_EXITED_STATUS_KEYS = Object.freeze([
  'kind', 'exitCode', 'signal',
]);

/**
 * Affirmative terminal input requires the original arguments to be a strict
 * plain-JSON record with own string text and submit either absent or own
 * literal true. Missing/null/array/custom-prototype/accessor raw arguments
 * never qualify; normalized {} cannot impersonate an omitted-submit call.
 */
function terminalInputSubmitted(input) {
  const fields = readPlainJsonFields(input);
  if (!fields || typeof fields.get('text') !== 'string') return false;
  if (!fields.has('submit')) return true;
  return fields.get('submit') === true;
}

/** Return the viewport string for an affirmative terminal success, else null. */
function installedTerminalSuccessViewport(value, input) {
  const fields = readPlainJsonFields(value);
  if (!fields || fields.size !== INSTALLED_TERMINAL_FOREGROUND_KEYS.length) return null;
  for (const key of INSTALLED_TERMINAL_FOREGROUND_KEYS) if (!fields.has(key)) return null;
  if (fields.get('kind') !== 'foreground') return null;
  const viewport = fields.get('viewport');
  if (typeof viewport !== 'string' || typeof fields.get('truncated') !== 'boolean') return null;
  if (fields.get('waitReason') !== 'session_exit') return null;
  const status = readPlainJsonFields(fields.get('sessionStatus'));
  if (!status || status.size !== INSTALLED_TERMINAL_EXITED_STATUS_KEYS.length
    || !INSTALLED_TERMINAL_EXITED_STATUS_KEYS.every((key) => status.has(key))) return null;
  if (status.get('kind') !== 'exited') return null;
  // Installed schema: exited requires integer|null exitCode and string|null signal.
  // Only numeric integer zero with null signal is an affirmative completion.
  if (!Number.isInteger(status.get('exitCode')) || status.get('exitCode') !== 0) return null;
  if (status.get('signal') !== null) return null;
  if (!terminalInputSubmitted(input)) return null;
  return viewport;
}

/**
 * Deterministic tagged encoding that can never equal an offered option label.
 * Used for free-form custom text, malformed/unoffered selections and questions
 * that cannot be treated as a single unambiguous click (multi-select or
 * duplicate labels). The supplied set is the GLOBAL union of every projected
 * question's offered labels: an answer produced by one question must never
 * become raw exact-label consent for another question in the same bundle.
 * The lowest collision suffix not offered anywhere in the bundle wins.
 */
function encodeCollisionSafeAnswer(base, offeredLabels) {
  let encoded = base;
  let collision = 2;
  while (offeredLabels.has(encoded)) {
    encoded = `${base} [collision ${collision}]`;
    collision += 1;
  }
  return encoded;
}

/** Preserve both clicked labels and any nonblank custom caveat without minting. */
function encodeCustomAnswer(selected, custom, offeredLabels) {
  const base = selected.length
    ? `[PACT selected] ${selected.join(', ')}; [PACT custom answer] ${custom}`
    : `[PACT custom answer] ${custom}`;
  return encodeCollisionSafeAnswer(base, offeredLabels);
}

// Installed rc.4 UI removes a trailing recommended marker on submit. Mirror
// its exact ASCII/fullwidth-parentheses, case-insensitive suffix grammar.
const RECOMMENDED_LABEL_SUFFIX = /\s*(?:\((?:recommended|推荐)\)|（(?:recommended|推荐)）)\s*$/i;

function parseRecommendedLabel(label) {
  return label.replace(RECOMMENDED_LABEL_SUFFIX, '');
}

/**
 * Read both installed snake_case and vendored camelCase selection modes from
 * the question's own data descriptors. Only literal false or absence is
 * single-select; true, nonboolean values and conflicting fields are multi.
 */
function selectionIsMultiFromFields(fields) {
  if (!fields) return true;
  let multi = false;
  for (const key of ['multi_select', 'multiSelect']) {
    if (!fields.has(key)) continue;
    const mode = fields.get(key);
    if (typeof mode !== 'boolean') return true;
    if (mode === true) multi = true;
  }
  return multi;
}

/**
 * Fresh hook-facing question bundle with the pinned guard's camelCase mode
 * key. Every consumed nested array (questions and each question.options) is
 * snapshotted descriptor-only; malformed structure fails to a no-question
 * record without invoking getters or reading any index more than once.
 */
function projectHookQuestions(rawQuestions) {
  const questions = snapshotPlainJsonArray(rawQuestions);
  if (!questions) return null;
  const projectedQuestions = [];
  for (const question of questions) {
    const fields = readPlainJsonFields(question);
    if (!fields) return null;
    const projected = {};
    for (const [key, fieldValue] of fields) {
      let value = fieldValue;
      if (key === 'options') {
        const options = snapshotPlainJsonArray(fieldValue);
        if (!options) return null;
        value = [];
        for (const option of options) {
          const optionRecord = snapshotPlainJsonRecord(option);
          if (!optionRecord) return null;
          value.push(optionRecord);
        }
      }
      Object.defineProperty(projected, key, {
        value, enumerable: true, writable: true, configurable: true,
      });
    }
    Object.defineProperty(projected, 'multiSelect', {
      value: selectionIsMultiFromFields(fields),
      enumerable: true, writable: true, configurable: true,
    });
    projectedQuestions.push(projected);
  }
  return projectedQuestions;
}

/**
 * Identity used to attribute an installed answer item to its question. Only a
 * strict plain-JSON record with own nonempty string id and question text can
 * be attributed; malformed or unkeyable identities fail the whole bundle.
 */
function questionIdentityOf(question) {
  const fields = readPlainJsonFields(question);
  if (!fields) return null;
  const id = fields.get('id');
  const text = fields.get('question');
  if (typeof id !== 'string' || id.length === 0) return null;
  if (typeof text !== 'string' || text.length === 0) return null;
  return { fields, id, text };
}

/** Read offered string labels descriptor-only from one plain question record. */
function offeredLabelsFromQuestion(fields) {
  const offered = [];
  if (!fields.has('options')) return offered;
  const options = snapshotPlainJsonArray(fields.get('options'));
  if (!options) return null;
  for (const option of options) {
    const optionFields = readPlainJsonFields(option);
    if (!optionFields) return null;
    const label = optionFields.get('label');
    if (typeof label === 'string') offered.push(label);
  }
  return offered;
}

function answersByQuestion(input, value) {
  const inputFields = readPlainJsonFields(input);
  const valueFields = readPlainJsonFields(value);
  if (!inputFields || !valueFields) return undefined;
  const questions = snapshotPlainJsonArray(inputFields.get('questions'));
  const answers = snapshotPlainJsonArray(valueFields.get('answers'));
  if (!questions || !questions.length || !answers || !answers.length) return undefined;
  // The pinned merge guard consumes a dictionary keyed only by question text,
  // while installed rc.4 admits repeated ids and texts and returns one answer
  // item per question. First prove that every question has a strict plain
  // identity and that NO id or exact question text repeats anywhere in the
  // bundle. Any duplicate or malformed/empty identity fails the WHOLE bundle
  // closed (undefined -> normalizeToolResult keeps its raw {value} wrapper),
  // so no partial answer dictionary can mint or consume for an unclicked,
  // skipped or misattributed question.
  const seenIds = new Set();
  const seenTexts = new Set();
  const globalOfferedLabels = new Set();
  const byId = new Map();
  for (const question of questions) {
    const identity = questionIdentityOf(question);
    if (!identity) return undefined;
    const { fields, id, text } = identity;
    if (seenIds.has(id) || seenTexts.has(text)) return undefined;
    seenIds.add(id);
    seenTexts.add(text);
    const offeredLabels = new Set();
    const offeredList = [];
    let hasDuplicateOfferedLabels = false;
    const offered = offeredLabelsFromQuestion(fields);
    if (offered === null) return undefined;
    for (const label of offered) {
      if (offeredLabels.has(label)) hasDuplicateOfferedLabels = true;
      offeredLabels.add(label);
      offeredList.push(label);
      globalOfferedLabels.add(label);
    }
    byId.set(id, {
      text,
      offeredLabels,
      offeredList,
      hasDuplicateOfferedLabels,
      provenSingleSelect: !selectionIsMultiFromFields(fields),
    });
  }
  const byText = {};
  const seenAnswerIds = new Set();
  for (const rawAnswer of answers) {
    const answerFields = readPlainJsonFields(rawAnswer);
    if (!answerFields) return undefined;
    const rawId = answerFields.get('id');
    if (typeof rawId !== 'string' || rawId.length === 0) return undefined;
    if (seenAnswerIds.has(rawId)) return undefined;
    seenAnswerIds.add(rawId);
    const entry = byId.get(rawId);
    if (!entry) return undefined;
    let selectedSnapshot = [];
    if (answerFields.has('selected')) {
      selectedSnapshot = snapshotPlainJsonArray(answerFields.get('selected'));
      if (!selectedSnapshot) return undefined;
    }
    const selected = selectedSnapshot.filter((label) => typeof label === 'string' && label);
    const singleRawSelection = selectedSnapshot.length === 1
      && typeof selectedSnapshot[0] === 'string' && selectedSnapshot[0].length > 0;
    const rawCustom = answerFields.get('custom');
    const customText = typeof rawCustom === 'string' && rawCustom.trim().length > 0
      ? rawCustom
      : null;
    // Only omitted/undefined, null or a blank string custom is absent. Any
    // other non-string custom is malformed, never a raw click beside a selection.
    const malformedCustom = rawCustom !== undefined && rawCustom !== null && typeof rawCustom !== 'string';
    if (!selected.length && customText === null) continue;
    let normalized;
    if (customText !== null) {
      // Nonblank custom is always tagged, alone or alongside clicked labels.
      normalized = encodeCustomAnswer(selected, customText, globalOfferedLabels);
    } else if (!malformedCustom && entry.provenSingleSelect && !entry.hasDuplicateOfferedLabels && singleRawSelection) {
      // A raw selected answer with no malformed custom is a click only when it
      // names exactly one offered label of a proven single-select question with
      // no duplicate offered labels. Mirror installed UI submission: an exact
      // offered label stays untouched; otherwise only an unambiguous
      // recommended-suffix restoration may map back to its original label.
      const submitted = selectedSnapshot[0];
      let clickedLabel = null;
      if (entry.offeredLabels.has(submitted)) {
        clickedLabel = submitted;
      } else {
        const restored = entry.offeredList.filter((label) => parseRecommendedLabel(label) === submitted);
        if (restored.length === 1) clickedLabel = restored[0];
      }
      normalized = clickedLabel !== null
        ? clickedLabel
        : encodeCollisionSafeAnswer(`[PACT selected] ${selected.join(', ')}`, globalOfferedLabels);
    } else {
      // Multi-select (including one clicked label), duplicate offered labels,
      // unoffered or malformed selections, and malformed non-string non-null
      // custom beside a valid selection are tagged without serializing custom
      // content. They never equal an offered label on ANY question in the
      // bundle, so pinned exact-label matching cannot mint from them.
      normalized = encodeCollisionSafeAnswer(`[PACT selected] ${selected.join(', ')}`, globalOfferedLabels);
    }
    // defineProperty keeps keys such as __proto__ as own enumerable answers
    // instead of invoking Object.prototype.__proto__ setter semantics.
    Object.defineProperty(byText, entry.text, {
      value: normalized, enumerable: true, configurable: true, writable: true,
    });
  }
  return Object.keys(byText).length ? byText : undefined;
}
