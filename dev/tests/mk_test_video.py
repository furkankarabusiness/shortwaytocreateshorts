"""Make a synthetic 'talking head' test video: a portrait that drifts left/right over a noisy background."""
import subprocess, sys
import numpy as np, cv2
from skimage import data

W, H, FPS, SEC = 1280, 720, 25, 12
face_img = cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR)       # 512x512, public-domain NASA photo
face_img = cv2.resize(face_img, (440, 440), interpolation=cv2.INTER_AREA)

def cx_truth(t):
    # portrait centre x (px): hold, glide right, hold, glide left
    pts = [(0, 420), (2.5, 420), (5.5, 960), (8.0, 960), (10.5, 560), (12, 560)]
    for (t0, x0), (t1, x1) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            return x0 + (x1 - x0) * (t - t0) / (t1 - t0)
    return pts[-1][1]

rng = np.random.default_rng(1)
bg = np.zeros((H, W, 3), np.uint8)
for y in range(H):
    bg[y, :, 0] = 60 + y * 0.12
    bg[y, :, 1] = 90 + y * 0.05
    bg[y, :, 2] = 40
noise = rng.integers(0, 25, (H, W, 3), dtype=np.uint8)
bg = cv2.add(bg, noise)
for x in range(0, W, 160):
    cv2.line(bg, (x, 0), (x, H), (200, 200, 200), 2)   # vertical lines make the pan visible

out = sys.argv[1]
cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
       "-r", str(FPS), "-i", "-", "-f", "lavfi", "-i", f"sine=frequency=440:duration={SEC}",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
       "-c:a", "aac", "-shortest", out]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
for i in range(FPS * SEC):
    t = i / FPS
    fr = bg.copy()
    cx = int(cx_truth(t))
    x0 = cx - 220
    y0 = H - 440 - 10
    fr[y0:y0 + 440, x0:x0 + 440] = face_img
    p.stdin.write(fr.tobytes())
p.stdin.close(); p.wait()
print("ok", out)
