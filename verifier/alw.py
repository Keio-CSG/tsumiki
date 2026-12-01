"""ALW-style adapted score; GDS-derived geometry, fixed task manifest.
Not official ALW reimplementation: published task-specific parameters unavailable.
"""
import collections,hashlib,json,math,re
from pathlib import Path
import klayout.db as k
from verifier.gds import Geometry
from verifier.verify import geometry_netmap
from verifier.electrical import evaluate
VERSION='ALW_style.adapted.task_fixed_canonical.1'
PARAMS={'max_aspect':4.,'rho_min':.1,'rho_target':.6,'quality_weights':{'matching':.4,'routing':.45,'power':.15},'quality_targets':{'matching':.8,'routing':.8,'power':.9}}

from verifier.density import VERSION as DENSITY_VERSION, canonical_effective_area
DENSITY_POLICY = {'version': DENSITY_VERSION}

def effective_area(text):
 lines=[]
 for line in text.splitlines():
  if line.startswith('+') and lines:lines[-1]+=' '+line[1:]
  else:lines.append(line)
 total=0.;count=0
 for line in lines:
  p=line.split();mid=next((i for i,x in enumerate(p) if x.startswith('sky130_fd_pr__')),None)
  if not mid:continue
  props={x.split('=',1)[0].lower():x.split('=',1)[1] for x in p[mid+1:] if '=' in x}
  def val(key,default=0.):
   try:return float(props.get(key,default))
   except (ValueError,TypeError):return float('nan')
  fixed_width=0.
  if '__res_high_po_' in p[mid] or '__res_xhigh_po_' in p[mid]:
   fixed_width=float(p[mid].rsplit('_',1)[-1].replace('p','.'))
  w,l=val('w',fixed_width),val('l');a=w*l
  if 'fet' in p[mid]:a+=val('as')+val('ad')
  if not math.isfinite(a) or a<0:raise ValueError('nonfinite effective area')
  total+=a;count+=1
 return total,count

def power_nets(task):
 cons=task.get('constraints',{})
 declared={n for n,rule in cons.get('net_classes',{}).items() if rule.get('power') or rule.get('class')=='power'}
 return declared|{n for n in task['ports'] if n.upper() in {'VDD','VSS','GND','VPWR','VGND','VCC'}}

def morphology(g,netmap,powers=None):
 powers={n.upper() for n in (powers or {'VDD','VSS','GND','VPWR','VGND','VCC'})};h=collections.defaultdict(list);v=collections.defaultdict(list)
 for idx,(layer,p) in enumerate(g.nodes):
  if layer not in ['m1','m2','m3','m4','m5']:continue
  root=g.uf.find(idx);name=netmap.get(g.name(root),g.name(root))
  if name.upper() in powers:continue
  for ed in p.each_edge():
   dx=abs(ed.p1.x-ed.p2.x)*g.scale;dy=abs(ed.p1.y-ed.p2.y)*g.scale
   if dx>=5 and dy<.001:h[name].append(dx)
   if dy>=2 and dx<.001:v[name].append(dy)
 centers=[(d['x'],d['y'],d['w']) for d in g.channels];rows=[]
 for x,y,w in centers:
  group=[q for q in centers if abs(q[1]-y)<=max(1.,w)]
  thickness=max(q[1]+q[2]/2 for q in group)-min(q[1]-q[2]/2 for q in group)
  length=max(q[0] for q in group)-min(q[0] for q in group)
  rows.append({'fraction':len(group)/max(1,len(centers)),'length_to_thickness':length/max(thickness,.005)})
 dominant=any(q['fraction']>=.7 and q['length_to_thickness']>=4 for q in rows)
 bus=len(h)>=5 and len(v)>=5 and dominant
 return {'pass':not bus,'long_parallel_signal_nets':len(h),'perpendicular_drop_nets':len(v),'dominant_device_row':dominant,'method':'GDS polygon-edge Manhattan proxy; long>=5um/drop>=2um; joint 5/5/70%/4 tests','limitation':'edge decomposition is a proxy for paper route-level morphology'}

