import json
import sqlite3
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from adapters.multimodal.ui26_asr import ASRService

class LocalASRDiagnostics(unittest.TestCase):
    def run_case(self, message):
        conn=sqlite3.connect(':memory:');conn.row_factory=sqlite3.Row
        schema=Path(__file__).resolve().parents[3]/'core/assisthub_core/ui26_schema_asr.sql'
        conn.executescript(schema.read_text())
        binding=('p','profile','s');key='key'
        conn.execute('INSERT INTO ui26_asr_jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (*binding,key,'upload','draft',0,json.dumps({}),json.dumps({}),'attempt','task','prepared',0,'now'))
        calls=[]
        def executor(row,identity,*,resume):
            calls.append(resume)
            if not resume:raise ValueError(message)
            return dict(status='unknown',data=None,gaps=['submission_unknown'],evidence_refs=[],usage_refs=[],job_ref='attempt')
        service=ASRService(SimpleNamespace(conn=conn,_lock=threading.RLock()),None,executor)
        row=service._row(binding,key)
        first=service._execute('submit',binding,key,row,{})
        second=service._execute('submit',binding,key,service._row(binding,key),{})
        conn.close()
        return first,second,calls

    def test_specific_safe_error_and_unknown_replay(self):
        first,second,calls=self.run_case('local_transcript_timestamps_invalid')
        self.assertEqual(first['state'],'unknown')
        self.assertEqual(first['capability_result']['gaps'],['local_transcript_timestamps_invalid'])
        self.assertEqual(second['capability_result']['gaps'],['submission_unknown'])
        self.assertEqual(calls,[False,True])
    def test_arbitrary_exception_text_remains_private(self):
        first,_,_=self.run_case('/private/path provider secret')
        self.assertEqual(first['capability_result']['gaps'],['asr_execution_unknown'])
