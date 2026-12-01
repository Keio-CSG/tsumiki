"""Pin-shape discovery for device instances, no task/grade/reference access."""
import collections
import klayout.db as k
class PinGraph:
    def __init__(self,ly,cell):
        self.ly=ly;self.cell=cell;self.reg={}
        for i in ly.layer_indices():self.reg[(ly.get_info(i).layer,ly.get_info(i).datatype)]=k.Region(cell.begin_shapes_rec(i)).merged()
        def r(l,d=20):return self.reg.get((l,d),k.Region())
        regs={'diff':r(65)-r(66)-r(65,13),'tap':r(65,44),'poly':r(66)-r(79)-r(66,13),'li':r(67)-r(67,13)}
        regs.update({f'm{i}':r(67+i)-r(67+i,13) for i in range(1,6)})
        self.nodes=[];self.by={}
        for name,reg in regs.items():
            self.by[name]=[]
            for p in reg.each():self.by[name].append(len(self.nodes));self.nodes.append((name,p))
        self.parent=list(range(len(self.nodes)))
        for cut,lo,hi in [(r(66,44),['diff','tap','poly'],['li']),(r(67,44),['li'],['m1']),(r(68,44),['m1'],['m2']),(r(69,44),['m2'],['m3']),(r(70,44)-r(89,44),['m3'],['m4']),(r(71,44),['m4'],['m5'])]:
            for p in cut.each():
                groups=[[j for layer in layers for j in self.by[layer] if not (k.Region(self.nodes[j][1])&k.Region(p)).is_empty()] for layers in [lo,hi]]
                for a in groups[0]:
                    for b in groups[1]:self.parent[self.root(a)]=self.root(b)
        self.channels=sorted([(p.bbox().center().x,p.bbox().center().y,p.bbox()) for p in (r(65)&r(66)).each()])
    def root(self,i):
        while self.parent[i]!=i:self.parent[i]=self.parent[self.parent[i]];i=self.parent[i]
        return i
    def at(self,layer,x,y):
        probe=k.Region(k.Box(x-1,y-1,x+1,y+1))
        hits=[i for i in self.by[layer] if not (k.Region(self.nodes[i][1])&probe).is_empty()]
        if not hits:raise ValueError('No native terminal conductor')
        return self.root(hits[0])
    def shapes(self,root):
        for lev in ['m5','m4','m3','m2','m1','li']:
            reg=k.Region()
            for i in self.by[lev]:
                if self.root(i)==root:reg.insert(self.nodes[i][1])
            if not reg.is_empty():return lev,reg.merged()
        raise ValueError('Native terminal has no metal access')
    def fet_pins(self):
        out={};sd={}
        for j,(x,y,b) in enumerate(self.channels):
            out['G'+str(j)]=self.at('poly',x,y)
            for xx in [b.left-1,b.right+1]:
                root=self.at('diff',xx,y);sd.setdefault(root,xx)
        for j,(root,x) in enumerate(sorted(sd.items(),key=lambda q:q[1])):out['SD'+str(j)]=root
        taps={self.root(i) for i in self.by['tap']}
        if len(taps)==1:out['B']=next(iter(taps))
        return out
    def all_metal_pins(self):
        roots=sorted({self.root(i) for i,(layer,p) in enumerate(self.nodes) if layer.startswith('m') or layer=='li'})
        named={}
        for i in self.ly.layer_indices():
            info=self.ly.get_info(i);layer='li' if info.layer==67 else 'm'+str(info.layer-67) if 68<=info.layer<=72 else None
            if layer:
                for sh in self.cell.shapes(i).each():
                    if sh.is_text():
                        try:root=self.at(layer,sh.text.x,sh.text.y)
                        except ValueError:continue
                        if root in roots:named.setdefault(sh.text.string,root)
        used=set(named.values())
        named.update({'T'+str(j):root for j,root in enumerate(roots) if root not in used})
        return named
