from pathlib import Path
import json
import io
import wave
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'images'
OUT.mkdir(exist_ok=True)
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    context = browser.new_context(viewport={'width': 1440, 'height': 1000}, device_scale_factor=1)
    page = context.new_page()
    for key, url in [('home','http://127.0.0.1:5173/'), ('result_example','http://127.0.0.1:5173/tasks/example'), ('history_guest','http://127.0.0.1:5173/history')]:
        page.goto(url, wait_until='networkidle')
        page.screenshot(path=str(OUT / f'tingxu_{key}.png'), full_page=True)
        (OUT / f'tingxu_{key}.txt').write_text(page.locator('body').inner_text(), encoding='utf-8')
    page.goto('http://127.0.0.1:5173/', wait_until='networkidle')
    page.get_by_role('tab', name='上传音频', exact=True).click()
    page.screenshot(path=str(OUT / 'tingxu_upload.png'), full_page=True)
    page.get_by_role('button', name='登录 / 注册', exact=True).click()
    page.screenshot(path=str(OUT / 'tingxu_login.png'), full_page=True)
    page.get_by_role('button', name='创建账号', exact=True).click()
    page.screenshot(path=str(OUT / 'tingxu_register.png'), full_page=True)
    page.get_by_role('button', name='关闭', exact=True).click()
    page.goto('http://127.0.0.1:5173/tasks/example', wait_until='networkidle')
    page.get_by_role('button', name='原文', exact=True).click()
    page.get_by_label('段落 1 原文', exact=True).fill('好的，我们开始今天的讨论。关于这次课程项目，大家有没有新的想法？')
    page.screenshot(path=str(OUT / 'tingxu_edit.png'), full_page=True)
    page.get_by_role('button', name='保存修改', exact=True).click()
    with page.expect_download() as download:
        page.get_by_role('button', name='导出文件', exact=True).click()
    download.value.save_as(str(OUT / 'tingxu_export_demo.txt'))
    page.screenshot(path=str(OUT / 'tingxu_export.png'), full_page=True)
    page.set_viewport_size({'width':390,'height':844})
    page.goto('http://127.0.0.1:5173/', wait_until='networkidle')
    page.screenshot(path=str(OUT / 'tingxu_mobile.png'), full_page=True)
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.set_viewport_size({'width':1440,'height':1000})
    print('LOCAL_SCREENSHOTS_OK')
    try:
        page.goto('https://otranscribe.com/', wait_until='networkidle', timeout=45000)
        page.screenshot(path=str(OUT / 'otranscribe_home.png'), full_page=True)
        (OUT / 'otranscribe_home.txt').write_text(page.locator('body').inner_text(), encoding='utf-8')
        (OUT / 'otranscribe_dom.html').write_text(page.content(), encoding='utf-8')
        print('COMPETITOR_BODY', page.locator('body').inner_text())
        print('COMPETITOR_BUTTONS', page.locator('button').evaluate_all('(els)=>els.map(e=>({text:e.textContent,id:e.id,class:e.className}))'))
        print('COMPETITOR_LINKS', page.locator('a').evaluate_all('(els)=>els.map(e=>({text:e.textContent,href:e.getAttribute("href"),class:e.className}))'))
        page.locator('.language-title').click()
        page.locator('[data-language="zh-hans"]').click()
        page.wait_for_timeout(700)
        page.screenshot(path=str(OUT / 'otranscribe_home_zh.png'), full_page=True)
        page.locator('.start-ready').click()
        page.wait_for_timeout(350)
        page.screenshot(path=str(OUT / 'otranscribe_import.png'), full_page=True)
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000)
            audio.writeframes(b'\x00\x00' * 8000 * 60)
        page.locator('.file-input-wrapper input[type=file]').set_input_files({'name':'课程访谈_操作演示.wav','mimeType':'audio/wav','buffer':buffer.getvalue()})
        page.wait_for_function('document.querySelector("audio")?.readyState >= 1')
        page.locator('#textbox').fill('操作演示：以下文字由人工键入，用于展示听写、时间标记和导出流程。\n访谈者：这次课程项目希望解决什么问题？\n受访者：希望减轻整理课堂与讨论录音的负担。')
        page.locator('.sbutton.time').click()
        page.screenshot(path=str(OUT / 'otranscribe_editor.png'), full_page=True)
        page.locator('#textbox').click(); page.keyboard.press('Control+s')
        page.locator('.sbutton.backup').click(); page.wait_for_timeout(250)
        page.screenshot(path=str(OUT / 'otranscribe_history.png'), full_page=True)
        print('COMPETITOR_HISTORY',page.locator('body').inner_text())
        page.locator('.backup-close').click()
        page.locator('.sbutton.export').click()
        page.screenshot(path=str(OUT / 'otranscribe_export.png'), full_page=True)
        print('COMPETITOR_EXPORT',page.locator('body').inner_text())
        (OUT / 'otranscribe_editor_dom.html').write_text(page.content(), encoding='utf-8')
    except Exception as exc:
        (OUT / 'competitor_capture_error.txt').write_text(str(exc), encoding='utf-8')
        print('COMPETITOR_CAPTURE_ERROR', str(exc))
    browser.close()
