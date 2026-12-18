/**
 * Rendering directives into DSH decisions.
 *
 * The bridge never invents a verdict; it renders what the harness decided and
 * applies the configured enforcement policy. In shadow mode a deny from a gate
 * that is not on the enforce list becomes an allow plus a logged notice, so the
 * verdict is observable without interrupting work.
 */

/** The three modes a gate can be in (P2, G-20). */
export const GATE_MODES = Object.freeze(['off', 'shadow', 'enforce']);

/**
 * Policy rule ids. Each is a matrix policy row, so each is governed
 * independently by the per-gate mode table.
 */
export const POLICY_RULES = Object.freeze({
  RUN_CODE: 'run_code_capability',
  NATIVE_DISPATCH: 'native_dispatch',
});

/**
 * Native tools that are a dispatch channel rather than a plain tool.
 *
 * This is the runtime dispatch set (A8): the catalog is conformance evidence,
 * not runtime config, and tool_catalog.test.js binds this constant to the
 * catalog's `channel: dispatch` rows so the two cannot drift. `pact_agent` is
 * deliberately absent: it is the bridge's own PACT-shaped channel (catalog
 * channel `bridge`) and the native-dispatch rule allows it.
 */
export const DISPATCH_CHANNELS = Object.freeze([
  'subagent',
  'subagent_fork',
  'spawn_teammate',
]);

/**
 * Raw tool-channel names governed by the native_dispatch policy (A08).
 *
 * They are deliberately NOT Agent dispatch channels: ralph/workflow stay raw
 * canonical tool events, and the policy keys on the raw tool name/channel.
 */
export const RAW_DISPATCH_TOOLS = Object.freeze(['workflow', 'ralph']);

/**
 * Native tools whose approval ask the host owns (G-16).
 *
 * This is the runtime source of truth, not config: the bridge never reads
 * tool-catalog.json. tool_catalog.test.js binds this constant to the catalog's
 * `nativeAsk: true` rows in both directions, exactly as DISPATCH_CHANNELS is
 * bound to the `channel: dispatch` rows, so a one-sided edit is red.
 */
export const NATIVE_ASK_TOOLS = Object.freeze(['exit_plan_mode']);

/** True when the host owns the ask for this tool (G-16). */
export function isNativeAskTool(native) {
  return typeof native === 'string' && NATIVE_ASK_TOOLS.includes(native);
}

/**
 * Defer a PACT ask on a native-ask tool (G-16).
 *
 * Returns the "continue to the next listener" outcome (decision: null) plus a
 * marker for the caller to log. Only an `ask` is deferred: a deny is not an
 * ask and must never be turned into one, and a shadowed deny (decision null
 * with a `shadowed` note) is already a "no pre-execute decision". Returning
 * null means "no defer" -- the caller keeps the decision it already has.
 *
 * Pure (no settings, no host), so the W-APR-3 precedence table is a plain unit
 * test; index.js calls it AFTER decidePre, so an enforced deny has already
 * returned and cannot be seen here.
 */
export function deferNativeAsk(decision, native) {
  if (decision?.kind !== 'ask') return null;
  if (!isNativeAskTool(native)) return null;
  return { decision: null, shadowed: null, deferred: { tool: native, reason: 'native-ask' } };
}

/**
 * The matrix's hook gate ids (docs/conformance/gate-matrix.json §4).
 *
 * The bridge uses this list only for the harness-failure fail direction
 * (anyGateEnforced); it never reads the matrix at runtime, and the policy ids
 * are taken from POLICY_RULES rather than duplicated here.
 */
export const MATRIX_GATE_IDS = Object.freeze([
  'merge_guard_pre',
  'git_commit_check',
  'bootstrap_gate',
  'wait_filler_gate',
  'dispatch_gate',
  'worktree_guard',
  'pin_staleness_gate',
  'pin_caps_gate',
  'task_claim_gate',
  'handoff_ordering_gate',
  'stop_background_gate',
  'validate_handoff',
  'acceptance_stall_launcher',
]);

