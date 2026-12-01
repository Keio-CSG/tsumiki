"""Thin compatibility wrapper around unmodified public SKY130 KLayout PCells."""
import os,sys,warnings,json,functools
sys.dont_write_bytecode=True  # Public PDK directory is read-only, including caches.
from pathlib import Path
# A package import and the sandbox's flat API import must share one PDK library.
sys.modules.setdefault('native',sys.modules[__name__])
sys.modules.setdefault('v2.api.native',sys.modules[__name__])
import klayout.db as k
_pcell_root=os.environ.get('LAYOUT_PDK_PCELLS')
if not _pcell_root:
    if not os.environ.get('PDKPATH'):raise RuntimeError('Set PDKPATH or LAYOUT_PDK_PCELLS')
    _pcell_root=str(Path(os.environ['PDKPATH'])/'libs.tech/klayout/pymacros')
PDK=Path(_pcell_root)
DEPS=Path(os.environ.get('LAYOUT_PCELL_DEPS',str(Path(__file__).resolve().parents[1]/'deps')))
if str(DEPS) not in sys.path:sys.path.insert(0,str(DEPS))
if str(PDK) not in sys.path:sys.path.insert(0,str(PDK))
import gdsfactory as gf
from loguru import logger
logger.disable('gdsfactory')
warnings.filterwarnings('ignore',category=UserWarning,module=r'cells\..*')
_boolean=gf.boolean
def _compat_boolean(*args,**kwargs):
    # Public PDK uses legacy spelling; Boolean semantics remain unchanged.
    if kwargs.get('operation')=='A-B':kwargs['operation']='not'
    return _boolean(*args,**kwargs)
gf.boolean=_compat_boolean
import cells
_LIBRARY=cells.sky130()
ALLOWED={'nfet','pfet','mim_cap','cap_vpp','cap_var','res_poly','res_diff','res_metal','n_diode','p_diode','photodiode','guard_ring_gen','npn_bjt','pnp_bjt','vias_gen'}
def schema(name):
    if name not in ALLOWED:raise ValueError('Unknown public device PCell')
    decl=_LIBRARY.layout().pcell_declaration(name)
    def description(value):
        if value is None or isinstance(value,(str,int,float,bool)):return value
        if isinstance(value,(list,tuple)):return [description(v) for v in value]
        # Editor handles are descriptive metadata, never live native objects
        # passed into an untrusted program's namespace.
        return str(value)
    return [{'name':p.name,'default':description(p.default),'choices':description(list(p.choice_values()))} for p in decl.get_parameters()]
def _make_uncached(name,params):
    if name not in ALLOWED:raise ValueError('Unknown public device PCell')
    supported={p['name'] for p in schema(name)}
    if set(params)-supported:raise ValueError('Unsupported PCell parameter '+str(sorted(set(params)-supported)))
    params=dict(params)
    for descriptor in schema(name):
        key=descriptor['name'];choices=descriptor.get('choices',[])
        if key not in params or not choices:continue
        if params[key] is None and 'None' in choices:params[key]='None'
        if params[key] not in choices:
            raise ValueError('Invalid native PCell '+name+' parameter '+key+'='+repr(params[key])+'; expected one of '+repr(choices))
    ly=k.Layout();ly.dbu=.001;c=ly.create_cell(name,'skywater130',params)
    if c is None or c.bbox().empty():raise ValueError('Native PCell generation failed')
    c.flatten(-1)
    # Native labels remain available for pin discovery; placement copies mask
    # regions only, so only the top-level pin API writes electrical labels.
    return ly,c

@functools.lru_cache(maxsize=128)
def _template(name,encoded):
    return _make_uncached(name,json.loads(encoded))

def make(name,params):
    # Reuse the original PDK's exact generated masks. A private layout copy per
    # caller prevents queries/cell mutations from modifying the cached template.
    encoded=json.dumps(params,sort_keys=True,allow_nan=False,separators=(',',':'))
    source,cell=_template(name,encoded);layout=source.dup()
    return layout,layout.cell(cell.cell_index())
