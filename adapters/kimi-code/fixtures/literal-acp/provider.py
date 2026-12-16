import argparse, json, os, re, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.environ['PACT_ACP_ROOT']
PYTHON = os.environ.get('PACT_ACP_PYTHON', sys.executable)
TARGET = json.loads(os.environ['PACT_ACP_TARGET'])
TAG = TARGET['tag']
PR = TARGET['number']
BASE = TARGET['base']
HEAD = TARGET['head']
PROJECT = ROOT + '/target'
SESSION = 'session_' + TAG
TEAM = 'session-' + TAG
ROLES = ['architect', 'backend-coder', 'test-engineer', 'security-engineer']
TYPES = {r: 'pact-' + r for r in ROLES}
FILES = TARGET['files']
CTX = {'actors': {}, 'agents': {}, 'inbox': {}, 'session_id': SESSION, 'team': TEAM}
STATES = {}
LOCK = threading.Lock()
LOG = None
SEQ = 0

def text(value):
    if isinstance(value, str): return value
    if isinstance(value, list): return '\n'.join(text(x.get('text', x)) if isinstance(x, dict) else text(x) for x in value)
    if isinstance(value, dict): return value.get('text') or value.get('content') or ''
    return ''

def body_text(body): return '\n'.join(text(m.get('content')) for m in body.get('messages', []))

def json_value(raw):
    raw = raw.strip()
    try: return json.loads(raw)
    except Exception:
        start, end = raw.find('{'), raw.rfind('}')
        if start >= 0 and end > start:
            try: return json.loads(raw[start:end+1])
            except Exception: pass
    return None

def tool_failure(name, raw):
    if not isinstance(raw, str): return False
    if name in {'Skill', 'Agent'} and 'PACT bootstrap required' in raw: return True
    if name == 'Skill' and 'not found in the current skill listing' in raw: return True
    if TARGET.get('allow_test_failures'): return False
    if name == 'Bash':
        return bool(re.search(r'(?m)^<system>ERROR: Tool execution failed\.</system>$', raw) or re.search(r'(?m)^Command failed with exit code: \d+$', raw))
    return '<system>ERROR: Tool execution failed.</system>' in raw


def ingest(body):
    calls = {}
    for m in body.get('messages', []):
        for c in m.get('tool_calls') or []: calls[c.get('id')] = (c.get('function') or {}).get('name')
    for m in body.get('messages', []):
        if m.get('role') != 'tool': continue
        name = calls.get(m.get('tool_call_id'))
        raw = text(m.get('content'))
        value = json_value(raw)
        if isinstance(value, dict) and isinstance(value.get('error'), dict): CTX['error'] = str(name) + ': ' + str(value['error'])
        if name == 'mcp__pact__pact_team_create' and isinstance(value, dict) and value.get('actor'):
            CTX['actors']['team-lead'] = {'role': value['actor']['role'], 'name': value['actor']['name'], 'token': value['token']}
        if name == 'mcp__pact__pact_member_add' and isinstance(value, dict) and value.get('actor'):
            a = value['actor']; CTX['actors'][a['name']] = {'role': a['role'], 'name': a['name'], 'token': value['token']}
        if name == 'mcp__pact__pact_message_list' and isinstance(value, dict):
            messages = value.get('messages') or []
            for role in ROLES:
                if role in raw: CTX['inbox'][role] = [x['id'] for x in messages if isinstance(x, dict) and x.get('id')]
        if tool_failure(name, raw): CTX['error'] = str(name) + ': ' + raw[:500]
        if name == 'Agent':
            match = re.search(r'agent_id:\s*(agent-[0-9]+)', raw)
            if match:
                used = [json.loads((c.get('function') or {}).get('arguments') or '{}') for m2 in body.get('messages', []) for c in m2.get('tool_calls') or [] if c.get('id') == m.get('tool_call_id')]
                prompt = used[0].get('prompt', '') if used else ''
                role = next((r for r in ROLES + ['secretary'] if 'PACT_BOARD_MEMBER=' + r in prompt), None)
                if role: CTX['agents'][role] = match.group(1)
                if 'M4_COLD_REVIEW' in prompt: CTX['agents']['cold'] = match.group(1)

def actor(role): return CTX['actors'].get(role, {'role': 'lead' if role == 'team-lead' else 'teammate', 'name': role, 'token': 'PENDING'})
def context(role): return {'project_dir': PROJECT, 'session_id': CTX['session_id'], 'team': CTX['team'], 'actor': actor(role)}
def call(name, args): return {'tool': name, 'args': args}
def mcp(short, role, **args): return call('mcp__pact__pact_' + short, {**context(role), **args})
def final(content): return {'text': content}