/**
 * The mode that governs one gate (P2, G-20).
 *
 * Resolution order (design A6): an explicit per-gate entry wins; otherwise the
 * global mode decides, with `enforceGates` membership promoting a single gate
 * only while the global mode is shadow. `off` is a per-gate drop: the hook
 * still runs, its directive is simply never rendered, and nothing is logged.
 */
export function modeOf(rule, settings = {}) {
  // The harness-failure pseudo-gate (P5): a refusal from `ask()` when the worker
  // is unreachable carries the `pact-harness` rule. It is not a matrix row, so
  // it resolves specially -- if ANY gate is effectively enforcing, the failure
  // must deny rather than be shadowed by the global mode.
  if (rule === 'pact-harness' && anyGateEnforced(settings)) return 'enforce';
  const gates = settings?.gates;
  if (
    rule !== undefined &&
    rule !== null &&
    gates &&
    typeof gates === 'object' &&
    Object.prototype.hasOwnProperty.call(gates, rule)
  ) {
    return gates[rule];
  }
  const mode = settings?.mode ?? 'shadow';
  if (mode === 'off') return 'off';
  if (mode === 'enforce') return 'enforce';
  const enforced = Array.isArray(settings?.enforceGates) ? settings.enforceGates : [];
  return enforced.includes(rule) ? 'enforce' : 'shadow';
}

/** Whether a refusal should actually refuse. */
export function shouldEnforce(rule, settings) {
  return modeOf(rule, settings) === 'enforce';
}

/**
 * The gate attribution of one directive (A11).
 *
 * `deny` carries `rule`; the additive kinds (`inject`, `notify`, `block`)
 * carry `gate`. Keying every sink on `gate ?? rule` is what makes `off` and
 * per-gate `enforce` reachable for the non-deny kinds.
 */
export function directiveGate(directive) {
  if (!directive || typeof directive !== 'object') return undefined;
  return directive.gate ?? directive.rule;
}

/**
 * Whether ANY gate is effectively enforcing (promotion-policy P5).
 *
 * Used when the harness itself is unreachable: if any gate would refuse, that
 * failure must deny rather than allow, even when the global mode is shadow and
 * only a single per-gate entry enforces. Iterates the matrix gate ids plus the
 * policy ids; an unknown explicit id is the doctor's to report.
 */
export function anyGateEnforced(settings) {
  return [...MATRIX_GATE_IDS, ...Object.values(POLICY_RULES)].some(
    (gate) => modeOf(gate, settings) === 'enforce',
  );
}

/**
 * Drop directives whose gate is off.
 *
 * Every render sink goes through this: an `off` gate's directives must not be
 * rendered anywhere, while every other mode keeps its directive visible to the
 * sink that applies the per-gate enforcement rule.
 */
export function visibleDirectives(directives, settings) {
  return (Array.isArray(directives) ? directives : []).filter(
    (directive) => modeOf(directiveGate(directive), settings) !== 'off',
  );
}

/** The first refusal in a directive list, if any. */
export function refusalOf(directives) {
  return directives.find((directive) => directive.kind === 'deny');
}

/** The first approval request in a directive list, if any. */
export function askOf(directives) {
  return directives.find((directive) => directive.kind === 'ask');
}

/** The first turn refusal in a directive list, if any. */
export function blockOf(directives) {
  return directives.find((directive) => directive.kind === 'block');
}

/** The first cancel in a directive list, if any. */
export function cancelOf(directives) {
  return directives.find((directive) => directive.kind === 'cancel');
}

/** Every context injection in a directive list. */
export function injectionsOf(directives) {
  return directives.filter((directive) => directive.kind === 'inject');
}

/** Every user-facing notice in a directive list. */
export function noticesOf(directives) {
  return directives.filter((directive) => directive.kind === 'notify');
}

