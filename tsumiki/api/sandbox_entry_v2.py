"""Trusted launcher mounted separately; never imports references or grader.

Trusted sandbox launcher with fail-closed
seccomp (exact 20-syscall deny list), RLIMIT_NPROC=(1,1), closure-isolated
public view (preventing private attribute format-string leaks and method
rebinding), and no in-sandbox task enumeration APIs (B1/B3/M2/M3).
"""
import json, os, sys
sys.path.insert(0, '/api')
# kfactory's import-time asynchronous logger uses POSIX shared semaphores,
# avoiding unnecessary shared semaphores inside isolated mounts. Synchronous logging also avoids
# an otherwise unnecessary background thread in this single-process worker.
sys.path.insert(0, '/deps')
from loguru import logger
_logger_add = logger.add
def _synchronous_add(*args, **kwargs):
    kwargs['enqueue'] = False
    return _logger_add(*args, **kwargs)
logger.add = _synchronous_add
try:
    from api.layout_api_v2 import API_VERSION, LayoutV2, Port
    from backends.sky130_backend import Sky130Backend
    _backend = Sky130Backend()
    _backend._ensure_native()
finally:
    logger.add = _logger_add

# Expose lightweight Port-only module aliases for restricted imports
import types as _types
_port_mod = _types.ModuleType('layout_api_v2')
_port_mod.Port = Port
sys.modules['layout_api_v2'] = _port_mod
sys.modules['layout_api'] = _port_mod

# Deny process creation, executable loading and sockets after runtime import (fail closed).
import ctypes, resource
resource.setrlimit(resource.RLIMIT_NPROC, (1, 1))
lib = ctypes.CDLL('libseccomp.so.2', use_errno=True)
lib.seccomp_init.restype = ctypes.c_void_p
lib.seccomp_init.argtypes = [ctypes.c_uint32]
lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
lib.seccomp_load.argtypes = [ctypes.c_void_p]
lib.seccomp_release.argtypes = [ctypes.c_void_p]
lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
ctx = lib.seccomp_init(0x7fff0000)
if not ctx:
    raise RuntimeError('seccomp init failed')
for name in [
    'clone', 'clone3', 'fork', 'vfork', 'execve', 'execveat',
    'socket', 'connect', 'ptrace', 'mount', 'umount2', 'unshare', 'setns',
    'fsopen', 'fsconfig', 'fsmount', 'fspick', 'move_mount', 'open_tree', 'mount_setattr',
]:
    nr = lib.seccomp_syscall_resolve_name(name.encode())
    if nr >= 0 and lib.seccomp_rule_add(ctx, 0x00050001, nr, 0) != 0:
        raise RuntimeError('seccomp rule failed')
if lib.seccomp_load(ctx) != 0:
    raise RuntimeError('seccomp load failed')
lib.seccomp_release(ctx)

payload = json.load(open('/input/task.json'))
_layout = LayoutV2(payload, backend=_backend)


def _make_public_view(lay, level):
    """Closure-isolated facade with __slots__=() (no private attrs, no method rebinding)."""
    class _LayoutView:
        __slots__ = ()
        version = API_VERSION

        def place(self, *args, **kwargs):
            return lay.place(*args, **kwargs)

        def row(self, *args, **kwargs):
            return lay.row(*args, **kwargs)

        def footprint(self, *args, **kwargs):
            return lay.footprint(*args, **kwargs)

        def row_footprint(self, *args, **kwargs):
            return lay.row_footprint(*args, **kwargs)

        def bounds(self, *args, **kwargs):
            return lay.bounds(*args, **kwargs)

        def placement_bounds(self, *args, **kwargs):
            return lay.placement_bounds(*args, **kwargs)

        def floorplan(self, *args, **kwargs):
            return lay.floorplan(*args, **kwargs)

        def shared_guard(self, *args, **kwargs):
            return lay.shared_guard(*args, **kwargs)

        def external_pin(self, *args, **kwargs):
            return lay.external_pin(*args, **kwargs)

        def floorplan_rail(self, *args, **kwargs):
            return lay.floorplan_rail(*args, **kwargs)

        def net_rule(self, *args, **kwargs):
            return lay.net_rule(*args, **kwargs)

        def diff_pair(self, *args, **kwargs):
            return lay.diff_pair(*args, **kwargs)

        def shield_net(self, *args, **kwargs):
            return lay.shield_net(*args, **kwargs)

        def power_bus(self, *args, **kwargs):
            return lay.power_bus(*args, **kwargs)

        def power_ring(self, *args, **kwargs):
            return lay.power_ring(*args, **kwargs)

        def align_block(self, *args, **kwargs):
            return lay.align_block(*args, **kwargs)

        def pin_access(self, *args, **kwargs):
            return lay.pin_access(*args, **kwargs)

        def get(self, *args, **kwargs):
            return lay.get(*args, **kwargs)

        def snap(self, *args, **kwargs):
            return lay.snap(*args, **kwargs)

        # Legacy API24 error catchers (F4)
        def pcell(self, *args, **kwargs):
            return lay.pcell(*args, **kwargs)

        def cap(self, *args, **kwargs):
            return lay.cap(*args, **kwargs)

        def res(self, *args, **kwargs):
            return lay.res(*args, **kwargs)

    if level != 'L1':
        def _route(self, *args, **kwargs):
            return lay.route(*args, **kwargs)
        _LayoutView.route = _route

    return _LayoutView()


