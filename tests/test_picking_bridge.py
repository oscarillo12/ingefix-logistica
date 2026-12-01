import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
from send_picking import deliver

class BridgeTests(unittest.TestCase):
    def test_delivery_validates_ack_and_preserves_idempotency_key(self):
        seen=[]
        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                seen.append((self.headers['Idempotency-Key'],self.headers['Authorization'],body))
                self.send_response(200);self.end_headers()
                self.wfile.write(json.dumps(dict(event_id=body['event_id'],receipt='RECEIPT-QA')).encode())
            def log_message(self,*args):pass
        http=HTTPServer(('127.0.0.1',0),Receiver)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            event=dict(id='EVENT-QA',payload=json.dumps(dict(event_id='EVENT-QA',lines=[dict(code='QA',quantity=2)])))
            for _ in range(2):self.assertEqual(deliver(f'http://127.0.0.1:{http.server_port}','test-token',event),'RECEIPT-QA')
            self.assertEqual(seen[0],seen[1]);self.assertEqual(seen[0][0],'EVENT-QA')
            self.assertEqual(seen[0][1],'Bearer test-token')
        finally:http.shutdown();http.server_close()
    def test_insecure_remote_endpoint_rejected_before_network_access(self):
        with self.assertRaises(ValueError):deliver('http://erp.example.invalid','test-token',dict(id='QA',payload='{}'))

if __name__=='__main__':unittest.main()