// ─── Envelope validation and additive renderings (A11, A14) ─────────────────

/** Envelope versions this bridge can consume; v2 adds capability-gated kinds. */
export const SUPPORTED_ENVELOPE_VERSIONS = Object.freeze([1, 2]);

/** Every directive kind known to the wire contract. */
export const DIRECTIVE_KINDS = Object.freeze([
  'deny',
  'ask',
  'cancel',
  'allow',
  'inject',
  'notify',
  'block',
  'compact_instructions',
  'silent',
  'hook_error',
  'turn_stop',
]);

/** Policy bound for turn_stop.stop_reason (mirrors the Python contract). */
export const TURN_STOP_REASON_MAX_CHARS = 2000;

/** Policy bound for the optional origin gate named by turn_stop (R17b B-1). */
export const TURN_STOP_GATE_MAX_CHARS = 200;

/**
 * The explicit, cross-language blank-gate set (R17c F-R17-SEC-02).
 *
 * This is the measured union of ECMAScript trim whitespace and Python
 * str.isspace/strip code points. It is deliberately literal and numeric so
 * neither runtime's host whitespace table can drift this wire contract.
 * U+200B is not a member; U+FEFF and the Python-only C0/NEL separators are.
 */
export const TURN_STOP_GATE_WHITESPACE_CODE_POINTS = Object.freeze([
  0x0009, 0x000A, 0x000B, 0x000C, 0x000D,
  0x001C, 0x001D, 0x001E, 0x001F, 0x0020,
  0x0085, 0x00A0, 0x1680,
  0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005,
  0x2006, 0x2007, 0x2008, 0x2009, 0x200A,
  0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF,
]);
const TURN_STOP_GATE_WHITESPACE = new Set(TURN_STOP_GATE_WHITESPACE_CODE_POINTS);

/** True iff every Unicode code point of a gate is in the shared blank set. */
export function isBlankTurnStopGate(gate) {
  return Array.from(gate).every((character) => TURN_STOP_GATE_WHITESPACE.has(character.codePointAt(0)));
}

/** Policy bound for one additive advisory rendering. */
export const ADVISORY_TEXT_MAX_CHARS = 4000;

/** Capability carried by envelope v2. */
const TURN_STOP_CAPABILITY = 'turn_stop';
const ENVELOPE_VERSIONS = Object.freeze({
  1: Object.freeze({ directives: Object.freeze([]) }),
  2: Object.freeze({ directives: Object.freeze([TURN_STOP_CAPABILITY]) }),
});
const ENVELOPE_KEYS = new Set(['v', 'directives', 'meta']);

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Number of Unicode code points (mirrors Python str length for bounds). */
export function codePointLength(value) {
  return Array.from(String(value ?? '')).length;
}

/** Strip control characters and bound text by Unicode code points. */
export function boundAdvisoryText(value, max = ADVISORY_TEXT_MAX_CHARS) {
  const text = String(value ?? '')
    .replace(/\r\n?/g, '\n')
    .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/g, '');
  const limit = Number.isInteger(max) && max > 0 ? max : ADVISORY_TEXT_MAX_CHARS;
  const chars = Array.from(text);
  if (chars.length <= limit) return text;
  const marker = '… [truncated]';
  const markerChars = Array.from(marker);
  if (limit <= markerChars.length) return chars.slice(0, limit).join('');
  return chars.slice(0, limit - markerChars.length).join('') + marker;
}

