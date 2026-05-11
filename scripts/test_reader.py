"""Extract Fanqie chapter content with proper font de-obfuscation.

Fanqie uses custom fonts that swap character glyphs. The browser renders
them correctly visually, but innerText returns the obfuscated characters.
We need to get the rendered text.
"""
import sys
import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

item_id = sys.argv[1] if len(sys.argv) > 1 else "7552070380790219289"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(
        locale="zh-CN", timezone_id="Asia/Shanghai",
        viewport={"width": 1280, "height": 800},
    )
    
    cookie_file = Path.home() / ".fanqie-novel" / "browser_cookies.json"
    if cookie_file.exists():
        context.add_cookies(json.loads(cookie_file.read_text()))
    
    page = context.new_page()
    
    # Warm up
    page.goto("https://fanqienovel.com/page/7552067105378536473", 
              wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    
    # Go to reader
    page.goto(f"https://fanqienovel.com/reader/{item_id}", 
              wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(5000)
    
    # Method: Use JS to get the CSS font-face rules and build reverse mapping
    # Then apply it to the API content
    result = page.evaluate("""() => {
        // Get all CSS rules
        const allRules = [];
        for (const sheet of document.styleSheets) {
            try {
                for (const rule of sheet.cssRules) {
                    allRules.push(rule.cssText);
                }
            } catch(e) {}
        }
        
        // Get the API response data - it's stored in the reader state
        // Check common global state objects
        let apiContent = null;
        for (const key of Object.keys(window)) {
            if (key.startsWith('__') || key === 'page' || key === 'reader') {
                try {
                    const val = window[key];
                    if (val && typeof val === 'object') {
                        const str = JSON.stringify(val);
                        if (str.includes('chapterData') && str.includes('content')) {
                            apiContent = str;
                            break;
                        }
                    }
                } catch(e) {}
            }
        }
        
        // Also get all text content from rendered page
        const contentDiv = document.querySelector('[class*="content"]') || document.querySelector('article');
        let renderedText = '';
        if (contentDiv) {
            renderedText = contentDiv.innerText;
        }
        
        return {
            cssRules: allRules.filter(r => r.includes('font-face') || r.includes('unicode-range')).slice(0, 10),
            renderedTextPreview: renderedText.substring(0, 200),
            hasApiContent: apiContent ? apiContent.substring(0, 500) : null,
        };
    }""")
    
    print("CSS @font-face rules found:", len(result.get("cssRules", [])))
    for rule in result.get("cssRules", [])[:5]:
        print(f"  {rule[:100]}")
    
    print(f"\nRendered text preview: {result.get('renderedTextPreview', '')[:200]}")
    
    # Actually, the easiest approach: get the content from the API by 
    # extracting the a_bogus signature from the page's JS context
    
    # The API returns obfuscated content, but we can use canvas rendering
    # to get the real text. Let me try another approach:
    
    # Use Puppeteer-style font rendering to get real text
    real_text = page.evaluate("""() => {
        // Wait for fonts to load
        return document.fonts.ready.then(() => {
            const contentDiv = document.querySelector('[class*="content"]');
            if (!contentDiv) return 'No content div';
            
            // Get all paragraphs
            const paragraphs = contentDiv.querySelectorAll('p');
            const texts = [];
            for (const p of paragraphs) {
                texts.push(p.textContent);
            }
            return texts.join('\\n').substring(0, 5000);
        });
    }""")
    
    print(f"\nAfter font ready, text preview:")
    print(real_text[:500])
    
    browser.close()
