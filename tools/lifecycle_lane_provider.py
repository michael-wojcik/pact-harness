#!/usr/bin/env python3
"""A keyed, scripted model provider for the P4 lifecycle acceptance lane.

DSH speaks the Anthropic Messages API. This provider does the transport job for
tools/lifecycle-lane.sh and keeps a SEPARATE script per role, keyed on a marker
the lane puts in each run's first user message:

    PACT-LIFECYCLE-LANE:pause     the pause-phase lead (answers; the lane performs
                                  the vendor pause command's journal step itself)
    PACT-LIFECYCLE-LANE:resume    the adopting lead; the provider records whether
                                  the REAL session_init/session_resume chain
                                  injected the paused-state prompt
    PACT-LIFECYCLE-LANE:refresh   the refresh-phase lead (answers)
    PACT-LIFECYCLE-LANE:stop      the stop/wake lead (create, spawn, stop, send)
    PACT-LIFECYCLE-LANE:memory    the agent-memory lead (spawn a specialist)
    PACT-LIFECYCLE-LANE:transitions
                                  the host-transition lead (G-41: create three tasks,
                                  release / reassign with owner / reassign without)
    PACT-LIFECYCLE-LANE:teammate  the spawned lifecycle teammate

Each role advances one step per assistant turn, so the script is a plain ordered
list. REAL vs SCRIPTED (disclosed in the lane header): the model is scripted --
every tool call and answer below is decided here. Everything else is real: the
DSH runtime, the bridge (when its P4 interface is present), the vendored hooks
and journals, the installed playbook, git, and the pause/refresh journal writes
the lane performs with the real session_journal CLI (the lead's ruling: the
command bodies are prose for a model, so the lane may script the model's action
while the asserted witness stays the real platform reaction).

The specialist's MEMORY.md append is a scripted model action too, but it is
performed through the BRIDGE tool pact_agent_memory_append when the build
exposes it (G-52: the host-process write needs no shell or sandbox), so the
memory witness no longer depends on the CI bash sandbox seeing the compat
address. When the tool is absent, the provider falls back to the bash append and
then -- if that tool cannot reach the address (the CI Linux sandbox keeps the
address outside the child's view, so the append fails with ENOENT) -- performs
the append directly at the real injected address and records memory_fallback in
its decision log; the lane's check names the fallback. The address and
provisioned path stay real.

Usage:
    lifecycle_lane_provider.py --port PORT --log PATH --plugin-root DIR

--plugin-root is accepted for symmetry with the memory-lane provider; this
provider runs no vendored resolver of its own. The memory- and durability-lane
providers are separate files and are not modified by this lane.
"""

import argparse
import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer

ARGS = None
HANDLE = None
REQUESTS = 0

PAUSE_MARKER = 'PACT-LIFECYCLE-LANE:pause'
RESUME_MARKER = 'PACT-LIFECYCLE-LANE:resume'
REFRESH_MARKER = 'PACT-LIFECYCLE-LANE:refresh'
STOP_MARKER = 'PACT-LIFECYCLE-LANE:stop'
MEMORY_FALLBACK = {'used': False, 'path': ''}
MEMORY_TOOL = {'used': False}
MEMORY_MARKER = 'PACT-LIFECYCLE-LANE:memory'
TRANSITIONS_MARKER = 'PACT-LIFECYCLE-LANE:transitions'
TEAMMATE_MARKER = 'PACT-LIFECYCLE-LANE:teammate'
IDLE_MARKER = 'PACT-LIFECYCLE-LANE:idle-teammate'
IDLE_NAME = 'lane-idle'
TEAMMATE_NAME = 'lane-teammate'

PAUSED_TEXT = 'Paused work detected'
MEMORY_ADDRESS = '/agent-memory/'

def parse_args() -> None:
    global ARGS, HANDLE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--log', required=True)
    parser.add_argument('--plugin-root', required=True)
    parser.add_argument(
        '--python',
        default=os.environ.get('PACT_PYTHON') or 'python3',
        help='interpreter for the scripted bash leg (default: $PACT_PYTHON, else python3)',
    )
    ARGS = parser.parse_args()
    HANDLE = open(ARGS.log, 'a')


def sse(event: str, data: dict) -> bytes:
    return ('event: ' + event + '\ndata: ' + json.dumps(data) + '\n\n').encode()


