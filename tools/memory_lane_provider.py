#!/usr/bin/env python3
"""A keyed, scripted model provider for the G-06 memory acceptance lane.

DSH speaks the Anthropic Messages API. tools/mock_model_provider.py scripts one
PACT bootstrap by looking at which tools a conversation has already used; it is
deliberately single-role (once a spawn has happened, every later request gets a
final answer). This provider does the same transport job for tools/memory-lane.sh
but keeps a SEPARATE script per role, keyed on a marker the lane puts in each
role's first user message:

    PACT-MEMORY-LANE:lead       the session lead
    PACT-MEMORY-LANE:teammate   the spawned teammate

The G-34 durability lane (tools/durability-lane.sh) uses a separate marker
family on top of the same transport:

    PACT-DURABILITY-LANE:lead       run 1 session lead: create the task, spawn
                                    the teammate, then answer
    PACT-DURABILITY-LANE:teammate   run 1 spawned teammate: store the handoff,
                                    claim and complete the task (the dispatch the
                                    bridge is about to make is the one the lane
                                    injects a worker failure into)
    PACT-DURABILITY-LANE:resume     runs 2 and 3 adopt the run-1 session and send
                                    one of these; the provider answers with ZERO
                                    tool calls because the reconciliation under
                                    test happens at activation (the bridge's lead
                                    agent/created branch), before the model turn.

Each role advances one step per assistant turn, so the script is a plain ordered
list. Nothing about the model's judgement is scripted: every tool call below is
decided here, and that is disclosed in the lane's output and HANDOFF. What is
real is everything the calls touch: the DSH runtime, the bridge, the vendored
hooks, the mirrored task file, the journal, the harvest scripts and the memory DB.

Usage:
    memory_lane_provider.py --port PORT --log PATH \
        --plugin-root DIR [--python PATH]

--python is the interpreter the scripted bash leg uses to run the vendored
resolver. It defaults to $PACT_PYTHON when that is set, else python3, so the
lane's PACT_PYTHON override is honoured where the lane exercises the resolver.
"""

import argparse
import json
import os
import re
import shlex
from http.server import BaseHTTPRequestHandler, HTTPServer

ARGS = None
HANDLE = None
REQUESTS = 0

LEAD_MARKER = 'PACT-MEMORY-LANE:lead'
TEAMMATE_MARKER = 'PACT-MEMORY-LANE:teammate'
TEAMMATE_NAME = 'lane-teammate'

DURABILITY_LEAD_MARKER = 'PACT-DURABILITY-LANE:lead'
DURABILITY_TEAMMATE_MARKER = 'PACT-DURABILITY-LANE:teammate'
DURABILITY_RESUME_MARKER = 'PACT-DURABILITY-LANE:resume'

HANDOFF = {
    'produced': 'The memory-lane teammate wrote a HANDOFF-shaped metadata.handoff '
                'through pact_task_metadata and completed its task.',
    'decisions': 'Store handoff before completing so the completion dispatch passes '
                 'the vendored emitter; use the bridge metadata tool because DSH '
                 'team_task_update has no metadata field.',
    'reasoning_chain': 'handoff must be on the mirrored task file before the '
                       'task.completed event is emitted, so the emitter finds a '
                       'non-empty metadata.handoff; the completion transition then '
                       'produces exactly one agent_handoff row in the lead journal.',
    'uncertainty': 'The model is scripted by tools/memory_lane_provider.py; every '
                   'other component in the chain is real.',
    'integration': 'The lead session harvest reads the same journal this run '
                   'writes; the scratch repo CLAUDE.md receives the synced block.',
    'open_questions': 'Whether the scripted provider can drive bash inside the '
                      'session on every platform; the lane reports NOT RUN if not.',
}

TEACHBACK = {
    'understanding': 'Scripted teammate: store a handoff then complete the task.',
    'most_likely_wrong': 'That the mirrored file is seeded before pact_task_metadata runs.',
    'least_confident_item': 'That no hook denies the scripted completion.',
    'first_action': 'Write the teachback metadata, then claim the task.',
    'variety_acknowledgment': {'rationale_articulates_this_dispatch': 'yes'},
}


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
    """Every user-message text, in order.

    The resume branch needs the whole list, not just the first message: a run
    that adopts a persisted session receives the adopted conversation first,
    so run-1's marker is the first user text even though the prompt that
    matters on runs 2 and 3 is a later user message.
    """
    texts = []
    for message in messages:
        if message.get('role') != 'user':
            continue
        if isinstance(message.get('content'), str):
            texts.append(message['content'])
        else:
            texts.append('\n'.join(text_of(block) for block in blocks(message)))
    return texts


def classify(messages) -> str:
    texts = user_texts(messages)
    # Adoption runs: the reconciliation under test happens at activation, so the
    # scripted answer must make ZERO tool calls regardless of how much of the
    # adopted conversation the request carries.
    if any(DURABILITY_RESUME_MARKER in text for text in texts):
        return 'durability-resume'
    head = texts[0] if texts else ''
    if TEAMMATE_MARKER in head:
        return 'teammate'
    if LEAD_MARKER in head:
        return 'lead'
    if DURABILITY_TEAMMATE_MARKER in head:
        return 'durability-teammate'
    if DURABILITY_LEAD_MARKER in head:
        return 'durability-lead'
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


