"""Transactional picking, location locks, packing and durable ERP outbox."""
import json
import uuid
from pathlib import Path

LAYOUT = json.loads((Path(__file__).resolve().parent/'warehouse-layout.json').read_text(encoding='utf-8'))

def initialize(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS picks(id TEXT PRIMARY KEY, request_id TEXT UNIQUE, reference TEXT UNIQUE, operator TEXT, status TEXT, created_at TEXT, closed_at TEXT);
    CREATE TABLE IF NOT EXISTS pick_lines(order_id TEXT, code TEXT, location TEXT, quantity REAL, picked REAL DEFAULT 0, packed REAL DEFAULT 0, snapshot_version TEXT, reconciled TEXT, PRIMARY KEY(order_id,code));
    CREATE TABLE IF NOT EXISTS pick_scans(request_id TEXT PRIMARY KEY, order_id TEXT, code TEXT, stage TEXT, quantity REAL, operator TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS softland_outbox(id TEXT PRIMARY KEY, order_id TEXT UNIQUE, payload TEXT, status TEXT, receipt TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS five_s(code TEXT PRIMARY KEY, status TEXT, operator TEXT, note TEXT, updated_at TEXT);
    ''')

def slots():
    out=[]
    for rack in LAYOUT['propuesto']['objects']:
        if rack['name'] not in ('R1','R2','R3','R4'):continue
        for bay in range(1,round(rack['sx'])+1):
            for level in range(1,6):
                for cell in range(1,4):
                    out.append(dict(code=f"TCO-{rack['name']}-M{bay:02}-N{level}-C{cell}",rack=rack['name'],bay=bay,level=level,cell=cell,
                                    x=rack['x']+bay-1+(cell-.5)/3,y=rack['y'],z=(level-.5)*1.1,
                                    access_y={'R1':5.2,'R2':5.8,'R3':9.2,'R4':9.8}[rack['name']]))
    return out

SLOTS=slots()
SLOT_BY_CODE={s['code']:s for s in SLOTS}

def adjustments(db):
    return {r['code']:r['q'] for r in db.execute("SELECT l.code,SUM(l.quantity) q FROM pick_lines l JOIN picks p ON p.id=l.order_id WHERE p.status IN ('picking','packing') OR (p.status='dispatched' AND l.reconciled IS NULL) GROUP BY l.code")}

def location_locked(db,code):
    return bool(db.execute("SELECT 1 FROM pick_lines l JOIN picks p ON p.id=l.order_id WHERE l.code=? AND p.status IN ('picking','packing')",(code,)).fetchone())

def route(lines):
    # Each aisle is reached from the right-hand longitudinal corridor.
    remaining=list(lines);ordered=[];current_y=9.235
    while remaining:
        line=min(remaining,key=lambda l:(abs(SLOT_BY_CODE[l['location']]['access_y']-current_y),-SLOT_BY_CODE[l['location']]['x']))
        remaining.remove(line);s=SLOT_BY_CODE[line['location']];current_y=s['access_y']
        ordered.append(dict(line,stop=len(ordered)+1,**{k:s[k] for k in ('x','y','z','access_y')}))
    points=[[9.6,9.235]]
    for l in ordered:points.extend([[9.6,l['access_y']],[l['x'],l['access_y']],[9.6,l['access_y']]])
    points.append([9.6,9.235])
    distance=sum(abs(a[0]-b[0])+abs(a[1]-b[1]) for a,b in zip(points,points[1:]))
    return dict(stops=ordered,points=points,distance=round(distance,1),method='Recorrido por pasillos y corredor lateral; confirmar transitabilidad en terreno')

def read_state(db,products):
    # P1's ergonomic target covers the 147 highest-outbound SKUs without
    # relabeling the existing cumulative-volume ABC classification.
    for p in products:
        p['priority_p1']=bool(p.get('volume_rank') and p['volume_rank']<=147 and (p['outbound'] or 0)>0)
    orders=[dict(r) for r in db.execute('SELECT * FROM picks ORDER BY created_at DESC')]
    for order in orders:
        order['lines']=[dict(r) for r in db.execute('SELECT * FROM pick_lines WHERE order_id=?',(order['id'],))]
        order['route']=route(order['lines'])
    occupied={p['location'] for p in products if p['location']}
    candidates=sorted((p for p in products if not p['location']),key=lambda p:(not p['priority_p1'],-(p['outbound'] or 0),p['code']))
    mesa=next(o for o in LAYOUT['propuesto']['objects'] if o['name']=='Mesa_Packing')
    free=sorted((s for s in SLOTS if s['code'] not in occupied),key=lambda s:(s['level']>2,abs(s['access_y']-mesa['y'])+abs(s['x']-mesa['x']),s['level'],s['code']))
    suggestions=[]
    for p in candidates:
        eligible=next((s for s in free if not (p['priority_p1'] or p['abc']=='A') or s['level']<=2),None)
        if eligible:
            suggestions.append(dict(code=p['code'],location=eligible['code']));free.remove(eligible)
    holds={r['code']:dict(r) for r in db.execute('SELECT * FROM five_s')}
    departed={r['code']:r['q'] for r in db.execute("SELECT l.code,SUM(l.quantity) q FROM pick_lines l JOIN picks p ON p.id=l.order_id WHERE p.status='dispatched' AND l.reconciled IS NULL GROUP BY l.code")}
    for p in products:
        p['wms_departed']=departed.get(p['code'],0)
        p['wms_stock']=p['erp_stock']-p['wms_departed'] if p['erp_stock'] is not None else None
        p['wms_available']=p['position']-p['in_transit'] if p['position'] is not None else None
        p['five_s']=holds.get(p['code'])
        if p['five_s'] and p['five_s']['status']!='restored':p['wms_available']=0 if p['wms_available'] is not None else None
    return dict(layout=LAYOUT,slots=SLOTS,orders=orders,suggestions=suggestions,
                outbox=[dict(r) for r in db.execute('SELECT * FROM softland_outbox ORDER BY created_at DESC')],
                inactive=[p['code'] for p in products if p['outbound']==0],
                stats=dict(a=sum(p['abc']=='A' for p in products),priority=sum(p['priority_p1'] for p in products),inactive=sum(p['outbound']==0 for p in products),located=sum(bool(p['location']) for p in products),capacity=len(SLOTS)))

def mutate(db,path,b,helpers,products):
    required,number,now,log=helpers
    op=required(b.get('operator'),'Responsable',80)
    bycode={p['code']:p for p in products}
    if path=='/api/warehouse/assign':
        code=required(b.get('code'),'SKU',100);loc=required(b.get('location'),'Ubicación',80)
        if code not in bycode or loc not in SLOT_BY_CODE:raise ValueError('Producto o ubicación codificada no válidos')
        if location_locked(db,code):raise ValueError('Ubicación bloqueada por un picking activo')
        if db.execute('SELECT 1 FROM products WHERE location=? AND code<>?',(loc,code)).fetchone():raise ValueError('La posición ya está ocupada por otro SKU')
        if (bycode[code]['abc']=='A' or bycode[code]['priority_p1']) and SLOT_BY_CODE[loc]['level']>2:raise ValueError('Clase A o prioridad P1: utilizar niveles 1 o 2')
        db.execute('UPDATE products SET location=? WHERE code=?',(loc,code));log(db,'Ubicación codificada',f'{code}: {loc}; {op}')
        return dict(ok=True)
    if path=='/api/warehouse/5s':
        code=required(b.get('code'),'SKU',100);status=b.get('status');note=required(b.get('note'),'Observación',1000)
        if code not in bycode or status not in ('separated','return_requested','restored'):raise ValueError('Producto o estado 5S no válido')
        if location_locked(db,code):raise ValueError('Hay un picking activo: resuelva el pedido antes de separar')
        db.execute('INSERT INTO five_s VALUES(?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET status=excluded.status,operator=excluded.operator,note=excluded.note,updated_at=excluded.updated_at',(code,status,op,note,now()))
        log(db,'5S',f'{code}: {status}; {note}; {op}');return dict(ok=True)
    if path=='/api/warehouse/orders':
        request=required(b.get('request_id'),'ID de operación',100)
        old=db.execute('SELECT id FROM picks WHERE request_id=?',(request,)).fetchone()
        if old:return dict(id=old[0],already_saved=True)
        ref=required(b.get('reference'),'Orden de pedido',100)
        if db.execute('SELECT 1 FROM picks WHERE reference=?',(ref,)).fetchone():raise ValueError('Esa orden de pedido ya existe')
        lines=b.get('lines')
        if not isinstance(lines,list) or not 1<=len(lines)<=200:raise ValueError('Agregue entre 1 y 200 productos')
        checked=[];seen=set()
        for line in lines:
            code=line.get('code');qty=number(line.get('quantity'),'Cantidad',.001)
            p=bycode.get(code)
            if not p or code in seen:raise ValueError('SKU desconocido o repetido')
            seen.add(code)
            if p['location'] not in SLOT_BY_CODE:raise ValueError(f'{code}: confirme una ubicación codificada en el plano')
            if p['wms_available'] is None or qty>p['wms_available']:raise ValueError(f'{code}: saldo disponible insuficiente o desconocido')
            checked.append((code,p['location'],qty,p['snapshot_version']))
        ident='PK-'+uuid.uuid4().hex[:10].upper()
        db.execute('INSERT INTO picks VALUES(?,?,?,?,?,?,NULL)',(ident,request,ref,op,'picking',now()))
        for code,loc,qty,version in checked:db.execute('INSERT INTO pick_lines(order_id,code,location,quantity,snapshot_version) VALUES(?,?,?,?,?)',(ident,code,loc,qty,version))
        log(db,'Picking emitido',f'{ident}: {ref}; {op}; stock reservado');return dict(id=ident)
    order=db.execute('SELECT * FROM picks WHERE id=?',(b.get('id'),)).fetchone()
    if path=='/api/warehouse/outbox-ack':
        event=db.execute('SELECT * FROM softland_outbox WHERE id=?',(b.get('event_id'),)).fetchone()
        if not event:raise ValueError('Mensaje no encontrado')
        receipt=required(b.get('receipt'),'Acuse del conector Softland',200)
        if event['status']=='acknowledged':return dict(ok=True,already_saved=True)
        db.execute("UPDATE softland_outbox SET status='acknowledged',receipt=? WHERE id=?",(receipt,event['id']))
        log(db,'Acuse Softland',f'{event["id"]}: {receipt}; {op}');return dict(ok=True)
    if not order:raise ValueError('Picking no encontrado')
    ident=order['id'];lines=[dict(r) for r in db.execute('SELECT * FROM pick_lines WHERE order_id=?',(ident,))]
    if path=='/api/warehouse/cancel':
        if order['status']=='cancelled':return dict(ok=True,already_saved=True)
        if order['status']!='picking' or any(l['picked'] for l in lines):raise ValueError('Solo puede cancelar antes de retirar productos; resuelva el retorno físico con el encargado')
        db.execute("UPDATE picks SET status='cancelled',closed_at=? WHERE id=?",(now(),ident));log(db,'Picking cancelado',f'{ident}; reserva liberada; {op}');return dict(ok=True)
    if path=='/api/warehouse/scan':
        request=required(b.get('request_id'),'ID de lectura',100)
        if db.execute('SELECT 1 FROM pick_scans WHERE request_id=?',(request,)).fetchone():return dict(ok=True,already_saved=True)
        stage=b.get('stage');code=required(b.get('code'),'Código escaneado',100)
        line=next((l for l in lines if l['code']==code),None)
        if not line:raise ValueError('Producto equivocado: no pertenece a este pedido')
        if stage not in ('picked','packed') or order['status'] not in ('picking','packing'):raise ValueError('Etapa o pedido no válido')
        if stage=='picked' and order['status']!='picking':raise ValueError('El pedido ya pasó a embalaje')
        if stage=='picked' and b.get('location')!=line['location']:raise ValueError('La ubicación escaneada no coincide con la ruta')
        if stage=='packed' and not all(l['picked']>=l['quantity'] for l in lines):raise ValueError('Complete el retiro de todos los productos antes de embalar')
        qty=number(b.get('quantity'),'Cantidad escaneada',.001)
        if line[stage]+qty>line['quantity']+.0000001:raise ValueError('La lectura supera la cantidad pedida')
        db.execute(f'UPDATE pick_lines SET {stage}={stage}+? WHERE order_id=? AND code=?',(qty,ident,code))
        db.execute('INSERT INTO pick_scans VALUES(?,?,?,?,?,?,?)',(request,ident,code,stage,qty,op,now()))
        if stage=='packed' or all(l['picked']+(qty if l['code']==code else 0)>=l['quantity'] for l in lines):db.execute("UPDATE picks SET status='packing' WHERE id=?",(ident,))
        log(db,'Escaneo picking',f'{ident}; {stage}; {code}; {qty:g}; {op}');return dict(ok=True)
    if path=='/api/warehouse/dispatch':
        if order['status']=='dispatched':return dict(ok=True,already_saved=True)
        if order['status']!='packing' or any(l['packed']<l['quantity'] for l in lines):raise ValueError('Escanee todos los productos al embalar antes de despachar')
        event='WMS-'+ident
        payload=dict(event_id=event,type='picking.dispatched',order_id=ident,reference=order['reference'],warehouse='08',operator=op,created_at=now(),lines=[dict(code=l['code'],quantity=l['quantity'],location=l['location']) for l in lines])
        for line in lines:
            db.execute('UPDATE pick_lines SET snapshot_version=? WHERE order_id=? AND code=?',(bycode[line['code']]['snapshot_version'],ident,line['code']))
            p=bycode[line['code']]
            if p['wms_stock'] is not None and abs(p['wms_stock']-line['quantity'])<.000001:
                db.execute("UPDATE products SET location='' WHERE code=?",(line['code'],))
                log(db,'Posición liberada por despacho',f'{line["location"]}; {line["code"]}; {ident}; {op}')
        db.execute("UPDATE picks SET status='dispatched',closed_at=? WHERE id=?",(now(),ident))
        db.execute('INSERT INTO softland_outbox VALUES(?,?,?,?,?,?)',(event,ident,json.dumps(payload,ensure_ascii=False),'pending',None,now()))
        log(db,'Despacho validado',f'{ident}; descuento WMS; mensaje {event} pendiente Softland; {op}');return dict(ok=True,event_id=event)
    if path=='/api/warehouse/reconcile':
        if order['status']!='dispatched':raise ValueError('Pedido aún no despachado')
        code=b.get('code');line=next((l for l in lines if l['code']==code),None)
        movement=db.execute('SELECT * FROM erp_movements WHERE id=?',(b.get('movement_id'),)).fetchone()
        if not line or not movement:raise ValueError('Línea o movimiento ERP no encontrado')
        if line['reconciled']:return dict(ok=True,already_saved=True)
        if db.execute('SELECT 1 FROM pick_lines WHERE reconciled=?',(movement['id'],)).fetchone():raise ValueError('Movimiento ya conciliado')
        p=bycode[code]
        if movement['code']!=code or movement['entry'] or abs(movement['exit']-line['quantity'])>.00001 or movement['document']!=order['reference']:raise ValueError('El movimiento no coincide con SKU, documento y cantidad')
        if p['snapshot_version']==line['snapshot_version'] or p['snapshot_at']<max(movement['day'],order['closed_at'][:10]):raise ValueError('Importe un saldo ERP actualizado que incluya el despacho antes de conciliar')
        db.execute('UPDATE pick_lines SET reconciled=? WHERE order_id=? AND code=?',(movement['id'],ident,code));log(db,'Despacho conciliado',f'{ident}; {code}; {movement["id"]}; {op}');return dict(ok=True)
    raise ValueError('Operación de bodega no soportada')