const DIRECTIVE_KEYS = new Set([
  'kind', 'reason', 'rule', 'info', 'text', 'target', 'source', 'level',
  'hook', 'stage', 'message', 'fatal', 'gate', 'continue', 'stop_reason',
]);
const DIRECTIVE_OPTIONAL_STRINGS = Object.freeze([
  'reason', 'rule', 'text', 'target', 'source', 'level', 'hook', 'stage',
  'message', 'gate', 'stop_reason',
]);
const DIRECTIVE_KIND_FIELDS = Object.freeze({
  deny: new Set(['reason', 'rule', 'info']),
  ask: new Set(['reason']),
  cancel: new Set(),
  allow: new Set(),
  inject: new Set(['text', 'target', 'source', 'gate']),
  notify: new Set(['text', 'level', 'gate']),
  block: new Set(['reason', 'gate']),
  compact_instructions: new Set(['text']),
  silent: new Set(),
  hook_error: new Set(['hook', 'stage', 'message', 'fatal']),
  turn_stop: new Set(['continue', 'stop_reason', 'gate']),
});
const DIRECTIVE_KIND_REQUIRED = Object.freeze({
  deny: new Set(['reason']),
  ask: new Set(),
  cancel: new Set(),
  allow: new Set(),
  inject: new Set(['text', 'target', 'source']),
  notify: new Set(['text', 'level']),
  block: new Set(['reason']),
  compact_instructions: new Set(['text']),
  silent: new Set(),
  hook_error: new Set(['hook', 'stage', 'message']),
  turn_stop: new Set(['continue', 'stop_reason']),
});
const INJECT_TARGETS = Object.freeze(['step', 'turn', 'user']);
const NOTIFY_LEVELS = Object.freeze(['info', 'warning']);
const HOOK_ERROR_STAGES = Object.freeze(['launch', 'exit', 'decode']);
const ENVELOPE_META_KEYS = new Set([
  'hook', 'event', 'adapter', 'tier', 'exit', 'elapsed_ms',
  'raw_stdout_bytes', 'gate_skips',
]);
const ENVELOPE_TIERS = Object.freeze(['T0', 'T1', 'T2', 'T3']);

function hasOwn(value, key) {
  return Object.prototype.hasOwnProperty.call(value, key);
}

function pyTruthy(value) {
  if (value === null || value === undefined || value === false || value === 0 || value === '') return false;
  if (Array.isArray(value)) return value.length > 0;
  if (isPlainObject(value)) return Object.keys(value).length > 0;
  return true;
}

function validateEnvelopeMeta(meta) {
  if (!isPlainObject(meta)) return { ok: false, reason: 'meta must be an object' };
  for (const key of Object.keys(meta)) {
    if (!ENVELOPE_META_KEYS.has(key)) return { ok: false, reason: `unknown meta field: ${key}` };
  }
  for (const key of ['hook', 'event', 'adapter']) {
    if (typeof meta[key] !== 'string' || meta[key].length === 0) {
      return { ok: false, reason: `meta.${key} must be a non-empty string` };
    }
  }
  const tier = hasOwn(meta, 'tier') ? meta.tier : 'T0';
  if (typeof tier !== 'string' || !ENVELOPE_TIERS.includes(tier)) {
    return { ok: false, reason: `meta.tier is invalid: ${String(tier)}` };
  }
  if (meta.exit !== undefined && meta.exit !== null && !Number.isInteger(meta.exit)) {
    return { ok: false, reason: 'meta.exit must be an integer' };
  }
  for (const key of ['elapsed_ms', 'raw_stdout_bytes']) {
    const value = meta[key];
    if (value !== undefined && value !== null && (!Number.isInteger(value) || value < 0)) {
      return { ok: false, reason: `meta.${key} must be a non-negative integer` };
    }
  }
  const skips = hasOwn(meta, 'gate_skips') ? meta.gate_skips : [];
  if (!Array.isArray(skips)) return { ok: false, reason: 'meta.gate_skips must be an array' };
  for (let index = 0; index < skips.length; index += 1) {
    const skip = skips[index];
    const label = `meta.gate_skips[${index}]`;
    if (!isPlainObject(skip)) return { ok: false, reason: `${label} must be an object` };
    for (const key of Object.keys(skip)) {
      if (key !== 'gate' && key !== 'reason') return { ok: false, reason: `${label}: unknown field ${key}` };
    }
    if (typeof skip.gate !== 'string' || skip.gate.length === 0) {
      return { ok: false, reason: `${label}.gate must be a non-empty string` };
    }
    if (typeof skip.reason !== 'string' || skip.reason.length === 0) {
      return { ok: false, reason: `${label}.reason must be a non-empty string` };
    }
  }
  return { ok: true };
}

