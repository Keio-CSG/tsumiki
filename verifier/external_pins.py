"""External-port shape/layer/boundary checks from the actual GDS only."""
import math
import klayout.db as k

def check(geometry,rules):
 errors=[];details={};bb=geometry.bbox;s=geometry.scale
 for net,rule in rules.items():
  layer=rule['layer'];layer=int(layer[3:]) if isinstance(layer,str) and layer.startswith('met') else layer
  edge=rule['edge'];tolerance=rule.get('edge_tolerance_um',.30)
  if layer not in [3,4] or edge not in ['west','east','north','south'] or not isinstance(tolerance,(int,float)) or not math.isfinite(tolerance) or not 0<tolerance<=.30:raise ValueError('Invalid fixed external-pin rule')
  labels=[p for p in geometry.labels if p['name']==net]
  if len(labels)!=1:errors.append('external_pin:'+net+':unique_label');continue
  p=labels[0]
  if p['layer']!=67+layer or p['datatype']!=16:errors.append('external_pin:'+net+':layer')
  point=k.Point(p['x'],p['y'])
  if not any(poly.inside(point) for poly in geometry.r(67+layer).each()):errors.append('external_pin:'+net+':no_physical_pad')
  distance={'west':abs(p['x']-bb.left),'east':abs(p['x']-bb.right),'south':abs(p['y']-bb.bottom),'north':abs(p['y']-bb.top)}[edge]*s
  if distance>tolerance+1e-9:errors.append('external_pin:'+net+':edge')
  details[net]={'layer':p['layer'],'required_metal':layer,'edge':edge,'edge_distance_um':distance,'edge_tolerance_um':tolerance,'position_um':[p['x']*s,p['y']*s]}
 return errors,details
