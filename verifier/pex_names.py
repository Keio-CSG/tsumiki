"""Canonical simulation names from verified GDS extraction correspondence.

Only alpha-renaming and subcircuit port reordering occur. This never merges nets,
adds GDS labels or uses model-generated metadata. Keep the original PEX immutable.
"""
import hashlib,re

def canonicalize(text,task,netmap):
    headers=re.findall(r'^\s*\.subckt\s+(\S+)\s+([^\n]+)',text,re.I|re.M)
    if len(headers)!=1:raise ValueError('Expected one flattened extracted top')
    top,ports=headers[0];ports=ports.split()
    mapped=[netmap.get(n,n) for n in ports]
    if set(mapped)!=set(task['ports']) or len(mapped)!=len(task['ports']):raise ValueError('Extracted top-port correspondence incomplete')
    # Verify injectivity on every actual node, including parasitic-only conductors.
    models={d['model'] for d in task.get('devices',[])}
    node_fields=[];allnodes=set(ports);logical_lines=[]
    for line in text.splitlines():
        if line.lstrip().startswith('+') and logical_lines:logical_lines[-1]+=' '+line.lstrip()[1:]
        else:logical_lines.append(line)
    for line in logical_lines:
        p=line.split()
        if not p:continue
        if p[0].startswith('*'):node_fields.append((p,[]));continue
        mid=next((i for i,q in enumerate(p) if q in models),None)
        if p[0][0].upper() in ['X','M'] and mid is None:raise ValueError('Extracted device model missing from fixed task specification')
        idx=list(range(1,mid)) if mid and p[0][0].upper() in ['X','M'] else [1,2] if p[0][0].upper() in ['C','R','V','I'] and len(p)>=4 else []
        allnodes.update(p[i] for i in idx);node_fields.append((p,idx))
    names={n:netmap.get(n,n) for n in allnodes};used={}
    for raw,n in names.items():
        if n in used and used[n]!=raw:raise ValueError('PEX name mapping would merge physical nets')
        used[n]=raw
    lines=[]
    for p,idx in node_fields:
        if p[0].lower()=='.subckt':lines.append('.subckt '+task['subckt']+' '+' '.join(task['ports']));continue
        if p[0].lower()=='.ends':lines.append('.ends '+task['subckt']);continue
        for i in idx:p[i]=names[p[i]]
        lines.append(' '.join(p))
    return '\n'.join(lines)+'\n',{'version':'pex.alpha_names.1','source_sha256':hashlib.sha256(text.encode()).hexdigest(),
                                'top_before':top,'top_after':task['subckt'],'node_mapping':names,'connections_changed':False}
