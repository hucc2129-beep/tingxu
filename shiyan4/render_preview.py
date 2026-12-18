from pathlib import Path
from playwright.sync_api import sync_playwright
import sys, json

ROOT=Path(__file__).resolve().parent
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True,executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    page=browser.new_page(viewport={'width':1700,'height':1100})
    if '--images' in sys.argv:
        page.goto('http://127.0.0.1:5173/',wait_until='networkidle')
        page.get_by_role('tab',name='上传音频',exact=True).click()
        page.locator('.workspace').screenshot(path=str(ROOT/'images'/'tingxu_upload_report.png'))
        page.get_by_role('button',name='登录 / 注册',exact=True).click()
        page.locator('.auth-modal').screenshot(path=str(ROOT/'images'/'tingxu_login_crop.png'))
        page.get_by_role('button',name='创建账号',exact=True).click()
        page.locator('.auth-modal').screenshot(path=str(ROOT/'images'/'tingxu_register_crop.png'))
        page.get_by_role('button',name='关闭',exact=True).click()
        page.goto('http://127.0.0.1:5173/tasks/example',wait_until='networkidle')
        page.locator('.transcript-panel').screenshot(path=str(ROOT/'images'/'tingxu_bilingual_report.png'))
        page.get_by_role('button',name='原文',exact=True).click()
        page.get_by_label('段落 1 原文',exact=True).fill('好的，我们开始今天的讨论。关于这次课程项目，大家有没有新的想法？')
        page.locator('.result-heading').screenshot(path=str(ROOT/'images'/'tingxu_edit_report.png'))
        print('Element crops complete.')
    else:
        page.goto((ROOT/'实验四报告_预览.html').as_uri(),wait_until='networkidle')
        missing=page.locator('img').evaluate_all('(els)=>els.filter(e=>!e.complete||!e.naturalWidth).map(e=>e.src)')
        assert not missing,missing
        layout=page.locator('.paper').evaluate_all('''els=>els.map((e,i)=>({page:i+1,title:e.querySelector('h2').textContent,contentBottom:e.querySelector('.page-content').getBoundingClientRect().bottom-e.getBoundingClientRect().top,footerTop:e.querySelector('.page-number').getBoundingClientRect().top-e.getBoundingClientRect().top,overflow:e.querySelector('.page-content').getBoundingClientRect().bottom>e.querySelector('.page-number').getBoundingClientRect().top-8}))''')
        (ROOT/'排版检查.json').write_text(json.dumps(layout,ensure_ascii=False,indent=2),encoding='utf-8')
        page.pdf(path=str(ROOT/'实验四报告_听序.pdf'),format='A4',print_background=True,prefer_css_page_size=True)
        for index in [0,1,3,5,10,14,16]:
            page.locator('.paper').nth(index).screenshot(path=str(ROOT/'images'/f'report_page_{index+1:02}.png'))
        print(json.dumps({'pages':len(layout),'overflow':[x for x in layout if x['overflow']],'missing_images':missing},ensure_ascii=False,indent=2))
    browser.close()