def mst(points):
 points=list(set(points))
 if len(points)<2:return 0.
 chosen={0};total=0.
 while len(chosen)<len(points):
  d,j=min((abs(points[i][0]-p[0])+abs(points[i][1]-p[1]),j) for i in chosen for j,p in enumerate(points) if j not in chosen)
  chosen.add(j);total+=d
 return total

def quality(g,task,grade,netmap):
 cons=task.get('constraints',{});errors=grade.get('constraints',{}).get('errors',[]);terms={};detail={}
 groups=cons.get('matching_groups',[]);sym=cons.get('symmetric_pairs',[])
 if groups or sym:
  tags=['matching_'+str(i) for i in range(len(groups))]+['symmetry_'+str(i) for i in range(len(sym))]
  measured=grade.get('constraints',{}).get('details',{})
  good=sum(tag in measured and not any(e.startswith(tag+':') for e in errors) for tag in tags)
  terms['matching']=good/len(tags);detail['matching']={'applicable_groups':len(tags),'measured_geometric_groups':sum(tag in measured for tag in tags),'passed_geometric_groups':good,'limitation':'existing GDS dimension/orientation/moment/mirror checks; local environment/end-distance not fully scored'}
 critical={n for n,q in cons.get('net_classes',{}).items() if q.get('sensitive')};critical.update(n for pair in cons.get('differential_nets',[]) for n in pair)
 if critical:
  ratios=[]
  for n in sorted(critical):
   roots={r for r in {g.uf.find(i) for i in range(len(g.nodes))} if netmap.get(g.name(r),g.name(r))==n};points=[];length=0.
   for d in g.channels:
    if any(r in roots for r in d['roots']):points.append((d['x'],d['y']))
   for lab in g.labels:
    if lab['name']==n:points.append((lab['x']*g.scale,lab['y']*g.scale))
   for i,(layer,p) in enumerate(g.nodes):
    if layer.startswith('m') and g.uf.find(i) in roots:length+=p.perimeter()*g.scale/2
   lower=mst(points);ratios.append(min(1.,lower/max(length,.005)) if lower else 0.)
  terms['routing']=sum(ratios)/len(ratios);detail['routing']={'critical_nets':sorted(critical),'MST_over_half_metal_perimeter':ratios,'limitation':'Manhattan center-to-pin lower bound and polygon perimeter proxy, not detailed centerline routing'}
 powers=sorted(power_nets(task))
 if powers:
  values=[];pdetail=[]
  for n in powers:
   roots=g.label_roots.get(n,set());metal=k.Region();cuts=0
   for i,(layer,p) in enumerate(g.nodes):
    if layer in ['m3','m4'] and g.uf.find(i) in roots:metal.insert(p)
   for lay in [68,69,70,71]:
    for cut in g.r(lay,44).each():
     if not (k.Region(cut)&metal).is_empty():cuts+=1
   connected=len(roots)==1;width=not metal.is_empty() and metal.width_check(round(.599/g.scale)).is_empty();redundancy=min(1.,cuts/2)
   values.append((float(connected)+float(width)+redundancy)/3);pdetail.append({'net':n,'physical_label_roots':len(roots),'M3_M4_min_width_0p6':width,'via_cut_overlap_count':cuts})
  terms['power']=sum(values)/len(values);detail['power']={'nets':pdetail,'limitation':'geometry/connectivity/via proxy only; no current density, IR or EM qualification'}
 coupling_pairs=cons.get('coupling_pairs',[]);coupling=grade.get('pex',{}).get('coupling',[])
 if coupling_pairs:
  total=sum(grade.get('pex',{}).get('total_fF',{}).values());coupled=sum(q['fF'] for q in coupling);penalty=min(1.,coupled/max(total,1e-12)) if len(coupling)==len(coupling_pairs) else 1.
 else:penalty=0.
 weights=PARAMS['quality_weights'];targets=PARAMS['quality_targets'];denom=sum(weights[n] for n in terms)
 q=(1-penalty)*sum(weights[n]*min(1.,v/targets[n]) for n,v in terms.items())/denom if denom else 0.
 return {'score':q,'terms':terms,'coupling_penalty':penalty,'details':detail,'not_measured_categories_get_no_credit':True}

