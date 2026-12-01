"""Read geometry from the supplied FlexSim 25.2 trees, preserving originals."""
import gzip
import hashlib
import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def extract(path):
    raw = path.read_bytes()
    tree = gzip.decompress(raw[raw.index(b'\x1f\x8b\x08\x00'):])
    nodes = list(re.finditer(rb'([A-Za-z][A-Za-z0-9_ ]{0,40})\x00@.{18}.{0,20}classes\x00', tree, re.S))
    result = []
    for index, node in enumerate(nodes):
        name = node.group(1).decode()
        if not (re.fullmatch(r'R[1-4]|Pillar\d+', name) or name in ('Mesa_Packing', 'Zona_Despacho', 'Puerta_Bodega', 'Puerta_Clientes', 'Porton','Pallets','Transpaleta','Productos_Colgados1','Productos_Colgados2')):
            continue
        end = nodes[index+1].start() if index+1 < len(nodes) else len(tree)
        values = {}
        for key in ('x','y','z','sx','sy','sz','rz'):
            token = ('spatial'+key).encode()+b'\0'
            pos = tree.find(token, node.start(), end)
            if pos < 0:
                raise ValueError(f'Missing {key}: {name}')
            values[key] = round(struct.unpack_from('<d', tree, pos+len(token))[0], 6)
        result.append(dict(name=name, **values))
    return dict(file=path.name, sha256=hashlib.sha256(raw).hexdigest(), format='FlexSim 25.2', objects=result)

if __name__ == '__main__':
    layout = {key: extract(ROOT/name) for key,name in [('actual','Ingefix_actual_oficial.fsm'),('propuesto','Ingefix_propuesto_oficial.fsm')]}
    layout['note'] = 'Transformaciones extraídas de los FSM originales. Subdivisión de posiciones propuesta: 3 casilleros por módulo de 1 m, 5 niveles; confirmar capacidad, accesos y medidas en terreno.'
    (ROOT/'app'/'warehouse-layout.json').write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Geometría exportada:', {k:len(layout[k]['objects']) for k in ('actual','propuesto')})
