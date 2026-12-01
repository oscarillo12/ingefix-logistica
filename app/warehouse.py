"""Transactional picking, location locks, packing and durable ERP outbox."""
import json
import uuid
import hashlib
from datetime import datetime, timezone
from pathlib import Path

LAYOUT = json.loads((Path(__file__).resolve().parent/'warehouse-layout.json').read_text(encoding='utf-8'))

def initialize(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS picks(id TEXT PRIMARY KEY, request_id TEXT UNIQUE, reference TEXT UNIQUE, operator TEXT, status TEXT, created_at TEXT, closed_at TEXT);
    CREATE TABLE IF NOT EXISTS pick_lines(order_id TEXT, code TEXT, location TEXT, quantity REAL, picked REAL DEFAULT 0, packed REAL DEFAULT 0, snapshot_version TEXT, reconciled TEXT, PRIMARY KEY(order_id,code));
    CREATE TABLE IF NOT EXISTS pick_scans(request_id TEXT PRIMARY KEY, order_id TEXT, code TEXT, stage TEXT, quantity REAL, operator TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS softland_outbox(id TEXT PRIMARY KEY, order_id TEXT UNIQUE, payload TEXT, status TEXT, receipt TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS five_s(code TEXT PRIMARY KEY, status TEXT, operator TEXT, note TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS warehouse_count_tasks(id TEXT PRIMARY KEY,code TEXT,context TEXT UNIQUE,snapshot_version TEXT,severity TEXT,status TEXT,assignee TEXT,created_at TEXT,updated_at TEXT,count_id TEXT);
    CREATE TABLE IF NOT EXISTS softland_profile(id INTEGER PRIMARY KEY,body TEXT);
    CREATE TABLE IF NOT EXISTS bridge_delivery(event_id TEXT PRIMARY KEY,attempts INTEGER,last_attempt TEXT,next_attempt TEXT,last_error TEXT);
    CREATE INDEX IF NOT EXISTS warehouse_task_code_status ON warehouse_count_tasks(code,status);
    CREATE INDEX IF NOT EXISTS warehouse_outbox_status ON softland_outbox(status,created_at);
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

def sync_alert_tasks(db,products):
    """Create one durable in-app task and bridge event per inventory context."""
    stamp=datetime.now(timezone.utc).isoformat()
    for p in products:
        severity='critical' if p.get('wms_alert') else 'warning' if p.get('count_alert') else None
        context=hashlib.sha256(json.dumps([p['code'],p['snapshot_version'],p.get('position'),p.get('rop'),p.get('count_trigger')],sort_keys=True).encode()).hexdigest()
        obsolete=[r['id'] for r in db.execute("SELECT id FROM warehouse_count_tasks WHERE code=? AND status IN ('pending','assigned') AND (context<>? OR ? IS NULL)",(p['code'],context,severity))]
        for ident in obsolete:
            db.execute("UPDATE warehouse_count_tasks SET status=?,updated_at=? WHERE id=?",('superseded' if severity else 'resolved',stamp,ident))
            db.execute("UPDATE softland_outbox SET status='superseded' WHERE order_id=? AND status='pending'",('ALERT:'+ident,))
        if not severity:continue
        ident='CT-'+context[:16].upper()
        previous=db.execute('SELECT * FROM warehouse_count_tasks WHERE context=?',(context,)).fetchone()
        if previous:
            if previous['status'] in ('superseded','resolved'):
                db.execute("UPDATE warehouse_count_tasks SET status='pending',assignee='',updated_at=? WHERE id=?",(stamp,previous['id']))
                db.execute("UPDATE softland_outbox SET status='pending' WHERE order_id=? AND status='superseded'",('ALERT:'+previous['id'],))
            continue
        db.execute('INSERT INTO warehouse_count_tasks VALUES(?,?,?,?,?,?,?,?,?,NULL)',(ident,p['code'],context,p['snapshot_version'],severity,'pending','',stamp,stamp))
        event='WMS-ROP-'+ident
        payload=dict(schema='ingefix.wms.event/v1',event_id=event,type='inventory.rop.warning',task_id=ident,warehouse='08',code=p['code'],location=p['location'],severity=severity,position=p['position'],available=p['position']-p['in_transit'],rop=p['rop'],count_trigger=p['count_trigger'],snapshot_at=p['snapshot_at'],created_at=stamp,action='physical_count_required',erp_adjustment=False)
        db.execute('INSERT OR IGNORE INTO softland_outbox VALUES(?,?,?,?,?,?)',(event,'ALERT:'+ident,json.dumps(payload,ensure_ascii=False),'pending',None,stamp))

def complete_count_tasks(db,code,count_id,quantity,operator,stamp):
    for task in db.execute("SELECT * FROM warehouse_count_tasks WHERE code=? AND status IN ('pending','assigned')",(code,)).fetchall():
        db.execute("UPDATE warehouse_count_tasks SET status='counted',count_id=?,assignee=?,updated_at=? WHERE id=?",(count_id,operator,stamp,task['id']))
        db.execute("UPDATE softland_outbox SET status='superseded' WHERE order_id=? AND status='pending'",('ALERT:'+task['id'],))
        event='WMS-COUNT-'+task['id']
        payload=dict(schema='ingefix.wms.event/v1',event_id=event,type='inventory.count.completed',task_id=task['id'],count_id=count_id,code=code,quantity=quantity,operator=operator,warehouse='08',snapshot_version=task['snapshot_version'],created_at=stamp,erp_adjustment=False)
        db.execute('INSERT OR IGNORE INTO softland_outbox VALUES(?,?,?,?,?,?)',(event,'COUNT:'+task['id'],json.dumps(payload,ensure_ascii=False),'pending',None,stamp))

def adjustments(db):
    return {r['code']:r['q'] for r in db.execute("SELECT l.code,SUM(l.quantity) q FROM pick_lines l JOIN picks p ON p.id=l.order_id WHERE p.status IN ('picking','packing') OR (p.status='dispatched' AND l.reconciled IS NULL) GROUP BY l.code")}

def location_locked(db,code):
    return bool(db.execute("SELECT 1 FROM pick_lines l JOIN picks p ON p.id=l.order_id WHERE l.code=? AND p.status IN ('picking','packing')",(code,)).fetchone())

def availability_error(p,quantity):
    """Explain why a recognized SKU cannot be reserved; never invent a balance."""
    unit=p.get('unit') or 'unidades'
    source=p.get('snapshot_at') or 'fecha no informada'
    hold=p.get('five_s')
    if hold and hold['status']!='restored':
        return f"{p['code']}: producto bloqueado por revisión 5S. El encargado debe revisar su estado antes de preparar un pedido."
    available=p.get('wms_available')
    if available is None:
        return f"{p['code']}: saldo sin informar. Importe un saldo actualizado de Softland para la bodega 08; una ubicación o un conteo no crea existencias."
    if quantity>available:
        return f"{p['code']}: solicitas {quantity:g} {unit}; disponible {available:g} {unit} (saldo ERP {p['erp_stock']:g}, fuente {source}). Actualiza el saldo desde Softland; si falta una recepción, regístrala en el ERP e importa el saldo resultante."
    return None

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
    sync_alert_tasks(db,products)
    tasks=[dict(r) for r in db.execute("SELECT * FROM warehouse_count_tasks ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END,created_at DESC")]
    profile=db.execute('SELECT body FROM softland_profile WHERE id=1').fetchone()
    return dict(layout=LAYOUT,slots=SLOTS,orders=orders,suggestions=suggestions,
                count_tasks=tasks,softland_profile=json.loads(profile[0]) if profile else {},
                outbox=[dict(r) for r in db.execute('SELECT o.*,d.attempts,d.last_attempt,d.next_attempt,d.last_error FROM softland_outbox o LEFT JOIN bridge_delivery d ON d.event_id=o.id ORDER BY o.created_at DESC')],
                inactive=[p['code'] for p in products if p['outbound']==0],
                stats=dict(a=sum(p['abc']=='A' for p in products),priority=sum(p['priority_p1'] for p in products),inactive=sum(p['outbound']==0 for p in products),located=sum(bool(p['location']) for p in products),capacity=len(SLOTS)))

def mutate(db,path,b,helpers,products):
    required,number,now,log=helpers
    op=required(b.get('operator'),'Responsable',80)
    bycode={p['code']:p for p in products}
    if path=='/api/warehouse/count-task':
        task=db.execute('SELECT * FROM warehouse_count_tasks WHERE id=?',(b.get('task_id'),)).fetchone()
        if not task or task['status'] not in ('pending','assigned'):raise ValueError('Tarea cerrada o no encontrada; actualice la bodega')
        if task['assignee'] and task['assignee']!=op:raise ValueError('La tarea ya está asignada a '+task['assignee'])
        db.execute("UPDATE warehouse_count_tasks SET status='assigned',assignee=?,updated_at=? WHERE id=?",(op,now(),task['id']))
        log(db,'Conteo ROP asignado',f'{task["id"]}; {task["code"]}; {op}')
        return dict(ok=True)
    if path=='/api/warehouse/softland-profile':
        mode=b.get('mode')
        if mode not in ('wms_batch','api_bridge','read_only'):raise ValueError('Seleccione un mecanismo de integración')
        previous=db.execute('SELECT body FROM softland_profile WHERE id=1').fetchone()
        profile=dict(mode=mode,version=str(b.get('version','')).strip()[:100],contact=str(b.get('contact','')).strip()[:150],module=str(b.get('module','')).strip()[:150],notes=str(b.get('notes','')).strip()[:1000],operator=op,updated_at=now(),provider_confirmed=b.get('provider_confirmed') is True)
        if previous and json.loads(previous[0]).get('contract'):profile['contract']=json.loads(previous[0])['contract']
        if profile['provider_confirmed'] and not all(profile[k] for k in ('version','contact','module')):raise ValueError('Complete versión, contacto TI/proveedor y módulo antes de confirmar')
        db.execute('INSERT INTO softland_profile VALUES(1,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body',(json.dumps(profile,ensure_ascii=False),))
        log(db,'Perfil de integración Softland',f'{mode}; datos del proveedor registrados por {op}')
        return dict(ok=True)
    if path=='/api/warehouse/softland-contract':
        from softland_contract import inspect_contract
        contract=inspect_contract(b.get('content'))
        previous=db.execute('SELECT body FROM softland_profile WHERE id=1').fetchone()
        profile=json.loads(previous[0]) if previous else {}
        profile['contract']=contract
        db.execute('INSERT INTO softland_profile VALUES(1,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body',(json.dumps(profile,ensure_ascii=False),))
        log(db,'Contrato API inspeccionado',f'{contract["title"]}; {contract["operation_count"]} operaciones; {op}; sin envío a ERP')
        return dict(ok=True,contract=contract)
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
        checked=[];seen=set();new_locations={}
        for line in lines:
            if not isinstance(line,dict):raise ValueError('Cada línea debe indicar producto y cantidad')
            entered=required(line.get('code'),'Código de producto',100)
            code=next((c for c in bycode if c.casefold()==entered.casefold()),entered)
            qty=number(line.get('quantity'),'Cantidad',.001)
            p=bycode.get(code)
            if not p or code in seen:raise ValueError('SKU desconocido o repetido')
            seen.add(code)
            shortage=availability_error(p,qty)
            if shortage:raise ValueError(shortage)
            loc=p['location']
            if loc not in SLOT_BY_CODE:
                loc=line.get('location')
                if loc not in SLOT_BY_CODE or line.get('location_confirmed') is not True:raise ValueError(f'{code}: código reconocido; falta confirmar su ubicación física para crear la ruta')
                if (p['abc']=='A' or p['priority_p1']) and SLOT_BY_CODE[loc]['level']>2:raise ValueError(f'{code}: prioridad P1 requiere nivel 1 o 2')
                if location_locked(db,code):raise ValueError('Producto bloqueado por otro picking')
                if loc in new_locations.values() or db.execute('SELECT 1 FROM products WHERE location=? AND code<>?',(loc,code)).fetchone():raise ValueError('Una de las posiciones seleccionadas ya está ocupada')
                new_locations[code]=loc
            checked.append((code,loc,qty,p['snapshot_version']))
        ident='PK-'+uuid.uuid4().hex[:10].upper()
        for code,loc in new_locations.items():
            db.execute('UPDATE products SET location=? WHERE code=?',(loc,code))
            log(db,'Ubicación confirmada al emitir picking',f'{code}; {loc}; {op}')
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
