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
  const out = { ...args };
  if (typeof args.task_id === 'string') {
    out.taskId = args.task_id;
  } else {
    delete out.taskId;
  }
  delete out.status;
  if (typeof args.action === 'string') {
    const status = ACTION_STATUS[args.action];
    if (status) out.status = status;
  }
  const appliesBlockers =
    BLOCKER_LIST_NATIVE.has(native) || BLOCKER_LIST_ACTIONS.has(args.action);
  if (appliesBlockers && Array.isArray(args.blocked_by)) {
    out.addBlockedBy = args.blocked_by;
  } else {
    delete out.addBlockedBy;
  }
  // G-40 (ruling A): DSH's store applies the owner only on create and reassign;
  // on the other writes it discards it. An owner carried alongside addBlockedBy
  // is the composite shared/dispatch_helpers.py:319-327 reads as terminal
  // dispatch wiring -- which handoff_ordering_gate denies and task_lifecycle_gate
  // E1 watches -- for a write that never wired a dependency. Keep the owner only
  // where the store applies it so the frame describes the call DSH performs.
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
  if (FILE_TOOLS.has(canonical) && typeof args.file_path !== 'string') {
    if (typeof args.path === 'string') args.file_path = args.path;
  }
  // terminal_send's text is the command the PTY will execute, including when
  // submit === false: the staged text is a pending execution and the next
  // submit runs it, so it must be gate-visible now. Without this synthesis a
  // staged `git push --force` reaches the shell with no merge_guard_pre verdict.
  if (native === 'terminal_send' && canonical === 'Bash' && typeof args.text === 'string') {
    args.command = args.text;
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
  return { value };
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
