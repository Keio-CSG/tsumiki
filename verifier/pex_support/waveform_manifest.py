"""Declarative waveform exports and measurements, with no command/file inputs."""
import math,re
from .waveform import settling,frequency

def validate(rule):
    kind=rule.get('kind')
    if kind=='settling':
        required={'event','deadline','end','band','target','minimum_tail'}
        outputs={'last_entry_seconds','max_post_deadline_error'}
    elif kind=='frequency':
        required={'start','end','level','min_cycles','max_relative_period_spread'}
        outputs={'frequency_Hz','relative_period_spread'}
    else:raise ValueError('Unknown waveform measurement kind')
    allowed=required|{'kind','vector','result','max_sample_step_seconds'}
    if set(rule)!=allowed:raise ValueError('Waveform definition must have exactly the fixed required fields')
    if not re.fullmatch(r'[vi]\([A-Za-z][A-Za-z0-9_]*\)',rule['vector'],re.I):raise ValueError('Waveform vector must be a single voltage or current')
    if rule['result'] not in outputs:raise ValueError('Invalid waveform result field')
    if any(not isinstance(rule[k],(int,float)) or isinstance(rule[k],bool) or not math.isfinite(rule[k]) for k in required|{'max_sample_step_seconds'}):raise ValueError('Finite waveform definition required')
    if rule['max_sample_step_seconds']<=0:raise ValueError('Positive waveform resolution bound required')
    if kind=='settling' and not (rule['event']<rule['deadline']<rule['end'] and rule['band']>0 and 0<rule['minimum_tail']<=rule['end']-rule['deadline']):raise ValueError('Invalid settling window/band')
    if kind=='frequency' and not (rule['start']<rule['end'] and rule['min_cycles']>=2 and int(rule['min_cycles'])==rule['min_cycles'] and rule['max_relative_period_spread']>=0):raise ValueError('Invalid frequency window/cycles')
    return rule

def exports(bench,rules):
    """Call only after validating the public bench's original file commands."""
    vectors=[]
    for rule in rules:
        validate(rule)
        if rule['vector'] not in vectors:vectors.append(rule['vector'])
    if not vectors:return bench,{}
    lines=bench.splitlines();starts=[i for i,line in enumerate(lines) if line.strip().lower()=='.control'];ends=[i for i,line in enumerate(lines) if line.strip().lower()=='.endc']
    if len(starts)!=1 or len(ends)!=1 or starts[0]>=ends[0]:raise ValueError('Waveform export needs one public control block')
    quits=[i for i,line in enumerate(lines) if line.strip().lower()=='quit']
    if len(quits)>1 or (quits and not starts[0]<quits[0]<ends[0]):raise ValueError('Ambiguous control exit')
    at=quits[0] if quits else ends[0];names={v:f'waveform_{i}.dat' for i,v in enumerate(vectors)}
    lines[at:at]=['set numdgt=15','set wr_singlescale','unset wr_vecnames']+['wrdata '+names[v]+' '+v for v in vectors]
    return '\n'.join(lines)+'\n',names

def measure(path,rule):
    validate(rule);time=[];signal=[]
    with open(path) as f:
        for line in f:
            words=line.split()
            if not words:continue
            if len(words)!=2:raise ValueError('Exactly two waveform columns required')
            t,v=map(float,words);time.append(t);signal.append(v)
    args={k:v for k,v in rule.items() if k not in {'kind','vector','result','max_sample_step_seconds'}}
    result=(settling if rule['kind']=='settling' else frequency)(time,signal,**args)
    step=max(b-a for a,b in zip(time,time[1:]));resolved=step<=rule['max_sample_step_seconds']*(1+1e-9)
    okay=result.get('pass',result.get('stable',False)) and resolved
    result['sampling_resolution_pass']=resolved;result['sample_count']=len(time);result['max_sample_step_seconds']=step
    return result.get(rule['result']),bool(okay),result
