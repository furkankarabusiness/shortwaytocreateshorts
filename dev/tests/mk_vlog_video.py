"""1920x1080 'vlog' test video: a close-up head-and-shoulders (face ~20% of width) that drifts left/right."""
import subprocess, sys
import numpy as np, cv2
from skimage import data

W, H, FPS, SEC = 1920, 1080, 30, 9
img = cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR)
img = img[20:320, 110:410]                                        # head and shoulders
S = 1080
img = cv2.resize(img, (S, S), interpolation=cv2.INTER_CUBIC)

def cx_truth(t):
    pts = [(0, 700), (2, 700), (4.5, 1250), (6.5, 1250), (8.5, 520), (9, 520)]
    for (t0, x0), (t1, x1) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            return x0 + (x1 - x0) * (t - t0) / (t1 - t0)
    return pts[-1][1]

rng = np.random.default_rng(2)
bg = np.zeros((H, W, 3), np.uint8)
for y in range(H):
    bg[y, :, 0] = 70 + y * 0.10
    bg[y, :, 1] = 95 + y * 0.05
    bg[y, :, 2] = 55
bg = cv2.add(bg, rng.integers(0, 22, (H, W, 3), dtype=np.uint8))
for x in range(0, W, 192):
    cv2.line(bg, (x, 0), (x, H), (205, 205, 205), 3)
out = sys.argv[1]
cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
       "-r", str(FPS), "-i", "-", "-f", "lavfi", "-i", f"sine=frequency=440:duration={SEC}",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", out]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
for i in range(FPS * SEC):
    fr = bg.copy()
    x0 = int(cx_truth(i / FPS)) - S // 2
    xa, xb = max(0, x0), min(W, x0 + S)
    fr[:, xa:xb] = img[:, xa - x0:xb - x0]
    p.stdin.write(fr.tobytes())
p.stdin.close(); p.wait()
print("ok", out)
