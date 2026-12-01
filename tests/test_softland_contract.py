import json
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
from softland_contract import inspect_contract
from send_picking import endpoint_for
from unittest.mock import patch

class ContractTests(unittest.TestCase):
    def test_inspection_uses_provided_contract_and_excludes_example_secrets(self):
        doc=dict(openapi='3.0.1',info=dict(title='Softland empresa / QA',version='QA'),paths={'/api/stock':{'get':dict(summary='Stock',parameters=[dict(name='warehouse',**{'in':'query'},required=True,example='08')])}},components=dict(securitySchemes={'key':dict(type='apiKey',name='X-Company-Key',**{'in':'header'},example='SECRET-MUST-NOT-RETURN')}))
        result=inspect_contract(json.dumps(doc))
        self.assertEqual(result['operations'][0]['required'],[dict(name='warehouse',location='query')])
        self.assertEqual(result['security'][0]['header'],'X-Company-Key');self.assertNotIn('SECRET',json.dumps(result))
    def test_invalid_contract_rejected(self):
        for doc in ('not JSON','[]','{"paths":{}}'):
            with self.assertRaises(ValueError):inspect_contract(doc)
    def test_rop_warning_is_never_sent_to_picking_endpoint(self):
        with patch.dict('os.environ',dict(INGEFIX_SOFTLAND_PICKING_URL='https://picking.example',INGEFIX_SOFTLAND_PICKING_TOKEN='QA'),clear=True):
            self.assertEqual(endpoint_for(dict(payload=json.dumps(dict(type='inventory.rop.warning')))),('',''))
            self.assertEqual(endpoint_for(dict(payload=json.dumps(dict(type='picking.dispatched')))),('https://picking.example','QA'))

if __name__=='__main__':unittest.main()