function validateDirective(directive, label) {
  if (!isPlainObject(directive)) return `${label} must be an object`;
  for (const key of Object.keys(directive)) {
    if (!DIRECTIVE_KEYS.has(key)) return `${label}: unknown field ${key}`;
  }
  const kind = directive.kind;
  if (typeof kind !== 'string' || !DIRECTIVE_KINDS.includes(kind)) {
    return `${label}.kind is unknown: ${String(kind)}`;
  }
  const supplied = new Set();
  for (const key of DIRECTIVE_OPTIONAL_STRINGS) {
    const value = directive[key];
    if (value === undefined || value === null) continue;
    if (typeof value !== 'string' || value.length === 0) {
      return `${label}.${key} must be a non-empty string`;
    }
    supplied.add(key);
  }
  if (directive.info !== undefined && directive.info !== null) {
    if (!isPlainObject(directive.info)) return `${label}.info must be an object`;
    supplied.add('info');
  }
  const rawFatal = hasOwn(directive, 'fatal') ? directive.fatal : false;
  if (kind === 'hook_error') {
    if (typeof rawFatal !== 'boolean') return `${label}.fatal must be a boolean`;
  }
  if (rawFatal === true) supplied.add('fatal');
  else if (pyTruthy(rawFatal)) supplied.add('fatal');
  if (directive.continue !== undefined && directive.continue !== null) supplied.add('continue');
  const allowed = DIRECTIVE_KIND_FIELDS[kind];
  for (const field of supplied) {
    if (!allowed.has(field)) return `${label}: field ${field} does not belong to kind ${kind}`;
  }
  const required = DIRECTIVE_KIND_REQUIRED[kind];
  for (const field of required) {
    if (!supplied.has(field)) return `${label}: kind ${kind} requires ${field}`;
  }
  if (kind === 'inject') {
    if (!INJECT_TARGETS.includes(directive.target)) return `${label}.target is invalid`;
  }
  if (kind === 'notify') {
    if (!NOTIFY_LEVELS.includes(directive.level)) return `${label}.level is invalid`;
  }
  if (kind === 'hook_error') {
    if (!HOOK_ERROR_STAGES.includes(directive.stage)) return `${label}.stage is invalid`;
  }
  if (kind === 'turn_stop') {
    if (typeof directive.continue !== 'boolean') return `${label}.continue must be a boolean`;
    if (directive.continue !== false) return `${label}.continue must be exactly false`;
    if (codePointLength(directive.stop_reason) > TURN_STOP_REASON_MAX_CHARS) {
      return `${label}.stop_reason must be a non-empty string of at most ${TURN_STOP_REASON_MAX_CHARS} characters`;
    }
    // Attribution is additive on v2 turn_stop only (R17b B-1). It is optional
    // for legacy wire compatibility, but when present it is strict and
    // bounded; runtime policy never infers it from another directive.
    if (directive.gate !== undefined && directive.gate !== null) {
      if (isBlankTurnStopGate(directive.gate)) {
        return `${label}.gate must not be blank`;
      }
      if (codePointLength(directive.gate) > TURN_STOP_GATE_MAX_CHARS) {
        return `${label}.gate must be a non-empty string of at most ${TURN_STOP_GATE_MAX_CHARS} characters`;
      }
    }
  }
  return null;
}

/**
 * Validate one decoded envelope before any directive is trusted (Cold#3/#4).
 *
 * Strict full v1/v2 schema matching python/src/pact_harness/contract/directives.py:
 * required envelope version/meta, per-kind allowed/required fields and enum
 * values, bounded turn_stop (Unicode code points, at most one, v2 only).
 * Returns {ok:true, v, directives} or {ok:false, reason}; never mutates input.
 */
