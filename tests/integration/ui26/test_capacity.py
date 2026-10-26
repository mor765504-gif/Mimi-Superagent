"""Material transport must carry the policy advertised by the actual host."""
import base64
from test_candidate import CandidateCase


class MaterialCapacity(CandidateCase):
    def test_upload_beyond_old_32mib_envelope_reaches_real_core(self):
        # 25 MiB original becomes >32 MiB in the actual JSON/base64 ingress.
        data=b'%PDF-1.4\n'+b'x'*(25*1024*1024)+b'\n%%EOF\n'
        body=dict(session_id='session-a',request_key='large-material',original_name='large.pdf',
                  declared_mime='application/pdf',content_base64=base64.b64encode(data).decode())
        receipt=self.ok('/api/features/attachments/upload',body)
        self.assertEqual(receipt['status'],'registered')
        self.assertEqual(receipt['bytes'],len(data))
        native=self.ok('/api/features/attachments/original?session_id=session-a&request_key=large-material')
        self.assertEqual(base64.b64decode(native['content_base64']),data)
