"""用 Chrome/Chromium 实际打开虚拟摄像头，验证海外浏览器通道。

链路：VirtualCamera 写入共享内存 → Chrome getUserMedia 选择 "OBS Virtual Camera"
→ 把视频画到 canvas 读像素，同时保存一张 JPEG 证据。

用法：
  .venv\\Scripts\\python.exe -m tools.selftest_chrome_vcam
"""
from __future__ import annotations

import base64
import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core.realtime import VirtualCamera  # noqa: E402
from app.core.vcam import DEVICE_NAME  # noqa: E402

CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]


def _find_browser() -> str:
    for p in CHROME_PATHS:
        if Path(p).exists():
            return p
    raise SystemExit("没有找到 Chrome/Edge")


def _ws_send(sock, obj) -> None:
    data = json.dumps(obj).encode()
    n = len(data)
    hdr = bytearray([0x81])
    if n < 126:
        hdr.append(0x80 | n)
    elif n < 65536:
        hdr.append(0x80 | 126)
        hdr += struct.pack(">H", n)
    else:
        hdr.append(0x80 | 127)
        hdr += struct.pack(">Q", n)
    mask = os.urandom(4)
    sock.sendall(bytes(hdr) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))


def _ws_recv(sock):
    _b1, b2 = sock.recv(2)
    ln = b2 & 0x7F
    if ln == 126:
        ln = struct.unpack(">H", sock.recv(2))[0]
    elif ln == 127:
        ln = struct.unpack(">Q", sock.recv(8))[0]
    return json.loads(sock.recv(ln).decode())


def _connect(port: int) -> socket.socket:
    for _ in range(40):
        try:
            lst = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2))
            break
        except Exception:
            time.sleep(0.3)
    else:
        raise RuntimeError("Chrome DevTools 没有就绪")
    page = [x for x in lst if x.get("type") == "page"][0]
    hostport = page["webSocketDebuggerUrl"].split("://")[1].split("/")[0]
    host, p = hostport.split(":")
    sock = socket.create_connection((host, int(p)), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (f"GET /devtools/page/{page['id']} HTTP/1.1\r\nHost: {hostport}\r\n"
           f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
           f"Sec-WebSocket-Version: 13\r\n\r\n")
    sock.sendall(req.encode())
    if b"101" not in sock.recv(4096):
        raise RuntimeError("WebSocket 握手失败")
    return sock


def main() -> int:
    browser = _find_browser()
    cam = VirtualCamera()
    ok, msg = cam.start(1280, 720, 30)
    print(f"[启动] {msg}")
    if not ok:
        return 1

    stop = False

    def pump() -> None:
        while not stop:
            f = np.zeros((720, 1280, 3), np.uint8)
            f[:, :640] = (0, 0, 255)   # 左红
            f[:, 640:] = (255, 0, 0)   # 右蓝
            cam.send(f)
            time.sleep(1 / 30)

    th = threading.Thread(target=pump, daemon=True)
    th.start()
    time.sleep(1.0)

    port = 9335
    user_dir = ROOT / "Cache" / "chrome_vcam_selftest"
    html = ROOT / "Cache" / "cam_enum.html"
    proc = subprocess.Popen(
        [browser, "--headless=new", f"--remote-debugging-port={port}",
         "--remote-allow-origins=*", f"--user-data-dir={user_dir}",
         "--no-first-run", "--use-fake-ui-for-media-stream", "--disable-gpu",
         html.as_uri()],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    code = 1
    try:
        sock = _connect(port)
        time.sleep(1.5)  # 等待 fixture 页面加载完成，navigator.mediaDevices 才可用
        expr = r'''(async()=>{try{
const ds=await navigator.mediaDevices.enumerateDevices();
const d=ds.find(x=>x.kind==='videoinput'&&x.label.includes('OBS Virtual Camera'));
if(!d)return JSON.stringify({error:'NO_DEVICE',devices:ds.filter(x=>x.kind==='videoinput').map(x=>x.label)});
const stream=await navigator.mediaDevices.getUserMedia({video:{deviceId:{exact:d.deviceId},width:{exact:1280},height:{exact:720}}});
const v=document.createElement('video'); v.srcObject=stream; v.muted=true; await v.play();
await new Promise(r=>setTimeout(r,1200));
const c=document.createElement('canvas'); c.width=320;c.height=180;
const ctx=c.getContext('2d'); ctx.drawImage(v,0,0,320,180);
const left=[...ctx.getImageData(20,90,1,1).data], right=[...ctx.getImageData(300,90,1,1).data];
const jpg=c.toDataURL('image/jpeg',0.85).split(',')[1];
stream.getTracks().forEach(t=>t.stop());
return JSON.stringify({label:d.label,w:v.videoWidth,h:v.videoHeight,left,right,jpg});
}catch(e){return JSON.stringify({error:String(e)})}})()'''
        _ws_send(sock, {"id": 1, "method": "Runtime.evaluate",
                        "params": {"expression": expr, "awaitPromise": True, "returnByValue": True}})
        t0 = time.time()
        while time.time() - t0 < 25:
            msg2 = _ws_recv(sock)
            if msg2.get("id") == 1:
                raw = msg2["result"]["result"].get("value", "")
                break
        else:
            print("[失败] Chrome 调用超时")
            return 3
        print(f"[Chrome] {raw}")
        data = json.loads(raw)
        if data.get("error"):
            print(f"[失败] {data['error']}")
            return 4
        jpg = data.pop("jpg", "")
        if jpg:
            out = ROOT / "Cache" / "chrome_vcam.jpg"
            out.write_bytes(base64.b64decode(jpg))
            print(f"[证据] {out}")
        left, right = data.get("left") or [], data.get("right") or []
        passed = (data.get("label") == DEVICE_NAME and data.get("w") == 1280
                  and data.get("h") == 720 and left and right
                  and left[0] > 180 and right[2] > 180)
        print("[结果] " + ("通过：Chrome 已打开虚拟摄像头并读到左红右蓝" if passed
                          else "失败：Chrome 读到的设备或画面不符合预期"))
        code = 0 if passed else 5
    except Exception as exc:
        print(f"[失败] {exc}")
    finally:
        proc.terminate()
        try:
            proc.wait(3)
        except Exception:
            proc.kill()
        stop = True
        th.join(timeout=0.5)
        cam.stop()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
