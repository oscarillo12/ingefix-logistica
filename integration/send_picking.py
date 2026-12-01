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
from datetime import datetime, timezone, timedelta

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))

def endpoint_for(event):
    kind=json.loads(event['payload']).get('type','')
    prefix='INGEFIX_SOFTLAND_ALERT' if kind.startswith('inventory.') else 'INGEFIX_SOFTLAND_PICKING'
    return os.environ.get(prefix+'_URL',''),os.environ.get(prefix+'_TOKEN','')

def pending(db):
    stamp=datetime.now(timezone.utc).isoformat()
    result=[]
    for row in db.execute("SELECT o.* FROM softland_outbox o LEFT JOIN bridge_delivery d ON d.event_id=o.id WHERE o.status='pending' AND (d.next_attempt IS NULL OR d.next_attempt<=?) ORDER BY o.created_at",(stamp,)):
        event=dict(row);endpoint,token=endpoint_for(event)
        if endpoint and token:result.append(event)
        if len(result)>=50:break
    return result

def record_attempt(db,event,error=False):
    previous=db.execute('SELECT attempts FROM bridge_delivery WHERE event_id=?',(event['id'],)).fetchone()
    attempts=(previous[0] if previous else 0)+1;stamp=datetime.now(timezone.utc)
    retry=(stamp+timedelta(seconds=min(3600,10*2**min(attempts-1,9)))).isoformat() if error else None
    db.execute('INSERT INTO bridge_delivery VALUES(?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET attempts=excluded.attempts,last_attempt=excluded.last_attempt,next_attempt=excluded.next_attempt,last_error=excluded.last_error',(event['id'],attempts,stamp.isoformat(),retry,'Sin acuse válido; reintento programado' if error else None))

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
    failed=0
    for event in events:
        url,token=endpoint_for(event)
        if not url or not token:
            failed+=1;print(event['id']+': canal pendiente de configurar; no enviado');continue
        try:
            receipt=deliver(url,token,event)
            with server.LOCK,server.connect() as db:
                record_attempt(db,event)
                server.mutate(db,'/api/warehouse/outbox-ack',dict(event_id=event['id'],receipt=receipt,operator='Puente Softland'))
            print(event['id']+': acuse guardado')
        except Exception:
            # Response bodies and exception URLs can contain secrets: do not print.
            with server.LOCK,server.connect() as db:record_attempt(db,event,error=True)
            failed+=1;print(event['id']+': sin acuse confirmado; permanece pendiente',file=sys.stderr)
    if failed:raise SystemExit(1)

if __name__=='__main__':main()