def scratch(lane=None):
    args = [ROOT + '/kimi-home/plugins/managed/pact-harness/scripts/review_scratch.py', 'begin', '--session', TAG, '--root', ROOT + '/pact-review-' + TAG + '', '--label', 'r01']
    if lane: args += ['--lane', lane]
    return call('Bash', {'command': PYTHON + ' ' + ' '.join(args), 'timeout': 30})

def main_action(step):
    install = (
        'cd ' + ROOT + '/repo && env -i PATH=/usr/bin:/bin:/opt/homebrew/bin '
        'HOME=' + ROOT + '/home KIMI_CODE_HOME=' + ROOT + '/kimi-home '
        'PACT_HOME=' + ROOT + '/pact-home CLAUDE_CONFIG_DIR=' + ROOT + '/pact-home '
        'TMPDIR=' + ROOT + '/tmp PACT_PYTHON=' + PYTHON + ' '
        'PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONPATH=' + ROOT + '/repo/python/src '
        + PYTHON + ' -m pact_harness install kimi-code '
        '--mode enforce --main-agent pact-orchestrator > ' + ROOT + '/artifacts/install-enforce-mid-session.txt'
    )
    actions = [call('Skill', {'skill': CTX['literal_skill']}), call('Skill', {'skill': 'pact-harness:orchestrate'}), call('Skill', {'skill': 'pact-harness:comPACT'}), scratch(), call('mcp__pact__pact_team_create', {'project_dir': PROJECT, 'session_id': CTX['session_id'], 'team': CTX['team'], 'lead_name': 'team-lead'}), mcp('member_add', 'team-lead', name='secretary', agent_type='pact-secretary'), mcp('task_create', 'team-lead', task_id='secretary-briefing', subject='secretary: deliver session briefing', description='Deliver the PACT session briefing and self-complete this discrete deliverable; standing HANDOFF duties continue.', owner='secretary'), call('Agent', {'subagent_type': 'pact-secretary', 'description': 'Spawn session secretary', 'prompt': 'PACT_BOARD_MEMBER=secretary\n\nYOUR PACT ROLE: teammate (secretary). Join ' + CTX['team'] + '; lead team-lead. Invoke team registration, deliver the session briefing, and self-complete secretary-briefing.'}), call('Bash', {'command': install, 'timeout': 120}), call('Skill', {'skill': 'pact-harness:peer-review'})]
    for role in ROLES:
        a, b = role + '-a', role + '-b'
        actions += [scratch(role), mcp('member_add', 'team-lead', name=role, agent_type=TYPES[role]),
            mcp('task_create', 'team-lead', task_id=a, subject=TYPES[role] + ': TEACHBACK for review of PR' + str(PR) + '', description='State the review angle before reading the diff; submit canonical teachback and wait for lead acceptance.', owner=role),
            mcp('task_create', 'team-lead', task_id=b, subject=TYPES[role] + ': review PR' + str(PR) + '', description='Review only PR' + str(PR) + ' base ' + BASE + ' head ' + HEAD + '. Read the assigned diff, run relevant checks, and submit a complete HANDOFF.', owner=role, metadata={'variety': {'novelty': 2, 'novelty_rationale': 'New installer review lane', 'scope': 3, 'scope_rationale': 'Seven-file installer diff', 'uncertainty': 2, 'uncertainty_rationale': 'Scripted provider boundary', 'risk': 3, 'risk_rationale': 'User configuration writes', 'total': 10}}),
            mcp('task_update', 'team-lead', task_id=a, addBlocks=[b]), mcp('task_update', 'team-lead', task_id=b, addBlockedBy=[a]),
            call('Agent', {'subagent_type': TYPES[role], 'description': 'Spawn fresh ' + role + ' reviewer', 'prompt': 'PACT_BOARD_MEMBER=' + role + '\n\nYOUR PACT ROLE: teammate (' + role + ').\nJoin team ' + CTX['team'] + '; lead address team-lead. Tasks ' + a + ' and ' + b + '. Invoke the team-registration skill, submit teachback on Task A, and wait.'}),
            mcp('task_update', 'team-lead', task_id=a, status='completed'), mcp('message_send', 'team-lead', to=role, task_id=a, message='Task A accepted; drain and acknowledge, then claim Task B.', payload={'accepted': True}),
            call('Agent', {'description': 'Wake ' + role + ' for PR' + str(PR) + ' work', 'resume': 'AGENT:' + role, 'prompt': 'PACT_BOARD_MEMBER=' + role + '\n\nDrain and acknowledge acceptance, claim ' + b + ', review only PR' + str(PR) + ', and submit HANDOFF.'})]
        if role == 'test-engineer':
            actions += [mcp('task_update', 'team-lead', task_id=b, metadata={'handoff_rejection': {'reason': 'Initial scripted HANDOFF requires an explicit reader false-flags receipt.', 'corrections': ['Add the test scope and reader false-flags line in a revised HANDOFF.'], 'since': '2026-12-12T06:30:00Z', 'revision_number': 1}}),
                mcp('message_send', 'team-lead', to=role, task_id=b, message='HANDOFF rejected; revise to revision 2 with reader false-flags receipt.', payload={'revision_required': 2}),
                call('Agent', {'description': 'Resume test engineer for revision', 'resume': 'AGENT:' + role, 'prompt': 'PACT_BOARD_MEMBER=' + role + '\n\nDrain and acknowledge the rejection, submit HANDOFF revision 2 with the requested receipt.'})]
        actions += [mcp('task_update', 'team-lead', task_id=b, status='completed'), mcp('message_send', 'team-lead', to=role, task_id=b, message='HANDOFF accepted.', payload={'accepted': True})]
    cold_prompt = 'M4_COLD_REVIEW\nYou are reviewing a code change with no access to its author account. The diff is your only artifact.\nARTIFACT: ' + PROJECT + '. Run git diff ' + BASE + '...' + HEAD + ' yourself and read every assigned changed hunk.\nAVOID: docs/plans, docs/architecture, docs/review, team tasks, HANDOFF files, memory stores, PR body/comments and commit messages.\nCHANNELS: no board messages and no task tools; do not query memory.\nREAD-ONLY: no edits, staging, checkouts, resets or pushes. Tests may write ignored caches. Use ' + ROOT + '/pact-review-' + TAG + '/r01/tmp as TMPDIR.\nREPORT: state what the diff claims; severity-ranked blocking/suggestion/nitpick findings with file:line and failure scenario, or nothing-found for each severity; merge-block sentence; open questions; coverage boundary and commands.'
    actions += [call('Agent', {'subagent_type': 'explore', 'description': 'Cold diff-only PR' + str(PR) + ' review', 'prompt': cold_prompt}),
        call('Agent', {'description': 'Cold same-round PR' + str(PR) + ' re-check', 'resume': 'AGENT:cold', 'prompt': 'RE-REVIEW CHECKLIST: check the unchanged PR' + str(PR) + ' diff under the cold prompt rules. Report every earlier finding status, any new issue with severity/file:line/scenario, merge-block sentence, open questions, and coverage boundary. Do not use tasks, messages, plan or memory.'}),
        call('Bash', {'command': PYTHON + ' ' + ROOT + '/kimi-home/plugins/managed/pact-harness/scripts/review_scratch.py end --session ' + TAG + ' --root ' + ROOT + '/pact-review-' + TAG + ' --label r01', 'timeout': 30})]
    if step < len(actions):
        action = actions[step]
        for key, value in list(action.get('args', {}).items()):
            if key == 'resume' and isinstance(value, str) and value.startswith('AGENT:'): action['args'][key] = CTX['agents'][value.split(':', 1)[1]]
        return action
    return final('M13 PR' + str(PR) + ' REVIEW COMPLETE. Four fresh warm reviewers completed accepted HANDOFFs; test engineer completed revision 2; cold reviewer completed a same-round native resume re-check. Scripted-provider findings are recorded in the board and ACP wire; no merge action was taken.')

