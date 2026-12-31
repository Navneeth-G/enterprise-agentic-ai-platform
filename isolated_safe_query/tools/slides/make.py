import sys
from playwright.sync_api import sync_playwright
html = open("/deck/deck.html", encoding="utf-8").read().replace("@@TESTS@@", sys.argv[1]); open("/deck/final.html", "w", encoding="utf-8").write(html)
with sync_playwright() as p:
    b = p.chromium.launch(); g = b.new_page(viewport={"width": 1280, "height": 720}); g.goto("file:///deck/final.html"); g.wait_for_timeout(800)
    print("too tall or wide:", g.evaluate("""()=>[...document.querySelectorAll('.s')].flatMap((s,i)=>{const r=s.getBoundingClientRect(),f=s.querySelector('.f'),lim=f?f.getBoundingClientRect().top:r.bottom;return [...s.querySelectorAll('h1,h3,p,li,td,.bx,.step,.shot,table,svg,img')].filter(e=>!e.closest('.f')&&!(e.tagName=='IMG'&&e.closest('.shot'))).filter(e=>{const q=e.getBoundingClientRect();return q.bottom>lim-2||q.right>r.right-40}).map(e=>(i+1)+':'+e.tagName+':'+e.textContent.slice(0,30))})"""))
    g.pdf(path="/deck/out.pdf", prefer_css_page_size=True, print_background=True)
    for i, s in enumerate(g.query_selector_all(".s")): s.screenshot(path=f"/deck/p{i+1:02d}.png")
