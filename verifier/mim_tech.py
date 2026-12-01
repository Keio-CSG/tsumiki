"""Extraction-only copied-tech MIM1 plane-order candidate; no PDK writes.
Call only from a separate C/RC extraction process, after original DRC/LVS.
Never use for admission until independently validated and versioned in source.
"""
from pathlib import Path
import difflib,hashlib,json,re,subprocess
VERSION='sky130-mim1-extraction-shield-planeorder-candidate.1'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def _section(text,name):
 m=re.search(r'(?m)^'+re.escape(name)+r'\s*\n',text)
 if not m:raise ValueError('Missing section '+name)
 end=re.search(r'(?m)^end\s*$',text[m.end():])
 if not end:raise ValueError('Unterminated section '+name)
 return m.start(),m.end()+end.end()
def build(source,destination,expected_source_sha256=None):
 source=Path(source).resolve();destination=Path(destination).resolve()
 if destination.exists() or source==destination:raise ValueError('Unique copied-tech destination required')
 if expected_source_sha256 and sha(source)!=expected_source_sha256:raise ValueError('PDK source hash changed')
 old=source.read_text();start,end=_section(old,'extract');section=old[start:end];orders={'cap1':7,'metal4':8,'metal5':9,'metali':10,'block':11,'comment':12}
 for name,value in orders.items():
  pattern=r'(?m)^([ \t]*planeorder[ \t]+'+name+r'[ \t]+)\d+'
  section,n=re.subn(pattern,lambda m:m[1]+str(value),section)
  if n!=1:raise ValueError('Unexpected plane order count for '+name)
 new=old[:start]+section+old[end:]
 if old[:start]!=new[:start] or old[end:]!=new[start+len(section):]:raise ValueError('Changed outside extraction section')
 a,b=_section(old,'drc');c,d=_section(new,'drc')
 if old[a:b]!=new[c:d]:raise ValueError('DRC section changed')
 destination.parent.mkdir(parents=True,exist_ok=True);destination.write_text(new)
 patch=''.join(difflib.unified_diff(old.splitlines(True),new.splitlines(True),fromfile='PDK-original.tech',tofile=VERSION+'.tech'));destination.with_suffix('.patch').write_text(patch)
 record={'version':VERSION,'source_sha256':sha(source),'copied_tech_sha256':sha(destination),'patch_sha256':hashlib.sha256(patch.encode()).hexdigest(),'drc_section_sha256':hashlib.sha256(old[a:b].encode()).hexdigest(),'only_extraction_section_changed':True,'candidate_only':True,'MIM2_fixed':False,'admitted':False};destination.with_suffix('.json').write_text(json.dumps(record,indent=2)+'\n');return record

def tcl_prefix(copied_tech,expected_sha256):
 p=Path(copied_tech).resolve()
 if sha(p)!=expected_sha256:raise ValueError('Copied-tech hash changed')
 if any(ch in str(p) for ch in '{}\\\n\r'):raise ValueError('Unsafe Tcl path')
 return f'tech load {{{p}}}\nextract style ngspice()\nputs "TSUMIKI_EXTRACTION_TECH_SHA256={expected_sha256}"\nputs "TSUMIKI_EXTRACTION_STYLE=ngspice()"\n'
def magic_argv(magic,original_rcfile,script):
 return [str(magic),'-dnull','-noconsole','-rcfile',str(original_rcfile),str(script)]
def check_log(log,expected_sha256,returncode):
 errors=[]
 for line in log.splitlines():
  if re.search(r'\.tech: line \d+: section \w+:',line) or re.search(r'(?i)TechError|Unknown (?:technology|extract(?:ion)? style)|Error loading tech',line):errors.append(line)
 if returncode:errors.append('Magic returncode='+str(returncode))
 if f'TSUMIKI_EXTRACTION_TECH_SHA256={expected_sha256}' not in log:errors.append('Missing loaded tech identity marker')
 if 'TSUMIKI_EXTRACTION_STYLE=ngspice()' not in log:errors.append('Missing extraction style marker')
 return {'pass':not errors,'errors':errors,'expected_tech_sha256':expected_sha256,'ignored_known_warning':'non-electrical ubm warning does not match tech parser error markers'}
def dependencies(source,copied):
 return {'adapter_version':VERSION,'adapter_sha256':sha(__file__),'original_tech_sha256':sha(source),'copied_tech_sha256':sha(copied),'patch_sha256':sha(Path(copied).with_suffix('.patch'))}
