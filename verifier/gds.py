"""Physical checks reconstructed solely from a flattened GDS; no API metadata."""
import collections,math,re
import klayout.db as k

class DSU:
 def __init__(self,n):self.p=list(range(n))
 def find(self,a):
  while self.p[a]!=a:self.p[a]=self.p[self.p[a]];a=self.p[a]
  return a
 def union(self,a,b):self.p[self.find(a)]=self.find(b)

def inside(poly,x,y):return poly.inside(k.Point(round(x),round(y)))
def near(poly,x,y):
 r=k.Region(k.Box(round(x)-1,round(y)-1,round(x)+1,round(y)+1))
 return not (k.Region(poly)&r).is_empty()

def encloses_hole(poly,point):
 return any(k.Polygon(list(poly.each_point_hole(i))).inside(point) for i in range(poly.holes()))

class Geometry:
 def __init__(self,path):
  self.ly=k.Layout();self.ly.read(str(path));tops=self.ly.top_cells()
  if len(tops)!=1:raise ValueError('Exactly one top cell required')
  self.top=tops[0];self.top.flatten(-1);self.scale=self.ly.dbu
  self.regions={};self.labels=[];self.errors=[]
  for i in self.ly.layer_indices():
   info=self.ly.get_info(i);reg=k.Region()
   for sh in self.top.shapes(i).each():
    if sh.is_text():self.labels.append({'name':sh.text.string,'layer':info.layer,'datatype':info.datatype,'x':sh.text.x,'y':sh.text.y})
    else:
     if sh.is_box():reg.insert(sh.box)
     elif sh.is_polygon():reg.insert(sh.polygon)
     elif sh.is_path():reg.insert(sh.path.polygon())
     else:self.errors.append('unsupported_gds_shape')
   reg.merge();self.regions[(info.layer,info.datatype)]=reg
  self.bbox=self.top.bbox();self.area=self.bbox.area()*self.scale**2
  self._connect()
 def r(self,a,b=20):return self.regions.get((a,b),k.Region())
 def _connect(self):
  # Channels and resistor cores are devices, never ohmic connections.
  active=self.r(65)-self.r(66)
  # Poly resistor identification is on 79/20 (hvi-based models are verified
  # separately by Magic); remove any resistor ID before conductive joining.
  poly=self.r(66)-self.r(66,13)-self.r(79)
  self.cond={'diff':active,'tap':self.r(65,44),'poly':poly,'li':self.r(67),
             'm1':self.r(68),'m2':self.r(69),'m3':self.r(70),'m4':self.r(71),'m5':self.r(72)}
  self.nodes=[];self.by_layer={}
  for layer,r in self.cond.items():
   self.by_layer[layer]=[]
   for p in r.each():
    idx=len(self.nodes);self.nodes.append((layer,p));self.by_layer[layer].append(idx)
  self.uf=DSU(len(self.nodes))
  contacts=[(self.r(66,44),['diff','tap','poly'],['li']),
            (self.r(67,44),['li'],['m1']),
            (self.r(68,44),['m1'],['m2']),
            (self.r(69,44),['m2'],['m3']),
            (self.r(70,44)-self.r(89,44),['m3'],['m4']),
            (self.r(71,44),['m4'],['m5'])]
  for cuts,low,high in contacts:
   for cut in cuts.each():
    b=cut.bbox();groups=[]
    for levs in [low,high]:
     hits=[]
     for lev in levs:
      for idx in self.by_layer[lev]:
       p=self.nodes[idx][1]
       if p.bbox().overlaps(b) and not (k.Region(p)&k.Region(cut)).is_empty():hits.append(idx)
     groups.append(hits)
    for a in groups[0]:
     for b in groups[1]:self.uf.union(a,b)
  self.label_roots=collections.defaultdict(set);self.root_labels=collections.defaultdict(set)
  for lab in self.labels:
   layer='li' if lab['layer']==67 else 'm'+str(lab['layer']-67) if 68<=lab['layer']<=72 else None
   hits=self.at(layer,lab['x'],lab['y']) if layer else []
   if not hits:self.errors.append('label_without_conductor:'+lab['name'])
   for idx in hits:
    root=self.uf.find(idx);self.label_roots[lab['name']].add(root);self.root_labels[root].add(lab['name'])
  for name,roots in self.label_roots.items():
   if len(roots)>1:self.errors.append('disconnected_same_name:'+name)
  for root,names in self.root_labels.items():
   if len(names)>1:self.errors.append('shorted_pins:'+','.join(sorted(names)))
  self.channels=[];self.capacitors=[];self.resistors=[]
  # Native high-poly resistor marker (66/13) is the electrical core. Its
  # straight end leads remain separate conductive roots after subtracting
  # the core above. Recover dimensions, orientation and body from GDS only.
  for core in self.r(66,13).each():
   b=core.bbox();x=b.center().x;y=b.center().y
   lr=[self.at('poly',px,py) for px,py in [(b.left-2,y),(b.right+2,y)]]
   bt=[self.at('poly',px,py) for px,py in [(x,b.bottom-2),(x,b.top+2)]]
   if bool(all(lr))==bool(all(bt)):
    self.errors.append('ambiguous_poly_resistor_orientation');continue
   horizontal=bool(all(lr));ends=lr if horizontal else bt
   rings=[i for i in self.by_layer['tap'] if encloses_hole(self.nodes[i][1],k.Point(x,y))]
   if not rings:
    self.errors.append('poly_resistor_body_unresolved');continue
   body=self.uf.find(min(rings,key=lambda i:self.nodes[i][1].bbox().area()))
   self.resistors.append({'kind':'res','x':x*self.scale,'y':y*self.scale,
    'w':(b.height() if horizontal else b.width())*self.scale,
    'l':(b.width() if horizontal else b.height())*self.scale,
    'roots':[self.uf.find(ends[0][0]),self.uf.find(ends[1][0]),body],
    'axis':'x' if horizontal else 'y','gate_contact_sides':[],
    'marker_bbox':[b.left,b.bottom,b.right,b.top]})
  for core in self.r(89,44).each():
   b=core.bbox();roots=[]
   for lev in ['m3','m4']:
    hits=[idx for idx in self.by_layer[lev] if not (k.Region(self.nodes[idx][1])&k.Region(core)).is_empty()]
    unique={self.uf.find(i) for i in hits}
    if len(unique)!=1:self.errors.append('unresolved_MIM_plate');break
    roots.append(next(iter(unique)))
   if len(roots)==2:
    self.capacitors.append({'kind':'mim','x':b.center().x*self.scale,'y':b.center().y*self.scale,'w':b.width()*self.scale,'l':b.height()*self.scale,'roots':roots,'axis':'plate'})
  active_parents=list(self.r(65).each())
  for ch in (self.r(65)&self.r(66)).each():
   b=ch.bbox();x=b.center().x;y=b.center().y
   gate=self.at('poly',x,y)
   # Source/drain continuation determines the length axis. Min/max bbox
   # dimensions are wrong for legitimate long-channel devices with L > W.
   lr=[self.at('diff',px,py) for px,py in [(b.left-2,y),(b.right+2,y)]]
   bt=[self.at('diff',px,py) for px,py in [(x,b.bottom-2),(x,b.top+2)]]
   if bool(all(lr))==bool(all(bt)):
    self.errors.append('ambiguous_channel_orientation');continue
   horizontal=bool(all(lr));diffusion=lr if horizontal else bt
   if not gate or any(not q for q in diffusion):self.errors.append('unresolved_device_terminal');continue
   kind='pfet' if not (k.Region(ch)&self.r(64)).is_empty() else 'nfet'
   roots=[self.uf.find(diffusion[0][0]),self.uf.find(gate[0]),self.uf.find(diffusion[1][0])]
   rings=[]
   for idx in self.by_layer['tap']:
    tap=self.nodes[idx][1];tb=tap.bbox()
    if encloses_hole(tap,k.Point(x,y)):rings.append(idx)
   bodyroot=self.uf.find(min(rings,key=lambda idx:self.nodes[idx][1].bbox().area())) if rings else None
   gatecuts=[]
   for cut in self.r(66,44).each():
    if not (k.Region(cut)&k.Region(self.nodes[gate[0]][1])).is_empty():
     delta=(cut.bbox().center().y-y) if horizontal else (cut.bbox().center().x-x)
     gatecuts.append(1 if delta>0 else -1 if delta<0 else 0)
   self.channels.append({'kind':kind,'w':(b.height() if horizontal else b.width())*self.scale,
     'l':(b.width() if horizontal else b.height())*self.scale,'x':x*self.scale,'y':y*self.scale,
     'bbox':[b.left,b.bottom,b.right,b.top],'roots':roots,'diff_nodes':[diffusion[0][0],diffusion[1][0]],'body_root':bodyroot,
     'guarded':bool(rings),'gate_poly':gate[0],'axis':'x' if horizontal else 'y',
     'gate_contact_sides':sorted(set(gatecuts)),
     'active_parent':next((i for i,p in enumerate(active_parents) if near(p,x,y)),None)})
 def at(self,layer,x,y):
  if layer not in self.by_layer:return []
  return [i for i in self.by_layer[layer] if near(self.nodes[i][1],x,y)]
 def name(self,root):
  if root is None:return None
  labels=self.root_labels.get(root,set());return next(iter(labels)) if len(labels)==1 else '@'+str(root)
 def basic_checks(self,task,strict=True):
  errors=list(self.errors)
  if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,99}',self.top.name):errors.append('unsafe_cell_name')
  if self.area<=0 or self.bbox.empty():errors.append('empty_gds')
  if max(abs(v*self.scale) for v in [self.bbox.left,self.bbox.right,self.bbox.bottom,self.bbox.top])>1000:errors.append('coordinate_limit')
  allowed={(64,20),(65,20),(65,44),(66,20),(66,44),(67,20),(67,44),(68,20),(68,44),(69,20),(69,44),(70,20),(70,44),(71,20),(71,44),(72,20),(89,44),(94,20),(93,44),(95,20),(79,20),(78,44),(81,20),(80,20),(86,20),(66,13),(125,44)}
  for spec,reg in self.regions.items():
   if strict and not reg.is_empty() and spec not in allowed:errors.append('unapproved_layer:'+str(spec))
   for poly in reg.each():
    for pt in poly.each_point_hull():
     if abs(pt.x*self.scale/.005-round(pt.x*self.scale/.005))>1e-5 or abs(pt.y*self.scale/.005-round(pt.y*self.scale/.005))>1e-5:
      errors.append('off_manufacturing_grid');break
  expected=set(task['ports']);actual=set(self.label_roots)
  if strict:
   if expected!=actual:errors.append('pin_set_mismatch:'+str(sorted(actual^expected)))
   counts=collections.Counter(q['name'] for q in self.labels)
   if any(v!=1 for v in counts.values()):errors.append('one_top_label_per_port_required')
   if any(q['datatype']!=16 for q in self.labels):errors.append('non_top_pin_label')
  return sorted(set(errors))
 def metal_for_net(self,name,layer,netmap=None):
  netmap=netmap or {};roots={self.uf.find(i) for i in range(len(self.nodes)) if netmap.get(self.name(self.uf.find(i)),self.name(self.uf.find(i)))==name};r=k.Region()
  for idx in self.by_layer['m'+str(layer)]:
   if self.uf.find(idx) in roots:r.insert(self.nodes[idx][1])
  r.merge();return r
 def constraint_checks(self,task,netmap=None):
  cons=task.get('constraints',{});errors=[];details={}
  netmap=netmap or {}
  def nam(root):return netmap.get(self.name(root),self.name(root))
  def selected(selector):
   unknown=set(selector)-{'any_of','kind','gate','drain','net','terminals','w_um','l_um'}
   if unknown:raise ValueError('Unsupported GDS selector fields: '+','.join(sorted(unknown)))
   if 'any_of' in selector:
    if not isinstance(selector['any_of'],list) or not selector['any_of']:raise ValueError('Empty selector union')
    result=[]
    for child in selector['any_of']:
     for d in selected(child):
      if not any(d is other for other in result):result.append(d)
    return result
   out=[]
   candidates=self.capacitors if selector.get('kind')=='mim' else self.resistors if selector.get('kind')=='res' else self.channels
   for d in candidates:
    if any(key in selector and abs(d[dimension]-selector[key])>.0005 for key,dimension in [('w_um','w'),('l_um','l')]):continue
    if selector.get('terminals') and sorted(selector['terminals'])!=sorted(nam(r) for r in d['roots']):continue
    if selector.get('net') and selector['net'] not in [nam(r) for r in d['roots']]:continue
    if selector.get('gate') and nam(d['roots'][1])!=selector['gate']:continue
    if selector.get('kind') and d['kind']!=selector['kind']:continue
    if selector.get('drain') and selector['drain'] not in [nam(d['roots'][0]),nam(d['roots'][2])]:continue
    out.append(d)
   return out
  guarded=all(d['guarded'] and d['body_root'] is not None and len(self.root_labels.get(d['body_root'],set()))==1 for d in self.channels)
  if cons.get('guard_rings') and not guarded:errors.append('guard_missing_open_or_unpowered')
  if cons.get('guard_rings'):
   for core in self.r(66,13).each():
    pt=core.bbox().center();rings=[i for i in self.by_layer['tap'] if encloses_hole(self.nodes[i][1],pt)]
    if not rings or any(not self.root_labels.get(self.uf.find(i)) for i in rings):errors.append('resistor_guard_missing_open_or_unpowered')
  for j,pair in enumerate(cons.get('symmetric_pairs',[])):
   a=selected(pair['a']);b=selected(pair['b']);key='symmetry_'+str(j)
   if len(a)!=len(b) or not a:errors.append(key+':count');continue
   axis=sum(d['x'] for d in a+b)/len(a+b)
   aa=sorted((round(2*axis-d['x'],3),round(d['y'],3),d['kind'],round(d['w'],3),round(d['l'],3)) for d in a)
   bb=sorted((round(d['x'],3),round(d['y'],3),d['kind'],round(d['w'],3),round(d['l'],3)) for d in b)
   if aa!=bb:errors.append(key+':device_geometry')
   details[key]={'axis_x_um':axis,'a_count':len(a),'b_count':len(b)}
   # Diff paths: compare lengths/areas by layer, and literal reflected polygons
   # when requested. Labels alone never supply a path.
   for na,nb in pair.get('nets',[]):
    for layer in [3,4]:
     ra=self.metal_for_net(na,layer,netmap);rb=self.metal_for_net(nb,layer,netmap)
     balance=abs(ra.area()-rb.area())/max(ra.area(),rb.area(),1)
     details[key].setdefault('route_metrics',[]).append({'nets':[na,nb],'layer':layer,'areas_um2':[ra.area()*self.scale**2,rb.area()*self.scale**2],'relative_area_difference':balance})
     if pair.get('route_mirror',False):
      # Mirror around x=axis: R90+mirror reflects x, then translate.
      rr=ra.transformed(k.Trans(k.Trans.M90,round(2*axis/self.scale),0))
      if not (rr^rb).is_empty():errors.append(key+f':route_mirror_m{layer}')
     elif pair.get('route_balance',False):
      if balance>pair.get('route_tolerance',.2):errors.append(key+f':route_balance_m{layer}')
  for j,pair in enumerate(cons.get('balanced_routing',[])):
   nets=pair.get('nets');layers=pair.get('layers',[3,4]);tolerance=pair.get('tolerance',.2);tag='route_balance_'+str(j)
   if not isinstance(nets,list) or len(nets)!=2 or len(set(nets))!=2 or any(not isinstance(n,str) for n in nets):raise ValueError('Two distinct routing nets required')
   if not isinstance(layers,list) or not layers or len(set(layers))!=len(layers) or any(not isinstance(n,int) or isinstance(n,bool) or not 1<=n<=5 for n in layers):raise ValueError('Explicit routing metal layers required')
   if not isinstance(tolerance,(int,float)) or isinstance(tolerance,bool) or not math.isfinite(tolerance) or not 0<=tolerance<=1:raise ValueError('Finite routing balance tolerance required')
   present={nam(self.uf.find(i)) for i in range(len(self.nodes))}
   if any(n not in present for n in nets):errors.append(tag+':missing_net')
   metrics=[]
   for layer in layers:
    ra,rb=[self.metal_for_net(n,layer,netmap) for n in nets];balance=abs(ra.area()-rb.area())/max(ra.area(),rb.area(),1)
    metrics.append({'nets':nets,'layer':layer,'areas_um2':[ra.area()*self.scale**2,rb.area()*self.scale**2],'relative_area_difference':balance,'both_layer_unused':ra.is_empty() and rb.is_empty()})
    if balance>tolerance:errors.append(tag+f':relative_area_m{layer}')
   details[tag]={'nets':nets,'tolerance':tolerance,'route_metrics':metrics,'device_reflection_required':False}
  for j,group in enumerate(cons.get('matching_groups',[])):
   parts=[selected(s) for s in group['members']];tag='matching_'+str(j)
   if any(not a for a in parts):errors.append(tag+':missing');continue
   if any({id(d) for d in a}&{id(d) for d in b} for i,a in enumerate(parts) for b in parts[i+1:]):errors.append(tag+':overlapping_member_selection')
   counts=[len(a) for a in parts]
   ratio=group.get('ratio')
   if ratio is not None:
    if not isinstance(ratio,list) or len(ratio)!=len(parts) or any(not isinstance(n,int) or isinstance(n,bool) or n<=0 for n in ratio):raise ValueError('Positive integer matching ratio required')
    if any(counts[i]*ratio[0]!=counts[0]*ratio[i] for i in range(len(parts))):errors.append(tag+':finger_ratio')
   elif len(set(counts))!=1:errors.append(tag+':finger_count')
   shapes=[[(d['kind'],round(d['w'],4),round(d['l'],4),d['axis']) for d in a] for a in parts]
   if ratio is not None:
    if len({v for seq in shapes for v in seq})!=1:errors.append(tag+':unit_dimensions_orientation')
   elif any(sorted(s)!=sorted(shapes[0]) for s in shapes):errors.append(tag+':dimensions_orientation')
   if group.get('same_orientation'):
    if len({(d['axis'],tuple(d.get('gate_contact_sides',[]))) for a in parts for d in a})!=1:errors.append(tag+':gate_contact_orientation')
   if group.get('common_centroid'):
    cent=[(sum(d['x'] for d in a)/len(a),sum(d['y'] for d in a)/len(a)) for a in parts]
    tolerance=group.get('centroid_tolerance_um',.005)
    if not isinstance(tolerance,(int,float)) or not math.isfinite(tolerance) or not 0<=tolerance<=.5:raise ValueError('Invalid centroid tolerance')
    if max(abs(c[z]-cent[0][z]) for c in cent for z in [0,1])>tolerance:errors.append(tag+':centroid')
    moments=[(sum((d['x']-c[0])**2 for d in a)/len(a),sum((d['y']-c[1])**2 for d in a)/len(a)) for a,c in zip(parts,cent)]
    # Balanced second moments plus interleaving: excludes segregated islands.
    if group.get('check_second_moment',True) and ratio is None and len(parts)==2 and any(abs(moments[0][z]-moments[1][z])>group.get('moment_tolerance_um2',8.01) for z in [0,1]):errors.append(tag+':environment_moment')
    sequence=sorted([(d['y'],d['x'],i) for i,a in enumerate(parts) for d in a])
    changes=sum(a[2]!=b[2] for a,b in zip(sequence,sequence[1:]))
    if changes<2:errors.append(tag+':noninterleaved')
    if ratio is None and len(sequence)==4 and [v[2] for v in sequence] not in [[0,1,1,0],[1,0,0,1]]:errors.append(tag+':not_ABBA_or_BAAB')
    details[tag]={'centroids_um':cent,'moments_um2':moments,'transitions':changes,'counts':counts,'ratio':ratio}
   elif group.get('interdigitated'):
    sequence=sorted([(d['y'],d['x'],i) for i,a in enumerate(parts) for d in a]);changes=sum(a[2]!=b[2] for a,b in zip(sequence,sequence[1:]))
    if changes<group.get('minimum_transitions',2):errors.append(tag+':noninterleaved')
    details[tag]={'transitions':changes,'counts':counts,'ratio':ratio}
  for j,dm in enumerate(cons.get('dummies',[])):
   selector=dm['selector'];active=selected(selector)
   if not active:errors.append('dummies:no_active');continue
   axes={d['axis'] for d in active}
   if len(axes)!=1:errors.append('dummies:mixed_array_axes');continue
   along='x' if next(iter(axes))=='x' else 'y';across='y' if along=='x' else 'x'
   lo=min(d[along] for d in active);hi=max(d[along] for d in active);body=dm['net']
   dums=[d for d in self.channels if all(nam(r)==body for r in d['roots']) and (not dm.get('dummy_kind') or d['kind']==dm['dummy_kind']) and ('dummy_w' not in dm or abs(d['w']-dm['dummy_w'])<.0001) and ('dummy_l' not in dm or abs(d['l']-dm['dummy_l'])<.0001)]
   left=[d for d in dums if d[along]<lo and any(abs(d[across]-q[across])<.005 for q in active)]
   right=[d for d in dums if d[along]>hi and any(abs(d[across]-q[across])<.005 for q in active)]
   if len(left)<dm.get('each_end',1) or len(right)<dm.get('each_end',1):errors.append('dummies:missing_ends')
   if dm.get('per_row',False):
    for y in {round(d[across],3) for d in active}:
     row=[d for d in active if abs(d[across]-y)<.005];xmin=min(d[along] for d in row);xmax=max(d[along] for d in row)
     if sum(d[along]<xmin and abs(d[across]-y)<.005 for d in dums)<dm.get('each_end',1) or sum(d[along]>xmax and abs(d[across]-y)<.005 for d in dums)<dm.get('each_end',1):errors.append('dummies:missing_row_ends')
  for net,spec in cons.get('net_classes',{}).items():
   if spec.get('min_width_um'):
    for layer in [3,4]:
     r=self.metal_for_net(net,layer,netmap)
     if not r.width_check(round((spec['min_width_um']-1e-4)/self.scale)).is_empty():errors.append('sensitive_width:'+net)
  if cons.get('max_aspect_ratio'):
   aspect=max(self.bbox.width()/max(self.bbox.height(),1),self.bbox.height()/max(self.bbox.width(),1))
   if aspect>cons['max_aspect_ratio']:errors.append('aspect_ratio')
  if cons.get('external_pins'):
   from verifier.external_pins import check as check_external_pins
   pin_errors,pin_details=check_external_pins(self,cons['external_pins']);errors+=pin_errors;details['external_pins']=pin_details
  return {'pass':not errors,'errors':sorted(set(errors)),'details':details}
