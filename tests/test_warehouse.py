import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import server
import warehouse

class WarehouseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.previous=server.DB;server.DB=Path(self.tmp.name)/'test.db';server.initialize();self.db=server.connect()
        self.code='2ABFESS11510M00'
        self.db.execute('UPDATE products SET erp_stock=10,reserved=0,location=? WHERE code=?',('TCO-R3-M06-N1-C3',self.code))
        self.db.commit()
    def tearDown(self):
        self.db.close();server.DB=self.previous;self.tmp.cleanup()
    def call(self,action,**body):return server.mutate(self.db,'/api/warehouse/'+action,dict(operator='QA',**body))
    def product(self):return next(p for p in server.state(self.db)['products'] if p['code']==self.code)
    def order(self,qty=3,**extra):return self.call('orders',request_id=str(uuid.uuid4()),reference='NV-'+uuid.uuid4().hex,lines=[dict(code=self.code,quantity=qty)],**extra)['id']
    def scan(self,ident,stage,qty=3,**extra):return self.call('scan',id=ident,stage=stage,code=self.code,location='TCO-R3-M06-N1-C3',quantity=qty,request_id=str(uuid.uuid4()),**extra)
    def dispatch(self):
        ident=self.order();self.scan(ident,'picked');self.scan(ident,'packed');self.call('dispatch',id=ident);return ident
    def test_reservation_prevents_overselling_and_location_move(self):
        ident=self.order(8);self.assertEqual(self.product()['wms_available'],2)
        with self.assertRaises(ValueError):self.order(3)
        with self.assertRaises(ValueError):self.call('assign',code=self.code,location='TCO-R1-M01-N1-C1')
        with self.assertRaises(ValueError):server.mutate(self.db,'/api/locations',dict(code=self.code,location='otro'))
        self.call('cancel',id=ident);self.assertEqual(self.product()['wms_available'],10)
    def test_unknown_balance_location_and_duplicate_position_blocked(self):
        self.db.execute('UPDATE products SET erp_stock=NULL WHERE code=?',(self.code,))
        with self.assertRaises(ValueError):self.order()
        self.db.execute('UPDATE products SET erp_stock=10,location=NULL WHERE code=?',(self.code,))
        with self.assertRaises(ValueError):self.order()
        other=next(p for p in server.state(self.db)['products'] if p['code']!=self.code)
        self.call('assign',code=other['code'],location='TCO-R1-M01-N1-C1')
        with self.assertRaises(ValueError):self.call('assign',code=self.code,location='TCO-R1-M01-N1-C1')
    def test_zero_balance_error_explains_source_without_confusing_unknown(self):
        code='QUGOCA-0250004GPR'
        self.db.execute("UPDATE products SET erp_stock=0,reserved=0,location='' WHERE code=?",(code,))
        with self.assertRaisesRegex(ValueError,'disponible 0 UN.*2026-11-16'):
            self.call('orders',request_id=str(uuid.uuid4()),reference='NV-ZERO',lines=[dict(code=code,quantity=1)])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM picks').fetchone()[0],0)
        self.db.execute('UPDATE products SET erp_stock=NULL WHERE code=?',(code,))
        with self.assertRaisesRegex(ValueError,'saldo sin informar'):
            self.call('orders',request_id=str(uuid.uuid4()),reference='NV-UNKNOWN',lines=[dict(code=code,quantity=1)])
    def test_scanning_mismatch_excess_and_stage_order(self):
        ident=self.order()
        for body in [dict(code='WRONG',location='TCO-R3-M06-N1-C3',stage='picked'),dict(code=self.code,location='WRONG',stage='picked'),dict(code=self.code,stage='packed')]:
            with self.assertRaises(ValueError):self.call('scan',id=ident,request_id=str(uuid.uuid4()),quantity=1,**body)
        with self.assertRaises(ValueError):self.scan(ident,'picked',4)
        self.scan(ident,'picked')
        with self.assertRaises(ValueError):self.call('cancel',id=ident)
        with self.assertRaises(ValueError):self.call('dispatch',id=ident)
        self.scan(ident,'packed');self.call('dispatch',id=ident)
        with self.assertRaises(ValueError):self.scan(ident,'picked',1)
    def test_idempotent_order_scan_and_dispatch_durable_outbox(self):
        request=str(uuid.uuid4());body=dict(request_id=request,reference='NV-QA',lines=[dict(code=self.code,quantity=3)])
        ident=self.call('orders',**body)['id'];self.assertEqual(self.call('orders',**body)['id'],ident)
        scan=dict(request_id=str(uuid.uuid4()),id=ident,code=self.code,location=self.product()['location'],quantity=3,stage='picked')
        self.call('scan',**scan);self.call('scan',**scan);self.scan(ident,'packed')
        self.call('dispatch',id=ident);self.call('dispatch',id=ident);self.db.commit()
        self.assertEqual(self.product()['wms_available'],7);self.assertEqual(self.product()['erp_stock'],10)
        events=server.state(self.db)['warehouse']['outbox'];self.assertEqual(len(events),1)
        self.assertEqual(json.loads(events[0]['payload'])['lines'][0]['quantity'],3)
        self.call('outbox-ack',event_id=events[0]['id'],receipt='ERP-ACK-QA')
        self.assertEqual(self.product()['wms_available'],7)
        with server.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM softland_outbox').fetchone()[0],1)
    def test_5s_holds_and_restore(self):
        self.call('5s',code=self.code,status='separated',note='Sin uso / revisar')
        self.assertEqual(self.product()['wms_available'],0)
        with self.assertRaises(ValueError):self.order()
        self.call('5s',code=self.code,status='restored',note='Apto')
        ident=self.order()
        with self.assertRaises(ValueError):self.call('5s',code=self.code,status='separated',note='Retirar')
    def test_reconcile_requires_matching_movement_and_fresh_snapshot(self):
        ident=self.dispatch();order=self.db.execute('SELECT reference FROM picks WHERE id=?',(ident,)).fetchone()[0]
        day=server.date.today().isoformat()
        self.db.execute('INSERT INTO erp_movements VALUES(?,?,?,?,?,?,?)',('MOV-QA',self.code,day,0,3,order,'QA'))
        with self.assertRaises(ValueError):self.call('reconcile',id=ident,code=self.code,movement_id='MOV-QA')
        self.db.execute('UPDATE products SET snapshot_version=?,snapshot_at=?,erp_stock=7 WHERE code=?',('after-dispatch',day,self.code))
        self.call('reconcile',id=ident,code=self.code,movement_id='MOV-QA')
        self.assertEqual(self.product()['wms_available'],7)
    def test_route_and_slotting_reference_flexsim(self):
        self.assertEqual(len(warehouse.SLOTS),390)
        w=server.state(self.db)['warehouse'];self.assertEqual(len([o for o in w['layout']['propuesto']['objects'] if o['name'] in ('R1','R2','R3','R4')]),4)
        self.assertEqual(w['stats']['priority'],147)
        bycode={p['code']:p for p in server.state(self.db)['products']}
        for s in w['suggestions']:
            if bycode[s['code']]['abc']=='A' or bycode[s['code']]['priority_p1']:self.assertLessEqual(warehouse.SLOT_BY_CODE[s['location']]['level'],2)
        route=warehouse.route([dict(code=self.code,location=self.product()['location'])]);self.assertGreater(route['distance'],0)
        self.assertEqual(route['points'][0],route['points'][-1])
    def test_all_lines_validated_before_any_reservation(self):
        with self.assertRaises(ValueError):self.call('orders',request_id=str(uuid.uuid4()),reference='NV-ERROR',lines=[dict(code=self.code,quantity=2),dict(code='INVALID',quantity=1)])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM picks').fetchone()[0],0)
    def test_empty_location_released_only_after_verified_dispatch(self):
        ident=self.order(10);self.assertTrue(self.product()['location'])
        self.scan(ident,'picked',10);self.assertTrue(self.product()['location'])
        self.scan(ident,'packed',10);self.call('dispatch',id=ident)
        self.assertEqual(self.product()['location'],'');self.assertEqual(self.product()['wms_available'],0)
        self.assertEqual(self.product()['wms_stock'],0)
    def test_valid_unlocated_code_can_confirm_location_atomically_in_order(self):
        self.db.execute("UPDATE products SET location='' WHERE code=?",(self.code,))
        line=dict(code='  '+self.code.lower()+' ',quantity=2,location='TCO-R3-M06-N1-C3',location_confirmed=True)
        result=self.call('orders',request_id=str(uuid.uuid4()),reference='NV-UNLOCATED',lines=[line])
        self.assertEqual(self.product()['location'],line['location']);self.assertEqual(self.product()['wms_available'],8)
        self.assertTrue(result['id'].startswith('PK-'))
    def test_no_location_assigned_when_another_order_line_is_invalid(self):
        self.db.execute("UPDATE products SET location='' WHERE code=?",(self.code,))
        lines=[dict(code=self.code,quantity=2,location='TCO-R3-M06-N1-C3',location_confirmed=True),dict(code='INVALID',quantity=1)]
        with self.assertRaises(ValueError):self.call('orders',request_id=str(uuid.uuid4()),reference='NV-ATOMIC-LOCATION',lines=lines)
        self.assertEqual(self.product()['location'],'');self.assertEqual(self.product()['wms_available'],10)
    def setup_rop(self,stock=6):
        self.db.execute('DELETE FROM daily');self.db.execute('UPDATE products SET outbound=NULL')
        self.db.execute('UPDATE products SET outbound=30,erp_stock=? WHERE code=?',(stock,self.code))
        settings=dict(server.DEFAULT_SETTINGS,planning_confirmed=True,period_confirmed=True,period_days=30,lead_days=4,buffer_days=1,review_days=3)
        self.db.execute('UPDATE settings SET body=? WHERE id=1',(json.dumps(settings),))
    def test_rop_tasks_are_deduplicated_and_replace_stale_warning(self):
        self.setup_rop();a=server.state(self.db)['warehouse'];b=server.state(self.db)['warehouse']
        self.assertEqual(len(a['count_tasks']),1);self.assertEqual(a['count_tasks'],b['count_tasks'])
        self.assertEqual(a['count_tasks'][0]['severity'],'warning')
        self.db.execute('UPDATE products SET erp_stock=4 WHERE code=?',(self.code,))
        state=server.state(self.db)['warehouse'];active=[t for t in state['count_tasks'] if t['status']=='pending']
        self.assertEqual(len(active),1);self.assertEqual(active[0]['severity'],'critical')
        self.assertEqual(sum(e['status']=='pending' for e in state['outbox']),1)
        self.assertEqual(sum(e['status']=='superseded' for e in state['outbox']),1)
        self.db.execute('UPDATE products SET erp_stock=6 WHERE code=?',(self.code,))
        restored=server.state(self.db)['warehouse']
        active=[t for t in restored['count_tasks'] if t['status']=='pending']
        self.assertEqual(len(active),1);self.assertEqual(active[0]['severity'],'warning')
        self.assertEqual(len(restored['count_tasks']),2)
    def test_assign_and_complete_rop_task_without_adjusting_erp(self):
        self.setup_rop(stock=4);task=server.state(self.db)['warehouse']['count_tasks'][0]
        self.call('count-task',task_id=task['id'])
        p=self.product();request=str(uuid.uuid4())
        server.mutate(self.db,'/api/counts',dict(request_id=request,code=self.code,quantity=3,location=p['location'],operator='QA',reason='Por investigar',snapshot_version=p['snapshot_version'],task_id=task['id']))
        state=server.state(self.db);updated=next(t for t in state['warehouse']['count_tasks'] if t['id']==task['id'])
        self.assertEqual(updated['status'],'counted');self.assertEqual(updated['count_id'],request)
        self.assertEqual(self.product()['erp_stock'],4)
        events=[json.loads(e['payload']) for e in state['warehouse']['outbox'] if e['status']=='pending']
        self.assertEqual(len(events),1);self.assertEqual(events[0]['type'],'inventory.count.completed');self.assertFalse(events[0]['erp_adjustment'])
        self.assertEqual(len(state['warehouse']['count_tasks']),1)

if __name__=='__main__':unittest.main()
