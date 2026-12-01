"""Smartphone demo remains isolated; real phone validates and dispatches once."""
import json
import os
import sys
import tempfile
import threading
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import server
from playwright.sync_api import sync_playwright

def main():
    root=Path(__file__).resolve().parents[1];previous=server.DB
    with tempfile.TemporaryDirectory() as tmp:
        server.DB=Path(tmp)/'phone.db';server.initialize();code='2ABFESS11510M00';location='TCO-R3-M06-N1-C3'
        with server.connect() as db:
            db.execute('UPDATE products SET erp_stock=10,reserved=0,location=? WHERE code=?',(location,code))
            order=server.mutate(db,'/api/warehouse/orders',dict(request_id=str(uuid.uuid4()),operator='QA',reference='NV-TELEFONO-QA',lines=[dict(code=code,quantity=2)]))['id']
        http=server.InventoryHTTPServer(('127.0.0.1',0),server.Handler);http.daemon_threads=False;threading.Thread(target=http.serve_forever,daemon=True).start();url=f'http://127.0.0.1:{http.server_port}'
        try:
            with sync_playwright() as pw:
                installed=sorted((Path(os.environ.get('LOCALAPPDATA',''))/'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))
                browser=pw.chromium.launch(headless=True,**({'executable_path':str(installed[-1])} if installed else {}))
                page=browser.new_page(viewport={'width':1440,'height':1000});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.add_init_script("localStorage.setItem('ingefix-tour-v3','done')")
                page.goto(url+'/#warehouse');page.locator('#wms-phone-launch').wait_for()
                page.locator('#wms-phone-launch').click();frame=page.frame_locator('#wms-phone-frame')
                frame.locator('.wms-mode.demo').wait_for();frame.locator('[data-wms=simulate-wrong]').click()
                frame.locator('.wms-message.error').filter(has_text='Producto incorrecto').wait_for()
                page.screenshot(path=str(root/'artifacts'/'wms-smartphone-error-demo.png'))
                for i in range(8):
                    if frame.locator('[data-wms=confirm]').count():break
                    frame.locator('[data-wms=simulate-correct]').click()
                    frame.locator('#wms-phone-scanner.reading').wait_for(state='hidden')
                    frame.locator('.wms-message.ok').wait_for()
                frame.locator('[data-wms=confirm]').click();frame.locator('.wms-confirmed').wait_for()
                page.screenshot(path=str(root/'artifacts'/'wms-smartphone-demo-confirmado.png'))
                state=page.request.get(url+'/api/state').json();real=next(o for o in state['warehouse']['orders'] if o['id']==order)
                assert real['status']=='picking';assert all(l['picked']==0 and l['packed']==0 for l in real['lines']);assert len(state['warehouse']['outbox'])==0
                frame.locator('[data-wms=view][data-view=verify]').click();frame.locator('[data-wms=simulate-verify]').click();frame.locator('.wms-step-label').filter(has_text='PRODUCTO RECONOCIDO').wait_for()
                page.locator('[data-action=close-modal]').click();page.locator('#modal').wait_for(state='hidden')
                page.locator('.p1-tabs [data-tab=picking]').click();page.locator('[data-wms=preview-real]').click()
                frame=page.frame_locator('#wms-phone-frame');frame.locator('.wms-mode.real').wait_for()
                assert frame.locator('[data-wms=simulate-correct]').count()==0
                frame.locator('#wms-phone-scan [name=location]').fill(location)
                frame.locator('#wms-phone-scan [name=code]').fill(code)
                frame.locator('#wms-phone-scan [name=quantity]').fill('2')
                frame.locator('#wms-phone-scan [name=operator]').fill('Bodeguero QA')
                frame.locator('#wms-phone-scan [type=submit]').click()
                frame.locator('.wms-step-label').filter(has_text='VERIFICAR AL EMBALAR').wait_for()
                frame.locator('#wms-phone-scan [name=code]').fill(code)
                frame.locator('#wms-phone-scan [name=quantity]').fill('2')
                frame.locator('#wms-phone-scan [type=submit]').click();frame.locator('[data-wms=confirm]').wait_for()
                frame.locator('[data-wms=confirm]').click();frame.locator('.wms-confirmed').wait_for()
                page.screenshot(path=str(root/'artifacts'/'wms-smartphone-real-qa.png'))
                state=page.request.get(url+'/api/state').json();real=next(o for o in state['warehouse']['orders'] if o['id']==order)
                assert real['status']=='dispatched';assert len(state['warehouse']['outbox'])==1
                product=next(p for p in state['products'] if p['code']==code);assert product['erp_stock']==10 and product['wms_available']==8
                assert not errors,errors
                browser.close();print(json.dumps(dict(ok=True,demo_isolated=True,wrong_product_rejected=True,real_order_dispatched=True,outbox_events=1,errors=errors)))
        finally:http.shutdown();http.server_close();server.DB=previous

if __name__=='__main__':main()
