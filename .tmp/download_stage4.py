import urllib.request, sys, json
from pathlib import Path

URLS = {
    "source1.jpg": "https://images.openai.com/static-rsc-4/Cuz6m9Fz8rfjdPTEN0dgN3toKJ8j3uHjAJZCUw-8vzxsELIhXF2ErrOwIqfjhzMuiFJwhYkFt8h6wQYS7b7gAaknuOZ55K9ASvJxIf742AIDUBH3kubVBgvt_CPOCd0QntOx6Fj2yI4nFoCfsjlS90deJq9nWZ-UAA5cWpfFtr4?purpose=inline",
    "source2.jpg": "https://images.openai.com/static-rsc-4/PaStNzjUNvEGvN-Sn3_5XhcHQUxCiKCt8HlUFAsSwaYhhLBSrdISO6xAta62z-qkYQyuHS9lSterdOZPeUsme6tKiisysrMxEIf8tPIsxfLoPUbv7OiuimIXoJv7YWUiYLyeeAEZBzrluIHm8xkxWN41iI1TBmBA7g8P0qJO0Xc?purpose=inline",
    "source3.jpg": "https://images.openai.com/static-rsc-4/QGuCdE2sLuc5THwlkBA1sI3KcYn1Txgcq3YEWH-ghBVqGd6qyU1manK-rWr_5rKDrgmmDHuEn3UhyO9cnMyjGw6l9o5d3VZFIC9E941iJLDUiVUxcSnJVfUVmf-8itRXTHg7CzEv5BLFnXAEtZj7d94QZIliMDxys96-PSyc-1AAzPjbitpSc7ECpeMz8RGl?purpose=inline",
    "target1.jpg": "https://images.openai.com/static-rsc-4/ESHpNhmhglkRe7Jnr0aPxJQHxK_oDwTeuIMSzafHPjjIvtOmCn_iZncrnKrvA8al4s_8SwCsKiSO0bZ-ph94ayTBV5acxyQbHbIS8bE8SQCC_4Hf15gY29bbpKAfMOXkxaQUrp80EJF0KC8N60mYqVsbY-H17LAqB2n6kFks180?purpose=inline",
    "target2.jpg": "https://images.openai.com/static-rsc-4/adGE5xPDY9Qdd7tv0pjxByp6qCzUUrwYMOt_vKyKT-_X2jvSbklgCagCaww_MkEsoCqQbK-R2iz9ZPNuC5ZXuTs-v1Ou995c6AXKPqzUSS5aMm4EZfc5dFCK9F7IfLktC179AK6pFTDlp4cZRC29NmsVEesW4YRJw_d3sgbTabw?purpose=inline",
    "target3.jpg": "https://images.openai.com/static-rsc-4/96Wd7zje6b0JTuPXQdyMOnUJ1V6BKN969FQ39iyfJCEFUzeafq3uZFOcXHR4CvgMl7oR63pG0JL1oRD1x0Fh3uOFxYKWuo0leSdFcOnxnzjyB9KYaqhNl2Lx5bRJ30oq5_5k_jG5Xtd-85N504NW3-3S3oj2ebrmb_JfYbRx8Zk?purpose=inline",
}
out = Path(".tmp/stage4_src")
out.mkdir(parents=True, exist_ok=True)
report = {}
for name, url in URLS.items():
    dst = out / name
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            dst.write_bytes(r.read())
        report[name] = {"bytes": dst.stat().st_size}
    except Exception as exc:
        report[name] = {"error": f"{type(exc).__name__}: {exc}"}
print(json.dumps(report, ensure_ascii=False, indent=2))
