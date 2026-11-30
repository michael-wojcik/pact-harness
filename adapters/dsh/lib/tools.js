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
 * owner's background-work records), and handoff_ordering_gate.py:164. Only the
 * actions that imply a status transition are mapped. edit / set_dependencies /
 * reassign / release leave the status alone, and inventing one for them would
 * assert a transition that did not happen.
 */
const ACTION_STATUS = Object.freeze({
  claim: 'in_progress',
  complete: 'completed',
  reopen: 'pending',
  delete: 'deleted',
});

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
 * blocked_by is a COMPLETE blocker list on DSH, while Claude's addBlockedBy is
 * a delta. The bridge reports the DSH list as the added set because it is the
 * only blocker signal DSH carries; the consumers that read the key ask "which
 * blockers does this write supply?", which is the list, not the difference.
 */
function normalizeTaskArguments(args) {
  if (typeof args.taskId !== 'string' && typeof args.task_id === 'string') {
    args.taskId = args.task_id;
  }
  if (typeof args.status !== 'string' && typeof args.action === 'string') {
    const status = ACTION_STATUS[args.action];
    if (status) args.status = status;
  }
  if (!Array.isArray(args.addBlockedBy) && Array.isArray(args.blocked_by)) {
    args.addBlockedBy = args.blocked_by;
  }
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
  // submit === false stages the text without running it, so there is no command
  // to gate; synthesising one would gate a command that never ran.
  if (
    native === 'terminal_send' &&
    canonical === 'Bash' &&
    typeof args.text === 'string' &&
    args.submit !== false
  ) {
    args.command = args.text;
  }
  if (TASK_WRITE_TOOLS.has(canonical)) normalizeTaskArguments(args);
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
