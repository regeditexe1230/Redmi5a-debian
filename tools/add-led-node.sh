#!/bin/sh
# Add the AW2013 notification LED (i2c@78b6000, 0x45) to the riva device tree.
set -e

DTB=/boot/dtbs/msm8917-xiaomi-riva.dtb
[ -f "$DTB" ] || { echo "no dtb at $DTB"; exit 1; }
[ -f "$DTB.bak-led" ] || cp -a "$DTB" "$DTB.bak-led"

dtc -I dtb -O dts "$DTB" -o /tmp/riva.dts 2>/dev/null
echo "src lines=$(wc -l </tmp/riva.dts) aw2013=$(grep -c aw2013 /tmp/riva.dts || true)"

python3 - <<'PY'
p = '/tmp/riva.dts'
s = open(p).read()
if 'aw2013' in s:
    print('already patched')
    raise SystemExit(0)
node = '''\t\t\tled-controller@45 {
\t\t\t\tcompatible = "awinic,aw2013";
\t\t\t\treg = <0x45>;
\t\t\t\tvcc-supply = <0x75>;
\t\t\t\tvio-supply = <0x59>;
\t\t\t\t#address-cells = <0x01>;
\t\t\t\t#size-cells = <0x00>;

\t\t\t\tled@0 {
\t\t\t\t\treg = <0x00>;
\t\t\t\t\tled-max-microamp = <0x1388>;
\t\t\t\t\tfunction = "indicator";
\t\t\t\t\tcolor = <0x00>;
\t\t\t\t};
\t\t\t};

'''
marker = '\t\t\tregulator@3e {'
i = s.index(marker)
s = s[:i] + node + s[i:]
open(p, 'w').write(s)
print('inserted at byte', i)
PY

dtc -I dts -O dtb /tmp/riva.dts -o /tmp/new.dtb 2>&1 | head -5
echo "roundtrip aw2013=$(dtc -I dtb -O dts /tmp/new.dtb 2>/dev/null | grep -c aw2013)"
fdtget /tmp/new.dtb /soc@0/i2c@78b6000/led-controller@45 reg
fdtget /tmp/new.dtb /soc@0/i2c@78b6000/led-controller@45 compatible
cp -f /tmp/new.dtb "$DTB"
[ -f "$DTB.bak" ] && cp -f /tmp/new.dtb "$DTB.bak" || true
ls -l "$DTB" "$DTB.bak-led"
