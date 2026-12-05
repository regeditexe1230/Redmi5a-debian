#!/usr/bin/env python3
"""Auto-rotate the DSI panel from the qcom-smgr accelerometer (IIO buffered device)."""
import os, struct, subprocess, sys, time

IIO = "/sys/bus/iio/devices/iio:device1"
DEV = "/dev/iio:device1"
STRIDE = 24
SCALE = 1.0 / 65536.0
DRY = os.environ.get("DRY_RUN") == "1"
DISPLAY = os.environ.get("DISPLAY", ":0")
TOUCH = os.environ.get("TOUCH_NAME", "generic ft5x06 (51)")
# libinput applies the calibration matrix TRANSPOSED, and it is ALSO composed
# with the generic "Coordinate Transformation Matrix" when both are set
# (setting both rotated the touch input twice).  So: feed the transpose here and
# keep the generic CTM at identity.
MATRIX = {
    "normal":   "1 0 0 0 1 0 0 0 1",
    "left":     "0 -1 1 1 0 0 0 0 1",
    "right":    "0 1 0 -1 0 1 0 0 1",
    "inverted": "-1 0 1 0 -1 1 0 0 1",
}

def sh(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)

def write(path, val):
    with open(path, "w") as f:
        f.write(str(val))

def disable():
    try:
        write(os.path.join(IIO, "buffer", "enable"), 0)
    except OSError:
        pass

def enable():
    # a previous instance may have died with the buffer still enabled
    disable()
    for name in ("in_accel_x_en", "in_accel_y_en", "in_accel_z_en"):
        try:
            write(os.path.join(IIO, "scan_elements", name), 1)
        except OSError:
            pass
    write(os.path.join(IIO, "buffer", "length"), 32)
    write(os.path.join(IIO, "buffer", "enable"), 1)

def setup_stream():
    fd = os.open(DEV, os.O_RDONLY | os.O_NONBLOCK)
    return fd

def read_samples(fd, want=32):
    buf = b""
    deadline = time.time() + 1.0
    while len(buf) < want * STRIDE and time.time() < deadline:
        try:
            chunk = os.read(fd, want * STRIDE)
            if chunk:
                buf += chunk
            else:
                time.sleep(0.02)
        except BlockingIOError:
            time.sleep(0.01)
    vals = []
    for i in range(len(buf) // STRIDE):
        x, y, z, _ts = struct.unpack("<iii4xQ", buf[i*STRIDE:(i+1)*STRIDE])
        vals.append((x*SCALE, y*SCALE, z*SCALE))
    return vals

def classify(dx, dy, dz):
    g = (dx*dx + dy*dy + dz*dz) ** 0.5
    if g < 5.0:
        return None
    if abs(dz) > 0.80 * g:
        return None
    if abs(dx) > abs(dy):
        return "right" if dx > 0 else "left"
    return "inverted" if dy < 0 else "normal"

def apply(rot):
    env = dict(os.environ, DISPLAY=DISPLAY)
    if DRY:
        print("would rotate:", rot, flush=True)
        return
    sh("xrandr --output DSI-1 --rotate %s" % rot)
    # neutralise the generic CTM first (it would be composed on top), then set
    # the libinput calibration matrix
    sh('xinput set-prop "%s" "Coordinate Transformation Matrix" 1 0 0 0 1 0 0 0 1' % TOUCH)
    sh('xinput set-prop "%s" "libinput Calibration Matrix" %s' % (TOUCH, MATRIX[rot]))
    print("rotated:", rot, flush=True)

def main():
    enable()
    fd = setup_stream()
    cur = None
    cand = None
    cand_since = 0.0
    print("auto-rotate started (dry=%s)" % DRY, flush=True)
    while True:
        vals = read_samples(fd, 32)
        if not vals:
            time.sleep(0.2)
            continue
        mx = sum(v[0] for v in vals) / len(vals)
        my = sum(v[1] for v in vals) / len(vals)
        mz = sum(v[2] for v in vals) / len(vals)
        # display frame: mount matrix 0,-1,0 / -1,0,0 / 0,0,1
        dx, dy, dz = my, mx, mz   # signs flipped 2026-12-05: device frame came out mirrored
        new = classify(dx, dy, dz)
        now = time.time()
        if new is None:
            cand = None
            continue
        if new != cand:
            cand, cand_since = new, now
        elif now - cand_since > 1.2 and new != cur:
            cur = new
            apply(cur)
        time.sleep(0.15)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
