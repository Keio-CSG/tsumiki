"""GDS-only verifier: physical graph -> full Magic DRC -> Netgen -> structure.
Task JSON/SPICE are trusted inputs. No model port map or sidecar is consumed.
"""
import collections,hashlib,json,math,os,re,subprocess,time,resource
from pathlib import Path
import networkx as nx
import klayout.db as k
from verifier.gds import Geometry
from verifier import mim_extraction as sky130_extraction
ROOT=Path(__file__).resolve().parents[1]
VERIFIER_VERSION='dense.grader.3.mim1.dev'
LOADED_SHA256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
from verifier.pdk_config import get_pdk_config
PDK=get_pdk_config().pdk_path

def run_logged(argv,work,timeout,log):
 def limits():resource.setrlimit(resource.RLIMIT_CORE,(0,0))
 try:
  result=subprocess.run(argv,cwd=work,capture_output=True,timeout=timeout,preexec_fn=limits)
 except subprocess.TimeoutExpired as error:
  Path(log).write_bytes((error.stdout or b'')+(error.stderr or b''))
  raise
 Path(log).write_bytes(result.stdout+result.stderr);return result

def spice_devices(text,subckt=None):
 lines=[]
 for line in text.splitlines():
  line=line.strip()
  if line.startswith('+') and lines:lines[-1]+=' '+line[1:]
  else:lines.append(line)
 out=[];ports=[];enabled=subckt is None
 for line in lines:
  p=line.split()
  if not p:continue
  if p[0].lower()=='.subckt':enabled=subckt is None or p[1].lower()==subckt.lower();ports=p[2:] if enabled else ports;continue
  if p[0].lower()=='.ends':enabled=False;continue
  if not enabled or p[0][0].upper() not in ['X','M']:continue
  mid=next((i for i,q in enumerate(p) if q.startswith('sky130_fd_pr__')),None)
  if mid is None:continue
  props={q.split('=',1)[0].lower():q.split('=',1)[1] for q in p[mid+1:] if '=' in q}
  def num(key,default):
   v=props.get(key,str(default));mult=1.
   if v.endswith('u'):v=v[:-1];mult=1e-6
   return float(v)*mult
  model=p[mid];nodes=p[1:mid]
  nf_value=num('nf',1);m_value=num('m',1)
  if any(not math.isfinite(v) or v<1 or not float(v).is_integer() for v in [nf_value,m_value]):raise ValueError('Positive integer nf/m required')
  nf,m=int(nf_value),int(m_value)
  expanded=nf*m if 'fet' in model else m
  if expanded>4096 or len(out)+expanded>4096:raise ValueError('Unmerged device budget exceeded')
  if 'fet' in model:
   w=num('w',0);l=num('l',0)
   # In SKY130 schematic convention w is total width and nf is the finger count.
   for i in range(nf*m):out.append({'model':model,'nets':nodes,'w':w/nf,'l':l,'finger_of':p[0],'nf':nf,'m':m})
  elif 'cap_mim' in model:
   for i in range(m):out.append({'model':model,'nets':nodes,'w':num('w',0),'l':num('l',0),'m':m,'finger_of':p[0]})
  elif model in ['sky130_fd_pr__res_high_po_0p35','sky130_fd_pr__res_high_po_0p69']:
   width=.69 if model.endswith('0p69') else .35
   for i in range(m):out.append({'model':model,'nets':nodes,'w':width,'l':num('l',0),'m':m,'finger_of':p[0]})
  else:out.append({'model':model,'nets':nodes,'unsupported':True,'w':num('w',0),'l':num('l',0)})
 return out,ports

def graph(devices,ports):
 g=nx.Graph();ports=set(ports)
 for dno,d in enumerate(devices):
  dn=('device',dno);g.add_node(dn,color=('device',d['model'],round(d.get('w',0),4),round(d.get('l',0),4)))
  mos='fet' in d['model'];res='__res_' in d['model']
  for ti,net in enumerate(d['nets']):
   nn=('net',net)
   if nn not in g:g.add_node(nn,color=('pin',net) if net in ports else ('net',))
   role=('DS' if ti in [0,2] else 'G' if ti==1 else 'B') if mos else ('B' if res and ti==2 else 'P')
   tn=('terminal',dno,ti);g.add_node(tn,color=('terminal',role));g.add_edge(dn,tn);g.add_edge(tn,nn)
 return g

