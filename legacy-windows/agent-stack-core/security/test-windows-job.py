"""Real Windows process-lifetime test; no model or user service is touched."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from windows_job import contain_current_process

if len(sys.argv)>1:
    contain_current_process()
    child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],creationflags=subprocess.CREATE_NO_WINDOW)
    Path(sys.argv[1]).write_text(json.dumps({'parent':os.getpid(),'child':child.pid}))
    time.sleep(60)
else:
    with tempfile.TemporaryDirectory(prefix='job-test-',dir=Path(__file__).parent) as tmp:
        state=Path(tmp)/'state.json'
        parent=subprocess.Popen([sys.executable,'-B',__file__,str(state)],creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline=time.monotonic()+10
            while not state.exists() and time.monotonic()<deadline:
                if parent.poll() is not None:raise RuntimeError('Job parent failed')
                time.sleep(.1)
            ids=json.loads(state.read_text())
            # Kill the process which owns the Job, not a possibly separate venv launcher.
            subprocess.run(['taskkill','/PID',str(ids['parent']),'/F'],check=True,capture_output=True)
            parent.wait(timeout=10)
            import ctypes
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.OpenProcess.restype=ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32]
            kernel.CloseHandle.argtypes=[ctypes.c_void_p]
            handle=kernel.OpenProcess(0x100000,False,ids['child'])
            if handle:
                assert kernel.WaitForSingleObject(handle,10000)==0,'Child survived parent crash'
                kernel.CloseHandle(handle)
            print('Windows Job parent-crash cleanup PASS')
        finally:
            if parent.poll() is None:parent.kill()
