"""Inspect the customer's OpenAPI contract without guessing ERP payloads."""
import json

def inspect_contract(content):
    if not isinstance(content,str) or len(content)>5_000_000:raise ValueError('Contrato JSON requerido; máximo 5 MB')
    try:doc=json.loads(content)
    except (ValueError,TypeError):raise ValueError('El archivo no contiene JSON válido')
    if not isinstance(doc,dict) or not (str(doc.get('openapi','')).startswith('3.') or doc.get('swagger')=='2.0') or not isinstance(doc.get('paths'),dict):raise ValueError('Se requiere un contrato OpenAPI 3 o Swagger 2 con paths')
    info=doc.get('info',{})
    components=doc.get('components',{})
    if not isinstance(info,dict) or not isinstance(components,dict):raise ValueError('info y components deben ser objetos JSON')
    operations=[]
    for path,item in doc['paths'].items():
        if not isinstance(path,str) or not path.startswith('/') or not isinstance(item,dict):continue
        for method,operation in item.items():
            if method not in ('get','post','put','patch','delete') or not isinstance(operation,dict):continue
            shared=item.get('parameters',[]);specific=operation.get('parameters',[]);body=operation.get('requestBody',{})
            if not isinstance(shared,list) or not isinstance(specific,list) or not isinstance(body,dict):raise ValueError('Parámetros y cuerpo de la operación no válidos')
            parameters=shared+specific
            required=[dict(name=str(p.get('name',''))[:100],location=str(p.get('in',''))[:30]) for p in parameters if isinstance(p,dict) and p.get('required')]
            operations.append(dict(method=method.upper(),path=path[:300],summary=str(operation.get('summary',''))[:300],required=required,request_body_required=bool(body.get('required'))))
    schemes=components.get('securitySchemes',doc.get('securityDefinitions',{}))
    if not isinstance(schemes,dict):raise ValueError('La definición de autenticación debe ser un objeto JSON')
    security=[dict(id=str(k)[:100],type=str(v.get('type',''))[:30],scheme=str(v.get('scheme',''))[:30],header=str(v.get('name',''))[:100],location=str(v.get('in',''))[:30]) for k,v in schemes.items() if isinstance(v,dict)]
    return dict(title=str(info.get('title','API de la empresa'))[:150],version=str(info.get('version',''))[:80],operations=operations[:500],operation_count=len(operations),security=security,
                note='Contrato inspeccionado; el mapeo documental y la compatibilidad con la licencia deben validarse con Softland. No se envían solicitudes al importar este archivo.')