export function validateEnvelope(envelope) {
  if (!isPlainObject(envelope)) return { ok: false, reason: 'envelope must be an object' };
  for (const key of Object.keys(envelope)) {
    if (!ENVELOPE_KEYS.has(key)) return { ok: false, reason: `unknown envelope field: ${key}` };
  }
  if (!hasOwn(envelope, 'v')) return { ok: false, reason: 'envelope.v is required' };
  if (!hasOwn(envelope, 'meta')) return { ok: false, reason: 'envelope.meta is required' };
  const v = envelope.v;
  if (typeof v !== 'number' || !Number.isInteger(v) || !SUPPORTED_ENVELOPE_VERSIONS.includes(v)) {
    return { ok: false, reason: `unsupported envelope version: ${String(v)}` };
  }
  const metaCheck = validateEnvelopeMeta(envelope.meta);
  if (!metaCheck.ok) return { ok: false, reason: metaCheck.reason };
  const directives = hasOwn(envelope, 'directives') ? envelope.directives : [];
  if (!Array.isArray(directives)) return { ok: false, reason: 'directives must be an array' };
  const available = ENVELOPE_VERSIONS[v].directives;
  let turnStops = 0;
  for (let index = 0; index < directives.length; index += 1) {
    const directive = directives[index];
    const label = `directives[${index}]`;
    const problem = validateDirective(directive, label);
    if (problem) return { ok: false, reason: problem };
    if (directive.kind === 'turn_stop') {
      if (!available.includes(TURN_STOP_CAPABILITY)) {
        return { ok: false, reason: `${label}: turn_stop requires envelope v2` };
      }
      turnStops += 1;
      if (turnStops > 1) return { ok: false, reason: 'multiple turn_stop directives' };
    }
  }
  return { ok: true, v, directives };
}

/**
 * Typed turn-stop intent for a validated v2 envelope, else null.
 * Exposes only {continue:false, stopReason, gate}; gate is the validated
 * attribution carried by this directive, or null when a legacy stop did not
 * name an origin. Callers never trust raw input and never infer attribution
 * from a refusal, joined meta.hook, or the stop reason text.
 */
export function turnStopOf(envelope) {
  const checked = validateEnvelope(envelope);
  if (!checked.ok || checked.v !== 2) return null;
  const directive = checked.directives.find((item) => item.kind === 'turn_stop');
  if (!directive) return null;
  return {
    continue: false,
    stopReason: directive.stop_reason,
    gate: typeof directive.gate === 'string' ? directive.gate : null,
  };
}

/**
 * Stable, sanitized hook/gate attribution for turn-stop diagnostics.
 * Only the validated turn_stop directive's own gate attests origin. A legacy
 * unattributed stop yields gate:null even when a refusal or fallback is given.
 */
export function turnStopAttribution(envelope, fallback = {}) {
  const meta = isPlainObject(envelope?.meta) ? envelope.meta : {};
  const hook = boundAdvisoryText(meta.hook ?? fallback.hook ?? 'unknown', 200);
  const stop = turnStopOf(envelope);
  const gate = stop?.gate === null || stop?.gate === undefined
    ? null
    : boundAdvisoryText(stop.gate, TURN_STOP_GATE_MAX_CHARS);
  return { hook, gate };
}

/**
 * Explicit non-host-terminating guidance appended to a deny reason when the
 * hook also requested a turn stop (A14). The host has no end-turn primitive,
 * so the operator/model is told to stop instead of retrying or using tools.
 */
export function turnStopGuidance(stopReason, { gate } = {}) {
  const reason = boundAdvisoryText(stopReason ?? '', TURN_STOP_REASON_MAX_CHARS);
  const gateText = gate ? ` (gate: ${boundAdvisoryText(gate, 200)})` : '';
  return (
    `PACT_TURN_STOP_GUIDANCE${gateText}: the hook requested a turn stop, and the host cannot end the turn automatically. ` +
    `Stop now instead of retrying or calling more tools. Stop reason: ${reason}`
  );
}

