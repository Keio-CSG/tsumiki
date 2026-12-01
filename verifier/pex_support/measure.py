"""Finite named measurements and declarative, non-executable unit reductions."""
import math,re
NUMBER=r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
def named(log,name):
    values=re.findall(r'^\s*RESULT\s+'+re.escape(name)+r'\s*=\s*('+NUMBER+r')(?=\s|$)',log,re.M|re.I)
    if not values:values=re.findall(r'^\s*'+re.escape(name)+r'\s*=\s*('+NUMBER+r')(?=\s|$)',log,re.M|re.I)
    if len(values)!=1:return None
    value=float(values[0]);return value if math.isfinite(value) else None

def metric(log,rule):
    sources=rule.get('sources')
    if sources is None:return named(log,rule['name'])
    values=[named(log,name) for name in sources]
    if any(v is None for v in values):return None
    if rule.get('absolute_sources',False):values=list(map(abs,values))
    method=rule.get('reduce','identity')
    if method=='max':value=max(values)
    elif method=='min':value=min(values)
    elif method=='mean':value=sum(values)/len(values)
    elif method=='difference':value=values[0]-values[1]
    elif method=='identity':value=values[0]
    else:raise ValueError('Unqualified metric reduction')
    value=value*rule.get('scale',1)+rule.get('offset',0)
    if rule.get('absolute',False):value=abs(value)
    return value if math.isfinite(value) else None
