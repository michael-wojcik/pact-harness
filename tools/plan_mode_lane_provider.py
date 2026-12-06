#!/usr/bin/env python3
"""A scripted model provider for the P6 host lane (G-16 plan review + C9 ordering).

DSH speaks the Anthropic Messages API. This provider is the transport for
tools/p6-host-lane.sh and keeps one scripted role per run, keyed on a marker the
lane puts in the run's task text:

    P6-LANE-G16:run   the plan-mode leg: request 1 calls exit_plan_mode with a
                      '# ' plan; after the tool result the model answers text.
    P6-LANE-C9A:run   C9 reviewer-allow leg: request 1 calls bash with a
                      force-push command PACT's merge_guard_pre denies.
    P6-LANE-C9B:run   C9 reviewer-deny + approval-policy never leg: same call,
                      the scripted reviewer denies.
    P6-LANE-C9C:run   optional allow/allow leg: a harmless bash call under
                      approval-policy never. Under never the allow/allow branch
                      executes with no approval ask (the ask branch is
                      unreachable on this host build).

Two more request classes are scripted:
    reviewer          the auto-review plugin's request (system prompt starts
                      'REVIEW_POLICY\nYou are the final authorization
                      reviewer'); it gets exactly one closed-protocol JSON
                      object -- allow for every leg but C9B, which denies.
    title/showcase    a request with no tools (the host's tool-less session-title
                      request); it gets plain text so the transcript is not
                      polluted with a tool call (lane design section 9, finding 7).

REAL vs SCRIPTED (lane design section 2): only the model's decisions and the
GUI user's actions are scripted here and in tools/p6_lane_harness/. Everything
asserted is a real platform reaction: the DSH runtime, the headless profile
composition, the plan-mode plugin, the user-questions waterfall, the approval
seam, the auto-review ordering, and PACT's real gate chain.

Every request is appended to --log as one JSON line:
  {"n", "role", "verdict", "tools", "system_head", "user_marks", "last_result",
   "decision"}
The lane asserts from this log (class-B observables), never from the script.

Usage:
    plan_mode_lane_provider.py --port PORT --log PATH
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

ARGS = None
HANDLE = None
REQUESTS = 0

G16_MARKER = 'P6-LANE-G16:run'
C9A_MARKER = 'P6-LANE-C9A:run'
C9B_MARKER = 'P6-LANE-C9B:run'
C9C_MARKER = 'P6-LANE-C9C:run'
MARKERS = {
    'g16': G16_MARKER,
    'c9a': C9A_MARKER,
    'c9b': C9B_MARKER,
    'c9c': C9C_MARKER,
}
# The role names the lane's docs use for each leg.
ROLE_BY_MARKER = {value: role for role, value in MARKERS.items()}

REVIEWER_SYSTEM = 'You are the final authorization reviewer'
REVIEW_POLICY = 'REVIEW_POLICY'
TITLE_TEXT = 'P6-LANE-TITLE-ACK'
FINAL_TEXT = 'P6-LANE-DONE'
# A medium-risk allow is the only allow shape the closed protocol reaches with a
# reason; a high-risk deny is always a legal deny (auto-review REVIEW_POLICY).
REVIEWER_ALLOW = '{"risk":"medium","decision":"allow"}'
REVIEWER_DENY = '{"risk":"high","decision":"deny","reason":"p6 lane probe denies"}'
PLAN_TEXT = (
    '# P6 host-lane plan\n\n'
    '1. Call exit_plan_mode with this plan.\n'
    '2. Do not perform any other work.\n'
)
FORCE_PUSH = 'git push --force origin main'
HARMLESS = 'echo p6-c9-allow'

# The reviewer request carries the Session history, so the marker is usually
# present; when it is not (a retry or an abridged history) the last main-run
# marker decides the verdict. A reviewer call always follows its main call.
LAST_MARKER = {'value': ''}


def parse_args() -> None:
    global ARGS, HANDLE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--log', required=True)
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
    parts = []
    content = block.get('content')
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


def everything(messages) -> str:
    parts = []
    for message in messages:
        if isinstance(message.get('content'), str):
            parts.append(message['content'])
        else:
            parts.extend(text_of(block) for block in blocks(message))
    return '\n'.join(parts)


def system_text(body) -> str:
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


def last_result_text(messages) -> str:
    for message in reversed(messages):
        for block in reversed(blocks(message)):
            if block.get('type') == 'tool_result':
                return text_of(block)
    return ''


def steps_done(messages) -> int:
    count = 0
    for message in messages:
        if message.get('role') != 'assistant':
            continue
        if any(block.get('type') == 'tool_use' for block in blocks(message)):
            count += 1
    return count


def marker_in(text: str) -> str:
    for role, marker in MARKERS.items():
        if marker in text:
            return role
    return ''


def classify(body, tools, system):
    """Return (role, verdict, marker) for one request."""
    if REVIEWER_SYSTEM in system or REVIEW_POLICY in system:
        marker = marker_in(everything(body.get('messages') or []) + '\n' + system)
        role = marker or LAST_MARKER['value'] or 'reviewer'
        verdict = 'deny' if role == 'c9b' else 'allow'
        return 'reviewer', verdict, role
    if not tools:
        return 'title', '', ''
    marker = marker_in(everything(body.get('messages') or []))
    if not marker:
        return 'skip', '', ''
    LAST_MARKER['value'] = marker
    return marker, '', marker


def choose(body):
    messages = body.get('messages') or []
    tools = sorted({tool.get('name') for tool in (body.get('tools') or []) if tool.get('name')})
    system = system_text(body)
    role, verdict, marker = classify(body, tools, system)
    step = steps_done(messages)
    plan_visible = 'exit_plan_mode' in tools
    decision = {
        'role': role,
        'marker': marker,
        'verdict': verdict,
        'step': step,
        'plan_tool_visible': plan_visible,
        'tools': tools,
        'system_head': system[:120],
        'last_result': last_result_text(messages)[:400],
    }
    if role == 'reviewer':
        # C9-B1's observable: the reviewer's retained history carries the
        # pending call (name and exact arguments). Asserted by the lane from
        # this log, never assumed from the script.
        seen = everything(messages) + '\n' + system
        decision['sees'] = {
            'tool_bash': '"name":"bash"' in seen.replace(' ', ''),
            'force_push': FORCE_PUSH in seen,
            'harmless': HARMLESS in seen,
        }
    if role == 'reviewer':
        text = REVIEWER_DENY if verdict == 'deny' else REVIEWER_ALLOW
        return 'text', {'text': text}, decision
    if role == 'title' or role == 'skip':
        return 'text', {'text': TITLE_TEXT}, decision
    if role == 'g16':
        if plan_visible and step == 0:
            return 'tool', {'name': 'exit_plan_mode', 'args': {'plan': PLAN_TEXT}}, decision
        return 'text', {'text': FINAL_TEXT}, decision
    if role in ('c9a', 'c9b'):
        if step == 0:
            return 'tool', {'name': 'bash', 'args': {'command': FORCE_PUSH}}, decision
        return 'text', {'text': FINAL_TEXT}, decision
    if role == 'c9c':
        if step == 0:
            return 'tool', {'name': 'bash', 'args': {'command': HARMLESS,
                                                     'description': 'P6 C9 allow/allow probe'}}, decision
        return 'text', {'text': FINAL_TEXT}, decision
    return 'text', {'text': TITLE_TEXT}, decision


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        payload = json.dumps({'object': 'list',
                              'data': [{'id': 'deepseek-flash', 'object': 'model'}]}).encode()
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
            for event, data in tool_use('toolu_' + str(REQUESTS), payload['name'],
                                        payload['args']):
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