/** Append turn-stop guidance to a hook deny reason without mutating inputs. */
export function withTurnStopGuidance(reason, stopReason, attribution = {}) {
  return `${String(reason ?? '')}\n\n${turnStopGuidance(stopReason, attribution)}`;
}

/**
 * Visible additive directives for pre-execute rendering (A11/A12).
 *
 * Returns visible inject and notify directives in emitted order with bounded,
 * sanitized text: `{kind:'inject'|'notify', text, gate, warning}`. Notify is
 * always rendered as warning text; refusals/asks/cancels are never additive.
 * Mode/off filtering is exactly visibleDirectives (shadow stays visible).
 */
export function additivePre(directives, settings) {
  const out = [];
  for (const directive of visibleDirectives(directives, settings)) {
    if (directive?.kind !== 'inject' && directive?.kind !== 'notify') continue;
    const gate = directiveGate(directive);
    out.push({
      kind: directive.kind,
      text: boundAdvisoryText(directive.text ?? ''),
      gate: gate ?? null,
      warning: directive.kind === 'notify',
    });
  }
  return out;
}

/**
 * Decide a pre-dispatch outcome.
 *
 * Returns either a DSH PreToolDecision or null, where null means "call next()".
 * Shadowed refusals are reported through `shadowed` so the caller can log them.
 */
export function decidePre(directives, settings) {
  const list = Array.isArray(directives) ? directives : [];
  const refusal = refusalOf(list);
  const gate = directiveGate(refusal);
  const shadowed = refusal
    ? `PACT would have denied (${gate ?? 'unknown gate'}): ${refusal.reason}`
    : null;
  // G-47 (P5 review NB-1): ANY enforced deny in the list is authoritative,
  // not just the first one. A null-matcher gate (bootstrap_gate's degraded
  // deny) can precede a tool gate's enforced deny; first-only logic turned
  // the enforced deny into allow+log. The first enforced denial in list order
  // provides the reason, and it outranks an ask.
  const enforcedRefusal = list.find(
    (directive) =>
      directive?.kind === 'deny' && shouldEnforce(directiveGate(directive), settings),
  );
  if (enforcedRefusal) {
    return { decision: { kind: 'deny', reason: enforcedRefusal.reason }, shadowed: null };
  }
  // NB-2: DEFENSIVE INVARIANT GUARD, not a host-reachable path. The Python
  // fold drops an ask whenever a refusal is present, so an envelope carries
  // either an ask or a refusal today, never both. This branch keeps the G-16
  // rule's promise anyway -- an ask is never downgraded to allow -- so a
  // future fold change cannot silently allow a gated call.
  const ask = askOf(list);
  if (ask) return { decision: { kind: 'ask', reason: ask.reason }, shadowed };
  if (refusal) return { decision: null, shadowed };
  const cancel = cancelOf(list);
  if (cancel) return { decision: { kind: 'cancel' }, shadowed: null };
  return { decision: null, shadowed: null };
}

/** Build the text blocks a turn-end steering message carries. */
export function turnEndMessage(reason) {
  return reason;
}

// ─── P2 policy rules (G-07, G-08) ────────────────────────────────────────────
//
// A policy row is a declared bound whose input is the event plus a small,
// bridge-resolved context (the sandbox policy answer and the persona playbook).
// These are pure: index.js resolves services and renders the {kind:'deny'}
// payload, so the rules are unit-testable without a host.

const RUN_CODE_DENY_REASON =
  'run_code is refused in enforce mode: the PTC transport can execute commands and reach the network with no PACT gate, and the DSH sandbox bounds file writes only. Use shadow mode (default) for PTC workflows.';
