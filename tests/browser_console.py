"""Regression: valid unlocated SKU, ROP count task, product chart and contract UI."""
import json
import os
import sys
import tempfile
import threading
from datetime import date,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import server
from playwright.sync_api import sync_playwright

def main():
    root=Path(__file__).resolve().parents[1];previous=server.DB
    with tempfile.TemporaryDirectory() as tmp:
        server.DB=Path(tmp)/'console.db';server.initialize();code='2ABFESS11510M00';loc='TCO-R3-M06-N1-C3'
        with server.connect() as db:
            db.execute("UPDATE products SET location='',outbound=NULL")
            db.execute('DELETE FROM daily')
            db.execute('UPDATE products SET erp_stock=6,outbound=56,reserved=0 WHERE code=?',(code,))
            for i in range(56):db.execute('INSERT INTO daily VALUES(?,?,?)',(code,(date.today()-timedelta(days=55-i)).isoformat(),1))
            settings=dict(server.DEFAULT_SETTINGS,planning_confirmed=True,period_confirmed=True,period_days=56,lead_days=4,buffer_days=1,review_days=3)
            db.execute('UPDATE settings SET body=? WHERE id=1',(json.dumps(settings),))
        http=server.InventoryHTTPServer(('127.0.0.1',0),server.Handler);threading.Thread(target=http.serve_forever,daemon=True).start();url=f'http://127.0.0.1:{http.server_port}'
        try:
            with sync_playwright() as pw:
                installed=sorted((Path(os.environ.get('LOCALAPPDATA',''))/'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))
                browser=pw.chromium.launch(headless=True,**({'executable_path':str(installed[-1])} if installed else {}))
                page=browser.new_page(viewport={'width':1536,'height':1100});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.add_init_script("localStorage.setItem('ingefix-tour-v3','done')")
                page.goto(url);page.locator('#p1-canvas').wait_for();assert page.url.endswith('#warehouse')
                assert page.locator('.p2-task.warning').count()==1
                page.locator('[data-p1=new-order]').first.click()
                assert page.locator('#p1-new-order select[name=code]').count()==0
                assert page.locator('#p2-skus option').count()==660
                page.locator('#p1-new-order [name=reference]').fill('NV-REGRESION-VALIDO')
                page.locator('#p1-new-order [name=code]').fill('UNKNOWN')
                page.locator('.p2-line-state').filter(has_text='Código no encontrado').wait_for()
                page.locator('#p1-new-order [name=code]').fill(code.lower())
                page.locator('#p1-new-order [name=code]').press('Enter')
                page.locator('.p2-recognized').filter(has_text='Código reconocido').wait_for()
                page.locator('#p1-new-order [name=quantity]').fill('2')
                page.locator('#p1-new-order [name=location]').select_option(loc)
                page.locator('#p1-new-order [name=location_confirmed]').check()
                page.locator('#p1-new-order [name=operator]').fill('Bodeguero QA')
                page.screenshot(path=str(root/'artifacts'/'p2-pedido-codigo-valido.png'))
                page.locator('#p1-new-order [type=submit]').click();page.locator('#modal').wait_for(state='hidden')
                page.locator('[data-p1=scan]').wait_for()
                state=page.request.get(url+'/api/state').json();p=next(p for p in state['products'] if p['code']==code)
                assert p['wms_available']==4;assert p['location']==loc
                task=next(t for t in state['warehouse']['count_tasks'] if t['status']=='pending');assert task['severity']=='critical'
                page.locator('.p1-tabs [data-p1=tab][data-tab=tasks]').click();page.locator('.p2-task.critical').wait_for()
                page.locator('[data-p1=assign-count]').click();page.locator('#p1-count-task [type=submit]').click();page.locator('#modal').wait_for(state='hidden')
                page.locator('[data-p1=task-count]').first.click();page.locator('#count-form [name=quantity]').fill('6')
                page.locator('#count-form [type=submit]').click();page.locator('#modal').wait_for(state='hidden')
                state=page.request.get(url+'/api/state').json();assert next(t for t in state['warehouse']['count_tasks'] if t['id']==task['id'])['status']=='counted'
                assert next(p for p in state['products'] if p['code']==code)['erp_stock']==6
                assert any(json.loads(e['payload'])['type']=='inventory.count.completed' for e in state['warehouse']['outbox'])
                page.locator('#nav [data-page=replenish]').click();page.locator('#rop-product').select_option(code)
                page.locator('#p2-rop-timeline').wait_for();aria=page.locator('#p2-rop-timeline').get_attribute('aria-label')
                assert 'ROP 5' in aria and 'posición registrada 4' in aria
                page.locator('#p2-product-rop-chart').screenshot(path=str(root/'artifacts'/'p2-rop-por-producto.png'))
                with page.expect_download() as info:page.locator('[data-p1=export-rop-chart]').click()
                assert info.value.suggested_filename.endswith('.svg')
                info.value.save_as(str(root/'artifacts'/'p2-rop-por-producto.svg'))
                other=next(p['code'] for p in state['products'] if p['code']!=code)
                page.locator('#rop-product').select_option(other)
                assert page.locator('#p2-rop-timeline').count()==0
                page.locator('#nav [data-page=warehouse]').click();page.locator('[data-p1=tab][data-tab=analytics]').click()
                assert page.locator('.p2-chart-grid svg').count()>=3
                page.evaluate('scrollTo(0,0)');page.screenshot(path=str(root/'artifacts'/'p2-graficas-wms.png'),full_page=True)
                page.locator('[data-p1=tab][data-tab=softland]').click()
                contract=dict(openapi='3.0.1',info=dict(title='Contrato de prueba TI',version='1'),paths={'/stock':{'get':dict(summary='Consultar saldo')}})
                page.locator('#p2-contract-file').set_input_files(dict(name='openapi-qa.json',mimeType='application/json',buffer=json.dumps(contract).encode()))
                page.locator('h2').filter(has_text='Contrato API inspeccionado').wait_for()
                mobile=browser.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True);mobile.add_init_script("localStorage.setItem('ingefix-tour-v3','done')");mobile.on('pageerror',lambda e:errors.append(str(e)))
                mobile.goto(url+'/bodega');mobile.locator('#p1-canvas').wait_for();assert mobile.evaluate('document.documentElement.scrollWidth<=innerWidth')
                mobile.screenshot(path=str(root/'artifacts'/'p2-console-movil.png'),full_page=True)
                assert not errors,errors
                print(json.dumps(dict(ok=True,unlocated_sku_order=True,rop_task_counted=True,per_product_chart=True,contract_inspected=True,errors=errors)))
                browser.close()
        finally:http.shutdown();http.server_close();server.DB=previous

if __name__=='__main__':main()
