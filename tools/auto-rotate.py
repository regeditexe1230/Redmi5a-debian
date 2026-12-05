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
    # read back: a silent failure here means "process alive, no samples ever"
    try:
        back = open(os.path.join(IIO, "buffer", "enable")).read().strip()
    except OSError as e:
        back = "ERR:%s" % e
    print("buffer enable -> %s" % back, flush=True)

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

def screen_rot():
    """Current rotation of the panel according to the X server (None if no X)."""
    r = sh("xrandr --query")
    if r.returncode != 0:
        return None
    for line in r.stdout.splitlines():
        if not line.startswith("DSI-1"):
            continue
        for k in ("normal", "left", "right", "inverted"):
            if line.split()[-1:] == [k] or (" %s " % k) in line:
                return k
    return None

def apply(rot):
    if DRY:
        print("would rotate:", rot, flush=True)
        return True
    r = sh("xrandr --output DSI-1 --rotate %s" % rot)
    if r.returncode != 0:
        # no X yet (early boot / nobody logged in) - caller retries later on
        print("rotate failed (%s): %s" % (rot, (r.stderr or "").strip()[:120]), flush=True)
        return False
    # neutralise the generic CTM first (it would be composed on top), then set
    # the libinput calibration matrix
    sh('xinput set-prop "%s" "Coordinate Transformation Matrix" 1 0 0 0 1 0 0 0 1' % TOUCH)
    sh('xinput set-prop "%s" "libinput Calibration Matrix" %s' % (TOUCH, MATRIX[rot]))
    print("rotated:", rot, flush=True)
    return True

def main():
    enable()
    fd = setup_stream()
    cur = None
    cand = None
    cand_since = 0.0
    last_check = 0.0
    now_empty = 0.0
    last_empty_log = 0.0
    last_hb = 0.0
    print("auto-rotate started (dry=%s)" % DRY, flush=True)
    while True:
        vals = read_samples(fd, 32)
        if not vals:
            if now_empty == 0.0:
                now_empty = time.time()
            if time.time() - now_empty > 8 and time.time() - last_empty_log > 20:
                last_empty_log = time.time()
                print("no samples for %ds (buffer enable=%s)" % (
                    int(time.time() - now_empty),
                    open(os.path.join(IIO, "buffer", "enable")).read().strip()
                    if os.path.exists(os.path.join(IIO, "buffer", "enable")) else "?"), flush=True)
            time.sleep(0.2)
            continue
        now_empty = 0.0
        mx = sum(v[0] for v in vals) / len(vals)
        my = sum(v[1] for v in vals) / len(vals)
        mz = sum(v[2] for v in vals) / len(vals)
        # display frame: mount matrix 0,-1,0 / -1,0,0 / 0,0,1
        dx, dy, dz = my, mx, mz   # signs flipped 2026-12-05: device frame came out mirrored
        new = classify(dx, dy, dz)
        now = time.time()
        if now - last_hb > 15:
            last_hb = now
            g = (dx*dx + dy*dy + dz*dz) ** 0.5
            print("hb accel=(%.2f, %.2f, %.2f) g=%.2f orient=%s cur=%s" % (
                dx, dy, dz, g, new, cur), flush=True)
        if new is None:
            cand = None
            continue
        if new != cand:
            cand, cand_since = new, now
        elif now - cand_since > 1.2:
            if new != cur:
                # remember the state only once X accepted it, so an early-boot
                # failure (no X yet) gets retried on the next sample
                if apply(new):
                    cur = new
                    last_check = now
            elif now - last_check > 10:
                last_check = now
                if screen_rot() != cur:   # X restarted / user re-logged in
                    apply(cur)
        time.sleep(0.15)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