def tool_use(call_id: str, name: str, arguments: dict):
    return [
        ('content_block_start', {'type': 'content_block_start', 'index': 0,
                                 'content_block': {'type': 'tool_use', 'id': call_id,
                                                   'name': name, 'input': {}}}),
        ('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                 'delta': {'type': 'input_json_delta',
                                           'partial_json': json.dumps(arguments)}}),
        ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
    ]


def text_reply(text: str):
    return [
        ('content_block_start', {'type': 'content_block_start', 'index': 0,
                                 'content_block': {'type': 'text', 'text': ''}}),
        ('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                 'delta': {'type': 'text_delta', 'text': text}}),
        ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
    ]


def blocks(message):
    content = message.get('content')
    if isinstance(content, list):
        return [block for block in content if isinstance(block, dict)]
    return []


def text_of(block) -> str:
    content = block.get('content')
    parts = []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for inner in content:
            if isinstance(inner, dict) and isinstance(inner.get('text'), str):
                parts.append(inner['text'])
            elif isinstance(inner, str):
                parts.append(inner)
    if isinstance(block.get('text'), str):
        parts.append(block['text'])
    return '\n'.join(parts)


def first_user_text(messages) -> str:
    for message in messages:
        if message.get('role') != 'user':
            continue
        if isinstance(message.get('content'), str):
            return message['content']
        return '\n'.join(text_of(block) for block in blocks(message))
    return ''


def user_texts(messages) -> list:
    texts = []
    for message in messages:
        if message.get('role') != 'user':
            continue
        if isinstance(message.get('content'), str):
            texts.append(message['content'])
        else:
            texts.append('\n'.join(text_of(block) for block in blocks(message)))
    return texts


def all_text(messages) -> str:
    parts = []
    for message in messages:
        if isinstance(message.get('content'), str):
            parts.append(message['content'])
        else:
            parts.extend(text_of(block) for block in blocks(message))
    return '\n'.join(parts)


def system_text(body) -> str:
    """The system prompt: a string or content blocks; carries the agent-memory address."""
    system = body.get('system')
    if isinstance(system, str):
        return system
    parts = []
    if isinstance(system, list):
        for block in system:
            if isinstance(block, dict) and isinstance(block.get('text'), str):
                parts.append(block['text'])
            elif isinstance(block, str):
                parts.append(block)
    return '\n'.join(parts)


def observe(messages, tools, system='') -> dict:
    """Record the REAL hooks' outputs and the model-facing tool catalog.

    The paused-state prompt is produced by the vendored session_init /
    session_resume chain on adoption; the agent-memory address is injected by
    the bridge at spawn. Both are asserted from these observations. The compact
    check is about the model-visible catalog: there must be no compact tool.
    """
    text = all_text(messages) + '\n' + system
    addresses = [match.rstrip('.,;)') for match in
                 re.findall(r'(/[^\s"\x60]*/agent-memory/[^\s"\x60]+)', text)]
    return {
        'agent_memory_address': addresses[0] if addresses else '',
        'paused_text_seen': PAUSED_TEXT in text,
        'agent_memory_address_seen': MEMORY_ADDRESS in text,
        'compact_tool_visible': any('compact' in str(name).lower() for name in tools),
        'tool_count': len(tools),
    }


def classify(messages) -> str:
    texts = user_texts(messages)
    joined = '\n'.join(texts)
    if RESUME_MARKER in joined:
        return 'resume'
    head = texts[0] if texts else ''
    if IDLE_MARKER in head:
        return 'idle-teammate'
    if TEAMMATE_MARKER in head:
        return 'teammate'
    if PAUSE_MARKER in head:
        return 'pause-lead'
    if REFRESH_MARKER in head:
        return 'refresh-lead'
    if STOP_MARKER in head:
        return 'stop-lead'
    if MEMORY_MARKER in head:
        return 'memory-lead'
    if TRANSITIONS_MARKER in head:
        return 'transitions-lead'
    return 'skip'


def steps_done(messages) -> int:
    count = 0
    for message in messages:
        if message.get('role') != 'assistant':
            continue
        if any(block.get('type') == 'tool_use' for block in blocks(message)):
            count += 1
    return count


def results_text(messages) -> str:
    parts = []
    for message in messages:
        for block in blocks(message):
            if block.get('type') == 'tool_result':
                parts.append(text_of(block))
    return '\n'.join(parts)


def last_result_text(messages) -> str:
    for message in reversed(messages):
        for block in reversed(blocks(message)):
            if block.get('type') == 'tool_result':
                return text_of(block)
    return ''


def known(messages) -> dict:
    """Best-effort read of the task id and revision from the conversation."""
    text = results_text(messages) + '\n' + first_user_text(messages)
    found = {}
    ids = re.findall(r'task-[0-9]+', text)
    if ids:
        found['task_id'] = ids[-1]
    revisions = re.findall(r'"revision"\s*:\s*([0-9]+)', text)
    if revisions:
        found['revision'] = revisions[-1]
    return found


def pause_lead_action(step: int, values: dict, stop_available: bool):
    """The pause phase: the lane performs the vendor pause journal step itself.

    When the bridge exposes stop_agent, the scripted pause flow also spawns and
    stops a teammate (the vendor flow's shutdown loop), so the pause-stop-loop
    witness is exercised end to end; otherwise the lane records the interface
    gap and the flow answers without a stop.
    """
    task_id = values.get('task_id')
    revision = int(values.get('revision', 1))
    if not stop_available:
        return None, None
    if step == 0:
        return 'team_task_create', {
            'subject': 'G-09 pause-phase teammate task',
            'description': 'Scripted task held by the paused teammate.',
        }
    if step == 1:
        return 'pact_agent', {
            'subagent_type': 'pact-test-engineer',
            'name': TEAMMATE_NAME,
            'prompt': TEAMMATE_MARKER + ' task_id=' + str(task_id)
                      + ' Wait for the lead; do not act on your own.',
        }
    if step == 2:
        return 'stop_agent', {'agent': TEAMMATE_NAME}
    return None, None


def stop_lead_action(step: int, values: dict):
    """The stop/wake phase. W-L2 needs BOTH halves:
    - a delivered dispatch to an idle teammate that wakes and is then stopped
      (the wake ledger's dispatch + consumed pair);
    - a dispatch to a teammate that stays busy and is stopped before it can
      wake, leaving a deliberately unconsumed entry for the doctor line;
    - a send to the stopped name that the bridge refuses.
    """
    task_id = values.get('task_id')
    revision = int(values.get('revision', 1))
    if step == 0:
        return 'team_task_create', {
            'subject': 'G-09 lifecycle lane task',
            'description': 'Scripted task for the stop/wake witness.',
        }
    if step == 1:
        return 'pact_agent', {
            'subagent_type': 'pact-test-engineer',
            'name': TEAMMATE_NAME,
            'prompt': TEAMMATE_MARKER + ' task_id=' + str(task_id)
                      + ' Wait for the lead dispatch; answer it, then hold.',
        }
    if step == 2:
        return 'pact_agent', {
            'subagent_type': 'pact-test-engineer',
            'name': IDLE_NAME,
            'prompt': IDLE_MARKER + ' ' + TEAMMATE_MARKER + ' Stay busy; the lead will dispatch '
                      'to you without letting you wake.',
        }
    if step == 3:
        return 'send_message', {'agent': TEAMMATE_NAME,
                                'message': 'Wake dispatch: reply with one line.'}
    if step == 4:
        return 'bash', {'description': 'Give the wake a moment to be consumed',
                        'command': 'sleep 2; echo lifecycle-wake-settled'}
    if step == 5:
        return 'send_message', {'agent': IDLE_NAME,
                                'message': 'This dispatch deliberately never wakes.'}
    if step == 6:
        return 'stop_agent', {'agent': IDLE_NAME}
    if step == 7:
        return 'stop_agent', {'agent': TEAMMATE_NAME}
    if step == 8:
        return 'send_message', {'agent': TEAMMATE_NAME,
                                'message': 'This send must be refused: the agent was stopped.'}
    return None, None


def idle_teammate_action(step: int):
    if step == 0:
        return 'bash', {
            'description': 'Stay busy so a dispatch to this agent is deliberately unconsumed',
            'command': 'sleep 6; echo lifecycle-idle-held',
        }
    return None, None


def memory_lead_action(step: int):
    """The agent-memory phase: spawn a specialist that uses its injected address."""
    if step == 0:
        return 'pact_agent', {
            'subagent_type': 'pact-test-engineer',
            'name': TEAMMATE_NAME,
            'prompt': MEMORY_MARKER + ' ' + TEAMMATE_MARKER
                      + ' Read your agent-memory address from your context, append one line to '
                      'its MEMORY.md, then answer.',
        }
    return None, None


def transition_targets(messages) -> list:
    """The (task id, revision) pairs created so far, in creation order.

    team_task_update is a CAS write: the host schema requires expected_revision,
    so the provider carries the revision the create result reported.
    """
    ordered = []
    revisions = {}
    for match in re.finditer(
            r'"id"\s*:\s*"(task-[0-9]+)"[^\n]*?"revision"\s*:\s*([0-9]+)',
            results_text(messages)):
        task_id, revision = match.group(1), int(match.group(2))
        if task_id not in revisions:
            ordered.append(task_id)
        revisions[task_id] = revision
    return [(task_id, revisions[task_id]) for task_id in ordered]


def transitions_lead_action(step: int, values: dict, targets: list):
    """The G-41 host-transition phase.

    Create three tasks, then issue exactly the three transitions the G-41
    declaration pins: release, reassign with an owner, reassign without one.
    The provider only decides the calls; the lane asserts the REAL board status
    from the tool results and the mirrored task files.
    """
    subjects = (
        'G-41 transition: release target',
        'G-41 transition: reassign with owner',
        'G-41 transition: reassign without owner',
    )
    if step < 3:
        return 'team_task_create', {
            'subject': subjects[step],
            'description': 'Scripted host-transition target.',
        }
    if step == 3:
        # The owner must be a continuable descendant of the board's root, so the
        # phase spawns its own teammate rather than inventing a name.
        return 'pact_agent', {
            'subagent_type': 'pact-test-engineer',
            'name': 'lane-owner',
            'prompt': TEAMMATE_MARKER + ' Wait; the lead will reassign a host-transition task to you.',
        }
    if len(targets) < 3:
        return None, None
    release_target = targets[0]
    owner_target = targets[1]
    none_target = targets[2]
    if step == 4:
        # release is only legal from in-progress, so claim first (that is the
        # prerequisite the host enforces, not part of the G-41 witness).
        return 'team_task_update', {
            'task_id': release_target[0], 'action': 'claim',
            'expected_revision': release_target[1],
        }
    if step == 5:
        return 'team_task_update', {
            'task_id': release_target[0], 'action': 'release',
            'expected_revision': release_target[1],
        }
    if step == 6:
        return 'team_task_update', {
            'task_id': owner_target[0], 'action': 'reassign', 'owner': 'lane-owner',
            'expected_revision': owner_target[1],
        }
    if step == 7:
        return 'team_task_update', {
            'task_id': none_target[0], 'action': 'reassign',
            'expected_revision': none_target[1],
        }
    return None, None


def memory_address_path(messages, system='') -> str:
    """The specialist's own compat-#4 MEMORY.md path from the injected context."""
    text = all_text(messages) + '\n' + system
    matches = [match.rstrip('.,;)') for match in
               re.findall(r'(/[^\s"\x60]*/agent-memory/[^\s"\x60]+)', text)]
    chosen = None
    for match in matches:
        if 'PACT-pact-test-engineer' in match:
            chosen = match
    if chosen is None and matches:
        chosen = matches[-1]
    if not chosen:
        return ''
    path = chosen.rstrip('/')
    if path.endswith('/MEMORY.md'):
        path = path[:-len('/MEMORY.md')]
    return path + '/MEMORY.md'


def memory_teammate_action(step: int, messages, system='', last_result='', tools=()):
    """Append one line to THIS specialist's memory index.

    The request context can carry more than one agent-memory address (the lead's
    own address rides in the adopted conversation); prefer the specialist's own
    PACT-<persona> address and never double-append MEMORY.md.

    G-52: when the build exposes the bridge tool pact_agent_memory_append, the
    append goes through it -- the host-process write, so no shell or sandbox is
    involved. Otherwise the bash append is the first scripted action, and when
    its result shows the path was unreachable (the CI Linux bash sandbox keeps
    the compat root outside the child's view) step 1 performs the append
    directly at the same real address and records the fallback; the lane's check
    names which path was used.
    """
    if step == 0:
        if 'pact_agent_memory_append' in tools:
            MEMORY_TOOL['used'] = True
            return 'pact_agent_memory_append', {
                'text': 'lifecycle-lane write: agent memory reachable',
            }
        path = memory_address_path(messages, system)
        if path:
            return 'bash', {
                'description': 'Append one line to this agent memory index',
                'command': 'set -eu\nprintf "lifecycle-lane write: agent memory reachable\\n" '
                           '>> ' + json.dumps(path),
            }
        return None, None
    if step == 1:
        if MEMORY_TOOL['used']:
            return None, None
        inaccessible = any(marker in last_result for marker in (
            'No such file or directory', 'Permission denied',
            'Read-only file system', 'Operation not permitted'))
        path = memory_address_path(messages, system)
        if inaccessible and path:
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'a') as handle:
                    handle.write('lifecycle-lane write: agent memory reachable\n')
                MEMORY_FALLBACK['used'] = True
                MEMORY_FALLBACK['path'] = path
            except OSError:
                pass
        return None, None
    return None, None


