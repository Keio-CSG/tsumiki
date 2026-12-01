"""Finite waveform metrics; no PDK or simulation-driver assumptions."""
import math

def validate(time,signal):
    if len(time)!=len(signal) or len(time)<3:raise ValueError('At least three aligned samples required')
    if any(not math.isfinite(x) for x in [*time,*signal]):raise ValueError('Nonfinite waveform')
    if any(b<=a for a,b in zip(time,time[1:])):raise ValueError('Time must be strictly increasing')

def settling(time,signal,*,event,deadline,end,band,target,minimum_tail):
    """Conservative sampled last-entry time and a fixed post-deadline band test.

    Crossing the band once is insufficient. The complete tail must stay in
    band, and its observation length and sample resolution are reported.
    """
    validate(time,signal)
    if not all(math.isfinite(v) for v in [event,deadline,end,band,target,minimum_tail]) or not event<deadline<end or band<=0 or minimum_tail<=0:raise ValueError('Explicit finite settling definition required')
    if time[0]>event or time[-1]<end:raise ValueError('Waveform does not cover the fixed window')
    tail=[i for i,t in enumerate(time) if deadline<=t<=end]
    window=[i for i,t in enumerate(time) if event<=t<=end]
    if len(tail)<3 or time[tail[-1]]-time[tail[0]]<minimum_tail:raise ValueError('Insufficient settled-tail coverage')
    error=max(abs(signal[i]-target) for i in tail);outside=[i for i in window if abs(signal[i]-target)>band]
    last=None
    if not outside:last=event
    elif outside[-1]<window[-1]:last=time[outside[-1]+1]
    return {'pass':error<=band and last is not None and last<=deadline,'last_entry_seconds':None if last is None else last-event,'max_post_deadline_error':error,'band':band,'target':target,'max_sample_step_seconds':max(b-a for a,b in zip(time,time[1:])),'tail_observation_seconds':time[tail[-1]]-time[tail[0]],'method':'sampled upper bound on last entry; all fixed-window tail samples checked'}

def frequency(time,signal,*,start,end,level,min_cycles=5,max_relative_period_spread=.05):
    validate(time,signal)
    if not time[0]<=start<end<=time[-1] or min_cycles<2:raise ValueError('Fixed frequency window and cycle count required')
    edges=[]
    for a,b,va,vb in zip(time,time[1:],signal,signal[1:]):
        if va<level<=vb:
            crossing=a+(b-a)*(level-va)/(vb-va)
            if start<=crossing<=end:edges.append(crossing)
    periods=[b-a for a,b in zip(edges,edges[1:])]
    if len(periods)<min_cycles:raise ValueError('Insufficient complete post-startup cycles')
    mean=sum(periods)/len(periods);spread=(max(periods)-min(periods))/mean
    return {'frequency_Hz':1/mean,'cycles':len(periods),'relative_period_spread':spread,'stable':spread<=max_relative_period_spread,'method':'interpolated rising crossings in the fixed window'}
