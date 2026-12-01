"""Read-only diagnostic of one SKU, its source balance and WMS commitments."""
import json
import sqlite3
import sys
import argparse
from pathlib import Path

root=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('code',help='Código exacto del maestro')
code=parser.parse_args().code
db=sqlite3.connect((root/'data'/'ingefix.db').as_uri()+'?mode=ro',uri=True,timeout=5)
db.row_factory=sqlite3.Row
product=db.execute('SELECT * FROM products WHERE code=?',(code,)).fetchone()
picks=[dict(r) for r in db.execute('SELECT l.*,p.status,p.reference FROM pick_lines l JOIN picks p ON p.id=l.order_id WHERE l.code=?',(code,))]
hold=db.execute('SELECT * FROM five_s WHERE code=?',(code,)).fetchone()
seed=json.loads((root/'data'/'seed.json').read_text(encoding='utf-8'))
print(json.dumps(dict(product=dict(product) if product else None,picks=picks,hold=dict(hold) if hold else None,source=next((p for p in seed['products'] if p['code']==code),None)),ensure_ascii=False,indent=2))
db.close()
