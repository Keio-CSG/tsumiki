"""Content-addressed GDS grading cache; no model metadata is trusted."""
import hashlib,json,os,shutil,tempfile
from pathlib import Path
import klayout.db as k

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def canonical_gds(path,translation_invariant=False):
    ly=k.Layout();ly.read(str(path));tops=ly.top_cells()
    if len(tops)!=1:raise ValueError('Exactly one top cell required')
    top=tops[0];top.flatten(-1);bb=top.bbox()
    tr=k.Trans(-bb.left,-bb.bottom) if translation_invariant else k.Trans()
    layers=[]
    for i in ly.layer_indices():
        info=ly.get_info(i);reg=k.Region();labels=[]
        for sh in top.shapes(i).each():
            if sh.is_text():
                t=sh.text.transformed(tr);labels.append((t.string,t.x,t.y))
            elif sh.is_box():reg.insert(sh.box)
            elif sh.is_polygon():reg.insert(sh.polygon)
            elif sh.is_path():reg.insert(sh.path.polygon())
            else:raise ValueError('Unsupported shape in canonical hash')
        shapes=sorted(p.transformed(tr).to_s() for p in reg.merged().each())
        if shapes or labels:layers.append((info.layer,info.datatype,shapes,sorted(labels)))
    return digest({'top':top.name,'dbu':ly.dbu,'layers':sorted(layers)})

class GradeCache:
    def __init__(self,root,dependencies):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.dependencies={str(p):hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in sorted(map(str,dependencies))}
    def key(self,gds,task,options):
        return digest({'gds':canonical_gds(gds),'task':task,'options':options,'dependencies':self.dependencies})
    def restore(self,key,destination):
        source=self.root/key
        if not (source/'COMPLETE.json').is_file():return False
        manifest=json.loads((source/'COMPLETE.json').read_text())
        for name,sha in manifest.items():
            if hashlib.sha256((source/name).read_bytes()).hexdigest()!=sha:raise ValueError('Corrupt grade cache')
        shutil.copytree(source,destination,dirs_exist_ok=True)
        return True
    def put(self,key,source):
        dest=self.root/key
        if dest.exists():return
        tmp=Path(tempfile.mkdtemp(prefix='cache-',dir=self.root))
        try:
            manifest={}
            for p in sorted(Path(source).rglob('*')):
                if p.is_symlink():raise ValueError('Symlink in grade artifacts')
                if not p.is_file() or p.name=='COMPLETE.json':continue
                rel=p.relative_to(source);out=tmp/rel;out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,out)
                manifest[str(rel)]=hashlib.sha256(out.read_bytes()).hexdigest()
            (tmp/'COMPLETE.json').write_text(json.dumps(manifest,sort_keys=True))
            try:os.rename(tmp,dest)
            except FileExistsError:pass
        finally:
            if tmp.exists():shutil.rmtree(tmp)
