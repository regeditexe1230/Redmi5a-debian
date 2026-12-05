#!/usr/bin/env python3
"""Auto-rotate the DSI panel from the qcom-smgr accelerometer (IIO buffered device).

The smgr accelerometer is reached through the ADSP, and enabling its buffer can
fail transiently (EBUSY while the driver tears down a previous buffer, or while
the remote processor is still coming up).  A one-shot `buffer/enable = 1` that
silently fails leaves this daemon running with no samples at all, so every
enable is verified by reading the attribute back, retried, and the main loop
re-enables (and reopens) whenever the sample stream goes quiet.
"""
import os, struct, subprocess, time

IIO_BUS = "/sys/bus/iio/devices"
DEV_NAME = "qcom-smgr-accel"
STRIDE = 24
SCALE = 1.0 / 65536.0
DRY = os.environ.get("DRY_RUN") == "1"
DISPLAY = os.environ.get("DISPLAY", ":0")
TOUCH = os.environ.get("TOUCH_NAME", "generic ft5x06 (51)")

# libinput applies the calibration matrix transposed, and composes it with the
# generic "Coordinate Transformation Matrix" when both are set, so keep the
# generic CTM at identity and only drive the libinput one.
MATRIX = {
    "normal":   "1 0 0 0 1 0 0 0 1",
    "left":     "0 -1 1 1 0 0 0 0 1",
    "right":    "0 1 0 -1 0 1 0 0 1",
    "inverted": "-1 0 1 0 -1 1 0 0 1",
}

def log(msg):
    print(msg, flush=True)

def sh(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)

def find_iio():
    """Locate the accelerometer by name; iio:deviceN numbering is not stable."""
    try:
        entries = os.listdir(IIO_BUS)
    except OSError:
        return None
    for e in entries:
        path = os.path.join(IIO_BUS, e)
        try:
            if open(os.path.join(path, "name")).read().strip() == DEV_NAME:
                return path
        except OSError:
            continue
    return None

def read_attr(path, name="enable"):
    try:
        return open(os.path.join(path, "buffer", name)).read().strip()
    except OSError:
        return None

def disable(iio):
    try:
        with open(os.path.join(iio, "buffer", "enable"), "w") as f:
            f.write("0")
    except OSError:
        pass

def enable(iio, tries=40):
    """Enable the buffer and verify it; retries through the transient EBUSY."""
    for n in range(tries):
        disable(iio)
        for name in ("in_accel_x_en", "in_accel_y_en", "in_accel_z_en"):
            try:
                with open(os.path.join(iio, "scan_elements", name), "w") as f:
                    f.write("1")
            except OSError:
                pass
        try:
            with open(os.path.join(iio, "buffer", "length"), "w") as f:
                f.write("32")
        except OSError:
            pass
        try:
            with open(os.path.join(iio, "buffer", "enable"), "w") as f:
                f.write("1")
        except OSError as e:
            if n % 10 == 0:
                log("enable(%d): %s" % (n, e))
        back = read_attr(iio)
        if back == "1":
            if n:
                log("buffer enabled after %d retries" % n)
            return True
        time.sleep(0.5)
    log("!! buffer could not be enabled (enable=%s)" % read_attr(iio))
    return False

def setup_stream(iio):
    dev = "/dev/" + os.path.basename(iio)
    try:
        return os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as e:
        log("open %s: %s" % (dev, e))
        return None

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
        except OSError:
            break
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
    r = sh("xrandr --query")
    if r.returncode != 0:
        return None
    for line in r.stdout.splitlines():
        if line.startswith("DSI-1") or " DSI-1 " in line:
            for word in line.split():
                if word in MATRIX:
                    return word
    return "normal"

def apply(rot):
    if DRY:
        log("would rotate: %s" % rot)
        return True
    r = sh("xrandr --output DSI-1 --rotate %s" % rot)
    if r.returncode != 0:
        log("rotate failed (%s): %s" % (rot, (r.stderr or r.stdout).strip()[:120]))
        return False
    sh('xinput set-prop "%s" "Coordinate Transformation Matrix" 1 0 0 0 1 0 0 0 1' % TOUCH)
    sh('xinput set-prop "%s" "libinput Calibration Matrix" %s' % (TOUCH, MATRIX[rot]))
    log("rotated: %s" % rot)
    return True

def main():
    iio = None
    while iio is None:
        iio = find_iio()
        if iio is None:
            log("waiting for %s ..." % DEV_NAME)
            time.sleep(2)
    log("iio device: %s" % iio)
    ok = enable(iio)
    fd = setup_stream(iio)
    cur = None
    cand = None
    cand_since = 0.0
    last_check = 0.0
    last_hb = 0.0
    silent_since = 0.0
    log("auto-rotate started (dry=%s, buffer=%s)" % (DRY, ok))
    while True:
        if fd is None:
            fd = setup_stream(iio)
            if fd is None:
                time.sleep(2)
                continue
        vals = read_samples(fd, 32)
        now = time.time()
        if not vals:
            if silent_since == 0.0:
                silent_since = now
            elif now - silent_since > 5:
                # the stream died (ADSP recovery, buffer torn down ...): reopen
                silent_since = now
                log("no samples for 5s, re-enabling (enable=%s)" % read_attr(iio))
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
                enable(iio)
                fd = setup_stream(iio)
            time.sleep(0.2)
            continue
        silent_since = 0.0
        mx = sum(v[0] for v in vals) / len(vals)
        my = sum(v[1] for v in vals) / len(vals)
        mz = sum(v[2] for v in vals) / len(vals)
        # display frame: mount matrix 0,-1,0 / -1,0,0 / 0,0,1
        dx, dy, dz = my, mx, mz
        new = classify(dx, dy, dz)
        if now - last_hb > 60:
            last_hb = now
            g = (dx*dx + dy*dy + dz*dz) ** 0.5
            log("hb g=%.2f orient=%s cur=%s" % (g, new, cur))
        if new is None:
            cand = None
            continue
        if new != cand:
            cand, cand_since = new, now
        elif now - cand_since > 1.2:
            if new != cur:
                if apply(new):
                    cur = new
                    last_check = now
            elif now - last_check > 10:
                last_check = now
                if screen_rot() != cur:
                    apply(cur)
        time.sleep(0.15)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
