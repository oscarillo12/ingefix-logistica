"""End-to-end picking QA using an isolated database; screenshots for review."""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import server
from playwright.sync_api import sync_playwright

def main():
    root=Path(__file__).resolve().parents[1];previous=server.DB
    with tempfile.TemporaryDirectory() as tmp:
        server.DB=Path(tmp)/'p1.db';server.initialize()
        code='2ABFESS11510M00';loc='TCO-R3-M06-N1-C3'
        with server.connect() as db:
            db.execute('UPDATE products SET erp_stock=10,reserved=0,location=? WHERE code=?',(loc,code))
        http=server.InventoryHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        url=f'http://127.0.0.1:{http.server_port}'
        try:
            with sync_playwright() as pw:
                installed=sorted((Path(os.environ.get('LOCALAPPDATA',''))/'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))
                browser=pw.chromium.launch(headless=True,**({'executable_path':str(installed[-1])} if installed else {}))
                page=browser.new_page(viewport={'width':1536,'height':1100});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.add_init_script("localStorage.setItem('ingefix-tour-v3','done')")
                page.goto(url+'/#warehouse');page.locator('#p1-canvas').wait_for();page.locator('.p1-live').wait_for()
                page.locator('#p1-search').fill(code);page.locator('[data-p1=product]').first.click()
                assert code in page.locator('#p1-detail').inner_text()
                assert page.locator('.p1-metrics article').nth(1).locator('b').inner_text()=='147'
                page.locator('[data-p1=location-label]').click();page.locator('#p1-label svg').wait_for()
                page.locator('[data-action=close-modal]').click()
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                page.evaluate('scrollTo(0,0)')
                page.screenshot(path=str(root/'artifacts'/'p1-bodega-3d.png'),full_page=True)
                # Click a rendered polygon to verify product picking in 3D.
                coords=page.evaluate("(()=>{const h=P1.scene.hits.find(h=>h.slot.code==='TCO-R3-M06-N1-C3');const r=document.querySelector('#p1-canvas').getBoundingClientRect();return [r.x+h.poly.reduce((a,p)=>a+p[0],0)/h.poly.length,r.y+h.poly.reduce((a,p)=>a+p[1],0)/h.poly.length]})()")
                page.mouse.click(*coords)
                page.locator('[data-p1=tab][data-tab=picking]').click();page.locator('[data-p1=new-order]').first.click()
                page.locator('#p1-new-order [name=reference]').fill('NV-COMISION-QA')
                page.locator('#p1-new-order input[name=code]').fill(code)
                page.locator('#p1-new-order [name=quantity]').fill('2')
                page.locator('#p1-new-order [name=operator]').fill('Demostración QA')
                page.locator('#p1-new-order [type=submit]').click();page.locator('#modal').wait_for(state='hidden')
                page.locator('[data-p1=scan]').wait_for()
                page.screenshot(path=str(root/'artifacts'/'p1-ruta-picking.png'),full_page=True)
                page.locator('[data-p1=scan]').click();page.locator('#p1-scan [name=location]').fill('WRONG')
                page.locator('#p1-scan [name=code]').fill(code);page.locator('#p1-scan [name=quantity]').fill('2')
                page.locator('#p1-scan [type=submit]').click();page.locator('.p1-form-error').filter(has_text='ubicación').wait_for()
                page.locator('#p1-scan [name=location]').fill(loc);page.locator('#p1-scan [type=submit]').click();page.locator('#modal').wait_for(state='hidden')
                page.locator('[data-p1=scan]').click();page.locator('#p1-scan [name=code]').fill('WRONG')
                page.locator('#p1-scan [type=submit]').click();page.locator('.p1-form-error').filter(has_text='Producto equivocado').wait_for()
                page.screenshot(path=str(root/'artifacts'/'p1-validacion-embalaje.png'))
                page.locator('#p1-scan [name=code]').fill(code);page.locator('#p1-scan [name=quantity]').fill('2')
                page.locator('#p1-scan [type=submit]').click();page.locator('#modal').wait_for(state='hidden')
                page.locator('[data-p1=dispatch]').click();page.locator('#p1-dispatch [type=submit]').click();page.locator('#modal').wait_for(state='hidden')
                page.locator('[data-p1=tab][data-tab=softland]').click();page.locator('td').filter(has_text='Pendiente de envío').wait_for()
                state=page.request.get(url+'/api/state').json();p=next(p for p in state['products'] if p['code']==code)
                assert p['wms_available']==8;assert p['erp_stock']==10;assert len(state['warehouse']['outbox'])==1
                # Confirm second browser receives polling updates.
                other=browser.new_page(viewport={'width':1440,'height':1000});other.add_init_script("localStorage.setItem('ingefix-tour-v3','done')")
                other.goto(url+'/#warehouse');other.locator('#p1-canvas').wait_for()
                first=other.evaluate('P1.updated?.getTime()||0')
                for attempt in range(30):
                    if other.evaluate('(P1.updated?.getTime()||0)>0 && S.warehouse.orders.length===1'):break
                    time.sleep(.5)
                assert other.evaluate('P1.updated.getTime()')>first
                mobile=browser.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True);mobile.on('pageerror',lambda e:errors.append(str(e)))
                mobile.add_init_script("localStorage.setItem('ingefix-tour-v3','done')")
                mobile.goto(url+'/bodega#warehouse');mobile.locator('#p1-canvas').wait_for()
                assert mobile.evaluate('document.documentElement.scrollWidth<=innerWidth')
                mobile.screenshot(path=str(root/'artifacts'/'p1-bodega-movil.png'),full_page=True)
                assert not errors,errors
                print(json.dumps(dict(ok=True,available=p['wms_available'],messages=len(state['warehouse']['outbox']),browser_errors=errors),ensure_ascii=False))
                browser.close()
        finally:http.shutdown();http.server_close();server.DB=previous

if __name__=='__main__':main()