const RUN_CODE_UNRESOLVED_SUFFIX =
  ' The bridge cannot resolve the DSH sandbox policy (fail-closed).';
const NATIVE_DISPATCH_REASON =
  'native dispatch cannot carry PACT roster/persona semantics; use pact_agent(subagent_type=<persona>, name=<short>)';
const WORKFLOW_REASON = 'the script/objective cannot be inspected for PACT intent';

/** True when a prompt carries a PACT dispatch marker (a persona token). */
function hasPactToken(prompt, playbook) {
  if (typeof prompt !== 'string' || prompt === '') return false;
  if (prompt.includes('YOUR PACT ROLE:')) return true;
  const personas = Array.isArray(playbook?.personas) ? playbook.personas : [];
  return personas.some(
    (persona) => typeof persona?.name === 'string' && persona.name !== '' && prompt.includes(persona.name),
  );
}

/**
 * run_code_capability (G-07, A9): PTC can execute commands and reach the
 * network with no PACT verdict; the DSH sandbox bounds file writes only, so no
 * session policy makes the channel bounded and enforce mode refuses the
 * transport unconditionally. The sandbox-policy resolution is used only to make
 * the fail-closed wording explicit when the service is unreachable.
 */
function runCodeRefusal(event, context) {
  if (event?.tool?.native !== 'run_code') return null;
  const resolved = context?.sandboxPolicy;
  if (!resolved || resolved.error || !resolved.mode) {
    return RUN_CODE_DENY_REASON + RUN_CODE_UNRESOLVED_SUFFIX;
  }
  return RUN_CODE_DENY_REASON;
}

/**
 * native_dispatch (G-08): a spawn that carries PACT roster/persona semantics
 * must travel through pact_agent; the anonymous native subagent lane (the
 * cold-reviewer path) stays allowed. The dispatch channel set is the catalog's
 * `channel: dispatch` rows, so a newly declared channel denies fail-closed.
 */
function nativeDispatchRefusal(event, context) {
  const spawn = event?.kind === 'agent.spawn.pre';
  const native = spawn ? event?.payload?.native : event?.tool?.native;
  if (typeof native !== 'string' || native === '') return null;
  if (native === 'pact_agent') return null;
  if (!DISPATCH_CHANNELS.includes(native) && !RAW_DISPATCH_TOOLS.includes(native)) return null;
  const input = event?.tool?.input ?? {};
  if (native === 'subagent') {
    const name = spawn ? event?.payload?.name : input.name;
    const preset = spawn ? event?.payload?.agent_preset : input.agent_preset;
    const prompt = spawn ? event?.payload?.prompt : input.prompt;
    if (!name && !preset && !hasPactToken(prompt, context?.playbook)) return null;
    return NATIVE_DISPATCH_REASON;
  }
  if (native === 'subagent_fork' || native === 'spawn_teammate') return NATIVE_DISPATCH_REASON;
  if (native === 'workflow' || native === 'ralph') return WORKFLOW_REASON;
  return `dispatch channel ${native} is not declared non-PACT; refusing fail-closed`;
}

const POLICY_EVALUATORS = Object.freeze({
  [POLICY_RULES.RUN_CODE]: runCodeRefusal,
  [POLICY_RULES.NATIVE_DISPATCH]: nativeDispatchRefusal,
});

/**
 * Evaluate the declared policy rows for one pre-execute event.
 *
 * Returns `{rule, reason}` for the first applicable rule whose mode is not
 * `off`, else null. The caller applies the per-gate mode: enforce denies,
 * shadow logs the would-be denial, off is skipped here entirely.
 */
export function policyRefusal(event, context = {}) {
  const settings = context?.settings ?? {};
  for (const rule of Object.keys(POLICY_EVALUATORS)) {
    if (modeOf(rule, settings) === 'off') continue;
    const reason = POLICY_EVALUATORS[rule](event, context);
    if (reason) return { rule, reason };
  }
  return null;
}
