"""Process-independent electrical manifest validation and threshold policies."""
import math,re

class ManifestError(ValueError):pass

def finite(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)

def validate(manifest,allow_empty=False):
    if 'gradient' in manifest:raise ManifestError('Compile author gradient declarations into explicit fixed PEX variant tests')
    if manifest.get('pex_mode') not in ['C','RC']:raise ManifestError('pex_mode must be C or RC')
    tests=manifest.get('tests')
    if not isinstance(tests,list) or (not tests and not allow_empty):raise ManifestError('Nonempty fixed tests required')
    if manifest.get('credit_unit','test') not in ['test','metric']:raise ManifestError('Declare credit_unit test or metric')
    ids=set()
    for test in tests:
        if test.get('corner','tt')!='tt' or test.get('temperature_C',test.get('temp_C',27))!=27:
            raise ManifestError('Scored tests require TT / 27 C; preserve other corners as informational')
        if 'waveform_crosscheck' in test:raise ManifestError('Compile waveform crosschecks into required waveform measures')
        if test.get('gradient_injection',{}).get('applies'):raise ManifestError('Expand required gradient orientations into fixed PEX variants')
        if test.get('scored') is False:raise ManifestError('Remove unscored diagnostics from the fixed electrical manifest')
        name=test.get('id','')
        if not re.fullmatch(r'[A-Za-z0-9_\-]{1,80}',name) or name in ids:raise ManifestError('Invalid or duplicate test id')
        ids.add(name)
        if not finite(test.get('timeout_seconds')) or not 0<test['timeout_seconds']<=600:raise ManifestError('Explicit bounded test timeout required')
        if not isinstance(test.get('tb'),str) or not test['tb']:raise ManifestError('Public testbench required')
        rules=test.get('measures');seen=set()
        if not isinstance(rules,list) or not rules:raise ManifestError('Every test needs measured limits')
        for rule in rules:
            metric=rule.get('name','')
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}',metric) or metric in seen:raise ManifestError('Invalid or duplicate metric id')
            seen.add(metric)
            if 'waveform' in rule:
                from .waveform_manifest import validate as validate_waveform
                validate_waveform(rule['waveform'])
                if any(k in rule for k in ['sources','scale','offset','reduce','absolute','absolute_sources']):raise ManifestError('Waveform metrics use declared physical units without log reductions')
            if 'sources' in rule:
                sources=rule['sources'];method=rule.get('reduce','identity')
                if not isinstance(sources,list) or not sources or any(not isinstance(n,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}',n) for n in sources):raise ManifestError('Finite named sources required')
                if method not in ['identity','max','min','mean','difference']:raise ManifestError('Unknown metric reduction')
                if method=='identity' and len(sources)!=1:raise ManifestError('Identity needs one source')
                if method=='difference' and len(sources)!=2:raise ManifestError('Difference needs two sources')
            if any(not finite(rule.get(k,default)) for k,default in [('scale',1),('offset',0)]):raise ManifestError('Finite unit conversion required')
            if not isinstance(rule.get('unit'),str) or not rule['unit']:raise ManifestError('Metric unit required')
            bounds={k:rule[k] for k in ['min','max'] if k in rule}
            if not bounds or any(not finite(v) for v in bounds.values()):raise ManifestError('Finite explicit metric limits required')
            if 'min' in bounds and 'max' in bounds and bounds['min']>bounds['max']:raise ManifestError('Reversed metric interval')
    return manifest

def derive(schematic_value,policy):
    """Only declared policies; never fit a limit to a submitted layout."""
    if not finite(schematic_value):raise ManifestError('Finite schematic measurement required')
    s=schematic_value;kind=policy['kind']
    if kind=='relative_min':
        if s<=0:raise ManifestError('Positive reference required for relative minimum')
        return {'min':s*policy.get('fraction',.85)}
    if kind=='gain_db_min':return {'min':s+20*math.log10(policy.get('fraction',.85))}
    if kind=='phase_margin_min':return {'min':max(s-policy.get('degradation_degrees',7),policy.get('floor_degrees',45))}
    if kind=='relative_band':
        d=abs(s)*policy.get('fraction',.1);return {'min':s-d,'max':s+d}
    if kind=='delay_max':
        if s<=0:raise ManifestError('Positive delay reference required')
        return {'max':s*policy.get('factor',1.25)}
    if kind=='absolute_band':
        limit=policy.get('limit')
        if not finite(limit) or limit<0:raise ManifestError('Absolute family limit is unresolved')
        return {'min':-limit,'max':limit}
    if kind=='degradation_band':
        d=policy.get('degradation')
        if not finite(d) or d<0:raise ManifestError('Fixed degradation allowance required')
        return {'min':s-d,'max':s+d}
    if kind=='upper_delta':
        d=policy.get('delta')
        if not finite(d) or d<0:raise ManifestError('Fixed upper allowance required')
        return {'max':s+d}
    if kind=='equal':
        value=policy.get('value')
        if not finite(value):raise ManifestError('Explicit equality value required')
        return {'min':value,'max':value}
    raise ManifestError('Unknown threshold policy: '+str(kind))
