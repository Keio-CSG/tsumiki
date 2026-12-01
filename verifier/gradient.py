"""Deterministic synthetic gate-offset gradient, not a silicon mismatch model.

Device locations are recovered from written GDS and the unmerged extracted
netlist. A series DC source shifts each device's internal gate. Equal-topology
devices are associated by physical terminal roots/W/L, never API metadata.
"""
import collections,hashlib,json,math
from pathlib import Path
from verifier.gds import Geometry
from verifier.verify import spice_devices,geometry_netmap

VERSION='gradient.gate_offset.2'
def channel_origin(channels):
    """Translation invariant; unaffected by routing, labels or empty bbox area."""
    if not channels:raise ValueError('MOS channels required for a gate gradient')
    total=sum(d['w']*d['l'] for d in channels)
    if not math.isfinite(total) or total<=0:raise ValueError('Finite positive MOS channel area required')
    return sum(d['x']*d['w']*d['l'] for d in channels)/total,sum(d['y']*d['w']*d['l'] for d in channels)/total
def _key(kind,w,l,nodes):
    return kind,round(w,4),round(l,4),nodes[1],tuple(sorted([nodes[0],nodes[2]])),nodes[3]

def inject(gds,extracted,ext_text,raw_to_reference,angle_degrees,gradient_v_per_um=.0001):
    if angle_degrees not in [0,90,180,270]:raise ValueError('Use four fixed gradient orientations')
    if not math.isfinite(gradient_v_per_um) or gradient_v_per_um<0:raise ValueError('Invalid gradient')
    geom=Geometry(gds);mapping=geometry_netmap(geom,ext_text,raw_to_reference)
    channels=collections.defaultdict(list)
    for d in geom.channels:
        nodes=[mapping.get(geom.name(r),geom.name(r)) for r in d['roots']]
        nodes.append(mapping.get(geom.name(d['body_root']),geom.name(d['body_root'])))
        channels[_key(d['kind'],d['w'],d['l'],nodes)].append((d['x'],d['y']))
    for points in channels.values():points.sort()
    # Explicitly require unmerged one-finger MOS instances. A merged nf/m device
    # would lose location information and is rejected rather than guessed.
    cx,cy=channel_origin(geom.channels)
    dx,dy={0:(1,0),90:(0,1),180:(-1,0),270:(0,-1)}[angle_degrees]
    lines=[];records=[];index=0
    for line in extracted.splitlines():
        p=line.split();mid=next((i for i,q in enumerate(p) if q.startswith('sky130_fd_pr__')),None)
        if not mid or 'fet' not in p[mid]:lines.append(line);continue
        ds,_=spice_devices('.subckt DUT\n'+line+'\n.ends DUT\n','DUT')
        if len(ds)!=1 or ds[0].get('nf',1)!=1 or ds[0].get('m',1)!=1:raise ValueError('Gradient requires unmerged extraction')
        d=ds[0];kind='pfet' if '__pfet_' in d['model'] else 'nfet'
        nodes=[raw_to_reference.get(n,n) for n in d['nets']]
        key=_key(kind,d['w'],d['l'],nodes)
        if not channels[key]:raise ValueError('Cannot associate extracted MOS with GDS channel: '+p[0])
        x,y=channels[key].pop(0);delta=gradient_v_per_um*((x-cx)*dx+(y-cy)*dy)
        gate=p[2];internal='GRAD_INTERNAL_'+str(index)
        if internal in extracted:raise ValueError('Gradient internal name collision')
        p[2]=internal;lines.extend([' '.join(p),f'VGRAD_{index} {gate} {internal} DC {delta:.12g}'])
        records.append({'instance':p[0],'x_um':x,'y_um':y,'gate':gate,'offset_V':delta});index+=1
    if not records or any(channels.values()):raise ValueError('Incomplete GDS/extracted MOS association')
    metadata={'version':VERSION,'synthetic_only':True,'angle_degrees':angle_degrees,
              'gradient_V_per_um':gradient_v_per_um,'coordinate_origin_um':[cx,cy],
              'origin_kind':'channel_area_weighted_centroid',
              'device_offsets':records,'input_sha256':hashlib.sha256(extracted.encode()).hexdigest()}
    return '\n'.join(lines)+'\n',metadata

def group_moments(points):
    """Analytic validation: CC cancels a linear gradient; AABB does not."""
    if not points:raise ValueError('No points')
    x=sum(p[0] for p in points)/len(points);y=sum(p[1] for p in points)/len(points)
    return {'centroid_um':[x,y],'second_moment_um2':sum((a-x)**2+(b-y)**2 for a,b in points)/len(points)}