def formula(gds,lvs,drc,eligible,rho,q,f):
 return .10*bool(gds)+bool(lvs)*(.10+.10*bool(drc))+bool(eligible)*(.20*min(1.,max(0.,rho)/PARAMS['rho_target'])**2+.10*max(0.,min(1.,q))+.40*max(0.,min(1.,f)))

def score(gds,task,grade,verify_dir,manifest,electrical_work,run_electrical=False):
 out={'version':VERSION,'parameters':PARAMS,'eligibility':False,'geometry_gate':False,'score':0.,'electrical':{'credit':0.,'PEX':False,'passed':0,'total':len(manifest['tests'])},'source_gds_sha256':None,'adapted_not_official_ALW':True}
 if gds is None or not Path(gds).is_file():return out
 out['source_gds_sha256']=hashlib.sha256(Path(gds).read_bytes()).hexdigest();out['score']=.1
 if grade.get('gds_sha256') and grade['gds_sha256']!=out['source_gds_sha256']:raise ValueError('grade/GDS hash mismatch')
 lvs=bool(grade.get('lvs_match'));drc=grade.get('drc_count')==0
 try:
  g=Geometry(gds);out['area_layout_um2']=g.area;out['aspect_ratio']=max(g.bbox.width()/max(g.bbox.height(),1),g.bbox.height()/max(g.bbox.width(),1));vdir=Path(verify_dir)
  pex=vdir/'capacitance.spice';ext=vdir/'extracted.spice';rawext=vdir/'TOP.ext'
  canonical=canonical_effective_area(task);aeff=canonical['A_eff_um2']
  out['density_metric']=canonical;out['density_metric_version']=DENSITY_POLICY['version'];out['effective_area_um2']=aeff;out['rho']=aeff/max(g.area,1e-12)
  # Optional historical observation NEVER supplies or gates canonical credit.
  try:
   legacy,count=effective_area(ext.read_text()) if ext.exists() else (0.,0)
   out['legacy_density_observation']={'version':'ALW_style.adapted.1.1','A_eff_um2':legacy,'rho':legacy/max(g.area,1e-12),'not_used_for_score':True};out['extracted_devices']=count
  except Exception as legacy_error:out['legacy_density_observation']={'error':type(legacy_error).__name__+': '+str(legacy_error),'not_used_for_score':True}
  netmap=geometry_netmap(g,rawext.read_text(),grade.get('structure',{}).get('netmap',{})) if rawext.exists() else {}
  out['morphology']=morphology(g,netmap,power_nets(task));out['geometry_gate']=not g.basic_checks(task,True) and out['aspect_ratio']<=PARAMS['max_aspect'] and out['rho']>=PARAMS['rho_min']
  out['structure_verified']=bool(grade.get('structure',{}).get('pass'));out['eligibility']=lvs and out['structure_verified'] and out['geometry_gate'] and out['morphology']['pass'];out['quality']=quality(g,task,grade,netmap)
  # Require a verified, structurally corresponding extraction for diagnostic F.
  if run_electrical:raise ValueError('Use pipeline.grade for structurally verified PEX naming, public task benches and functional evaluation')
  out['score']=formula(True,lvs,drc,out['eligibility'],out['rho'],out['quality']['score'],out['electrical']['credit'])
 except Exception as e:out['error']=type(e).__name__+': '+str(e);out['score']=formula(True,lvs,drc,False,0,0,0)
 out['complete_acceptance']=bool(out['eligibility'] and drc and out['electrical']['PEX'] and out['electrical']['passed']==out['electrical']['total'])
 return out