def bash_command() -> str:
    """The scripted bash leg: print the evidence, never write a file.

    On the Linux runner the bash child does not share the lane's /tmp view, so a
    file-based capture is invisible to the lane even when it succeeds locally.
    The tool RESULT is transported by DSH whatever the child's filesystem view,
    so every value is printed to stdout behind a stable marker and parsed from
    run.jsonl by the lane.
    """
    return (
        'set -eu\n'
        'echo "LANE-BASH-PWD:$(pwd)"\n'
        'echo "LANE-BASH-CLAUDE-CONFIG-DIR:${CLAUDE_CONFIG_DIR-}"\n'
        'CTX=".lane-bash/context.json"\n'
        'i=0\n'
        'while [ ! -f "$CTX" ] && [ "$i" -lt 100 ]; do\n'
        '  sleep 0.1\n'
        '  i=$(( i + 1 ))\n'
        'done\n'
        'if [ ! -f "$CTX" ]; then\n'
        '  echo "LANE-BASH-RESOLVED-ERROR:context file $CTX not present after 10s"\n'
        'elif RESOLVED="$(' + shlex.quote(ARGS.python) + ' "' + ARGS.plugin_root + '/hooks/shared/pact_harvest.py" '
        'resolve-session-dir --context-file "$CTX" 2>&1)"; then\n'
        '  echo "LANE-BASH-RESOLVED:${RESOLVED}"\n'
        'else\n'
        '  echo "LANE-BASH-RESOLVED-ERROR:${RESOLVED}"\n'
        'fi\n'
    )


def lead_action(step: int, values: dict):
    task_id = values.get('task_id')
    revision = int(values.get('revision', 1))
    if step == 0:
        return 'team_task_create', {
            'subject': 'G-06 acceptance lane task',
            'description': 'Scripted teammate task: store a handoff via pact_task_metadata, then complete.',
        }
    if step == 1:
        # The board only lets the root reassign a task to an EXISTING descendant,
        # so the not-yet-spawned teammate cannot be pre-assigned here. The child
        # claims the task right after the spawn instead; the dispatch gate is
        # advisory in shadow mode, and the mirror still ends owner=lane-teammate.
        return 'pact_agent', {
            'subagent_type': 'pact-test-engineer',
            'name': TEAMMATE_NAME,
            'prompt': TEAMMATE_MARKER + ' task_id=' + str(task_id) + ' revision=' + str(revision)
                      + '. Claim the task, store the HANDOFF via pact_task_metadata, then complete it.',
        }
    if step == 2:
        return 'bash', {
            'description': 'Capture the agent shell env and resolve the PACT session dir',
            'command': bash_command(),
        }
    return None, None


def durability_lead_action(step: int, values: dict):
    """Run 1's lead: create the work task, spawn the teammate, then answer.

    No bash leg: the durability leg needs only the mirror completion and the
    failing dispatch, and the harness waits for the spawned teammate before the
    headless run returns.
    """
    task_id = values.get('task_id')
    revision = int(values.get('revision', 1))
    if step == 0:
        return 'team_task_create', {
            'subject': 'G-34 durability task',
            'description': 'Scripted task: the mirror completes with a handoff while the '
                           'bridge dispatch is injected to fail.',
        }
    if step == 1:
        return 'pact_agent', {
            'subagent_type': 'pact-test-engineer',
            'name': TEAMMATE_NAME,
            'prompt': DURABILITY_TEAMMATE_MARKER + ' task_id=' + str(task_id)
                      + ' revision=' + str(revision)
                      + '. Claim the task, store the HANDOFF via pact_task_metadata, then complete it.',
        }
    return None, None


def teammate_action(step: int, values: dict):
    task_id = values.get('task_id')
    revision = int(values.get('revision', 1))
    if step == 0:
        return 'pact_task_metadata', {'task_id': task_id, 'metadata': {'teachback_submit': TEACHBACK}}
    if step == 1:
        return 'team_task_update', {'task_id': task_id, 'action': 'claim', 'expected_revision': revision}
    if step == 2:
        return 'pact_task_metadata', {'task_id': task_id, 'metadata': {'handoff': HANDOFF}}
    if step == 3:
        return 'team_task_update', {'task_id': task_id, 'action': 'complete', 'expected_revision': revision}
    return None, None


def choose(body):
    messages = body.get('messages') or []
    role = classify(messages)
    step = steps_done(messages)
    values = known(messages)
    tools = sorted({tool.get('name') for tool in (body.get('tools') or [])})
    if role == 'lead':
        name, args = lead_action(step, values)
    elif role == 'teammate':
        name, args = teammate_action(step, values)
    elif role == 'durability-lead':
        name, args = durability_lead_action(step, values)
    elif role == 'durability-teammate':
        name, args = teammate_action(step, values)
    else:
        name, args = None, None
    decision = {'role': role, 'step': step, 'tool': name,
                'values': {k: str(v) for k, v in values.items()},
                'tools': tools, 'last_result': last_result_text(messages)[:400]}
    if name is None:
        if role == 'skip':
            text = 'MEMORY-LANE-SKIP'
        elif role == 'durability-resume':
            text = 'DURABILITY-LANE-RESUME-OK'
        elif role.startswith('durability-'):
            text = 'DURABILITY-LANE-OK'
        else:
            text = 'MEMORY-LANE-OK'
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