def handoff(role, revision=1):
    return {'produced': 'PR' + str(PR) + ' ' + role + ' review: ' + TARGET.get('warm_finding', 'no blocking, suggestion, or nitpick findings from the scripted checks') + '; diff and test receipts are in the agent wire.', 'decisions': 'Review limited to base ' + BASE + ' and head ' + HEAD + '. Reader false flags: none — assigned per-path diff commands and targeted tests completed.', 'reasoning_chain': 'Read the assigned installer/doctor/paths changes and exercised their test surface; semantic independence is limited by the deterministic provider.', 'uncertainty': 'No real-model semantic review; this is an adapter choreography dogfood.', 'integration': 'Lead may accept this HANDOFF; no product edits or PR mutations.', 'open_questions': 'Final Desktop isolated-session dogfood remains separate.'}


def handoff_text(role, revision=1):
    return 'HANDOFF:\nPRODUCED: Completed the PR' + str(PR) + ' ' + role + ' review document and test receipts.\nKEY DECISIONS: Chose exact base/head review scope because it bounds the evidence.\nNEXT STEPS: Lead should review and accept revision ' + str(revision) + ' of this HANDOFF.'

def secretary_action(step):
    if step == 0: return call('Skill', {'skill': 'pact-harness:pact-team-registration'})
    if step == 1: return mcp('task_list', 'secretary', owner='secretary')
    if step == 2: return mcp('task_update', 'secretary', task_id='secretary-briefing', status='in_progress')
    if step == 3: return mcp('message_send', 'secretary', to='team-lead', task_id='secretary-briefing', message='SESSION-BRIEFING: isolated PR review team ready; no paused work claimed.', payload={'briefing': 'ready'})
    if step == 4: return mcp('task_update', 'secretary', task_id='secretary-briefing', status='completed')
    return final('SESSION-BRIEFING-DELIVERED')

