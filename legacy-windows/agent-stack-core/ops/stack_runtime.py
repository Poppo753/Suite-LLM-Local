"""Fixed-service native Windows supervisor. No model-selected commands.

Only restarts exited processes; never kills a busy model for a slow response.
Nested Windows Jobs prevent an orphan model from surviving gateway failure.
All state/logs stay on F. This is lifetime management, not an OS sandbox.
"""
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'security'))
from windows_job import contain_current_process

STATE=Path('F:/AI/AgentStack/state/operations')
LOGS=Path('F:/AI/AgentStack/logs')
NODE='C:/Program Files/nodejs/node.exe'
OPENCLAW='F:/AI/Toolbox/Apps/OpenClaw-2026.8.2/node_modules/openclaw/openclaw.mjs'
RAG_PYTHON='F:/Dev/Python Envs/AgentStack/rag/Scripts/python.exe'
ROLES=('model-gateway','opendesign','openclaw','rag-indexer')
PORTS={'model-gateway':(18000,18001,18002),'opendesign':(7456,),'openclaw':(18789,),'rag-indexer':()}

def write_state(name,value):
    path=STATE/name;tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value,indent=2),encoding='utf-8');os.replace(tmp,path)

def occupied(port):
    with socket.socket() as probe:
        probe.settimeout(.3)
        return probe.connect_ex(('127.0.0.1',port))==0

def free_ports(role,timeout=15):
    deadline=time.monotonic()+timeout
    while any(occupied(p) for p in PORTS[role]):
        if time.monotonic()>=deadline:raise RuntimeError(f'{role}: occupied port; no process was killed')
        time.sleep(.25)

def model_health():
    req=urllib.request.Request('http://127.0.0.1:18000/health',headers={'Authorization':'Bearer EXAMPLE_LOCAL_KEY'})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=2) as response:return json.load(response)

def command(role):
    env=os.environ.copy()
    temp=Path('F:/AI/AgentStack/tmp');temp.mkdir(parents=True,exist_ok=True)
    env.update(TEMP=str(temp),TMP=str(temp),PYTHONUTF8='1')
    if role=='model-gateway':
        return [NODE,'src/gateway.ts','--config','config/models.windows.json'],PROJECT/'gateway',env
    if role=='openclaw':
        env['PATH']='C:/Program Files/Tailscale;'+env.get('PATH','')
        return [NODE,OPENCLAW,'gateway','run','--bind','loopback','--port','18789','--tailscale','off'],Path('C:/Users/USER/.openclaw/workspace'),env
    if role=='opendesign':
        base=Path('F:/AI/Toolbox/Apps/OpenDesign')
        env.update(ELECTRON_RUN_AS_NODE='1',OD_DATA_DIR='F:/AI/AgentStack/opendesign/agentstack/data',
            OD_INSTALLATION_DIR='F:/AI/AgentStack/opendesign/installation',OD_RESOURCE_ROOT=str(base/'resources/open-design'),
            OD_BIND_HOST='127.0.0.1',OD_PORT='7456',OPEN_DESIGN_VELA_TELEMETRY='0')
        return [str(base/'Open Design.exe'),str(base/'resources/app/prebundled/daemon/daemon-cli.mjs'),
            '--host','127.0.0.1','--port','7456','--no-open'],base,env
    if role=='rag-indexer':
        return [RAG_PYTHON,'-B','-u',str(PROJECT/'ops/rag_indexer.py')],PROJECT,env
    raise ValueError('Unknown fixed service')

def child(role):
    if role not in ROLES:raise ValueError('Unknown role')
    contain_current_process()  # Before spawn; failure cannot leave a child behind.
    free_ports(role)
    args,cwd,env=command(role)
    process=subprocess.Popen(args,cwd=cwd,env=env,stdin=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW)
    write_state(role+'.json',{'role':role,'wrapper_pid':os.getpid(),'pid':process.pid,'started':time.time()})
    code=process.wait()
    print(f'{role} exited with code {code}; Windows Job closes remaining descendants',flush=True)
    return code

def singleton():
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.argtypes=[ctypes.c_void_p,w.BOOL,w.LPCWSTR];kernel.CreateMutexW.restype=w.HANDLE
    kernel.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD]
    handle=kernel.CreateMutexW(None,False,'Local\\LocalAgentStackCore-20260903')
    if not handle:raise ctypes.WinError(ctypes.get_last_error())
    if kernel.WaitForSingleObject(handle,0) not in (0,0x80):raise RuntimeError('Stack supervisor already running')
    return handle

def supervise():
    mutex=singleton()  # Keep handle alive; owner death releases the lock.
    contain_current_process()
    for role in ROLES:free_ports(role,timeout=1)
    stopfile=STATE/'stop.request'
    if stopfile.exists():stopfile.unlink()  # Exact operator control file, never recursive.
    processes={};restarts={role:[] for role in ROLES};paused={}
    status={'supervisor_pid':os.getpid(),'started':time.time(),'services':{}}
    try:
        while not stopfile.exists():
            for role in ROLES:
                process=processes.get(role)
                if process and process.poll() is None:continue
                if role in paused:continue
                if process:
                    restarts[role]=[t for t in restarts[role] if time.time()-t<300]+[time.time()]
                    if len(restarts[role])>3:
                        paused[role]='More than3 failures in5minutes; inspect logs'
                        continue
                    # Child exit closes its own Job first; never restart on top of its old backend.
                    time.sleep(min(2**len(restarts[role]),8))
                try:
                    free_ports(role)
                    stamp=time.strftime('%Y%m%d-%H%M%S')
                    logfile=LOGS/f'{role}-managed-{stamp}.log'
                    with logfile.open('ab') as output:
                        launched=subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),'--child',role],
                            cwd=PROJECT,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW)
                    processes[role]=launched
                    status['services'][role]={'launcher_pid':launched.pid,'log':str(logfile),'restarts':len(restarts[role])}
                    print(f'Started {role}; launcher pid {launched.pid}',flush=True)
                except Exception as error:paused[role]=str(error)
            status.update(updated=time.time(),paused=paused)
            write_state('stack.json',status)
            time.sleep(1)
    finally:
        # All descendants belong to our Job. Killing each owned launcher tree
        # first gives a bounded graceful supervisor exit; Job remains fallback.
        for process in processes.values():
            if process.poll() is None:
                subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,timeout=20,check=False)
        status.update(stopped=time.time());write_state('stack.json',status)
    return 0

if __name__=='__main__':
    STATE.mkdir(parents=True,exist_ok=True);LOGS.mkdir(parents=True,exist_ok=True)
    if len(sys.argv)==3 and sys.argv[1]=='--child':sys.exit(child(sys.argv[2]))
    if len(sys.argv)==1:sys.exit(supervise())
    raise SystemExit('Usage: stack_runtime.py [--child model-gateway|opendesign|openclaw]')
