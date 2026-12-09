"""Fixed loopback JSON transport for a gateway-owned specialist process."""
import argparse
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def serve_model(load, run):
    parser=argparse.ArgumentParser()
    parser.add_argument('-m',required=True);parser.add_argument('--alias',required=True)
    parser.add_argument('--host',choices=['127.0.0.1'],required=True)
    parser.add_argument('--port',type=int,required=True);parser.add_argument('--api-key',required=True)
    args=parser.parse_args()
    for key in ('HF_HUB_OFFLINE','TRANSFORMERS_OFFLINE','HF_HUB_DISABLE_TELEMETRY'):os.environ[key]='1'
    model=load(args.m,args.alias)
    lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_args):pass
        def authorized(self):return hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+args.api_key)
        def reply(self,status,value):
            data=json.dumps(value,ensure_ascii=False).encode('utf-8')
            self.send_response(status);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data)));self.end_headers()
            try:self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError):pass
        def do_GET(self):
            if not self.authorized():return self.reply(401,{'error':'Unauthorized'})
            if self.path=='/health':return self.reply(200,{'status':'ok'})
            if self.path=='/v1/models':return self.reply(200,{'data':[{'id':args.alias}]})
            self.reply(404,{'error':'Unknown endpoint'})
        def do_POST(self):
            if not self.authorized():return self.reply(401,{'error':'Unauthorized'})
            if self.path!='/v1/toolbox/run':return self.reply(404,{'error':'Unknown endpoint'})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 1<=size<=13_000_000:raise ValueError('Invalid body size')
                body=json.loads(self.rfile.read(size))
                if not isinstance(body,dict) or body.get('model')!=args.alias:raise ValueError('Invalid model')
                with lock:result=run(model,args.alias,body)
                self.reply(200,{'model':args.alias,'result':result})
            except ValueError as error:self.reply(400,{'error':str(error)})
            except Exception as error:
                import traceback
                traceback.print_exc()
                self.reply(500,{'error':type(error).__name__+': '+str(error)})
    print(f'Ready: {args.alias} on loopback',flush=True)
    ThreadingHTTPServer((args.host,args.port),Handler).serve_forever()