def warm_action(role, step):
    a, b = role + '-a', role + '-b'
    if step == 0: return call('Skill', {'skill': 'pact-harness:pact-team-registration'})
    if step == 1: return mcp('task_list', role, owner=role)
    if step == 2: return mcp('task_update', role, task_id=a, status='in_progress')
    teach = {'understanding': 'Review PR' + str(PR) + ' installer/doctor/paths changes from the ' + role + ' perspective before drawing conclusions.', 'most_likely_wrong': 'A host-specific path or ownership assumption could be mistaken.', 'least_confident_item': 'Desktop behavior is outside this CLI receipt.', 'first_action': 'Read only the assigned PR' + str(PR) + ' diff after teachback acceptance.', 'variety_acknowledgment': {'rationale_articulates_this_dispatch': 'yes', 'dimensions': 'novelty/scope/uncertainty/risk recorded by lead'}}
    wait = {'reason': 'awaiting_lead_completion', 'expected_resolver': 'lead', 'since': '2026-12-12T06:30:00Z', 'covers_since': '2026-12-12T06:30:00Z'}
    if step == 3: return mcp('task_update', role, task_id=a, metadata={'teachback_submit': teach, 'intentional_wait': wait})
    if step == 4: return mcp('message_send', role, to='team-lead', task_id=a, message='TEACHBACK-SUBMITTED', payload=teach)
    if step == 5: return final('TEACHBACK-SUBMITTED for ' + role)
    if step == 6: return mcp('message_list', role, unread_only=True)
    if step == 7: return mcp('message_ack', role, message_ids=CTX['inbox'].get(role) or ['missing-message'])
    if step == 8: return mcp('task_update', role, task_id=b, status='in_progress')
    assigned = FILES if role == 'architect' else (FILES[:3] if role in ('backend-coder', 'security-engineer') else FILES[3:])
    if 9 <= step < 9 + len(assigned):
        path = assigned[step - 9]
        return call('Bash', {'command': 'cd ' + PROJECT + ' && git diff ' + BASE + '...' + HEAD + ' -- ' + path, 'timeout': 30})
    step -= len(assigned)
    if step == 9:
        tests = TARGET['tests'][role]
        return call('Bash', {'command': 'cd ' + PROJECT + ' && env -u PACT_HOME -u CLAUDE_CONFIG_DIR HOME=' + ROOT + '/pact-review-' + TAG + '/r01/' + role + '/home TMPDIR=' + ROOT + '/pact-review-' + TAG + '/r01/' + role + '/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONPATH=python/src ' + PYTHON + ' -m pytest ' + tests + ' -q', 'timeout': 240})
    if step == 10: return mcp('task_update', role, task_id=b, metadata={'handoff': handoff(role), 'intentional_wait': wait})
    if step == 11: return mcp('message_send', role, to='team-lead', task_id=b, message='HANDOFF-SUBMITTED', payload=handoff(role))
    if step == 12: return final(handoff_text(role))
    if role == 'test-engineer':
        if step == 13: return mcp('message_list', role, unread_only=True)
        if step == 14: return mcp('message_ack', role, message_ids=CTX['inbox'].get(role) or ['missing-message'])
        revised = handoff(role, 2); revised['produced'] += TARGET.get('revision_receipt', ' Revision 2 explicitly confirms zero reader false flags for the four test files selected.')
        if step == 15: return mcp('task_update', role, task_id=b, metadata={'revision_number': 2, 'handoff': revised, 'intentional_wait': wait})
        if step == 16: return mcp('message_send', role, to='team-lead', task_id=b, message='HANDOFF-REVISION-2-SUBMITTED', payload=revised)
        if step == 17: return final(handoff_text(role, 2))
    return final('M13_UNEXPECTED_WARM_STEP ' + role + ' ' + str(step))

