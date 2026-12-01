"""Deliver durable picking messages to the company's configured ERP bridge.

The receiver MUST deduplicate the Idempotency-Key before creating ERP documents.
Configure INGEFIX_SOFTLAND_PICKING_URL and INGEFIX_SOFTLAND_PICKING_TOKEN.
No SQL writes are made to Softland.
"""
import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))

def deliver(url,token,event):
    target=urlparse(url)
    if target.scheme!='https' and not (target.scheme=='http' and target.hostname in ('localhost','127.0.0.1','::1')):
        raise ValueError('El puente ERP debe usar HTTPS (HTTP permitido solo en localhost)')
    request=urllib.request.Request(url,data=event['payload'].encode('utf-8'),method='POST',headers={
        'Content-Type':'application/json','Authorization':'Bearer '+token,'Idempotency-Key':event['id']})
    # Never forward credentials to a redirected destination.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):return None
    with urllib.request.build_opener(NoRedirect()).open(request,timeout=20) as response:
        receipt=json.loads(response.read(65536))
    if receipt.get('event_id')!=event['id'] or not isinstance(receipt.get('receipt'),str) or not receipt['receipt'].strip():
        raise ValueError('El puente no devolvió event_id y receipt válidos; mensaje conservado pendiente')
    return receipt['receipt']

def main():
    import server
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--send',action='store_true',help='Enviar mensajes pendientes al puente configurado')
    args=parser.parse_args()
    server.initialize()
    with server.LOCK,server.connect() as db:
        events=[dict(r) for r in db.execute("SELECT * FROM softland_outbox WHERE status='pending' ORDER BY created_at")]
    if not args.send:
        print(json.dumps(dict(pending=len(events),events=[e['id'] for e in events]),ensure_ascii=False));return
    url=os.environ.get('INGEFIX_SOFTLAND_PICKING_URL','');token=os.environ.get('INGEFIX_SOFTLAND_PICKING_TOKEN','')
    if not url or not token:raise SystemExit('Configure URL y token del puente Softland. No se envió ningún mensaje.')
    failed=0
    for event in events:
        try:
            receipt=deliver(url,token,event)
            with server.LOCK,server.connect() as db:
                server.mutate(db,'/api/warehouse/outbox-ack',dict(event_id=event['id'],receipt=receipt,operator='Puente Softland'))
            print(event['id']+': acuse guardado')
        except Exception:
            # Response bodies and exception URLs can contain secrets: do not print.
            failed+=1;print(event['id']+': sin acuse confirmado; permanece pendiente',file=sys.stderr)
    if failed:raise SystemExit(1)

if __name__=='__main__':main()
