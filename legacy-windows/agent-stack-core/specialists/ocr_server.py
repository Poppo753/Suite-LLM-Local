"""Full PaddleOCR-VL pipeline, exclusively owned by the single Model Gateway."""
import argparse
import base64
import hmac
import io
import json
import os
from pathlib import Path
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def load_pipeline(root):
    from paddleocr import PaddleOCRVL
    print('Loading full local OCR pipeline: orientation, unwarping, layout, VL',flush=True)
    return PaddleOCRVL(pipeline_version='v1.6',device='gpu:0',
        vl_rec_model_dir=str(root/'paddleocr-vl'),vl_rec_backend='native',
        layout_detection_model_dir=str(root/'paddle-layout'),
        doc_orientation_classify_model_dir=str(root/'paddle-orientation'),
        doc_unwarping_model_dir=str(root/'paddle-unwarping'),
        use_doc_orientation_classify=True,use_doc_unwarping=True,
        use_layout_detection=True,use_queues=False)

def source_images(body):
    from PIL import Image
    keys=set(body)-{'model'}
    if keys not in ({'image_base64'},{'pdf_base64'}):raise ValueError('Provide exactly one inline image or PDF')
    encoded=body[next(iter(keys))]
    if not isinstance(encoded,str) or len(encoded)>12_000_000:raise ValueError('Input size limit:9MB')
    raw=base64.b64decode(encoded,validate=True)
    if 'pdf_base64' in keys:
        import pypdfium2
        with pypdfium2.PdfDocument(raw) as document:
            if not 1<=len(document)<=5:raise ValueError('Initial PDF limit:1-5 pages')
            for page in document:
                width,height=page.get_size()
                if width*height*2.25>8_000_000:raise ValueError('PDF page too large at108dpi rendering')
                bitmap=page.render(scale=1.5)
                try:yield bitmap.to_pil().convert('RGB')
                finally:bitmap.close();page.close()
    else:
        with Image.open(io.BytesIO(raw)) as image:
            if image.width*image.height>8_000_000:raise ValueError('Image limit:8 megapixels')
            yield image.convert('RGB')

def run_task(pipeline, body):
    import numpy as np
    pages=[]
    for image in source_images(body):
        # Paddle receives OpenCV-style BGR. No user-controlled filesystem path.
        pixels=np.asarray(image)[:,:,::-1].copy()
        for result in pipeline.predict(pixels,max_new_tokens=2048):
            markdown=result.markdown['markdown_texts']
            pages.append({'markdown':markdown[:30000], 'truncated':len(markdown)>30000,
                          'model_settings':result['model_settings'],
                          'preprocessing':result.get('doc_preprocessor_res',{}).get('model_settings',{})})
    return {'pages':pages,'pipeline_version':'v1.6',
            'components':['paddle-orientation','paddle-unwarping','paddle-layout','paddleocr-vl']}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('-m',required=True);parser.add_argument('--alias',required=True)
    parser.add_argument('--host',choices=['127.0.0.1'],required=True)
    parser.add_argument('--port',type=int,required=True);parser.add_argument('--api-key',required=True)
    args=parser.parse_args()
    os.environ['HF_HUB_OFFLINE']='1';os.environ['HF_HUB_DISABLE_TELEMETRY']='1'
    os.environ['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK']='True'
    os.environ['FLAGS_allocator_strategy']='auto_growth'
    pipeline=load_pipeline(Path(args.m))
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
            if self.path=='/health':return self.reply(200,{'status':'ok','kind':'ocr'})
            if self.path=='/v1/models':return self.reply(200,{'data':[{'id':args.alias}]})
            return self.reply(404,{'error':'Unknown endpoint'})
        def do_POST(self):
            if not self.authorized():return self.reply(401,{'error':'Unauthorized'})
            if self.path!='/v1/toolbox/run':return self.reply(404,{'error':'Unknown endpoint'})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 1<=size<=13_000_000:raise ValueError('Invalid body size')
                body=json.loads(self.rfile.read(size))
                if not isinstance(body,dict) or body.get('model')!=args.alias:raise ValueError('Invalid model')
                with lock:result=run_task(pipeline,body)
                self.reply(200,{'model':args.alias,'result':result})
            except ValueError as error:self.reply(400,{'error':str(error)})
            except Exception as error:
                import traceback
                traceback.print_exc()
                self.reply(500,{'error':type(error).__name__+': '+str(error)})
    print('Ready full OCR pipeline on loopback',flush=True)
    ThreadingHTTPServer((args.host,args.port),Handler).serve_forever()

if __name__=='__main__':main()
