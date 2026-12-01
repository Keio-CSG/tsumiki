"""Public fixed PEX+ngspice manifest runner. Not terminal-signature grading."""
import hashlib,json,math,os,re,resource,subprocess,time
from pathlib import Path
from verifier.solver_policy import render_solver, verify_solver, POLICY
from verifier.pex_support.manifest import validate
from verifier.pex_support.measure import named as _measure,metric
from verifier.pex_support.bench import validate as validate_bench
from verifier.pex_support.waveform_manifest import exports as waveform_exports,measure as waveform_measure

VERSION='functional.manifest.4.klu.dev'
from verifier.pdk_config import get_pdk_config
NUMBER=r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
def limits():
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));resource.setrlimit(resource.RLIMIT_CPU,(600,600));resource.setrlimit(resource.RLIMIT_AS,(3*1024**3,3*1024**3));resource.setrlimit(resource.RLIMIT_FSIZE,(64*1024**2,64*1024**2))

def wrapper(pex,task):
    headers=re.findall(r'^\s*\.subckt\s+(\S+)\s+([^\n]+)',pex,re.I|re.M)
    selected=[(name,ports.split()) for name,ports in headers if name.lower()==task.get('subckt','TOP').lower()]
    if not selected and len(headers)==1:selected=[(headers[0][0],headers[0][1].split())]
    if len(selected)!=1:raise ValueError('PEX top not found uniquely')
    name,ports=selected[0]
    if set(ports)!=set(task['ports']) or len(ports)!=len(task['ports']):raise ValueError('PEX port set differs from task')
    return pex+'\n.subckt DUT_WRAPPER '+' '.join(task['ports'])+'\nXPEX '+' '.join(ports)+' '+name+'\n.ends DUT_WRAPPER\n'

def evaluate(task,pex_path,manifest,package,work,pex_variants=None,source_kind="PEX",verified_pex_mode='C'):
    package=Path(package).resolve();work=Path(work).resolve();work.mkdir(parents=True,exist_ok=True)
    validate(manifest,allow_empty=True)
    if source_kind not in ['PEX','schematic']:raise ValueError('Invalid electrical source kind')
    tests=manifest['tests'];unit=manifest.get('credit_unit','test')
    denominator=sum(len(t['measures']) for t in tests) if unit=='metric' else len(tests)
    out={'version':VERSION,'solver_policy':POLICY,'PEX':False,'pex_mode':manifest['pex_mode'],
        'manifest_sha256':hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest(),
        'passed':0,'total':denominator,'credit_unit':unit,'credit':0.,'pass':False,'items':[]}
    if manifest['pex_mode'] not in ['C','RC']:raise ValueError('Manifest must state C or RC extraction')
    if source_kind=='PEX' and manifest['pex_mode']!=verified_pex_mode:
        out['reason']='requested_extraction_mode_not_verified';(work/'functional.json').write_text(json.dumps(out,indent=2));return out
    if not pex_path or not Path(pex_path).is_file():out['reason']='missing_verified_PEX';(work/'functional.json').write_text(json.dumps(out,indent=2));return out
    pex=Path(pex_path).read_text();out['pex_sha256']=hashlib.sha256(pex.encode()).hexdigest();out['PEX']=source_kind=='PEX';out['analysis_source']=source_kind
    for test in tests:
        start=time.monotonic();item={'id':test['id'],'pass':False,'measures':{}}
        dest=work/test['id']
        if not re.fullmatch(r'[A-Za-z0-9_\-]{1,80}',test['id']):raise ValueError('Unsafe test identifier')
        dest.mkdir(exist_ok=True)
        try:
            tb=(package/test['tb']).resolve()
            if not tb.is_relative_to(package) or not tb.is_file():raise ValueError('Testbench outside public package')
            variant=test.get('pex_variant','nominal')
            selected=pex if variant=='nominal' else (pex_variants or {}).get(variant)
            if selected is None:raise ValueError('Required PEX variant missing: '+variant)
            (dest/'dut_pex.spice').write_text(wrapper(selected,task))
            corner=test.get('corner','tt')
            if corner not in ['tt','ss','ff']:raise ValueError('Unsupported public corner')
            bench=validate_bench(tb.read_text())
            temperatures=re.findall(r'^\s*\.temp\s+([^\n]+)',bench,re.M|re.I)
            if len(temperatures)!=1 or temperatures[0].strip() not in ['27','27.0']:
                raise ValueError('Scored bench must explicitly use .temp 27 only')
            if bench.count('@@PDK_LIB@@')!=1:raise ValueError('TB must declare one PDK library placeholder')
            cfg=get_pdk_config()
            if cfg.spice_lib is None or not cfg.spice_lib.is_file():raise RuntimeError('Configure PDK_ROOT or SKY130_SPICE_LIB before electrical verification')
            bench=bench.replace('@@PDK_LIB@@',f'.lib {cfg.spice_lib} {corner}')
            # A task-owned public bench has explicit include and named DUT_WRAPPER.
            if '.include dut_pex.spice' not in bench:raise ValueError('TB must include dut_pex.spice')
            bench,waveform_files=waveform_exports(bench,[r['waveform'] for r in test['measures'] if 'waveform' in r])
            bench,solver_proof=render_solver(bench)
            item['solver']=solver_proof
            (dest/'solver_render.json').write_text(json.dumps(solver_proof,indent=2)+'\n')
            (dest/'bench.spice').write_text(bench)
            timeout=float(test['timeout_seconds'])
            if not 0<timeout<=600:raise ValueError('Test timeout outside bound')
            with (dest/'ngspice.log').open('w') as log:
                proc=subprocess.run([cfg.ngspice_bin,'-n','-b','bench.spice'],cwd=dest,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,preexec_fn=limits,env={**os.environ,'OMP_NUM_THREADS':'1'})
            text=(dest/'ngspice.log').read_text();item['returncode']=proc.returncode
            item['solver']['actual']=verify_solver(text,item['solver']['selected'])
            (dest/'solver_render.json').write_text(json.dumps(item['solver'],indent=2)+'\n')
            for rule in test['measures']:
                extra={}
                if 'waveform' in rule:
                    definition=rule['waveform'];path=dest/waveform_files[definition['vector']]
                    val,okay,detail=waveform_measure(path,definition);extra={'waveform':detail,'waveform_sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
                else:val=metric(text,rule);okay=val is not None
                if okay and 'min' in rule:okay=val>=rule['min']
                if okay and 'max' in rule:okay=val<=rule['max']
                item['measures'][rule['name']]={'value':val,'pass':bool(okay),'unit':rule['unit'],'limits':{k:rule[k] for k in ['min','max'] if k in rule},**extra}
            item['pass']=bool(test['measures']) and proc.returncode==0 and all(v['pass'] for v in item['measures'].values())
        except Exception as e:item['error']=type(e).__name__+': '+str(e)
        item['seconds']=time.monotonic()-start;out['items'].append(item)
    out['test_passed']=sum(t['pass'] for t in out['items']);out['test_total']=len(tests)
    # A simulator failure cannot earn credit from partial output printed before it failed.
    out['passed']=(sum(m['pass'] for t in out['items'] if t.get('returncode')==0 and not t.get('error') for m in t['measures'].values())
                   if unit=='metric' else out['test_passed'])
    out['test_passing_fraction']=out['test_passed']/max(1,out['test_total']);out['credit_passing_fraction']=out['passed']/max(1,out['total']);out['credit']=out['credit_passing_fraction'] if out['PEX'] else 0.;out['pass']=bool(tests) and out['test_passed']==len(tests)
    (work/'functional.json').write_text(json.dumps(out,indent=2));return out
