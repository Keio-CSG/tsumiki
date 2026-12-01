"""Owned GDS-only prototype. Recover ordered native MIM axes; never sort W/L.

Templates come from the unmodified backend PCell, not model program metadata.
Only CAPM and VIA3 masks participate. Extra ambiguous intrinsic contact patterns
fail closed. This handles one isolated rectangular MIM; multi-MIM is refused.
"""
import klayout.db as k
MODEL='sky130_fd_pr__cap_mim_m3_1'
def masks(layout,cell):
 return {name:k.Region(cell.begin_shapes_rec(layout.layer(*layer))) for name,layer in [('capm',(89,44)),('via3',(70,44))]}
def identify(gds,make):
 ly=k.Layout();ly.read(str(gds));ms=masks(ly,ly.top_cell());cores=list(ms['capm'].merged().each())
 if len(cores)!=1:return {'pass':False,'reason':'prototype_requires_exactly_one_MIM','actual_count':len(cores)}
 core=k.Region(cores[0]);b=core.bbox()
 if core.area()!=b.area():return {'pass':False,'reason':'nonrectangular_CAPM'}
 matches=[]
 for w,l in sorted({(round(b.width()*ly.dbu,6),round(b.height()*ly.dbu,6)),(round(b.height()*ly.dbu,6),round(b.width()*ly.dbu,6))}):
  tl,tc=make('mim_cap',{'w':w,'l':l});template=masks(tl,tc)
  if abs(tl.dbu-ly.dbu)>1e-12:raise ValueError('Backend/template DBU mismatch')
  for rotation in [0,90,180,270]:
   rt=k.Trans(rotation//90,False,0,0);cb=template['capm'].transformed(rt).bbox();tr=k.Trans(b.left-cb.left,b.bottom-cb.bottom)*rt;cm=template['capm'].transformed(tr);vm=template['via3'].transformed(tr)
   if not (cm^core).is_empty():continue
   if not ((vm&cm)^(ms['via3']&cm)).is_empty():continue
   if (vm-ms['via3']).is_empty():matches.append({'model':MODEL,'w':w,'l':l,'rotation':rotation,'translation_dbu':[b.left-cb.left,b.bottom-cb.bottom],'matched_intrinsic_via3_area_dbu2':vm.area(),'CAPM_bbox_dbu':[b.left,b.bottom,b.right,b.top]})
 identities={(x['w'],x['l']) for x in matches}
 if len(identities)!=1:return {'pass':False,'reason':'missing_or_ambiguous_native_contact_axis','matches':matches}
 return {'pass':True,'physical':matches[0],'matches':matches,'source':'written_GDS_CAPM_plus_intrinsic_VIA3_only','normalization':'restore ordered native model axes; no W/L sorting; preserve r1'}
def normalize_single(text,proof):
 if not proof.get('pass'):raise ValueError('No unique physical MIM axis proof')
 out=[];count=0;p=proof['physical']
 for line in text.splitlines():
  words=line.split()
  if MODEL in words and words and words[0][0].upper() in ['X','M']:
   count+=1
   # Exactly one extracted instance; no merging or multiplicity adjustment.
   props={v.split('=',1)[0]:v.split('=',1)[1] for v in words if '=' in v}
   if any(float(props.get(key,'1'))!=1 for key in ['m','mf','nf']):raise ValueError('MIM multiplicity must remain one')
   if sorted([float(props['w']),float(props['l'])])!=sorted([p['w'],p['l']]):raise ValueError('GDS/extracted dimensional disagreement')
   words=[v for v in words if not v.startswith(('w=','l='))]+[f"w={p['w']:.12g}",f"l={p['l']:.12g}"];line=' '.join(words)
  out.append(line)
 if count!=1:raise ValueError('Exactly one unmerged MIM required')
 return '\n'.join(out)+'\n'

def _instances(text):
 result=[]
 for line in text.splitlines():
  p=line.split()
  if not p or p[0][0].upper() not in ['X','M'] or MODEL not in p:continue
  i=p.index(MODEL);props=dict(v.split('=',1) for v in p[i+1:] if '=' in v)
  result.append({'name':p[0],'w':float(props.get('w','0')),'l':float(props.get('l','0')),'m':float(props.get('m','1')),'mf':float(props.get('mf','1')),'nf':float(props.get('nf','1'))})
 return result

def normalize_if_needed(gds,text,reference,make):
 """Proposed verify AND C/RC-simulation integration API -> (text, audit).

 One MIM: require GDS-native ordered-axis proof even if raw W/L already match.
 Existing multi-MIM: preserve the legacy path byte-for-byte only if the entire
 ordered (model W,L,m,mf,nf) multiset already matches trusted reference. Never
 guess instance associations or rotate-sort a multi-device mismatch.
 """
 import collections,hashlib
 actual=_instances(text);expected=_instances(reference)
 def signature(ds):return collections.Counter((p['w'],p['l'],p['m'],p['mf'],p['nf']) for p in ds)
 audit={'gds_sha256':hashlib.sha256(open(gds,'rb').read()).hexdigest(),'raw_sha256':hashlib.sha256(text.encode()).hexdigest(),'reference_sha256':hashlib.sha256(reference.encode()).hexdigest(),'scope_model':MODEL,'other_model_lines_unchanged':True}
 if not actual and not expected:return text,dict(audit,mode='no_supported_MIM_passthrough',changed=False)
 if len(actual)!=len(expected):raise ValueError('MIM unmerged count mismatch; axis correction refused')
 if len(actual)>1:
  if signature(actual)!=signature(expected):raise ValueError('Multi-MIM ordered dimensions/multipliers mismatch; no axis inference')
  return text,dict(audit,mode='legacy_multi_MIM_ordered_exact_passthrough',changed=False,limitation='No new rotated multi-MIM qualification; existing checks remain mandatory')
 if any(p[key]!=1 for p in actual+expected for key in ['m','mf','nf']):raise ValueError('Single-MIM axis correction requires unit multiplicity')
 proof=identify(gds,make)
 if not proof.get('pass'):raise ValueError('MIM physical contact axis unresolved: '+proof.get('reason','unknown'))
 p=proof['physical'];wanted=expected[0]
 if (p['w'],p['l'])!=(wanted['w'],wanted['l']):raise ValueError('Physical intrinsic MIM ordered W/L differs from task; not corrected')
 corrected=normalize_single(text,proof)
 if (actual[0]['w'],actual[0]['l'])==(p['w'],p['l']):corrected=text
 return corrected,dict(audit,mode='GDS_native_contact_axis',changed=corrected!=text,physical_axis=proof,normalized_sha256=hashlib.sha256(corrected.encode()).hexdigest())
