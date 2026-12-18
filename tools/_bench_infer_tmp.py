import time

import numpy as np

from app.core.model_manager import manager as mm


def bench(key: str, ver: str | None, n: int = 3) -> float:
    sess = mm.load_model(key, ver)
    feed = {}
    for inp in sess.get_inputs():
        shape = [d if isinstance(d, int) and d > 0 else 1 for d in inp.shape]
        dtype = np.float64 if "double" in str(inp.type) else np.float32
        feed[str(inp.name)] = np.zeros(shape, dtype)
    sess.run(None, feed)
    t = time.perf_counter()
    for _ in range(n):
        sess.run(None, feed)
    return (time.perf_counter() - t) / n * 1000.0


for label, key, ver in (("inswapper_128", "inswapper", "v1"),
                        ("hyperswap_1c_256", "inswapper", "hyperswap_1c_256"),
                        ("gfpgan_1.4_512", "gfpgan", "v1")):
    try:
        print(f"{label}: {bench(key, ver):.1f} ms/次")
    except Exception as exc:
        print(f"{label}: 失败 {exc}")