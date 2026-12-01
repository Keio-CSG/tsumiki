"""Static boundary for public measurement benches; no external file commands."""
import re
BANNED={'shell','cd','source','write','wrdata','hardcopy','gnuplot','edit','bug','load','codemodel','pre_osdi','osdi','composefile','alias','unalias'}
def validate(text):
    if text.count('@@PDK_LIB@@')!=1:raise ValueError('Exactly one backend library placeholder required')
    includes=0
    for line in text.splitlines():
        line=line.strip()
        if not line or line.startswith('*'):continue
        if '`' in line or ';' in line or line.startswith('!'):raise ValueError('External command syntax forbidden')
        command=line.split()[0].lower()
        if command.startswith('$') or command in BANNED:raise ValueError('External command forbidden: '+command)
        if command=='.include':
            if not re.fullmatch(r'\.include\s+(?:dut_pex\.spice|"dut_pex\.spice")',line,re.I):raise ValueError('Only the verified DUT include is allowed')
            includes+=1
        if command=='.lib':raise ValueError('Use the backend library placeholder')
    if includes!=1:raise ValueError('Exactly one verified DUT include required')
    return text
