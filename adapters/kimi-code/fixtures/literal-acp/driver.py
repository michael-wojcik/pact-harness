import json, os, select, subprocess, sys, time
from pathlib import Path
ROOT=Path(os.environ['PACT_ACP_ROOT'])
TARGET=json.loads(os.environ['PACT_ACP_TARGET'])
PR=TARGET['number']
KIMI=os.environ.get('PACT_ACP_KIMI','kimi')
ABORT=None
env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'HOME':str(ROOT/'home'),'KIMI_CODE_HOME':str(ROOT/'kimi-home'),'PACT_HOME':str(ROOT/'pact-home'),'CLAUDE_CONFIG_DIR':str(ROOT/'pact-home'),'TMPDIR':str(ROOT/'tmp'),'PYTHONDONTWRITEBYTECODE':'1','PYTHONNOUSERSITE':'1'}
proc=subprocess.Popen([KIMI,'acp'],cwd=ROOT/'target',env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1,start_new_session=True)
out=open(ROOT/'artifacts'/'acp-literal.jsonl','a')
def send(value):
    proc.stdin.write(json.dumps(value)+'\n'); proc.stdin.flush()
def read(timeout=300):
    ready,_,_=select.select([proc.stdout],[],[],timeout)
    if not ready: raise TimeoutError('ACP inactivity timeout')
    line=proc.stdout.readline()
    if not line: raise RuntimeError('ACP EOF: '+proc.stderr.read())
    out.write(line); out.flush()
    value=json.loads(line)
    update=value.get('params',{}).get('update',{})
    if update.get('sessionUpdate')=='agent_message_chunk':
        text=update.get('content',{}).get('text','')
        if text.startswith(('M13_ABORT_BOARD_ERROR','M4_LITERAL_BOOTSTRAP_DIRECTIVE_MISSING','M4_LITERAL_SESSION_CONTEXT_MISSING')):
            globals()['ABORT']=text
    return value
def wait_id(ident,timeout=300):
    deadline=time.time()+timeout
    while True:
        value=read(max(1,deadline-time.time()))
        if value.get('method') == 'fs/read_text_file':
            request_id=value['id']; path=Path(value['params']['path'])
            try: content=path.read_text(encoding='utf-8')
            except Exception as exc: send({'jsonrpc':'2.0','id':request_id,'error':{'code':-32603,'message':str(exc)}})
            else: send({'jsonrpc':'2.0','id':request_id,'result':{'content':content}})
            continue
        if value.get('id')==ident: return value
try:
    send({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':1,'clientCapabilities':{'fs':{'readTextFile':True,'writeTextFile':False}}}})
    wait_id(1,60)
    send({'jsonrpc':'2.0','id':2,'method':'session/new','params':{'cwd':str(ROOT/'target'),'mcpServers':[]}})
    response=wait_id(2,90); session=response['result']['sessionId']
    (ROOT/'artifacts'/'acp-session-id.txt').write_text(session+'\n')
    send({'jsonrpc':'2.0','id':3,'method':'session/prompt','params':{'sessionId':session,'prompt':[{'type':'text','text':'M13_RUN_PR'+str(PR)+'_REVIEW: Invoke the pact-harness peer-review skill and review only this PR at exact base/head using four serial fresh warm reviewers, board teachback/HANDOFF/acceptance/revision, then cold review and native resume re-check. Do not modify product code or PR state.'}]}})
    response=wait_id(3,1500)
    if 'error' in response: raise RuntimeError(response['error'])
    if ABORT: raise RuntimeError(ABORT)
    hook_log=ROOT/'artifacts'/'hooks.jsonl'
    failures=[json.loads(line) for line in hook_log.read_text().splitlines() if line.strip() and json.loads(line).get('hook_event_name')=='PostToolUseFailure'] if hook_log.exists() else []
    if failures and not TARGET.get('allow_test_failures'): raise RuntimeError('Unexpected PostToolUseFailure: '+str(len(failures)))
    send({'jsonrpc':'2.0','id':4,'method':'session/close','params':{'sessionId':session}})
    wait_id(4,60)
    proc.stdin.close(); proc.wait(timeout=30)
    print(json.dumps({'session':session,'returncode':proc.returncode,'prompt_stop':response.get('result',{}).get('stopReason')}))
except Exception as exc:
    print('M13_ACP_ERROR '+repr(exc),file=sys.stderr)
    proc.kill(); proc.wait(timeout=10)
    print(proc.stderr.read(),file=sys.stderr)
    raise
finally:
    out.close()
