#!/usr/bin/env python3
"""Run private Node/PDF/media functionality probes, without changing global settings."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import wave
import tools


def pdf(path):
    stream=b'BT /F1 18 Tf 72 720 Td (Mimi Local PDF Check) Tj ET'
    objs=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    data=bytearray(b'%PDF-1.4\n');offsets=[0]
    for i,obj in enumerate(objs,1):offsets.append(len(data));data.extend(str(i).encode()+b' 0 obj\n'+obj+b'\nendobj\n')
    pos=len(data);data.extend(b'xref\n0 6\n0000000000 65535 f \n')
    for offset in offsets[1:]:data.extend(f'{offset:010d} 00000 n \n'.encode())
    data.extend(b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n'+str(pos).encode()+b'\n%%EOF\n');path.write_bytes(data)

def run(argv,env,input_data=None):
    return subprocess.run(argv,input=input_data,text=True,capture_output=True,env=env,timeout=30,check=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--home',required=True);parser.add_argument('--source',required=True);args=parser.parse_args()
    try:
        home=tools.private_home(args.home);status=tools.status(home);env={'HOME':str(Path.home()),'PATH':status['path']};results={}
        with tempfile.TemporaryDirectory(prefix='mimi-tools-check-') as tmp:
            root=Path(tmp)
            if 'pdftotext' in status['tools'] and 'pdfinfo' in status['tools']:
                file=root/'test.pdf';pdf(file);run(['pdfinfo',str(file)],env)
                text=run(['pdftotext',str(file),'-'],env).stdout
                if 'Mimi Local PDF Check' not in text:raise ValueError('pdf_text_mismatch')
                results['pdf']='pass'
            else:results['pdf']='missing'
            if 'ffmpeg' in status['tools']:
                output=root/'tone.wav';run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=440:duration=0.2','-y',str(output)],env)
                with wave.open(str(output),'rb') as f:
                    if f.getnframes()<=0:raise ValueError('wav_empty')
                results['ffmpeg']='pass'
            else:results['ffmpeg']='missing'
            if 'node' in status['tools']:
                script=Path(args.source)/'frontend/web/shared/genui/validate.mjs'
                content='Text\\n```mimi-ui\\n<Card title="real"><Slider name="h" value="2"/><Button turn="{h}">ok</Button></Card>\\n```'.replace('\\n','\n')
                def call(payload):return json.loads(run(['node',str(script)],env,json.dumps(payload)).stdout)
                p={'session_id':'s1','message_id':'m1','run_id':'r1','seq':1,'content':content}
                record=call({'operation':'event','event':{'name':'assistant.completed','payload':p}})
                record=call({'operation':'event','record':record,'event':{'name':'run.completed','payload':dict(p,seq=2)}})
                record=call({'operation':'event','record':record,'event':{'name':'chat:identity','payload':{'session_id':'s1','origin_session_id':'s1','run_id':'r1','stream_message_id':'m1','message_id':'native-42','role':'assistant','native_identity':'verified'}}})
                if not record['blocks'][0]['actions_enabled']:raise ValueError('genui_not_enabled')
                control={'session_id':'s1','message_id':'native-42','block_id':'ui_0','name':'h','value':3,'expected_version':0}
                updated=call({'operation':'control','record':record,'control':control})
                if updated['blocks'][0]['state']['h']!=3 or updated['blocks'][0]['state_revision']!=1:raise ValueError('genui_control_failed')
                results['node_genui_fixture']='pass'
            else:results['node_genui_fixture']='missing'
        print(json.dumps({'path':status['path'],'results':results},ensure_ascii=False));return 0 if results.get('node_genui_fixture')=='pass' and all(v in ('pass','missing') for v in results.values()) else 1
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
        print('Mimi tool check: '+str(error),file=sys.stderr);return 1
if __name__=='__main__':sys.exit(main())
