"""Build docs/images/github/social-preview.png (1280x640, GitHub's size).

The wordmark, the positioning line, and two real gallery screenshots (the
dashboard in Professional Dark and the rack elevation drawn from the
hardware catalog artwork). Rebuild it after recapturing those two:

    /usr/bin/python3 scripts/demo/build_social_preview.py

Needs Playwright (system Python). GitHub has no API for the social preview,
so upload the result by hand: Settings -> General -> Social preview.
"""
import pathlib

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
IMG = ROOT / 'docs' / 'images' / 'github'
OUT = IMG / 'social-preview.png'
BACK = IMG / 'client-dashboard-dark.png'
FRONT = IMG / 'rack-elevation-dark.png'
LOGO = ROOT / 'static' / 'images' / 'favicon.svg'

HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
html, body { margin: 0; width: 1280px; height: 640px; overflow: hidden; }
body { font-family: "Inter", "DejaVu Sans", "Segoe UI", Arial, sans-serif; color: #e6edf3; background: #0d1117; }
.left { position: absolute; left: 64px; top: 92px; width: 520px; }
.brand { display: flex; align-items: center; gap: 16px; }
.brand img { width: 64px; height: 64px; }
.name { font-size: 38px; font-weight: 700; letter-spacing: -.5px; }
.name b { color: #3b82f6; }
.tag { font-size: 12.5px; letter-spacing: 1.8px; color: #8b98a9; margin-top: 2px; }
h1 { font-size: 40px; line-height: 1.12; margin: 44px 0 20px; font-weight: 700; letter-spacing: -.4px; }
p { font-size: 20px; line-height: 1.45; color: #a9b4c2; margin: 0 0 30px; }
.facts { font-size: 16px; color: #c9d4e2; border-top: 1px solid #263244; padding-top: 18px; }
.facts span + span::before { content: "\\00B7"; margin: 0 10px; color: #56657a; }
.shot { position: absolute; border-radius: 8px; overflow: hidden; border: 1px solid #263244;
        box-shadow: 0 16px 40px rgba(0,0,0,.5); background: #0d1117; }
.shot img { display: block; width: 100%; height: 100%; object-fit: cover; object-position: left top; }
.back { left: 620px; top: 64px; width: 700px; height: 430px; }
.front { left: 860px; top: 300px; width: 380px; height: 300px; }
.front img { width: 160%; height: auto; margin-left: -50%; margin-top: -9%; }
</style></head><body>
<div class="left">
  <div class="brand"><img src="LOGO" alt="">
    <div><div class="name">ClientSt<b>0</b>r</div><div class="tag">SELF-HOSTED MSP OPERATIONS PLATFORM</div></div></div>
  <h1>The MSP operations platform you actually own.</h1>
  <p>PSA, IT documentation, credentials, infrastructure, Service Intelligence and business operations in one
     application on your server.</p>
  <div class="facts"><span>Open source (MIT)</span><span>Self-hosted</span><span>Unlimited technicians</span></div>
</div>
<div class="shot back"><img src="BACK" alt=""></div>
<div class="shot front"><img src="FRONT" alt=""></div>
</body></html>"""


def main():
    html = (HTML.replace('LOGO', LOGO.as_uri()).replace('BACK', BACK.as_uri())
            .replace('FRONT', FRONT.as_uri()))
    tmp = OUT.with_suffix('.html')
    tmp.write_text(html)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={'width': 1280, 'height': 640})
            page.goto(tmp.as_uri(), wait_until='networkidle')
            page.screenshot(path=str(OUT))
            browser.close()
    finally:
        tmp.unlink(missing_ok=True)
    print(OUT)


if __name__ == '__main__':
    main()