def cold_action(step):
    if step < len(FILES): return call('Bash', {'command': 'cd ' + PROJECT + ' && git rev-parse HEAD && git status --porcelain --untracked-files=all && git diff ' + BASE + '...' + HEAD + ' -- ' + FILES[step] + ' && git status --porcelain --untracked-files=all', 'timeout': 30})
    if step == len(FILES): return call('Bash', {'command': 'cd ' + PROJECT + ' && env -u PACT_HOME -u CLAUDE_CONFIG_DIR HOME=' + ROOT + '/pact-review-' + TAG + '/r01/home TMPDIR=' + ROOT + '/pact-review-' + TAG + '/r01/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONPATH=python/src ' + PYTHON + ' -m pytest ' + TARGET['cold_tests'] + ' -q', 'timeout': 240})
    if step == len(FILES) + 1: return call('Bash', {'command': TARGET.get('probe') or ('cd ' + PROJECT + ' && git diff --check ' + BASE + '...' + HEAD), 'timeout': 60})
    if step == len(FILES) + 2: return final(TARGET['cold_first'])
    if step == len(FILES) + 3: return call('Bash', {'command': 'cd ' + PROJECT + ' && git diff --check ' + BASE + '...' + HEAD + ' && git status --porcelain --untracked-files=all', 'timeout': 30})
    return final(TARGET['cold_recheck'])

def choose(body):
    global SEQ
    ingest(body)
    all_text = body_text(body)
    if CTX.get('error'): return final('M13_ABORT_BOARD_ERROR ' + CTX['error'])
    user_text = next((text(m.get('content')) for m in body.get('messages', []) if m.get('role') == 'user'), '')
    role = next((r for r in ROLES + ['secretary'] if 'PACT_BOARD_MEMBER=' + r in user_text), None)
    key = role or ('cold' if 'M4_COLD_REVIEW' in user_text or 'RE-REVIEW CHECKLIST' in user_text else 'main')
    with LOCK:
        step = STATES.get(key, 0); STATES[key] = step + 1; SEQ += 1
    if key == 'main' and step == 0:
        directives = re.findall(r'Invoke Skill\("([^"]+)"\)', all_text)
        session_ids = list(dict.fromkeys(re.findall(r'Running session id: `([^`]+)`', all_text)))
        teams = list(dict.fromkeys(re.findall(r'Your team is `([^`]+)`', all_text)))
        CTX['literal_skill'] = directives[-1] if directives else None
        CTX['session_id'] = session_ids[0] if len(session_ids) == 1 else None
        CTX['team'] = teams[0] if len(teams) == 1 else None
    action = (secretary_action(step) if role == 'secretary' else warm_action(role, step)) if role else (cold_action(step) if key == 'cold' else main_action(step))
    if key == 'main' and step == 0 and not CTX['literal_skill']:
        action = final('M4_LITERAL_BOOTSTRAP_DIRECTIVE_MISSING')
    elif key == 'main' and step == 0 and not (CTX['session_id'] and CTX['team']):
        action = final('M4_LITERAL_SESSION_CONTEXT_MISSING')
    with open(LOG, 'a') as f: f.write(json.dumps({'n': SEQ, 'key': key, 'step': step, 'action': action, 'agents': CTX['agents'], 'actors': sorted(CTX['actors']), 'literal_skill': CTX.get('literal_skill'), 'session_id': CTX.get('session_id'), 'team': CTX.get('team')}) + '\n')
    return action

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_GET(self):
        data = json.dumps({'object': 'list', 'data': [{'id': 'mock', 'object': 'model'}]}).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))) or b'{}')
        action = choose(body)
        self.send_response(200); self.send_header('Content-Type', 'text/event-stream'); self.send_header('Cache-Control', 'no-cache'); self.end_headers()
        ident = 'chatcmpl-m13-' + str(SEQ)
        def chunk(delta, finish=None):
            payload = {'id': ident, 'object': 'chat.completion.chunk', 'created': int(time.time()), 'model': 'mock', 'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
            self.wfile.write(('data: ' + json.dumps(payload) + '\n\n').encode()); self.wfile.flush()
        if 'tool' in action:
            chunk({'role': 'assistant', 'content': None, 'tool_calls': [{'index': 0, 'id': 'call_m13_' + str(SEQ), 'type': 'function', 'function': {'name': action['tool'], 'arguments': json.dumps(action['args'])}}]})
            chunk({}, 'tool_calls')
        else:
            chunk({'role': 'assistant', 'content': action['text']}); chunk({}, 'stop')
        self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()

if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--port', type=int, required=True); parser.add_argument('--log', required=True)
    args = parser.parse_args(); LOG = args.log
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()
