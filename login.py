"""Open the persistent ChatGPT profile so the owner can log in by hand. Close the window when done."""
import time
from common import launch

with launch(headless=False) as ctx:
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://chatgpt.com/", wait_until="domcontentloaded")
    while ctx.pages:
        time.sleep(1)
