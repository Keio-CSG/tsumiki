"""Fixed SKY130 electrical convention: nf=1 finger models on both S and PEX.

Physical nf/m structure remains a separate immutable layout requirement. Preserve
original source netlists and expose this deterministic normalization explicitly.
"""
import hashlib,math
VERSION='sky130.electrical.single_finger.1.draft'
def canonicalize(text):
    if any(line.lstrip().startswith('+') for line in text.splitlines()):raise ValueError('Resolve SPICE continuations before canonical electrical normalization')
    lines=[];changes=[]
    for original in text.splitlines():
        words=original.split()
        if not words or words[0][0].upper() not in ['X','M']:lines.append(original);continue
        mid=next((i for i,q in enumerate(words) if q.startswith('sky130_fd_pr__') and 'fet' in q),None)
        if mid is None:lines.append(original);continue
        props={q.split('=',1)[0].lower():q.split('=',1)[1] for q in words[mid+1:] if '=' in q}
        nf=float(props.get('nf',1));multiple=float(props.get('m',1));width=float(props['w']);length=float(props['l'])
        if not all(math.isfinite(v) and v>0 for v in [nf,multiple,width,length]) or not nf.is_integer() or not multiple.is_integer():raise ValueError('Resolved positive numeric W/L and integer nf/m required')
        junctions={key:float(props[key]) for key in ['ad','as','pd','ps'] if key in props}
        if any(not math.isfinite(v) or v<0 for v in junctions.values()):raise ValueError('Junction area/perimeter must be finite and nonnegative')
        if nf==1:lines.append(original);continue
        wanted={'w':width/nf,'nf':1,'m':multiple*nf}
        # Original junction areas/perimeters, if explicit, are totals per
        # logical device. The parallel nf=1 model receives the per-finger mean.
        for key,value in junctions.items():wanted[key]=value/nf
        rewritten=words[:mid+1]+[q for q in words[mid+1:] if q.split('=',1)[0].lower() not in wanted]
        rewritten += [f'{key}={value:.12g}' for key,value in wanted.items()];lines.append(' '.join(rewritten))
        changes.append({'instance':words[0],'logical_nf':int(nf),'logical_m':int(multiple),'total_W_um':width,'electrical_W_um':width/nf,'electrical_nf':1,'electrical_m':int(multiple*nf)})
    out='\n'.join(lines)+'\n'
    return out,{'version':VERSION,'source_sha256':hashlib.sha256(text.encode()).hexdigest(),'electrical_sha256':hashlib.sha256(out.encode()).hexdigest(),'physical_nf_m_requirements_changed':False,'source_netlist_overwritten':False,'changes':changes}
