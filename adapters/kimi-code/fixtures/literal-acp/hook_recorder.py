import json,os,sys
payload=json.load(sys.stdin)
line=(json.dumps(payload)+'\n').encode()
fd=os.open(os.environ['PACT_HOOK_LOG'],os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
os.write(fd,line); os.close(fd)
