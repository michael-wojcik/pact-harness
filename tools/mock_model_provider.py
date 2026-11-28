"""A scripted model provider for the orchestration acceptance lane.

DSH speaks the Anthropic Messages API. This server answers just enough of it to
drive one PACT bootstrap deterministically: it asks for the pact-bootstrap skill,
then spawns the secretary through pact_agent, then ends the turn. Once a spawn has
happened every later request (the child agent included) gets a final answer, so a
spawn cannot recurse.

CI must prove the harness wiring without a model key; the nightly model lane is
the real-model check. This lane proves the bridge, the skills, the tool map, the
team mirror and the marker writer work together.

Usage: mock_model_provider.py --port PORT --log PATH
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

ARGS = None
LOG = None


ARGV = None
STATE = {'requests': 0, 'spawned': False}


def parse_args() -> None:
    global ARGS, LOG
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--log', required=True)
    ARGS = parser.parse_args()
    LOG = ARGS.log


def sse(event: str, data: dict) -> bytes:
    return ('event: ' + event + '\ndata: ' + json.dumps(data) + '\n\n').encode()

def tool_use(call_id: str, name: str, arguments: dict) -> list[bytes]:
    chunks = [
        ('content_block_start', {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'tool_use', 'id': call_id, 'name': name, 'input': {}}}),
        ('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'input_json_delta', 'partial_json': json.dumps(arguments)}}),
        ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
    ]
    return chunks

def text_reply(text: str) -> list[bytes]:
    return [
        ('content_block_start', {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}}),
        ('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': text}}),
        ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
    ]

def summarise(messages):
    rows = []
    for message in messages:
        content = message.get('content')
        blocks = content if isinstance(content, list) else []
        kinds = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            kind = block.get('type')
            if kind == 'tool_use':
                kinds.append('use:' + str(block.get('name')))
            elif kind == 'tool_result':
                kinds.append('result')
            elif kind == 'text':
                kinds.append('text')
            else:
                kinds.append(str(kind))
        rows.append(str(message.get('role')) + '[' + ','.join(kinds) + ']')
    return rows

def used_tool_names(messages):
    names = set()
    for message in messages:
        content = message.get('content')
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'tool_use':
                names.add(str(block.get('name')))
    return names

def choose(body):
    messages = body.get('messages') or []
    tools = {tool.get('name') for tool in (body.get('tools') or [])}
    used = sorted(used_tool_names(messages))
    state = {'messages': summarise(messages), 'used': used, 'spawned': STATE['spawned'], 'tools': sorted(tools), 'pact_agent': 'pact_agent' in tools}
    if STATE['spawned']:
        return 'text', {'text': 'PACT-OK'}, 'final', state
    if 'skill' not in used:
        return 'tool', {'name': 'skill', 'args': {'name': 'pact-bootstrap'}}, 'bootstrap', state
    # PACT's first bootstrap step is TaskCreate. Exercise the DSH equivalent so
    # the lane fails if the session never selected the shared task board.
    if 'team_task_create' in tools and 'team_task_create' not in used:
        return (
            'tool',
            {
                'name': 'team_task_create',
                'args': {
                    'subject': 'Bootstrap the PACT session',
                    'description': 'Get the session ready for PACT orchestration.',
                },
            },
            'task-create',
            state,
        )
    if 'pact_agent' in tools:
        STATE['spawned'] = True
        return 'tool', {'name': 'pact_agent', 'args': {'subagent_type': 'pact-secretary', 'name': 'secretary', 'prompt': 'Deliver the PACT session briefing for this session.'}}, 'spawn', state
    return 'text', {'text': 'PACT-OK'}, 'final', state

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
        length = int(self.headers.get('Content-Length', '0'))
        body = json.loads(self.rfile.read(length).decode('utf-8', 'replace') or '{}')
        STATE['requests'] += 1
        kind, payload, label, state = choose(body)
        with open(LOG, 'a') as handle:
            handle.write(json.dumps({'n': STATE['requests'], 'kind': kind, 'label': label, 'payload': payload, 'state': state}) + '\n')
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        message = {'type': 'message_start', 'message': {'id': 'msg_' + str(STATE['requests']), 'type': 'message', 'role': 'assistant', 'model': body.get('model', 'deepseek-flash'), 'content': [], 'stop_reason': None, 'stop_sequence': None, 'usage': {'input_tokens': 100, 'output_tokens': 1}}}
        self.wfile.write(sse('message_start', message))
        if kind == 'tool':
            for event, data in tool_use('toolu_' + str(STATE['requests']), payload['name'], payload['args']):
                self.wfile.write(sse(event, data))
            stop_reason = 'tool_use'
        else:
            for event, data in text_reply(payload['text']):
                self.wfile.write(sse(event, data))
            stop_reason = 'end_turn'
        self.wfile.write(sse('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': stop_reason, 'stop_sequence': None}, 'usage': {'output_tokens': 20}}))
        self.wfile.write(sse('message_stop', {'type': 'message_stop'}))
        self.wfile.flush()

if __name__ == '__main__':
    parse_args()
    HTTPServer(('127.0.0.1', ARGS.port), Handler).serve_forever()
