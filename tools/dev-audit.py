#!/usr/bin/env python3
"""Audit which device-tree devices are not active on this board."""
import os
import sys

BASE = '/sys/firmware/devicetree/base'


def prop(path, name):
    try:
        with open(os.path.join(path, name), 'rb') as f:
            return f.read()
    except OSError:
        return None


def as_text(data):
    if not data:
        return None
    return data.rstrip(b'\x00').decode('utf-8', 'replace').replace('\x00', ' | ')


def walk(path, rel=''):
    comp = as_text(prop(path, 'compatible'))
    status = as_text(prop(path, 'status'))
    if comp is not None:
        yield (rel or '/', comp, status)
    try:
        entries = os.listdir(path)
    except OSError:
        return
    for e in sorted(entries):
        p = os.path.join(path, e)
        if os.path.isdir(p):
            yield from walk(p, os.path.join(rel, e))


# of_node symlink targets per bus
bound = {}
for bus in os.listdir('/sys/bus'):
    devdir = os.path.join('/sys/bus', bus, 'devices')
    try:
        devs = os.listdir(devdir)
    except OSError:
        continue
    for d in devs:
        of = os.path.join(devdir, d, 'of_node')
        try:
            tgt = os.path.realpath(of)
        except OSError:
            continue
        if tgt.startswith(BASE):
            bound[os.path.relpath(tgt, BASE)] = bus

nodes = list(walk(BASE))
disabled = [(r, c) for (r, c, s) in nodes if s not in (None, 'okay', 'ok')]
enabled = [(r, c) for (r, c, s) in nodes if s in (None, 'okay', 'ok')]

# filter out pseudo-devices that never bind to a driver by design
IGNORE = ('simple-bus', 'fixed-clock', 'fixed-factor-clock', 'opp-table',
          'operating-points-v2', 'syscon', 'simple-mfd', 'qcom,rpm-requests',
          'qcom,smd', 'qcom,smd-channels', 'qcom,rpm-proc', 'qcom,apr',
          'qcom,q6core', 'qcom,q6afe', 'qcom,q6adm', 'qcom,q6asm', 'qcom,q6prm',
          'qcom,q6cvp', 'qcom,q6cvs', 'qcom,q6mvm', 'qcom,q6voice', 'qcom,q6apm',
          'qcom,smp2p', 'qcom,smem', 'qcom,smd-edge', 'qcom,smd-rpm',
          'qcom,glink-smem-native-xprt', 'qcom,glink-smem-native-xprt-dsps',
          'qcom,smdtty', 'qcom,ipc-router', 'qcom,qmi-tmd')
CHILDLESS = ('qcom,smd-channels',)

unbound = []
for rel, comp in enabled:
    c0 = comp.split(' | ')[0]
    if any(x in c0 for x in IGNORE):
        continue
    if rel in bound:
        continue
    unbound.append((rel, comp))

print('=== nodes with compatible: %d  (enabled %d / disabled %d) ===' % (len(nodes), len(enabled), len(disabled)))
print()
print('--- DISABLED in device tree (no driver can ever probe) ---')
for rel, comp in sorted(disabled):
    print('  %-52s %s' % (rel, comp))
print()
print('--- ENABLED but no driver bound (%d) ---' % len(unbound))
for rel, comp in sorted(unbound):
    print('  %-52s %s' % (rel, comp))