def structural(extracted,reference,ports):
 unsupported=sorted({d['model'] for d in extracted+reference if d.get('unsupported')})
 if unsupported:return {'pass':False,'reason':'device_parser_not_qualified','models':unsupported}
 def summary(ds):return collections.Counter((d['model'],round(d.get('w',0),4),round(d.get('l',0),4)) for d in ds)
 a=summary(extracted);b=summary(reference)
 if a!=b:return {'pass':False,'reason':'unmerged_device_count_or_WL','actual':dict((str(k),v) for k,v in a.items()),'expected':dict((str(k),v) for k,v in b.items())}
 gm=nx.algorithms.isomorphism.GraphMatcher(graph(extracted,ports),graph(reference,ports),node_match=lambda x,y:x['color']==y['color'])
 okay=gm.is_isomorphic();mapping={}
 if okay:
  mapping={a[1]:b[1] for a,b in gm.mapping.items() if a[0]=='net'}
 return {'pass':okay,'reason':None if okay else 'unmerged_terminal_topology','netmap':mapping,'device_count':len(extracted)}

def pex_metrics(text,task,netmap=None):
 netmap=netmap or {};contributors=[];nodes=set();total=collections.defaultdict(float);couplings=collections.defaultdict(float)
 def value(s):
  scale={'f':1e-15,'p':1e-12,'n':1e-9,'u':1e-6,'m':1e-3}
  try:return float(s)
  except ValueError:return float(s[:-1])*scale[s[-1].lower()]
 for line in text.splitlines():
  p=line.split()
  if len(p)>=4 and p[0].upper().startswith('C'):
   c=value(p[3]);raw=p[1:3];a,b=[netmap.get(n,n) for n in raw];nodes.update([a,b]);total[a]+=c;total[b]+=c;couplings[tuple(sorted([a,b]))]+=c;contributors.append({'element':p[0],'nets':[a,b],'raw_nets':raw,'fF':c*1e15})
 cons=task.get('constraints',{});diff=[]
 for a,b in cons.get('differential_nets',[]):
  ca=total[a];cb=total[b];diff.append({'nets':[a,b],'a_fF':ca*1e15,'b_fF':cb*1e15,'relative_mismatch':abs(ca-cb)/((ca+cb)/2) if ca+cb else None})
 sensitive={n:total[n]*1e15 for n,s in cons.get('net_classes',{}).items() if s.get('sensitive')}
 coupling=[{'nets':[a,b],'fF':couplings[tuple(sorted([a,b]))]*1e15} for a,b in cons.get('coupling_pairs',[])]
 return {'total_fF':dict((n,v*1e15) for n,v in total.items()),'differential':diff,'sensitive_fF':sensitive,'coupling':coupling,'largest_contributors':sorted(contributors,key=lambda r:(-r['fF'],r['element']))[:20],'net_name_mapping':'unmerged structural correspondence from GDS extraction','resistive_IR':None,'extraction_mode':'C-only'}

