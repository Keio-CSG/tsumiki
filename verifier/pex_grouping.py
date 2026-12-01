"""Simulation-only restoration of fixed logical nf; raw M4 extraction is immutable.

Associate unmerged fingers through GDS terminals and local junction geometry.
Keep all parasitic C and aggregate explicit junction AD/AS/PD/PS. Never infer
logical nf from API metadata or silently change the task's transistor models.
"""
import collections,hashlib,math
import klayout.db as k
from verifier.gds import Geometry
from verifier.verify import geometry_netmap,spice_devices

def key(model,w,l,nodes):return model,round(w,4),round(l,4),nodes[1],tuple(sorted([nodes[0],nodes[2]])),nodes[3]
def value(v):
    result=float(v)
    if not math.isfinite(result):raise ValueError('Nonfinite device geometry')
    return result

def restore(gds,text,ext_text,netmap,task):
    specs=collections.defaultdict(list)
    for d in task['devices']:
        if d['kind'] in ['nfet','pfet']:
            specs[key(d['model'],d['w'],d['l'],d['nets'])].extend([d]*d.get('m',1))
    needed={q for q,ds in specs.items() if any(d.get('nf',1)>1 for d in ds)}
    meta={'version':'PEX.logical_nf.1.draft','source_sha256':hashlib.sha256(text.encode()).hexdigest(),'raw_M4_extraction_changed':False,'groups':[]}
    if not needed:meta['method']='identity: fixed task contains only nf=1 logical devices';return text,meta
    geom=Geometry(gds);names=geometry_netmap(geom,ext_text,netmap)
    def name(root):return names.get(geom.name(root),geom.name(root))
    incidence=collections.Counter(i for d in geom.channels for i in d['diff_nodes'])
    channels=collections.defaultdict(list)
    for d in geom.channels:
        nodes=[name(r) for r in d['roots']]+[name(d['body_root'])]
        core=k.Region(k.Box(*d['bbox']));lvt=not (core&geom.r(125,44)).is_empty();hvt=d['kind']=='pfet' and not (core&geom.r(78,44)).is_empty()
        if lvt and hvt:raise ValueError('Ambiguous threshold implant markers')
        model='sky130_fd_pr__'+d['kind']+'_01v8'+('_lvt' if lvt else '_hvt' if hvt else '')
        q=key(model,d['w'],d['l'],nodes)
        if q not in needed:continue
        reference=specs[q][0];drain,source=reference['nets'][0],reference['nets'][2]
        if nodes[0]==drain and nodes[2]==source:indices=d['diff_nodes']
        elif nodes[2]==drain and nodes[0]==source:indices=list(reversed(d['diff_nodes']))
        else:raise ValueError('Physical source/drain correspondence missing')
        geometry=[]
        for i in indices:
            poly=geom.nodes[i][1];geometry.extend([poly.area()*geom.scale**2/incidence[i],poly.perimeter()*geom.scale/incidence[i]])
        channels[q].append({'parent':d['active_parent'],'x':d['x'],'y':d['y'],'junctions':dict(zip(['ad','pd','as','ps'],geometry))})
    for ds in channels.values():ds.sort(key=lambda d:(d['parent'],d['x'],d['y']))
    retained=[];groups=collections.defaultdict(list);identifiers=set()
    for line in text.splitlines():
        words=line.split()
        if words:identifiers.add(words[0].lower())
        mid=next((i for i,w in enumerate(words) if w.startswith('sky130_fd_pr__')),None)
        if not mid or 'fet' not in words[mid]:retained.append(line);continue
        devices,_=spice_devices('.subckt DUT\n'+line+'\n.ends DUT\n','DUT')
        if len(devices)!=1 or devices[0]['nf']!=1 or devices[0]['m']!=1:raise ValueError('Requires unmerged one-finger extraction')
        d=devices[0];q=key(d['model'],d['w'],d['l'],d['nets'])
        if q not in needed:retained.append(line);continue
        props=dict(w.lower().split('=',1) for w in words[mid+1:] if '=' in w)
        if set(props)-{'w','l','ad','as','pd','ps','nf','m'}:raise ValueError('Unqualified device properties for nf restoration')
        if not {'ad','as','pd','ps'}<=set(props):raise ValueError('Missing extracted junction geometry')
        junction={p:value(props[p]) for p in ['ad','as','pd','ps']};reference=specs[q][0]
        if d['nets'][0]!=reference['nets'][0]:junction={**junction,'ad':junction['as'],'as':junction['ad'],'pd':junction['ps'],'ps':junction['pd']}
        matches=[(i,c) for i,c in enumerate(channels[q]) if all(abs(c['junctions'][p]-junction[p])<=.0005 for p in junction)]
        if not matches:raise ValueError('Unmerged junction geometry cannot be associated with GDS: '+words[0])
        i,channel=matches[0];channels[q].pop(i);groups[q,channel['parent']].append({'name':words[0],'junctions':junction,'x_um':channel['x'],'y_um':channel['y']})
    if any(channels.values()):raise ValueError('Incomplete physical finger association')
    actual=collections.defaultdict(list)
    for (q,parent),members in groups.items():actual[q].append(len(members))
    for q in needed:
        if sorted(actual[q])!=sorted(d.get('nf',1) for d in specs[q]):raise ValueError('Restoration disagrees with logical nf/m physical groups')
    replacements=[]
    for index,((q,parent),members) in enumerate(sorted(groups.items(),key=lambda item:str(item[0]))):
        reference=specs[q][0];nf=len(members);name='XTSUMIKI_NF_'+str(index)
        if name.lower() in identifiers:raise ValueError('Simulation instance name collision')
        totals={p:sum(d['junctions'][p] for d in members) for p in ['ad','as','pd','ps']}
        replacements.append(name+' '+' '.join(reference['nets'])+' '+reference['model']+f' w={reference["w"]*nf:.12g} l={reference["l"]:.12g} nf={nf} m=1 '+' '.join(f'{p}={v:.12g}' for p,v in totals.items()))
        meta['groups'].append({'instance':name,'nf':nf,'physical_active_parent':parent,'raw_instances':[d['name'] for d in members],'junction_totals':totals,'centroid_um':[sum(d['x_um'] for d in members)/nf,sum(d['y_um'] for d in members)/nf]})
    result=[];inserted=False
    for line in retained:
        if line.strip().lower().startswith('.ends'):
            if inserted:raise ValueError('One flattened simulation top required')
            result.extend(replacements);inserted=True
        result.append(line)
    if not inserted:raise ValueError('Simulation top missing')
    result='\n'.join(result)+'\n'
    def capacitors(s):return [line for line in s.splitlines() if line.split() and line.split()[0].upper().startswith('C')]
    if capacitors(text)!=capacitors(result):raise AssertionError('Parasitic capacitors changed')
    meta.update(method='GDS local junction geometry and exact physical nf groups; fixed source/drain orientation',parasitic_C_unchanged=True,simulation_sha256=hashlib.sha256(result.encode()).hexdigest())
    return result,meta
