/**
 * The canonical tool vocabulary.
 *
 * PACT's gates are written against Claude Code's tool names and argument
 * shapes, so the canonical vocabulary is Claude Code's. An unmapped name is
 * passed through unchanged rather than dropped: the gates treat an unknown
 * name as unclassified, and `pact doctor` is where that gets reported. A name
 * silently dropped here would be a gate silently not running.
 */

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

const PATCH_HEADER = /^\*\*\* (Add File|Update File|Delete File):(.*)$/;
const PATCH_MOVE = /^\*\*\* (Move to|Rename|Copy)(?::|\s|$)/i;
const PATCH_EOF_ANCHOR = /^\*\*\* End of File\s*$/;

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
  if (args === null || typeof args !== 'object' || Array.isArray(args)) {
    return limitedPatch('unsupported_native_payload', 0);
  }
  const ownKeys = Reflect.ownKeys(args);
  if (ownKeys.some((key) => typeof key !== 'string' || !INSTALLED_APPLY_PATCH_KEYS.has(key))) {
    return limitedPatch('conflicting_native_fields', 0);
  }
  if (!ownKeys.includes('input') || typeof args.input !== 'string') {
    return limitedPatch('unsupported_native_payload', 0);
  }
  for (const escalationKey of ['sandbox_permissions', 'justification']) {
    if (ownKeys.includes(escalationKey) && args[escalationKey] !== undefined
      && typeof args[escalationKey] !== 'string') {
      return limitedPatch('unsupported_native_payload', 0);
    }
  }
  const text = args.input;
  if (text.includes('\u0000')) return limitedPatch('malformed_patch', 0);
  const lines = text.split(/\r?\n/);
  // Ignore only a final empty line produced by a trailing newline; any other
  // content outside the Begin/End markers makes the payload ambiguous.
  while (lines.length && lines[lines.length - 1] === '') lines.pop();
  if (!lines.length || lines[0] !== '*** Begin Patch'
    || lines[lines.length - 1] !== '*** End Patch') {
    return limitedPatch('malformed_patch', 0);
  }
  const body = lines.slice(1, -1);
  const targets = [];
  let hasMoveOrRename = false;
  let hasDelete = false;
  let hasAmbiguousHeader = false;
  let contentOutsideTarget = false;
  let current = null;
  for (const line of body) {
    const header = PATCH_HEADER.exec(line);
    if (header) {
      const kind = header[1];
      const target = header[2].trim();
      if (kind === 'Delete File') {
        hasDelete = true;
        targets.push({ kind, target });
        current = null;
        continue;
      }
      targets.push({ kind, target });
      current = targets[targets.length - 1];
      continue;
    }
    if (PATCH_MOVE.test(line)) {
      hasMoveOrRename = true;
      current = null;
      continue;
    }
    // `*** End of File` is documented Update File grammar and still belongs
    // to the current target. Any other unknown/indented *** metadata cannot
    // be assigned safely.
    if (PATCH_EOF_ANCHOR.test(line)) {
      if (!current) hasAmbiguousHeader = true;
      continue;
    }
    if (/^\s*\*\*\*/.test(line)) {
      // Unknown/indented patch metadata cannot be assigned safely.
      hasAmbiguousHeader = true;
      current = null;
      continue;
    }
    if (!current) {
      if (line !== '') contentOutsideTarget = true;
      continue;
    }
    // Ordinary hunk/content lines belong to this target. A malformed bare
    // line is still content in the target section; the header count decides
    // trackability, and the pinned hooks remain the final syntax check.
  }
  const targetCount = targets.length;
  if (hasDelete) return limitedPatch('delete_not_supported', targetCount);
  if (hasMoveOrRename) return limitedPatch('move_rename_or_copy_not_supported', targetCount);
  if (hasAmbiguousHeader) return limitedPatch('ambiguous_headers', targetCount);
  if (contentOutsideTarget) return limitedPatch('content_outside_target', targetCount);
  if (targetCount === 0) return limitedPatch('no_target', 0);
  if (targetCount > 1) return limitedPatch('multiple_targets', targetCount);
  const only = targets[0];
  if (!only.target || only.target.includes('\u0000') || /[\r\n]/.test(only.target)) {
    return limitedPatch('invalid_target_path', targetCount);
  }
  return { kind: 'single', file_path: only.target, targetCount: 1 };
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
export function normalizeArguments(canonical, rawArgs, native) {
  const args = rawArgs && typeof rawArgs === 'object' ? { ...rawArgs } : {};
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
export function normalizeToolResult(canonical, input, value, native) {
  if (canonical === 'AskUserQuestion') {
    const answers = answersByQuestion(input, value);
    if (answers) return { answers };
  }
  // A terminal_send result describes a wait outcome, not a Bash response. Only a
  // foreground result that returned a viewport is a run whose success shape the
  // Bash post hooks can read: merge_guard_post.py retires a consumed merge token
  // on a response carrying stdout and interrupted: false. Background and
  // promoted results mean the command was dispatched, not finished -- keeping
  // the {value} wrapper makes that hook see no success shape and keep its token
  // (fail-closed on uncertainty) rather than treat the dispatch as the run.
  if (
    canonical === 'Bash' &&
    native === 'terminal_send' &&
    value?.kind === 'foreground' &&
    typeof value.viewport === 'string'
  ) {
    return { stdout: value.viewport, stderr: '', interrupted: false };
  }
  // Native Bash completed-success shape (F-01/A05 + F-RC-01). Two strict
  // forms are accepted for the native bash tool only:
  //   1. the installed host's nested foreground DTO
  //      {kind:'foreground', cwd, exitCode:0, signal:null, timedOut:false,
  //       aborted:false, timeoutMs, stdout:{text,truncated[,spillPath]},
  //       stderr:{text,truncated[,spillPath]}[,stopped][,sandbox]}
  //   2. the original synthetic flat {stdout:string, stderr:string,
  //      exitCode:0} fixture.
  // Both require a genuinely completed, non-interrupted, non-timed-out,
  // successful result. Background/promoted/pending/malformed/unknown fields
  // keep the { value } wrapper so no uncertain shape is mistaken for
  // completion and a merge token is never retired by a dispatched-not-finished
  // or failed command.
  if (canonical === 'Bash' && native === 'bash' && value !== null
    && typeof value === 'object' && !Array.isArray(value)) {
    if (isInstalledForegroundBashSuccess(value)) {
      return { stdout: value.stdout.text, stderr: value.stderr.text, interrupted: false };
    }
    if (!Object.prototype.hasOwnProperty.call(value, 'kind')
      && typeof value.stdout === 'string' && typeof value.stderr === 'string'
      && value.exitCode === 0 && !hasRecognizedInterrupt(value)) {
      return { stdout: value.stdout, stderr: value.stderr, interrupted: false };
    }
  }
  return { value };
}

const INSTALLED_BASH_KEYS = new Set([
  'kind', 'cwd', 'exitCode', 'signal', 'timedOut', 'aborted', 'timeoutMs',
  'stdout', 'stderr', 'stopped', 'sandbox',
]);
const INSTALLED_STREAM_KEYS = new Set(['text', 'truncated', 'spillPath']);
const INSTALLED_SANDBOX_KEYS = new Set([
  'mode', 'denied', 'enforcement', 'runnerFailed', 'remote',
]);

function isPlainRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function hasOnlyKeys(value, allowed) {
  return Object.keys(value).every((key) => allowed.has(key));
}

function isInstalledOutputStream(value) {
  return isPlainRecord(value)
    && hasOnlyKeys(value, INSTALLED_STREAM_KEYS)
    && typeof value.text === 'string'
    && typeof value.truncated === 'boolean'
    && (!Object.prototype.hasOwnProperty.call(value, 'spillPath')
      || typeof value.spillPath === 'string');
}

function isInstalledSandbox(value) {
  if (!isPlainRecord(value) || !hasOnlyKeys(value, INSTALLED_SANDBOX_KEYS)) return false;
  if (typeof value.mode !== 'string' || typeof value.denied !== 'boolean') return false;
  for (const key of ['enforcement']) {
    if (Object.prototype.hasOwnProperty.call(value, key) && typeof value[key] !== 'string') return false;
  }
  for (const key of ['runnerFailed', 'remote']) {
    if (Object.prototype.hasOwnProperty.call(value, key) && typeof value[key] !== 'boolean') return false;
  }
  return true;
}

function isInstalledForegroundBashSuccess(value) {
  if (!isPlainRecord(value) || !hasOnlyKeys(value, INSTALLED_BASH_KEYS)) return false;
  if (value.kind !== 'foreground') return false;
  if (typeof value.cwd !== 'string') return false;
  if (typeof value.exitCode !== 'number' || value.exitCode !== 0 || !Number.isFinite(value.exitCode)) return false;
  if (value.signal !== null) return false;
  if (value.timedOut !== false || value.aborted !== false) return false;
  if (typeof value.timeoutMs !== 'number' || !Number.isFinite(value.timeoutMs) || value.timeoutMs < 0) return false;
  if (!isInstalledOutputStream(value.stdout) || !isInstalledOutputStream(value.stderr)) return false;
  if (Object.prototype.hasOwnProperty.call(value, 'stopped') && typeof value.stopped !== 'string') return false;
  if (Object.prototype.hasOwnProperty.call(value, 'sandbox') && !isInstalledSandbox(value.sandbox)) return false;
  return true;
}

function hasRecognizedInterrupt(value) {
  for (const key of ['interrupted', 'isInterrupt', 'is_interrupt', 'aborted', 'timedOut']) {
    if (Object.prototype.hasOwnProperty.call(value, key)
      && value[key] !== undefined && value[key] !== false) {
      return true;
    }
  }
  if (Object.prototype.hasOwnProperty.call(value, 'signal')
    && value.signal !== undefined && value.signal !== null && value.signal !== '') {
    return true;
  }
  return false;
}

function answersByQuestion(input, value) {
  const questions = Array.isArray(input?.questions) ? input.questions : [];
  const answers = Array.isArray(value?.answers) ? value.answers : [];
  if (!questions.length || !answers.length) return undefined;
  const textById = new Map();
  for (const question of questions) {
    if (question && typeof question.id === 'string' && typeof question.question === 'string') {
      textById.set(question.id, question.question);
    }
  }
  const byText = {};
  for (const answer of answers) {
    if (!answer || typeof answer !== 'object') continue;
    const text = textById.get(typeof answer.id === 'string' ? answer.id : '');
    if (!text) continue;
    const selected = Array.isArray(answer.selected)
      ? answer.selected.filter((label) => typeof label === 'string' && label)
      : [];
    if (!selected.length) continue;
    byText[text] = selected.join(', ');
  }
  return Object.keys(byText).length ? byText : undefined;
}
