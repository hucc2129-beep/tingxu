"""End-to-end checks against running Vite and FastAPI servers.
Run: python tests/browser_smoke.py
Install once: pip install -r tests/requirements.txt && playwright install chromium
"""
import os
import pathlib
import time
from playwright.sync_api import sync_playwright, expect

base = os.environ.get('TEST_BASE_URL', 'http://127.0.0.1:5173')
output = pathlib.Path('screenshots')
output.mkdir(exist_ok=True)
with sync_playwright() as p:
    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    browser = p.chromium.launch(headless=True, **({'executable_path': executable} if executable else {}))
    page = browser.new_page(viewport={'width': 1440, 'height': 1080}, device_scale_factor=1)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(base)
    page.wait_for_load_state('networkidle')
    expect(page.get_by_role('heading', name='让声音成文，让表达有序。')).to_be_visible()
    expect(page.get_by_role('tab', name='实时转写')).to_have_attribute('aria-selected', 'true')
    expect(page.get_by_role('button', name='开始转写')).to_be_disabled()
    page.screenshot(path=str(output / 'home-desktop.png'), full_page=True)
    page.get_by_role('tab', name='上传音频').click()
    expect(page.get_by_label('选择音频文件')).to_have_attribute('accept', '.mp3,.wav,.m4a')
    page.get_by_label('选择音频文件').set_input_files({'name': 'invalid.txt', 'mimeType': 'text/plain', 'buffer': b'invalid'})
    expect(page.get_by_role('alert')).to_contain_text('MP3')
    page.get_by_label('选择音频文件').set_input_files({'name': 'meeting.mp3', 'mimeType': 'audio/mpeg', 'buffer': b'test-file'})
    expect(page.get_by_text('meeting.mp3', exact=True)).to_be_visible()
    page.get_by_role('tab', name='实时转写').click()
    page.get_by_label('源语言').select_option('en')
    page.get_by_role('tab', name='上传音频').click()
    page.get_by_role('tab', name='实时转写').click()
    expect(page.get_by_label('源语言')).to_have_value('en')
    page.get_by_role('button', name='登录 / 注册').click()
    expect(page.get_by_role('dialog')).to_be_visible()
    page.get_by_role('button', name='创建账号').click()
    username = f'e2e_{int(time.time())}'
    page.get_by_label('用户名').fill(username)
    page.get_by_label('密码', exact=True).fill('a-good-password-88')
    page.get_by_role('dialog').get_by_role('button', name='创建账号', exact=True).click()
    expect(page.get_by_role('dialog')).not_to_be_visible()
    expect(page.get_by_text(username, exact=True)).to_be_visible()
    page.get_by_role('link', name='历史记录', exact=True).click()
    expect(page.get_by_role('heading', name='第一份记录，从这里开始')).to_be_visible()
    page.goto(base + '/tasks/example')
    page.wait_for_load_state('networkidle')
    expect(page.get_by_text('这是交互示例', exact=False)).to_be_visible()
    page.get_by_role('button', name='原文', exact=True).click()
    page.get_by_label('段落 1 原文', exact=True).fill('这是一份经过校对的示例。')
    expect(page.get_by_text('有未保存的修改', exact=True)).to_be_visible()
    page.get_by_role('button', name='保存修改', exact=True).click()
    expect(page.get_by_text('已保存', exact=True)).to_be_visible()
    page.get_by_role('button', name='查看识别原文', exact=True).click()
    expect(page.get_by_text('识别原文：好的，我们开始今天的讨论。', exact=False)).to_be_visible()
    with page.expect_download() as download:
        page.get_by_role('button', name='导出文件', exact=True).click()
    assert download.value.suggested_filename.endswith('.txt')
    page.screenshot(path=str(output / 'result-desktop.png'), full_page=True)
    page.goto(base)
    page.wait_for_load_state('networkidle')
    page.set_viewport_size({'width': 390, 'height': 844})
    page.screenshot(path=str(output / 'home-mobile.png'), full_page=True)
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Mobile horizontal overflow'
    page.goto(base + '/tasks/example')
    page.wait_for_load_state('networkidle')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Result mobile horizontal overflow'
    page.screenshot(path=str(output / 'result-mobile.png'), full_page=True)
    assert not errors, f'Browser runtime errors: {errors}'
    browser.close()
print('Browser checks passed: tabs, validation, registration, history, editing, export, mobile layout, no runtime errors.')