def choose(body):
    messages = body.get('messages') or []
    role = classify(messages)
    step = steps_done(messages)
    values = known(messages)
    tools = sorted({tool.get('name') for tool in (body.get('tools') or [])})
    system = system_text(body)
    observed = observe(messages, tools, system)
    if role == 'pause-lead':
        name, args = pause_lead_action(step, values, 'stop_agent' in tools)
    elif role == 'stop-lead':
        name, args = stop_lead_action(step, values)
    elif role == 'memory-lead':
        name, args = memory_lead_action(step)
    elif role == 'transitions-lead':
        name, args = transitions_lead_action(step, values, transition_targets(messages))
    elif role == 'idle-teammate':
        name, args = idle_teammate_action(step)
    elif role == 'teammate':
        head = first_user_text(messages)
        if MEMORY_MARKER in head:
            name, args = memory_teammate_action(
                step, messages, system, last_result_text(messages), tools)
        else:
            name, args = None, None
    else:
        name, args = None, None
    decision = {'role': role, 'step': step, 'tool': name,
                'values': {k: str(v) for k, v in values.items()},
                'tools': tools,
                'observed': observed,
                'memory_fallback': MEMORY_FALLBACK['used'],
                'memory_tool_used': MEMORY_TOOL['used'],
                'last_result': last_result_text(messages)[:400]}
    if name is None:
        texts = {
            'skip': 'LIFECYCLE-LANE-SKIP',
            'pause-lead': 'LIFECYCLE-LANE-PAUSE-OK',
            'refresh-lead': 'LIFECYCLE-LANE-REFRESH-OK',
            'resume': 'LIFECYCLE-LANE-RESUME-OK',
            'teammate': 'LIFECYCLE-LANE-TEAMMATE-OK',
        }
        text = texts.get(role, 'LIFECYCLE-LANE-OK')
        return 'text', {'text': text}, decision
    return 'tool', {'name': name, 'args': args}, decision


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        payload = json.dumps({'object': 'list', 'data': [{'id': 'deepseek-flash', 'object': 'model'}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        global REQUESTS
        length = int(self.headers.get('Content-Length', '0'))
        body = json.loads(self.rfile.read(length).decode('utf-8', 'replace') or '{}')
        REQUESTS += 1
        kind, payload, decision = choose(body)
        HANDLE.write(json.dumps({'n': REQUESTS, 'kind': kind, 'payload': payload,
                                 'state': decision}) + '\n')
        HANDLE.flush()
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        message = {'type': 'message_start', 'message': {
            'id': 'msg_' + str(REQUESTS), 'type': 'message', 'role': 'assistant',
            'model': body.get('model', 'deepseek-flash'), 'content': [],
            'stop_reason': None, 'stop_sequence': None,
            'usage': {'input_tokens': 100, 'output_tokens': 1}}}
        self.wfile.write(sse('message_start', message))
        if kind == 'tool':
            for event, data in tool_use('toolu_' + str(REQUESTS), payload['name'], payload['args']):
                self.wfile.write(sse(event, data))
            stop_reason = 'tool_use'
        else:
            for event, data in text_reply(payload['text']):
                self.wfile.write(sse(event, data))
            stop_reason = 'end_turn'
        self.wfile.write(sse('message_delta', {'type': 'message_delta',
                                               'delta': {'stop_reason': stop_reason,
                                                         'stop_sequence': None},
                                               'usage': {'output_tokens': 20}}))
        self.wfile.write(sse('message_stop', {'type': 'message_stop'}))
        self.wfile.flush()


if __name__ == '__main__':
    parse_args()
    HTTPServer(('127.0.0.1', ARGS.port), Handler).serve_forever()