def geometry_netmap(geom,ext_text,raw_to_reference):
 mapping={n:n for n in geom.label_roots}
 geom.netmap_coordinate_audit=[]
 # Read physical coordinates from Magic's GDS extraction, never model metadata.
 # Derive ext coordinate units from named GDS pin coordinates, not an assumed grid.
 scales=[]
 for line in ext_text.splitlines():
  m=re.match(r'port "([^"]+)" \d+ (-?\d+) (-?\d+) ',line)
  if m:
   labs=[q for q in geom.labels if q['name']==m[1]]
   if labs:
    for val,ext in [(labs[0]['x']*geom.scale,int(m[2])),(labs[0]['y']*geom.scale,int(m[3]))]:
     if ext and val:scales.append(val/ext)
 unit=sorted(scales)[len(scales)//2] if scales else .005
 for line in ext_text.splitlines():
  m=re.match(r'(?:node|substrate) "([^"]+)" \S+ \S+ (-?\d+) (-?\d+) (\S+)',line)
  if not m:continue
  raw,x,y,layer=m.groups();kind={'metal1':'m1','metal2':'m2','metal3':'m3','metal4':'m4','locali':'li','ndif':'diff','pdif':'diff','ndiff':'diff','pdiff':'diff','ndc':'diff','pdc':'diff','pc':'poly','p':'poly','xpc':'li','l1':'li','psc':'tap','nsc':'tap'}.get(layer,layer)
  hits=geom.at(kind,int(x)*unit/geom.scale,int(y)*unit/geom.scale)
  if not hits and layer=='xpc':
   # Magic reports the lower-left of its derived poly-contact tile. On
   # native high-poly end contacts that tile starts20nm outside drawn LI.
   # Project at most100nm into LI, accepting only one physical conductor
   # root. This is below the public LI spacing and never joins two nets.
   px=int(x)*unit/geom.scale;py=int(y)*unit/geom.scale;distance=round(.1/geom.scale)
   probe=k.Region(k.Box(round(px)-distance,round(py)-distance,round(px)+distance,round(py)+distance))
   nearby=[i for i in geom.by_layer.get('li',[]) if not (probe & k.Region(geom.nodes[i][1])).is_empty()]
   roots={geom.uf.find(i) for i in nearby}
   if len(roots)==1:hits=nearby
   geom.netmap_coordinate_audit.append({'raw_node':raw,'extract_type':layer,'x_um':px*geom.scale,'y_um':py*geom.scale,'projection_bound_um':.1,'nearby_physical_roots':len(roots),'accepted':len(roots)==1})
  for idx in hits:
   root=geom.uf.find(idx);name=geom.name(root);target=raw_to_reference.get(raw,raw)
   if name in mapping and mapping[name]!=target:raise ValueError('Conflicting GDS/extraction net correspondence: '+name)
   mapping[name]=target
 return mapping

def finger_groups(geom,task,netmap):
 def key(kind,w,l,nets):
  d,g,s,b=nets;return (kind,round(w,4),round(l,4),g,tuple(sorted([d,s])),b)
 expected=collections.defaultdict(list)
 shareable={}
 for d in task.get('devices',[]):
  if d['kind'] not in ['nfet','pfet']:continue
  spec=key(d['kind'],d['w'],d['l'],d['nets']);expected[spec].extend([d.get('nf',1)]*d.get('m',1))
  shareable[spec]=shareable.get(spec,True) and d.get('nf',1)==1 and d.get('m',1)==1
 actual_counts=collections.Counter()
 for d in geom.channels:
  nets=[netmap.get(geom.name(r),geom.name(r)) for r in d['roots']]
  body=netmap.get(geom.name(d['body_root']),geom.name(d['body_root']))
  actual_counts[(key(d['kind'],d['w'],d['l'],nets+[body]),d['active_parent'])]+=1
 actual=collections.defaultdict(list)
 for (group,parent),count in actual_counts.items():actual[group].append(count)
 exp={str(q):sorted(v) for q,v in expected.items()};act={str(q):sorted(v) for q,v in actual.items()}
 units=[];okay=set(expected)==set(actual)
 for spec,groups in expected.items():
  if task.get('allow_unit_diffusion_sharing',False) and shareable[spec]:
   # Distinct logical nf=1,m=1 units may abut. Each must still be one
   # geometrically detected, unmerged W/L finger. Multiplier copies and
   # multi-finger devices retain their exact active-island grouping check.
   okay=okay and sum(actual.get(spec,[]))==len(groups);units.append(str(spec))
  else:okay=okay and sorted(actual.get(spec,[]))==sorted(groups)
 return {'pass':bool(okay),'expected_groups':exp,'actual_groups':act,'explicit_unit_sharing_keys':units}

def gated_reward(r):
 if not r.get('exec',True):return 0.
 if not r.get('precheck'):return .05
 if not r.get('drc_pass',r.get('drc_count')==0):return .1
 if not r.get('lvs_match') or not r.get('structure',{}).get('pass'):return .25
 if not r.get('constraints',{}).get('pass'):return .5
 if not r.get('area_pass'):return .75
 ratio=r.get('area_ratio',1);return min(1.,.85+.15*min(1.,.9/max(ratio,.001)))

def verify(gds,task,work,reference_spice=None,reference_area=None,strict=True,early_exit=True,extract_parasitics=True):
 start=time.monotonic();last=start;timings={};work=Path(work).resolve();work.mkdir(parents=True,exist_ok=True)
 gds=Path(gds).resolve();r={'verifier_version':VERIFIER_VERSION,'verifier_sha256':LOADED_SHA256,'exec':gds.is_file(),'precheck':False,'drc_count':None,'lvs_match':False,'structure':{'pass':False},'constraints':{'pass':False},'area_pass':False,'pass':False}
 try:
  cfg=get_pdk_config()
  if cfg.magic_rc is None or not cfg.magic_rc.is_file():raise RuntimeError('Configure PDK_ROOT (or PDKPATH / SKY130_MAGIC_RC) before grading')
  geom=Geometry(gds);r['gds_sha256']=hashlib.sha256(gds.read_bytes()).hexdigest();r['area_um2']=geom.area;r['final_bbox_um']=[v*geom.scale for v in [geom.bbox.left,geom.bbox.bottom,geom.bbox.right,geom.bbox.top]]
  from verifier.external_pins import check as pin_preview
  pe,pd=pin_preview(geom,task.get('constraints',{}).get('external_pins',{}));r['external_pin_preview']={'errors':pe,'details':pd}
  r['geometry_errors']=geom.basic_checks(task,strict);r['precheck']=not r['geometry_errors']
  r['area_bound_um2']=task.get('area_bound_um2');r['area_pass']=geom.area<=task.get('area_bound_um2',float('inf'))
  if reference_area:r['area_ratio']=geom.area/reference_area
  if 'unsafe_cell_name' in r['geometry_errors'] or (early_exit and not r['precheck']):raise ValueError('GDS precheck: '+','.join(r['geometry_errors']))
  # The extractor and geometric checks must see the same flattened masks.
  # Selecting this one cell omits orphan source cells left by flatten().
  import klayout.db as k
  flat=work/'grading_flattened.gds';options=k.SaveLayoutOptions();options.select_cell(geom.top.cell_index());geom.ly.write(str(flat),options)
  r['grading_flattened_gds_sha256']=hashlib.sha256(flat.read_bytes()).hexdigest()
  timings['gds_precheck']=time.monotonic()-last;last=time.monotonic()
  # Deterministic, re-read GDS, flattened hierarchy; use full rule style with no waivers.
  script=f'''gds readonly true
gds flatten false
gds read {flat}
load {geom.top.name}
select top cell
drc style drc(full)
drc euclidean on
drc check
drc catchup
set f [open drc.rpt w]
set total 0
foreach {{why rects}} [drc listall why] {{
 puts $f "$why : [llength $rects] $rects"
 incr total [llength $rects]
}}
close $f
puts "DRC_TOTAL=$total"
extract do local
extract all
ext2spice lvs
ext2spice merge none
ext2spice hierarchy off
ext2spice subcircuit top on
ext2spice format ngspice
ext2spice -o extracted.spice
ext2spice cthresh 0
ext2spice rthresh infinite
ext2spice -o capacitance.spice
quit -noprompt
'''
  if not extract_parasitics:
   script=script.replace('ext2spice cthresh 0\next2spice rthresh infinite\next2spice -o capacitance.spice\n','')
   script=script.replace('extract do local\nextract all\n','extract do local\nextract no capacitance\nextract no coupling\nextract no resistance\nextract all\n')
  (work/'magic.tcl').write_text(script)
  p=run_logged([cfg.magic_bin,'-dnull','-noconsole','-rcfile',str(cfg.magic_rc),'magic.tcl'],work,45,work/'magic.log')
  (work/'magic.log').write_bytes(p.stdout+p.stderr);m=re.search(rb'DRC_TOTAL=(\d+)',p.stdout)
  if not m:raise RuntimeError('Magic did not produce DRC count')
  r['drc_count']=int(m[1]);r['drc_errors']=(work/'drc.rpt').read_text()[:6000]
  r['magic_returncode']=p.returncode
  original_log_check=sky130_extraction.check_original_log((p.stdout+p.stderr).decode(errors='replace'),p.returncode)
  r['original_magic_log_check']=original_log_check
  (work/'ORIGINAL_TECH_LOG_PROOF.json').write_text(json.dumps(original_log_check,indent=2))
  if not original_log_check['pass']:raise ValueError('Original Magic technology/parser failed: '+str(original_log_check['errors']))
  if p.returncode!=0:raise RuntimeError('Magic DRC/extraction failed with return code '+str(p.returncode))
  timings['magic_drc_extract']=time.monotonic()-last;last=time.monotonic()
  if early_exit and r['drc_count']!=0:raise ValueError('DRC failed; later stages not run')
  actual_raw=(work/'extracted.spice').read_text()
  ref=reference_spice or task['netlist'];(work/'reference.spice').write_text(ref)
  actual,axis_proof=sky130_extraction.normalize(flat,actual_raw,ref)
  actual_filename='extracted.spice'
  if axis_proof.get('scope',axis_proof).get('MIM1_count',0):
   actual_filename='extracted_axis_normalized.spice';(work/actual_filename).write_text(actual)
  (work/'MIM_AXIS_PROOF.json').write_text(json.dumps(axis_proof,indent=2));r['MIM_axis']=axis_proof
  devices,actual_ports=spice_devices(actual,geom.top.name)
  expected,_=spice_devices(ref,task.get('subckt','TOP'))
  r['structure']=structural(devices,expected,task['ports'])
  r['physical_fingers']=len(geom.channels)
  expected_fets=sum('fet' in d['model'] for d in expected)
  if strict and len(geom.channels)!=expected_fets:r['structure'].update({'pass':False,'reason':'GDS_channel_count'})
  # Independent physical gate geometry verifies extracted W/L count too.
  actual_dims=collections.Counter((d['kind'],round(d['w'],4),round(d['l'],4)) for d in geom.channels)
  expected_dims=collections.Counter(('pfet' if '__pfet_' in d['model'] else 'nfet',round(d['w'],4),round(d['l'],4)) for d in expected if 'fet' in d['model'])
  if strict and actual_dims!=expected_dims:r['structure'].update({'pass':False,'reason':'GDS_finger_WL'})
  timings['structure']=time.monotonic()-last;last=time.monotonic()
  if early_exit and not r['structure']['pass']:raise ValueError('Structure failed; later stages not run')
  # Netgen may merge devices; structural comparison above explicitly does not.
  cmd=f'lvs "{actual_filename} {geom.top.name}" "reference.spice {task.get("subckt","TOP")}" {PDK}/libs.tech/netgen/sky130A_setup.tcl lvs.log -json\nquit\n'
  (work/'netgen.tcl').write_text(cmd)
  p=run_logged([cfg.netgen_bin,'-batch','source','netgen.tcl'],work,35,work/'netgen.stdout')
  r['netgen_returncode']=p.returncode
  if p.returncode!=0:raise RuntimeError('Netgen failed with return code '+str(p.returncode))
  (work/'netgen.stdout').write_bytes(p.stdout+p.stderr)
  log=(work/'lvs.log').read_text() if (work/'lvs.log').exists() else ''
  r['lvs_match']='Circuits match uniquely' in log and not re.search(r'(?i)(property errors were found|do not match|Top level cell failed|netlists do not match)',log)
  r['lvs_summary']=log[-2500:]
  timings['netgen_lvs']=time.monotonic()-last;last=time.monotonic()
  if early_exit and not r['lvs_match']:raise ValueError('LVS failed; later stages not run')
  ext_text=(work/(geom.top.name+'.ext')).read_text()
  gmap=geometry_netmap(geom,ext_text,r['structure'].get('netmap',{}))
  r['geometry_netmap_coordinate_audit']=geom.netmap_coordinate_audit
  if strict and task.get('devices'):
   r['finger_groups']=finger_groups(geom,task,gmap)
   if not r['finger_groups']['pass']:r['structure'].update({'pass':False,'reason':'nf_m_physical_grouping'})
  r['constraints']=geom.constraint_checks(task,gmap)
  timings['physical_constraints']=time.monotonic()-last;last=time.monotonic()
  if extract_parasitics:
   original_C=(work/'capacitance.spice').read_text();C_text=original_C
   if sky130_extraction.scope(flat)['MIM1_count']:
    C_text,C_proof=sky130_extraction.extract_C(flat,task,work/'corrected_C',cfg.magic_tech,cfg.magic_rc)
    r['corrected_extraction']=C_proof;r['original_pex']=pex_metrics(original_C,task,r['structure'].get('netmap',{}))
   r['pex']=pex_metrics(C_text,task,r.get('corrected_extraction',{}).get('structure',r['structure']).get('netmap',{}))
  else:r['pex']={'status':'not_run_precheck','PEX':False}
  r['pass']=r['precheck'] and r['drc_count']==0 and r['lvs_match']
  r['strict_pass']=r['pass'] and r['structure']['pass'] and r['constraints']['pass'] and r['area_pass']
 except Exception as e:r['error']=type(e).__name__+': '+str(e);r['strict_pass']=False
 timings['last_stage']=time.monotonic()-last;r['stage_seconds']=timings
 r['seconds']=time.monotonic()-start;r['reward']=gated_reward(r)
 (work/'grade.json').write_text(json.dumps(r,indent=2));return r