_view = _make_public_view(_layout, payload['api_level'])
ns = {'__name__': '__layout_program__'}
if payload.get('restricted_api', True):
    import builtins
    safe_names = [
        'abs', 'all', 'any', 'bool', 'dict', 'divmod', 'enumerate', 'filter', 'float',
        'frozenset', 'int', 'isinstance', 'len', 'list', 'map', 'max', 'min', 'next',
        'pow', 'range', 'reversed', 'round', 'set', 'slice', 'sorted', 'str',
        'sum', 'tuple', 'zip', 'Exception', 'ValueError', 'RuntimeError', 'AssertionError',
    ]
    safe = {name: getattr(builtins, name) for name in safe_names}
    _MAX_USER_STDOUT = 2000
    _stdout_state = [0, False]

    def _bounded_print(*args, **kwargs):
        if _stdout_state[1]:
            return
        sep = ' ' if kwargs.get('sep') is None else str(kwargs.get('sep'))
        end = '\n' if kwargs.get('end') is None else str(kwargs.get('end'))
        text = sep.join(str(a) for a in args) + end
        rem = _MAX_USER_STDOUT - _stdout_state[0]
        if len(text) <= rem:
            sys.stdout.write(text)
            _stdout_state[0] += len(text)
        else:
            if rem > 0:
                sys.stdout.write(text[:rem].rstrip('\n') + '\n')
            sys.stdout.write(f'[stdout truncated: excessive print output (>{_MAX_USER_STDOUT} chars) suppressed]\n')
            _stdout_state[0] = _MAX_USER_STDOUT
            _stdout_state[1] = True
        sys.stdout.flush()

    safe['print'] = _bounded_print
    def restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level or not (name == 'math' or (name in ('layout_api', 'layout_api_v2') and tuple(fromlist) == ('Port',))):
            raise ImportError('Only math and layout_api_v2.Port are exposed')
        return builtins.__import__(name, globals, locals, fromlist, level)
    safe['__import__'] = restricted_import
    ns['__builtins__'] = safe

exec(compile(open('/input/program.py').read(), '/input/program.py', 'exec'), ns)
if 'build' not in ns:
    raise ValueError('Define build(c)')
try:
    ns['build'](_view)
finally:
    sys.stdout.flush()
LayoutV2.validate_complete(_layout)
_layout._external_pin_rules = payload.get('external_pins', {})
if payload['api_level'] == 'L1':
    LayoutV2.route_all(_layout, order=payload.get('route_order'))
else:
    LayoutV2.finish(_layout)
LayoutV2.label_ports(_layout, payload['ports'])
import tempfile, shutil
with tempfile.TemporaryDirectory(prefix='gds-') as stage:
    path = stage + '/output.gds'
    LayoutV2.save(_layout, path)
    # The final filename is an individually bound regular file. Its parent
    # is read-only, so the program cannot replace it with a link or directory.
    shutil.copyfile(path, '/work/output.gds')
