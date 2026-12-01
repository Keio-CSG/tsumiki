"""Region diagnostics for ngspice BSIM polarity-normalized operating probes.

Primary implementation: ngspice src/spicelib/devices/bsim4/b4ld.c and b4ask.c.
VGS/VDS probes retain their sign after model-type normalization. Taking abs(VGS)
turns a clearly off transistor into a false conducting-device classification.
For reverse operation use VGD=VGS-VDS as the effective gate drive.
"""
import math
def bsim_region(voltages):
    required=['vgs','vth','vds','vdsat']
    if any(not isinstance(voltages.get(k),(int,float)) or not math.isfinite(voltages[k]) for k in required):return None
    if voltages['vth']<0 or voltages['vdsat']<0:return None
    gate=voltages['vgs']-min(voltages['vds'],0.)
    if gate<=voltages['vth']:return 'off'
    return 'sat' if abs(voltages['vds'])>=voltages['vdsat'] else 'tri'
