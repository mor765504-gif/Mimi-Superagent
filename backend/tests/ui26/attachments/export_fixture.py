"""Generate a full U10 WAV MaterialRef through real isolated Core adoption/registry.

Run from backend root with PYTHONPATH=core:. <runtime-python> this_script OUTPUT.
Output is a synthetic consumer fixture, not a grant to read any live material.
"""
import argparse
import base64
import io
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
import wave
from adapters.multimodal.ui26_materials import AttachmentMaterials
from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost

def export(output):
    memory=io.BytesIO()
    with wave.open(memory,'wb') as stream:
        stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(8000)
        stream.writeframes(b'\x00\x00'*80)
    raw=memory.getvalue()
    with tempfile.TemporaryDirectory() as directory:
        root=Path(directory).resolve();stage=root/'staging';stage.mkdir(mode=0o700)
        store=Store(root/'core.db',root/'blobs')
        try:
            sql=Path(__file__).resolve().parents[3]/'core/assisthub_core/ui26_schema_attachments.sql'
            store.conn.executescript(sql.read_text())
            with patch.dict(os.environ,{'ASSISTHUB_MATERIAL_STAGING_DIR':str(stage)}):host=CoreServiceHost(store,scopes={})
            service=AttachmentMaterials(host,registry_root=root/'registry',allowed_mimes=['audio/wav'])
            auth=dict(authenticated=True,principal='fixture-owner',profile='fixture',allowed_sessions=['fixture-session'])
            receipt=service.call('upload',dict(session_id='fixture-session',request_key='fixture-u10-audio',
                original_name='audio.wav',declared_mime='audio/wav',content_base64=base64.b64encode(raw).decode()),auth)
            if receipt['status']!='registered':raise RuntimeError(receipt)
            restored=service.call('original',dict(session_id='fixture-session',request_key='fixture-u10-audio'),auth)
            assert base64.b64decode(restored['content_base64'])==raw
            Path(output).write_text(json.dumps(dict(evidence_level='isolated-Core-generated-fixture',
                material_ref=receipt['material_ref'],content_base64=restored['content_base64']),indent=2)+'\n')
        finally:store.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output');args=parser.parse_args();export(args.output)
