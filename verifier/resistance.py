"""Detailed native Magic RC extraction with independent topology validation.

Wire contraction is used ONLY for validation/physical association. The circuit
submitted to SPICE retains every extracted resistor and its distinct nodes.
"""
import hashlib,json,math,re,resource,subprocess,time
from pathlib import Path
from verifier.verify import spice_devices,structural
from verifier.pdk_config import get_pdk_config
from verifier import mim_extraction as sky130_extraction

VERSION='magic.native_RC.2.mim1.dev'
def correspondence(text,task):
 parent={};resistors=[]
 def find(n):
  parent.setdefault(n,n)
  while parent[n]!=n:parent[n]=parent[parent[n]];n=parent[n]
  return n
 for line in text.splitlines():
  p=line.split()
  if len(p)>=4 and p[0].lower().startswith('r'):
   value=float(p[3])
   if not math.isfinite(value) or value<=0:raise ValueError('RC interconnect resistor must be finite and positive')
   resistors.append({'element':p[0],'nodes':p[1:3],'ohms':value});parent[find(p[2])]=find(p[1])
 headers=re.findall(r'^\s*\.subckt\s+(\S+)',text,re.I|re.M)
 if len(headers)!=1:raise ValueError('Expected one flattened RC top')
 devices,ports=spice_devices(text,headers[0])
 for d in devices:d['nets']=[find(n) for n in d['nets']]
 pinroots={find(n):n for n in ports}
 if len(pinroots)!=len(ports):raise ValueError('RC wire graph joins distinct task ports')
 for d in devices:d['nets']=[pinroots.get(n,n) for n in d['nets']]
 expected,_=spice_devices(task['netlist'],task['subckt']);proof=structural(devices,expected,task['ports'])
 if not proof['pass']:raise ValueError('RC contraction does not reproduce unmerged task topology: '+str(proof))
 association={n:proof['netmap'].get(pinroots.get(find(n),find(n)),pinroots.get(find(n),find(n))) for n in parent}
 if not resistors:raise ValueError('No detailed interconnect resistance extracted')
 return {'pass':True,'structure_after_wire_contraction':proof,'association_only_netmap':association,'resistor_count':len(resistors),'largest_resistors':sorted(resistors,key=lambda r:(-r['ohms'],r['element']))[:20],'simulation_wires_contracted':False}

def extract(flat_gds,task,work,*,copied_tech=None):
 work=Path(work).resolve();work.mkdir(exist_ok=False);gds=Path(flat_gds).resolve();tick=time.monotonic()
 script=f'''gds readonly true
gds flatten false
gds read {gds}
load TOP
select top cell
extract do local
extresist threshold 0
extresist mindelay 0
extresist minres 0
extresist prune 0
extract do resistance
extract all
ext2spice lvs
ext2spice merge none
ext2spice hierarchy off
ext2spice subcircuit top on
ext2spice format ngspice
ext2spice cthresh 0
ext2spice rthresh 0
ext2spice extresist on
ext2spice -o resistance.spice
quit -noprompt
'''
 (work/'magic.tcl').write_text(script)
 def limit():
  resource.setrlimit(resource.RLIMIT_CPU,(180,180));resource.setrlimit(resource.RLIMIT_AS,(4*1024**3,4*1024**3));resource.setrlimit(resource.RLIMIT_FSIZE,(64*1024**2,64*1024**2));resource.setrlimit(resource.RLIMIT_CORE,(0,0))
 cfg=get_pdk_config()
 proc=subprocess.run([cfg.magic_bin,'-dnull','-noconsole','-rcfile',str(cfg.magic_rc),'magic.tcl'],cwd=work,capture_output=True,timeout=200,preexec_fn=limit);(work/'magic.log').write_bytes(proc.stdout+proc.stderr)
 original_log_check=sky130_extraction.check_original_log((proc.stdout+proc.stderr).decode(errors='replace'),proc.returncode)
 (work/'ORIGINAL_TECH_LOG_PROOF.json').write_text(json.dumps(original_log_check,indent=2))
 if not original_log_check['pass']:raise ValueError('Original detailed RC technology/parser failed: '+str(original_log_check['errors']))
 if proc.returncode or not (work/'TOP.res.ext').is_file():raise ValueError('Detailed RC extraction failed')
 original_text=(work/'resistance.spice').read_text();text=original_text;backend=None;axis=None
 if sky130_extraction.scope(gds)['MIM1_count']:
  corrected=work/'corrected_RC'
  backend=sky130_extraction.run_corrected(gds,corrected,script,cfg.magic_tech,cfg.magic_rc,timeout=200,existing_tech=copied_tech,rc=True)
  if not (corrected/'TOP.res.ext').is_file():raise ValueError('Corrected detailed RC extraction missing resistive graph')
  raw=(corrected/'resistance.spice').read_text();text,axis=sky130_extraction.normalize(gds,raw,task['netlist'])
  (corrected/'resistance.axis_normalized.spice').write_text(text)
 proof=correspondence(text,task)
 if backend is not None:
  proof['corrected_extraction']=backend;proof['MIM_axis']=axis;proof['original_raw_RC_sha256']=hashlib.sha256(original_text.encode()).hexdigest();proof['original_raw_RC_preserved']=True
 proof.update(version=VERSION,seconds=time.monotonic()-tick,gds_sha256=hashlib.sha256(gds.read_bytes()).hexdigest(),PEX_sha256=hashlib.sha256(text.encode()).hexdigest(),tech_sha256=hashlib.sha256((Path(backend['copied_tech_path']) if backend else cfg.magic_tech).read_bytes()).hexdigest(),settings={'threshold_milliohm':0,'mindelay_ps':0,'minres_milliohm':0,'prune':0})
 (work/'RC_proof.json').write_text(json.dumps(proof,indent=2));return text,proof
