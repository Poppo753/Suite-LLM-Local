"""Synthetic document, real full pipeline through gateway, no external image."""
import base64
import io
import json
from pathlib import Path
import urllib.request
from PIL import Image, ImageDraw, ImageFont

image=Image.new('RGB',(800,600),'white')
draw=ImageDraw.Draw(image)
font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',38)
for y,text in [(170,'LOCAL OCR TEST'),(270,'Reference ORBITA 4729'),(370,'Total 42 euro')]:
    draw.text((100,y),text,font=font,fill='black')
out=io.BytesIO();image.save(out,format='PNG')
body={'model':'paddleocr-vl','image_base64':base64.b64encode(out.getvalue()).decode('ascii')}
req=urllib.request.Request('http://127.0.0.1:18000/v1/toolbox/run',data=json.dumps(body).encode(),
    headers={'Authorization':'Bearer EXAMPLE_LOCAL_KEY','Content-Type':'application/json'},method='POST')
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open(req,timeout=360) as response: payload=json.load(response)
pages=payload['result']['pages']
text='\n'.join(page['markdown'] for page in pages)
assert 'ORBITA' in text.upper() and '4729' in text and '42' in text,payload
assert all(p['model_settings']['use_doc_preprocessor'] and p['model_settings']['use_layout_detection'] for p in pages),payload
assert all(p['preprocessing'].get('use_doc_orientation_classify') and p['preprocessing'].get('use_doc_unwarping') for p in pages),payload
print('Full OCR pipeline PASS:',json.dumps(payload,ensure_ascii=False))
