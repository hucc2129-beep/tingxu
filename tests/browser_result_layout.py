"""Verify long transcript layout and audio loading using local API fixtures.

Run with an isolated Vite server; no user database or cloud service is used:
python tests/browser_result_layout.py --base http://127.0.0.1:5175
"""
import argparse
import io
import json
import os
import re
import time
import wave
from pathlib import Path
from playwright.sync_api import sync_playwright, expect


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--base', default='http://127.0.0.1:5175')
parser.add_argument('--executable', default=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
args = parser.parse_args()
output = Path('.test-data/result-layout')
output.mkdir(parents=True, exist_ok=True)
text = ('Today we discussed how audio transcripts help students review their classes. '
        'The interface should show the complete text, support corrections, and keep the overview visible. ' * 16)
insights = {'status': 'succeeded', 'keywords': ['Audio transcripts', 'Class review', 'Text editing'],
            'summary': 'The discussion covers class review, readable transcripts, and editing.',
            'chapters': [{'segment_id': 7, 'position': 0, 'start_ms': 1360,
                          'title': 'Reviewing a class', 'summary': 'Discussing how transcripts support class review.'}],
            'error': None}
task = {'id': 'layout-test', 'title': 'Long conversation', 'kind': 'file', 'status': 'succeeded',
        'language': 'en', 'display_mode': 'original', 'speakers': 'none', 'duration': 233,
        'created_at': 0, 'finished_at': 1, 'error': None, 'has_audio': False, 'has_timestamps': True,
        'revision': 0, 'insights': insights, 'segments': [{'id': 7, 'position': 0, 'start_ms': 1360,
        'end_ms': 233000, 'speaker': None, 'original': text, 'edited': None, 'language': 'en',
        'translation_zh': None, 'translation_en': None, 'translation_status': 'none', 'translation_error': None}]}
speaker_task = {**task, 'id': 'speakers-test', 'title': 'Automatic speakers', 'speakers': 'auto', 'speaker_count': 2,
    'segments': [
        {**task['segments'][0], 'original': 'First speaker discusses class review.', 'speaker': '发言人 1'},
        {**task['segments'][0], 'id': 8, 'position': 1, 'start_ms': 3000, 'original': 'Second speaker introduces a plan.', 'speaker': '发言人 2'},
        {**task['segments'][0], 'id': 9, 'position': 2, 'start_ms': 6000, 'original': 'Agreed.', 'speaker': '发言人 1'},
    ]}
submitted_speakers = []
audio_state = {'url_count': 0, 'fail': False, 'reuse_url': False}
wav_buffer = io.BytesIO()
with wave.open(wav_buffer, 'wb') as wav:
    wav.setnchannels(1)
    wav.setsampwidth(2)
    wav.setframerate(8000)
    wav.writeframes(b'\x00\x00' * 80000)
wav_bytes = wav_buffer.getvalue()


def mock_api(route):
    path = route.request.url.split('/api', 1)[1]
    if path == '/capabilities':
        data = {'upload': True, 'realtime': True, 'insights': True, 'translation': False, 'diarization': True,
                'max_file_mb': 100, 'max_duration_minutes': 5, 'realtime_max_minutes': 30}
    elif path == '/auth/me':
        data = {'id': 'layout-user', 'username': 'layout-user'}
    elif path == '/tasks/layout-test':
        data = task
    elif path == '/uploads/presign':
        data = {'id': 'test-upload', 'url': args.base + '/fixtures/upload', 'headers': {'Content-Type': 'audio/mpeg'}}
    elif path == '/tasks' and route.request.method == 'POST':
        body = route.request.post_data_json
        submitted_speakers.append(body['speakers'])
        assert body['speakers'] == 'auto'
        data = {'id': 'speakers-test'}
    elif path == '/tasks/speakers-test':
        data = speaker_task
    elif path == '/tasks/layout-test/audio-url':
        # Reproduce a slower signed-URL API while the result is already shown.
        time.sleep(.4)
        if not audio_state['reuse_url']:
            audio_state['url_count'] += 1
        data = {'url': f'/fixtures/silence.wav?v={audio_state["url_count"]}', 'expires_in': 3600}
    else:
        route.fulfill(status=404, json={'detail': 'Unexpected fixture request'})
        return
    route.fulfill(json=data)


def serve_audio(route):
    if audio_state['fail']:
        route.abort('failed')
    else:
        headers = {'Content-Type': 'audio/wav', 'Accept-Ranges': 'bytes'}
        requested = re.fullmatch(r'bytes=(\d+)-(\d*)', route.request.headers.get('range', ''))
        if requested:
            start = int(requested[1])
            end = min(int(requested[2]) if requested[2] else len(wav_bytes) - 1, len(wav_bytes) - 1)
            if start > end:
                route.fulfill(status=416, headers={**headers, 'Content-Range': f'bytes */{len(wav_bytes)}'})
                return
            route.fulfill(status=206, headers={**headers, 'Content-Range': f'bytes {start}-{end}/{len(wav_bytes)}'}, body=wav_bytes[start:end + 1])
        else:
            route.fulfill(headers=headers, body=wav_bytes)


def check_audio_loading(browser):
    task['has_audio'] = True
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.set_default_timeout(10000)
    try:
        page.add_init_script("""
            window.mediaErrors = []; window.mediaEvents = [];
            document.addEventListener('error', event => {
                if (event.target.tagName === 'AUDIO')
                    window.mediaErrors.push({src: event.target.getAttribute('src'), code: event.target.error?.code});
            }, true);
            for (const name of ['loadedmetadata', 'seeking', 'seeked', 'play', 'pause', 'emptied'])
                document.addEventListener(name, event => {
                    if (event.target.tagName === 'AUDIO')
                        window.mediaEvents.push({name, time: event.target.currentTime, ready: event.target.readyState});
                }, true);
        """)
        page.route('**/api/**', mock_api)
        page.route('**/fixtures/silence.wav*', serve_audio)
        page.goto(args.base + '/tasks/layout-test')
        page.wait_for_load_state('networkidle')
        page.wait_for_function('document.querySelector("audio")?.readyState >= 1')
        events = page.evaluate('window.mediaErrors')
        (output / 'audio-events.json').write_text(json.dumps(events), encoding='utf-8')
        assert not events, f'False startup media errors despite valid audio: {events}'
        expect(page.get_by_text('音频加载失败，请刷新播放地址或检查网络。', exact=True)).not_to_be_visible()

        page.reload()
        page.wait_for_load_state('networkidle')
        page.wait_for_function('document.querySelector("audio")?.readyState >= 1')
        assert not page.evaluate('window.mediaErrors'), 'Reload must not load an empty audio URL'
        page.get_by_role('button', name='播放', exact=True).click()
        page.wait_for_function('!document.querySelector("audio").paused')
        page.get_by_role('button', name='暂停', exact=True).click()
        page.evaluate('document.querySelector("audio").currentTime = 2')
        page.get_by_role('button', name='刷新播放地址', exact=True).click()
        page.wait_for_function('document.querySelector("audio")?.readyState >= 1 && Math.abs(document.querySelector("audio").currentTime - 2) < .1')
        assert not page.evaluate('window.mediaErrors'), 'Refreshing a valid URL must not show a media error'

        # A real media failure is local to the player. Retrying the same signed
        # URL must reload the audio and remove the message after recovery.
        audio_state['fail'] = True
        page.get_by_role('button', name='刷新播放地址', exact=True).click()
        expect(page.get_by_text('原音频加载失败，可刷新播放地址后重试。', exact=True)).to_be_visible()
        expect(page.get_by_text('音频加载失败，请刷新播放地址或检查网络。', exact=True)).not_to_be_visible()
        audio_state['fail'] = False
        audio_state['reuse_url'] = True
        page.get_by_role('button', name='刷新播放地址', exact=True).click()
        page.wait_for_function('document.querySelector("audio")?.readyState >= 1')
        expect(page.locator('.audio-error')).not_to_be_visible()
        (output / 'audio-verification.json').write_text(json.dumps({
            'initial_errors': events, 'checks': ['delayed_url', 'reload', 'playback',
            'position_restoration', 'real_failure', 'same_url_recovery'],
            'passed': True}, indent=2), encoding='utf-8')
        print('Browser audio passed: delayed URL, reload, playback, position restoration, real failure and same-URL recovery.')
    except Exception:
        print(page.evaluate("({events: window.mediaEvents, audio: {src: document.querySelector('audio')?.getAttribute('src'), time: document.querySelector('audio')?.currentTime, ready: document.querySelector('audio')?.readyState, paused: document.querySelector('audio')?.paused}})"))
        page.screenshot(path=str(output / 'audio-failure.png'), full_page=True)
        raise
    finally:
        page.close()


def check_auto_speakers(browser):
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    try:
        page.route('**/api/**', mock_api)
        page.route('**/fixtures/upload', lambda route: route.fulfill(status=200))
        page.goto(args.base)
        page.wait_for_load_state('networkidle')
        page.get_by_role('tab', name='上传音频', exact=True).click()
        selection = page.locator('#speakers')
        expect(selection).to_have_value('auto')
        expect(selection.locator('option:checked')).to_have_text('自动识别')
        assert selection.locator('option[value="two"]').is_disabled()
        assert selection.locator('option[value="many"]').is_disabled()
        assert selection.locator('option[value="none"]').count() == 0
        selection.select_option('one')
        selection.select_option('auto')
        page.get_by_label('选择音频文件', exact=True).set_input_files({'name': 'two-speakers.mp3', 'mimeType': 'audio/mpeg', 'buffer': b'local-test-only'})
        page.locator('input[type="checkbox"]').check()
        page.get_by_role('button', name='开始转写', exact=True).click()
        page.wait_for_url('**/tasks/speakers-test')
        expect(page.get_by_text('自动识别 · 2 位发言人', exact=True)).to_be_visible()
        expect(page.get_by_label('段落 1 发言人名称', exact=True)).to_have_value('发言人 1')
        expect(page.get_by_label('段落 2 发言人名称', exact=True)).to_have_value('发言人 2')
        assert submitted_speakers == ['auto']
        bubbles = page.locator('textarea.transcript-bubble')
        colors = bubbles.evaluate_all('els => els.map(el => getComputedStyle(el).backgroundColor)')
        assert colors[0] != colors[1] and colors[0] == colors[2], colors
        short = metrics(bubbles.nth(2))
        assert short['height'] < 60 and short['width'] < metrics(bubbles.nth(0))['width'], short
        page.get_by_label('搜索转写文字', exact=True).fill('Second')
        expect(bubbles).to_have_count(1)
        assert bubbles.first.evaluate('el => getComputedStyle(el).backgroundColor') == colors[1]
        page.get_by_label('搜索转写文字', exact=True).fill('')
        page.reload()
        page.wait_for_load_state('networkidle')
        expect(page.get_by_text('自动识别 · 2 位发言人', exact=True)).to_be_visible()
        assert bubbles.evaluate_all('els => els.map(el => getComputedStyle(el).backgroundColor)') == colors
        page.screenshot(path=str(output / 'auto-speakers.png'), full_page=True)
        print('Browser automatic speakers passed: upload, labels, compact bubbles, distinct/consistent colors, filtering and reload.')
    finally:
        page.close()


def metrics(element):
    return element.evaluate('el => ({height: el.clientHeight, scroll: el.scrollHeight, width: el.clientWidth})')


with sync_playwright() as p:
    executable = args.executable
    if not executable and not Path(p.chromium.executable_path).is_file():
        # Windows development machines may already have a previous Chromium
        # build installed; reuse it instead of downloading another browser.
        cache = Path(os.environ.get('LOCALAPPDATA', '')) / 'ms-playwright'
        installed = sorted(cache.glob('chromium-*/chrome-win64/chrome.exe'))
        if installed:
            executable = str(installed[-1])
    browser = p.chromium.launch(headless=True, **({'executable_path': executable} if executable else {}))
    try:
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/api/**', mock_api)
        page.goto(args.base + '/tasks/layout-test')
        page.wait_for_load_state('networkidle')
        editor = page.get_by_label('段落 1 原文', exact=True)
        expect(editor).to_have_value(text)
        expect(page.get_by_text('Audio transcripts', exact=True)).to_be_visible()
        page.wait_for_function('document.querySelector("textarea").clientHeight >= document.querySelector("textarea").scrollHeight')
        desktop = metrics(editor)
        assert desktop['height'] > 250 and desktop['width'] > 500, desktop
        page.screenshot(path=str(output / 'desktop.png'), full_page=True)

        editor.fill('A short corrected sentence.')
        short = metrics(editor)
        assert short['height'] < 60 and short['width'] < desktop['width'], (short, desktop)
        expect(page.get_by_text('有未保存的修改', exact=True)).to_be_visible()
        editor.fill(text + '\n\n' + text)
        grown = metrics(editor)
        assert grown['height'] > desktop['height'] and grown['height'] >= grown['scroll'], grown

        # Remounting the editor through a tab change also measures the full text.
        page.get_by_role('button', name='译文', exact=True).click()
        page.get_by_role('button', name='原文', exact=True).click()
        editor = page.get_by_label('段落 1 原文', exact=True)
        remounted = metrics(editor)
        assert remounted['height'] >= remounted['scroll'], remounted

        page.set_viewport_size({'width': 390, 'height': 844})
        page.wait_for_function('document.documentElement.scrollWidth <= window.innerWidth && document.querySelector("textarea").clientHeight >= document.querySelector("textarea").scrollHeight')
        mobile = metrics(editor)
        assert mobile['height'] > remounted['height'], (mobile, remounted)
        editor.fill(text)
        page.screenshot(path=str(output / 'mobile.png'), full_page=True)
        assert not errors, errors
        (output / 'metrics.json').write_text(json.dumps({'desktop': desktop, 'short': short,
            'grown': grown, 'remounted': remounted, 'mobile': mobile}, indent=2), encoding='utf-8')
        print('Browser layout passed: full long text, edit growth/shrink, tab remount, narrow viewport, no page errors.')
        check_audio_loading(browser)
        check_auto_speakers(browser)
    finally:
        browser.close()
