"""Check the dedicated realtime page with fake microphone and local API fixtures.

Run against an existing Vite server; no database or cloud service is used:
python tests/browser_realtime_layout.py --base http://127.0.0.1:5173
"""
import argparse
import json
import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--base', default='http://127.0.0.1:5173')
parser.add_argument('--executable', default=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
args = parser.parse_args()
output = Path('.test-data/realtime-layout')
output.mkdir(parents=True, exist_ok=True)


def segment(position, text, translation_status='none', speaker='发言人 1'):
    return {'id': position + 1, 'position': position, 'start_ms': None, 'end_ms': None,
            'speaker': speaker, 'original': text, 'edited': None, 'language': 'zh',
            'translation_zh': None, 'translation_en': None,
            'translation_status': translation_status, 'translation_error': None,
            'speaker_status': 'identified' if speaker else 'pending',
            'speaker_confidence': None, 'speaker_note': None}


class RealtimeFixture:
    """Run actual AudioContext/AudioWorklet while intercepting all cloud traffic."""

    def __init__(self, browser, width=1440, height=1000):
        self.context = browser.new_context(viewport={'width': width, 'height': height},
                                           permissions=['microphone', 'clipboard-read', 'clipboard-write'])
        self.page = self.context.new_page()
        self.page.set_default_timeout(10000)
        self.sessions = []
        self.segments = []
        self.socket = None
        self.pcm_messages = 0
        self.finish_received = False
        self.errors = []
        self.dialogs = []
        self.accept_leave = False
        self.task_status = 'recording'
        self.task_kind = 'realtime'
        self.task_duration = 12
        self.insights = None
        self.insights_available = False
        self.insights_results = []
        self.task_reads = []
        self.task_revision = 0
        self.saved_edits = []
        self.display_mode = 'original'
        self.speaker = '发言人 1'
        self.mode_requests = []
        self.speaker_requests = []
        self.translation_retries = 0
        self.translation_available = True
        self.diarization_available = True
        self.reject_mode = False
        self.reject_speaker = False
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.on('dialog', self.handle_dialog)
        self.page.route('**/api/**', self.api)
        self.page.route_web_socket('**/api/realtime/sessions/*/stream', self.websocket)
        self.page.add_init_script("""
            window.__mediaRequests = 0;
            window.__mediaStreams = [];
            window.__mediaStopCalls = 0;
            window.__denyMicrophone = false;
            const originalGetUserMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async options => {
                window.__mediaRequests++;
                if (window.__denyMicrophone)
                    throw new DOMException('Fixture denied microphone access', 'NotAllowedError');
                const stream = await originalGetUserMedia(options);
                window.__mediaStreams.push(stream);
                for (const track of stream.getTracks()) {
                    const originalStop = track.stop.bind(track);
                    track.stop = () => { window.__mediaStopCalls++; originalStop(); };
                }
                return stream;
            };
        """)

    def handle_dialog(self, dialog):
        self.dialogs.append(dialog.message)
        if self.accept_leave:
            dialog.accept()
        else:
            dialog.dismiss()

    def api(self, route):
        path = route.request.url.split('/api', 1)[1].split('?', 1)[0]
        if path == '/capabilities':
            data = {'upload': True, 'realtime': True, 'translation': self.translation_available, 'diarization': True,
                    'max_file_mb': 100, 'max_duration_minutes': 20, 'realtime_max_minutes': 30,
                    'timestamps': True, 'demo': True, 'model_name': 'Fixture ASR', 'insights': self.insights_available,
                    'realtime_diarization': self.diarization_available,
                    'realtime_diarization_source': 'local_voice_embedding', 'realtime_manual_speakers': True}
        elif path == '/auth/me':
            data = {'id': 'realtime-layout-user', 'username': 'realtime-layout-user'}
        elif path == '/realtime/sessions' and route.request.method == 'POST':
            if route.request.post_data_json.get('speakers', 'auto') == 'auto' and not self.diarization_available:
                route.fulfill(status=503, json={'detail': '自动识别发言人模型尚未准备好，请重试或选择其他标记方式。'})
                return
            self.sessions.append(route.request.post_data_json)
            self.task_status = 'recording'
            self.display_mode = self.sessions[-1]['display_mode']
            self.speaker = None if self.sessions[-1].get('speakers', 'auto') == 'auto' else '发言人 1'
            data = {'id': 'realtime-layout-test'}
        elif path == '/tasks/realtime-layout-test/mode' and route.request.method == 'PATCH':
            self.mode_requests.append(route.request.post_data_json)
            if self.reject_mode:
                route.fulfill(status=503, json={'detail': '测试翻译服务暂不可用，请稍后重试。'})
                return
            self.display_mode = self.mode_requests[-1]['display_mode']
            if self.display_mode != 'original':
                for value in self.segments:
                    if value['translation_status'] in ('none', 'stale'):
                        value['translation_status'] = 'pending'
            data = self.task()
        elif path == '/tasks/realtime-layout-test/translate' and route.request.method == 'POST':
            self.translation_retries += 1
            for value in self.segments:
                if value['translation_status'] in ('none', 'stale', 'failed'):
                    value['translation_status'] = 'pending'
            data = {'status': 'pending'}
        elif path == '/tasks/realtime-layout-test/segments' and route.request.method == 'PATCH':
            self.saved_edits.append(route.request.post_data_json)
            for edited in self.saved_edits[-1]['segments']:
                value = next(item for item in self.segments if item['id'] == edited['id'])
                value.update(edited=edited['edited'], speaker=edited['speaker'])
            self.task_revision += 1
            data = self.task()
        elif path in ('/tasks/realtime-layout-test', '/tasks/another-saved-record'):
            if self.insights_results:
                self.insights = self.insights_results.pop(0)
            data = self.task(path.rsplit('/', 1)[1])
            self.task_reads.append(data['insights']['status'] if data['insights'] else None)
        elif path == '/tasks':
            data = {'items': [], 'total': 0, 'stats': {'total': 0, 'seconds': 0, 'completed': 0}}
        else:
            route.fulfill(status=404, json={'detail': f'Unexpected fixture request: {path}'})
            return
        route.fulfill(json=data)

    def task(self, task_id='realtime-layout-test'):
        return {'id': task_id, 'title': '实时转写测试记录', 'kind': self.task_kind,
                'status': self.task_status, 'language': 'zh', 'display_mode': self.display_mode,
                'speakers': self.sessions[-1].get('speakers', 'auto') if self.sessions else 'auto',
                'duration': self.task_duration, 'created_at': 0, 'finished_at': self.task_duration, 'error': None,
                'has_audio': False, 'has_timestamps': False, 'revision': self.task_revision,
                'speaker_count': len({s['speaker'] for s in self.segments if s['speaker']}),
                'segments': self.segments, 'insights': self.insights}

    def websocket(self, socket):
        self.socket = socket
        socket.on_message(self.message)
        socket.send(json.dumps({'type': 'ready', 'speaker': self.speaker,
                               'speakers': self.sessions[-1].get('speakers', 'auto'),
                               'diarization': self.sessions[-1].get('speakers', 'auto') == 'auto'}))

    def message(self, message):
        if isinstance(message, bytes):
            self.pcm_messages += 1
        else:
            command = json.loads(message)
            if command.get('type') == 'finish':
                self.finish_received = True
            elif command.get('type') == 'speaker':
                self.speaker_requests.append(command['speaker'])
                if self.reject_speaker:
                    self.send({'type': 'control_error', 'command': 'speaker',
                               'message': '测试发言人切换失败，请重试。'})
                else:
                    self.speaker = command['speaker']
                    self.send({'type': 'speaker', 'speaker': self.speaker})

    def send(self, value):
        assert self.socket is not None
        self.socket.send(json.dumps(value))

    def confirm(self, text, translation_status=None, speaker=None):
        status = translation_status or ('pending' if self.display_mode != 'original' else 'none')
        value = segment(len(self.segments), text, status, speaker or self.speaker)
        self.segments.append(value)
        self.send({'type': 'segment', 'segment': value})
        return value

    def translate(self, value, english):
        value.update(translation_zh=value['original'], translation_en=english,
                     translation_status='succeeded', translation_error=None)
        self.send({'type': 'translation', 'segment': value})

    def identify(self, value, speaker, status='identified', note=None):
        value.update(speaker=speaker, speaker_status=status,
                     speaker_confidence=.85 if speaker else None, speaker_note=note)
        self.send({'type': 'speaker_update', 'segment': value})

    def done(self):
        self.task_status = 'succeeded'
        self.send({'type': 'done', 'status': 'succeeded'})

    def start(self, mode='original', speakers='auto'):
        page = self.page
        page.goto(args.base)
        page.wait_for_load_state('networkidle')
        expect(page.get_by_role('button', name='开始转写', exact=True)).to_be_disabled()
        if mode == 'bilingual':
            page.get_by_role('button', name='中英双语', exact=True).click()
        expect(page.locator('#realtime-speakers')).to_have_value('auto')
        if speakers != 'auto':
            page.locator('#realtime-speakers').select_option(speakers)
        page.locator('.consent input[type=checkbox]').check()
        page.get_by_role('button', name='开始转写', exact=True).click()
        page.wait_for_url('**/realtime/realtime-layout-test')
        expect(page.locator('.realtime-page')).to_be_visible()
        expect(page.locator('.live-status')).to_contain_text('正在聆听')
        assert self.sessions == [{'language': 'zh', 'display_mode': mode, 'speakers': speakers}], self.sessions
        assert not self.dialogs, 'Internal handoff must not trigger the leaving-recording dialog'
        assert page.evaluate('window.__mediaRequests === 1 && window.__mediaStopCalls === 0')
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'live'
        page.wait_for_function('window.__mediaStreams[0].active')

    def close(self):
        self.context.close()


def check_navigation_layout_and_stop(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start()
        viewport = page.locator('.live-scroll-area')
        metrics = viewport.evaluate('el => ({width: el.clientWidth, height: el.clientHeight})')
        assert metrics['width'] >= 950 and metrics['height'] >= 420, metrics
        expect(page.locator('.live-stop')).to_be_enabled()
        expect(page.locator('.live-mode-tabs').get_by_role('button', name='中英双语')).to_be_enabled()
        fixture.send({'type': 'partial', 'text': '正在识别这一句话'})
        expect(page.locator('.live-partial p')).to_contain_text('正在识别这一句话')
        fixture.confirm('这是已经确认并保留的第一句话。')
        expect(page.locator('.live-original')).to_have_text('这是已经确认并保留的第一句话。')
        expect(page.locator('.live-partial')).not_to_be_visible()
        for _ in range(20):
            if fixture.pcm_messages:
                break
            page.wait_for_timeout(100)
        assert fixture.pcm_messages > 0, 'The shared session must continue transmitting PCM after navigation'
        page.evaluate('async () => { document.activeElement?.blur(); window.scrollTo(0, 0); await new Promise(requestAnimationFrame); }')
        page.screenshot(path=str(output / 'desktop.png'), full_page=True)

        page.locator('.live-stop').click()
        expect(page.locator('.live-stop')).to_be_disabled()
        expect(page.locator('.live-status')).to_contain_text('正在保存')
        page.wait_for_function('window.__mediaStreams[0].getAudioTracks()[0].readyState === "ended"')
        # Playwright dispatches the mock WebSocket messages while waiting on page state.
        page.wait_for_timeout(150)
        assert fixture.finish_received, 'End must flush audio and send the finish command'
        assert '/realtime/' in page.url, 'Result navigation must wait for the final confirmed sentence'
        fixture.confirm('结束按钮点击后收到的最后一句也要保留。')
        expect(page.locator('.live-original').last).to_contain_text('最后一句也要保留')
        fixture.done()
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.get_by_label('段落 2 原文', exact=True)).to_have_value('结束按钮点击后收到的最后一句也要保留。')
        assert not fixture.dialogs, 'Completed recording must navigate without a leave confirmation'
        assert not fixture.errors, fixture.errors
        return metrics
    finally:
        fixture.close()


def check_auto_speaker_updates_and_persistence(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start()
        expect(page.get_by_label('当前发言人')).to_have_count(0)
        expect(page.locator('.live-auto-speakers')).to_be_visible()
        fixture.send({'type': 'partial', 'text': '根据声音识别，不根据文字猜人', 'speaker': None,
                      'speaker_status': 'pending'})
        expect(page.locator('.live-partial .live-speaker-tag')).to_have_count(0)
        first = fixture.confirm('声音不同的人可以说完全相同的句子。')
        expect(page.locator('.live-segment .live-speaker-analysis.pending')).to_have_count(1)
        expect(page.locator('.live-segment .live-speaker-tag')).to_have_count(0)
        fixture.identify(first, '发言人 1')
        second = fixture.confirm(first['original'])
        fixture.identify(second, '发言人 2')
        third = fixture.confirm('第一位再次发言，即使内容不同也保持相同标签。')
        fixture.identify(third, '发言人 1')
        expect(page.locator('.live-segment .live-speaker-tag')).to_have_text(['发言人 1', '发言人 2', '发言人 1'])
        expect(page.locator('.live-speaker-count')).to_contain_text('2 位发言人')
        colors = page.locator('.live-segment .live-bubble').evaluate_all('els => els.map(el => getComputedStyle(el).backgroundColor)')
        assert colors[0] == colors[2] and colors[0] != colors[1], colors
        assert not fixture.speaker_requests, 'Automatic labels must not require manual speaker commands'

        # An older translation response must not erase a newer voice identification.
        fixture.send({'type': 'translation', 'segment': {**first, 'speaker': None,
                      'speaker_status': 'pending', 'speaker_confidence': None, 'speaker_note': None}})
        expect(page.locator('.live-segment .live-speaker-tag').first).to_have_text('发言人 1')
        unknown = fixture.confirm('太短或重叠的声音保持未确定。')
        fixture.identify(unknown, None, 'uncertain', '声音信息不足，暂未确定发言人。')
        expect(page.locator('.live-speaker-analysis.uncertain')).to_be_visible()
        failed = fixture.confirm('声纹处理失败也不能影响文字保存。')
        fixture.identify(failed, None, 'failed', '发言人识别未完成，文字已保留。')
        expect(page.locator('.live-speaker-analysis.failed')).to_be_visible()
        expect(page.locator('.live-error')).not_to_be_visible()
        expect(page.locator('.live-stop')).to_be_enabled()
        expect(page.locator('.live-speaker-count')).to_contain_text('2 位发言人')
        assert page.evaluate('window.__mediaStopCalls') == 0
        page.locator('.live-scroll-area').evaluate('el => { el.scrollTop = 0; }')
        page.evaluate('async () => { document.activeElement?.blur(); window.scrollTo(0, 0); await new Promise(requestAnimationFrame); }')
        page.screenshot(path=str(output / 'auto-speaker-colors.png'), full_page=True)

        page.locator('.live-stop').click()
        page.wait_for_timeout(100)
        assert fixture.finish_received
        fixture.done()
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.get_by_label('段落 1 发言人名称', exact=True)).to_have_value('发言人 1')
        expect(page.get_by_label('段落 2 发言人名称', exact=True)).to_have_value('发言人 2')
        expect(page.get_by_label('段落 3 发言人名称', exact=True)).to_have_value('发言人 1')
        expect(page.locator('.speaker-identification-note')).to_be_visible()
        assert fixture.segments[3]['speaker'] is None and fixture.segments[4]['speaker'] is None
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_auto_model_gating_and_recheck(browser):
    fixture = RealtimeFixture(browser)
    fixture.diarization_available = False
    page = fixture.page
    try:
        page.goto(args.base)
        page.wait_for_load_state('networkidle')
        expect(page.locator('#realtime-speakers')).to_have_value('auto')
        page.locator('.consent input[type=checkbox]').check()
        expect(page.get_by_role('button', name='开始转写', exact=True)).to_be_disabled()
        expect(page.get_by_text('自动识别暂不可用', exact=False)).to_be_visible()
        expect(page.locator('.speaker-service-check')).to_be_visible()
        assert page.evaluate('window.__mediaRequests') == 0 and not fixture.sessions
        fixture.diarization_available = True
        page.locator('.speaker-service-check').click()
        expect(page.get_by_role('button', name='开始转写', exact=True)).to_be_enabled()
        page.get_by_role('button', name='开始转写', exact=True).click()
        page.wait_for_url('**/realtime/realtime-layout-test')
        expect(page.locator('.live-auto-speakers')).to_be_visible()
        assert fixture.sessions == [{'language': 'zh', 'display_mode': 'original', 'speakers': 'auto'}]
        assert page.evaluate('window.__mediaRequests') == 1
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_auto_identification_finishes_after_recording(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start()
        value = fixture.confirm('文字先保存，较慢的发言人标签随后自动补齐。')
        fixture.done()
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.locator('.speaker-identification-note')).to_contain_text('正在识别发言人标签')
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'ended'
        value.update(speaker='发言人 1', speaker_status='identified', speaker_confidence=.84)
        expect(page.get_by_label('段落 1 发言人名称', exact=True)).to_have_value('发言人 1', timeout=5000)
        expect(page.locator('.speaker-identification-note')).to_have_count(0)
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_follow_and_mobile(browser):
    fixture = RealtimeFixture(browser, 390, 844)
    page = fixture.page
    try:
        fixture.start()
        for i in range(12):
            fixture.confirm(f'段落 {i + 1}。' + '记录较长时，需要清晰阅读每一段内容，并且可以回看之前的文字。' * 4)
        viewport = page.locator('.live-scroll-area')
        page.wait_for_function("""() => {
            const el = document.querySelector('.live-scroll-area');
            return el.scrollHeight - el.scrollTop - el.clientHeight < 70;
        }""")
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Mobile horizontal overflow'
        stop_box = page.locator('.live-stop').bounding_box()
        assert stop_box and stop_box['y'] + stop_box['height'] <= 844, stop_box
        viewport.evaluate("el => { el.scrollTop = 0; el.dispatchEvent(new Event('scroll')); }")
        page.wait_for_timeout(80)
        fixture.confirm('这句话在回看旧文字时到达，不应打断阅读。')
        expect(page.locator('.live-latest')).to_be_visible()
        assert viewport.evaluate('el => el.scrollTop') < 30, 'Incoming text must not pull a reader away from earlier text'
        page.locator('.live-latest').click()
        page.wait_for_function("""() => {
            const el = document.querySelector('.live-scroll-area');
            return el.scrollHeight - el.scrollTop - el.clientHeight < 70;
        }""")
        page.evaluate('async () => { document.activeElement?.blur(); window.scrollTo(0, 0); await new Promise(requestAnimationFrame); }')
        page.screenshot(path=str(output / 'mobile.png'), full_page=True)
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_translation_and_interruption(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start('bilingual')
        translated = fixture.confirm('这句话等待翻译。', 'pending')
        expect(page.get_by_text('这句话等待翻译。', exact=True)).to_be_visible()
        translated.update(translation_zh='这句话等待翻译。', translation_en='This sentence is waiting for translation.',
                          translation_status='succeeded')
        fixture.send({'type': 'translation', 'segment': translated})
        expect(page.get_by_text('This sentence is waiting for translation.', exact=True)).to_be_visible()
        failed = fixture.confirm('翻译失败时，这句原文仍然保留。', 'failed')
        expect(page.get_by_text(failed['original'], exact=True)).to_be_visible()
        fixture.send({'type': 'error', 'message': '测试连接中断，已确认文字已保留。'})
        expect(page.locator('.live-error')).to_contain_text('测试连接中断')
        expect(page.locator('.live-status')).to_contain_text('中断')
        expect(page.get_by_text(failed['original'], exact=True)).to_be_visible()
        expect(page.get_by_role('link', name='校对与导出', exact=True)).to_be_visible()
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'ended'
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_live_mode_changes(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start()
        first = fixture.confirm('打开翻译前已经确认的句子。')
        tabs = page.locator('.live-mode-tabs')
        fixture.reject_mode = True
        tabs.get_by_role('button', name='中英双语', exact=True).click()
        expect(page.get_by_text('测试翻译服务暂不可用，请稍后重试。', exact=True)).to_be_visible()
        expect(tabs.get_by_role('button', name='原文', exact=True)).to_have_attribute('aria-pressed', 'true')
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'live'
        expect(page.locator('.live-error')).not_to_be_visible()

        fixture.reject_mode = False
        tabs.get_by_role('button', name='中英双语', exact=True).click()
        expect(tabs.get_by_role('button', name='中英双语', exact=True)).to_have_attribute('aria-pressed', 'true')
        assert fixture.mode_requests[-1] == {'display_mode': 'bilingual'}
        assert first['translation_status'] == 'pending'
        expect(page.get_by_text(first['original'], exact=True)).to_be_visible()
        fixture.translate(first, 'A sentence confirmed before enabling translation.')
        expect(page.get_by_text('A sentence confirmed before enabling translation.', exact=True)).to_be_visible()

        following = fixture.confirm('之后的新句子也应该自动翻译。')
        assert following['translation_status'] == 'pending'
        fixture.translate(following, 'New sentences should also be translated automatically.')
        expect(page.get_by_text('New sentences should also be translated automatically.', exact=True)).to_be_visible()
        failed = fixture.confirm('失败的译文可以单独重试，原文仍可阅读。', 'failed')
        expect(page.get_by_text(failed['original'], exact=True)).to_be_visible()
        page.locator('.live-translation-retry').click()
        page.wait_for_timeout(100)
        assert fixture.translation_retries == 1
        fixture.translate(failed, 'Failed translation can be retried without losing the original.')
        expect(page.get_by_text('Failed translation can be retried without losing the original.', exact=True)).to_be_visible()
        tabs.get_by_role('button', name='原文', exact=True).click()
        expect(tabs.get_by_role('button', name='原文', exact=True)).to_have_attribute('aria-pressed', 'true')
        assert fixture.mode_requests[-1] == {'display_mode': 'original'}
        assert page.evaluate('window.__mediaStopCalls') == 0
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_speaker_identity_search_copy_and_reading(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start(speakers='manual')
        selector = page.get_by_label('当前发言人')
        expect(selector).to_have_value('发言人 1')
        fixture.send({'type': 'partial', 'text': '第一位正在说话，尚未确认', 'speaker': '发言人 1'})
        fixture.reject_speaker = True
        selector.select_option('发言人 2')
        expect(page.get_by_text('测试发言人切换失败，请重试。', exact=True)).to_be_visible()
        expect(selector).to_have_value('发言人 1')
        assert page.evaluate('window.__mediaStopCalls') == 0

        fixture.reject_speaker = False
        selector.select_option('发言人 2')
        expect(selector).to_have_value('发言人 2')
        expect(page.locator('.live-partial')).to_contain_text('发言人 1')
        fixture.confirm('第一位已经开始的这句话属于发言人一。', speaker='发言人 1')
        fixture.confirm('第二位的新句话用另一种颜色显示。')
        selector.select_option('发言人 1')
        expect(selector).to_have_value('发言人 1')
        fixture.confirm('第一位再次发言，仍使用相同颜色。')
        expect(page.locator('.live-speaker-tag')).to_have_text(['发言人 1', '发言人 2', '发言人 1'])
        bubbles = page.locator('.live-segment .live-bubble')
        colors = bubbles.evaluate_all('els => els.map(el => getComputedStyle(el).backgroundColor)')
        assert len(colors) == 3 and colors[0] == colors[2] and colors[0] != colors[1], colors
        page.locator('.live-scroll-area').evaluate('el => { el.scrollTop = 0; }')
        if page.locator('.toast-message .icon-button').count():
            page.locator('.toast-message .icon-button').click()
            expect(page.locator('.toast-message')).not_to_be_visible()
        page.evaluate('async () => { document.activeElement?.blur(); window.scrollTo(0, 0); await new Promise(requestAnimationFrame); }')
        page.screenshot(path=str(output / 'speaker-colors.png'), full_page=True)

        search = page.get_by_label('搜索实时转写文字')
        search.fill('发言人 2')
        expect(page.locator('.live-segment')).to_have_count(1)
        assert bubbles.first.evaluate('el => getComputedStyle(el).backgroundColor') == colors[1]
        page.locator('.live-copy').click()
        copied = page.evaluate('navigator.clipboard.readText()')
        assert '发言人 2' in copied and fixture.segments[1]['original'] in copied
        assert fixture.segments[0]['original'] not in copied
        search.fill('不存在的关键词')
        expect(page.locator('.live-segment')).to_have_count(0)
        expect(page.locator('.live-copy')).to_be_disabled()
        search.fill('')
        expect(page.locator('.live-segment')).to_have_count(3)
        font_before = page.locator('.live-original').first.evaluate('el => parseFloat(getComputedStyle(el).fontSize)')
        page.locator('.live-font-toggle').click()
        font_after = page.locator('.live-original').first.evaluate('el => parseFloat(getComputedStyle(el).fontSize)')
        assert font_after > font_before, (font_before, font_after)
        fixture.send({'type': 'partial', 'text': '临时识别文字不应被复制', 'speaker': '发言人 1'})
        page.locator('.live-copy').click()
        copied = page.evaluate('navigator.clipboard.readText()')
        assert all(value['original'] in copied for value in fixture.segments)
        assert '临时识别文字不应被复制' not in copied
        page.locator('.live-stop').click()
        page.wait_for_timeout(100)
        assert fixture.finish_received
        fixture.done()
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.get_by_label('段落 1 发言人名称', exact=True)).to_have_value('发言人 1')
        expect(page.get_by_label('段落 2 发言人名称', exact=True)).to_have_value('发言人 2')
        expect(page.get_by_label('段落 3 发言人名称', exact=True)).to_have_value('发言人 1')
        result_colors = page.locator('textarea.transcript-bubble').evaluate_all('els => els.map(el => getComputedStyle(el).backgroundColor)')
        assert result_colors == colors, (colors, result_colors)
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_translation_unavailable(browser):
    fixture = RealtimeFixture(browser)
    fixture.translation_available = False
    page = fixture.page
    try:
        fixture.start()
        expect(page.locator('.live-mode-tabs').get_by_role('button', name='中英双语', exact=True)).to_be_disabled()
        expect(page.locator('.live-mode-tabs').get_by_role('button', name='译文', exact=True)).to_be_disabled()
        expect(page.get_by_text(re.compile('翻译.*未配置|翻译.*不可用'))).to_be_visible()
        fixture.confirm('没有翻译服务时，原文仍然正常记录。')
        expect(page.locator('.live-original')).to_contain_text('原文仍然正常记录')
        assert not fixture.mode_requests and not fixture.errors, (fixture.mode_requests, fixture.errors)
    finally:
        fixture.close()


def check_result_translation_fallback_and_copy(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.task_status = 'succeeded'
        fixture.display_mode = 'bilingual'
        first = segment(0, '结果页翻译失败时，这句原文仍然能阅读和复制。', 'failed', '发言人 1')
        second = segment(1, '第二位发言人的译文已经完成。', 'succeeded', '发言人 2')
        second.update(translation_zh=second['original'], translation_en='The second speaker translation is complete.')
        fixture.segments = [first, second]
        page.goto(args.base + '/tasks/realtime-layout-test')
        page.wait_for_load_state('networkidle')
        expect(page.get_by_text(first['original'], exact=True)).to_be_visible()
        expect(page.get_by_text(second['translation_en'], exact=True)).to_be_visible()
        page.locator('.result-copy').click()
        copied = page.evaluate('navigator.clipboard.readText()')
        assert first['original'] in copied and second['translation_en'] in copied
        assert '发言人 1' in copied and '发言人 2' in copied
        page.get_by_label('搜索转写文字').fill('发言人 2')
        expect(page.locator('.transcript-segment')).to_have_count(1)
        page.locator('.result-copy').click()
        copied = page.evaluate('navigator.clipboard.readText()')
        assert second['translation_en'] in copied and first['original'] not in copied
        page.get_by_label('搜索转写文字').fill('')
        page.get_by_role('button', name='原文', exact=True).click()
        expect(page.get_by_label('段落 1 原文', exact=True)).to_have_value(first['original'])
        assert fixture.mode_requests[-1] == {'display_mode': 'original'}
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_translation_finishes_after_recording(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start('bilingual')
        value = fixture.confirm('录音结束后，稍慢的译文仍会显示。')
        fixture.done()
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.get_by_text(value['original'], exact=True)).to_be_visible()
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'ended'
        # The WebSocket has closed. Only the saved-task poll can receive this update.
        value.update(translation_zh=value['original'], translation_en='Delayed translation appears after recording ends.',
                     translation_status='succeeded')
        expect(page.get_by_text('Delayed translation appears after recording ends.', exact=True)).to_be_visible(timeout=5000)
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_guarded_leave(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start()
        page.get_by_role('link', name='历史记录', exact=True).click()
        expect(page.locator('.realtime-page')).to_be_visible()
        assert '/realtime/' in page.url and len(fixture.dialogs) == 1
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'live'
        assert page.evaluate('window.__mediaStopCalls') == 0
        fixture.accept_leave = True
        page.get_by_role('link', name='历史记录', exact=True).click()
        page.wait_for_url('**/history')
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'ended'
        assert len(fixture.dialogs) == 2
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_server_finishing(browser):
    fixture = RealtimeFixture(browser)
    fixture.insights_available = True
    fixture.task_duration = 1800
    fixture.insights = {'status': 'succeeded', 'keywords': ['时长上限', '最后一句'],
                        'summary': '记录达到时长上限后结束，保留了服务结束前发来的最后一句。',
                        'chapters': [], 'error': None}
    page = fixture.page
    try:
        fixture.start()
        fixture.confirm('时长上限前已经确认的文字。')
        fixture.send({'type': 'finishing'})
        expect(page.locator('.live-stop')).to_be_disabled()
        expect(page.locator('.live-status')).to_contain_text('正在保存最后一句')
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'ended'
        assert '/realtime/' in page.url
        expect(page.locator('.insights-panel')).to_have_count(0)
        fixture.confirm('服务结束前发来的最后一句。')
        fixture.done()
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.get_by_label('段落 2 原文', exact=True)).to_have_value('服务结束前发来的最后一句。')
        expect(page.locator('.transcript-panel .insights-panel')).to_be_visible()
        expect(page.locator('.summary-text')).to_have_text(fixture.insights['summary'])
        assert page.locator('.insights-panel').evaluate('''el => el.getBoundingClientRect().top >=
            document.querySelector('.transcript-segment:last-child').getBoundingClientRect().bottom''')
        assert not fixture.dialogs and not fixture.errors, (fixture.dialogs, fixture.errors)
    finally:
        fixture.close()


def check_live_parameter_navigation(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start()
        fixture.confirm('切换到其他记录时，当前转写要先结束。')
        navigate = """async () => {
            const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router;
            await router.push('/realtime/another-saved-record');
        }"""
        page.evaluate(navigate)
        expect(page.locator('.realtime-page')).to_be_visible()
        expect(page.locator('.live-original')).to_contain_text('当前转写要先结束')
        assert page.url.endswith('/realtime/realtime-layout-test') and len(fixture.dialogs) == 1
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'live'
        assert page.evaluate('window.__mediaStopCalls') == 0

        fixture.accept_leave = True
        fixture.task_status = 'succeeded'
        page.evaluate(navigate)
        page.wait_for_url('**/tasks/another-saved-record')
        expect(page.get_by_label('段落 1 原文', exact=True)).to_have_value('切换到其他记录时，当前转写要先结束。')
        assert page.evaluate('window.__mediaStreams[0].getAudioTracks()[0].readyState') == 'ended'
        assert len(fixture.dialogs) == 2 and len(fixture.sessions) == 1
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_refresh_and_direct_link(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        fixture.start()
        fixture.confirm('刷新后应该打开已保存的记录。')
        fixture.task_status = 'interrupted'
        fixture.accept_leave = True
        page.reload()
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.get_by_label('段落 1 原文', exact=True)).to_have_value('刷新后应该打开已保存的记录。')
        assert len(fixture.sessions) == 1 and page.evaluate('window.__mediaRequests') == 0
        page.goto(args.base + '/realtime/realtime-layout-test')
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.get_by_label('段落 1 原文', exact=True)).to_be_visible()
        assert len(fixture.sessions) == 1 and page.evaluate('window.__mediaRequests') == 0
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_microphone_failure(browser):
    fixture = RealtimeFixture(browser)
    page = fixture.page
    try:
        page.goto(args.base)
        page.wait_for_load_state('networkidle')
        page.evaluate('window.__denyMicrophone = true')
        page.locator('.consent input[type=checkbox]').check()
        page.get_by_role('button', name='开始转写', exact=True).click()
        expect(page.get_by_role('alert')).to_contain_text('麦克风未授权')
        assert page.url.rstrip('/') == args.base.rstrip('/')
        assert not fixture.sessions, 'Denied microphone must not create a cloud session'
        expect(page.get_by_role('button', name='开始转写', exact=True)).to_be_enabled()
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


def check_completed_realtime_overview(browser, width):
    fixture = RealtimeFixture(browser, width=width)
    page = fixture.page
    fixture.insights_available = True
    fixture.task_duration = 65
    final_sentence = '最后确认：下周三完成原型，并由第二位发言人负责用户测试。'
    summary = ('讨论围绕课程项目、语音转写和回顾展开，确定记录应保留完整原文，并支持校对、搜索与导出。' * 8
               + '最后确认下周三完成原型，并由第二位发言人负责用户测试。')
    completed = {'status': 'succeeded', 'keywords': ['课程项目', '原型', '用户测试'],
                 'summary': summary, 'error': None,
                 'chapters': [{'segment_id': 1, 'position': 0, 'start_ms': None,
                               'title': '项目讨论', 'summary': '确定完整记录与回顾需求。'},
                              {'segment_id': 2, 'position': 1, 'start_ms': None,
                               'title': '最后确认', 'summary': '下周三完成原型，第二位发言人负责用户测试。'}]}
    empty = {'keywords': [], 'summary': '', 'chapters': [], 'error': None}
    try:
        fixture.start(speakers='manual')
        fixture.confirm('课程项目需要记录讨论全文，帮助大家回顾设计目标、原型计划和用户测试安排。' * 4)
        expect(page.locator('.insights-panel')).to_have_count(0)
        page.locator('.live-stop').click()
        expect(page.locator('.live-stop')).to_be_disabled()
        expect(page.locator('.insights-panel')).to_have_count(0)
        fixture.confirm(final_sentence)
        expect(page.locator('.live-original').last).to_have_text(final_sentence)
        fixture.insights_results = [{**empty, 'status': 'pending'},
                                    {**empty, 'status': 'processing'}, completed]
        fixture.done()
        page.wait_for_url('**/tasks/realtime-layout-test')
        expect(page.get_by_label('段落 2 原文', exact=True)).to_have_value(final_sentence)
        expect(page.locator('.insights-panel')).to_be_visible()
        expect(page.locator('.insights-notice')).to_contain_text('正在整理')
        edited = fixture.segments[0]['original'] + ' 本地校对内容应在概要更新时保留。'
        page.get_by_label('段落 1 原文', exact=True).fill(edited)
        expect(page.locator('.summary-text')).to_have_text(summary, timeout=10000)
        expect(page.get_by_label('段落 1 原文', exact=True)).to_have_value(edited)
        expect(page.locator('.regenerate-insights')).to_be_disabled()
        assert fixture.task_reads[:3] == ['pending', 'processing', 'succeeded'], fixture.task_reads
        expect(page.locator('.keyword-chip')).to_have_text(completed['keywords'])
        expect(page.locator('.chapter-card').last).to_contain_text('下周三完成原型')
        assert page.locator('.chapter-card').last.is_disabled(), 'Realtime text has no audio to play'
        page.wait_for_load_state('networkidle')
        placement = page.locator('.insights-panel').evaluate('''el => {
            const panel = el.closest('.transcript-panel');
            const last = panel?.querySelector('.transcript-segment:last-child');
            const footer = panel?.querySelector('.transcript-bottom');
            const rect = el.getBoundingClientRect();
            return {in_transcript: !!panel, summary_top: rect.top, summary_bottom: rect.bottom,
                last_bottom: last?.getBoundingClientRect().bottom,
                footer_top: footer?.getBoundingClientRect().top,
                page_width: document.documentElement.clientWidth,
                content_width: document.documentElement.scrollWidth};
        }''')
        assert placement['in_transcript'], placement
        assert placement['summary_top'] >= placement['last_bottom'], placement
        assert placement['summary_bottom'] <= placement['footer_top'], placement
        assert placement['content_width'] <= placement['page_width'], placement
        page.get_by_role('button', name='展开全部', exact=True).click()
        expect(page.locator('.summary-text')).not_to_have_class(re.compile('clamped'))
        page.evaluate('async () => { document.activeElement?.blur(); window.scrollTo(0, 0); await new Promise(requestAnimationFrame); }')
        page.screenshot(path=str(output / f'completed-summary-{width}.png'), full_page=True)
        summary += ' 保存校对后已重新整理全文。'
        refreshed = {**completed, 'summary': summary}
        fixture.insights = {**empty, 'status': 'pending'}
        fixture.insights_results = [{**empty, 'status': 'pending'},
                                    {**empty, 'status': 'processing'}, refreshed]
        page.get_by_role('button', name='保存修改', exact=True).click()
        expect(page.locator('.save-status')).to_have_text('已保存')
        expect(page.locator('.insights-notice')).to_contain_text('正在整理')
        expect(page.locator('.summary-text')).to_have_text(summary, timeout=10000)
        expect(page.get_by_label('段落 1 原文', exact=True)).to_have_value(edited)
        assert len(fixture.saved_edits) == 1 and fixture.saved_edits[0]['segments'][0]['edited'] == edited
        expect(page.locator('.regenerate-insights')).to_be_enabled()
        page.get_by_role('button', name='隐藏速览', exact=True).click()
        expect(page.locator('.insights-content')).to_have_count(0)
        expect(page.locator('.transcript-segment')).to_have_count(2)
        assert page.evaluate("localStorage.getItem('tingxu:insights-visible')") == 'false'
        fixture.accept_leave = True
        page.reload()
        page.wait_for_load_state('networkidle')
        expect(page.get_by_role('button', name='显示速览', exact=True)).to_be_visible()
        expect(page.locator('.insights-content')).to_have_count(0)
        page.get_by_role('button', name='显示速览', exact=True).click()
        expect(page.locator('.summary-text')).to_have_text(summary)
        assert page.evaluate("localStorage.getItem('tingxu:insights-visible')") == 'true'
        assert not fixture.errors, fixture.errors
        return placement
    finally:
        fixture.close()


def check_uploaded_overview_stays_above_transcript(browser):
    fixture = RealtimeFixture(browser)
    fixture.task_kind = 'file'
    fixture.task_status = 'succeeded'
    fixture.insights_available = True
    fixture.segments = [segment(0, '上传音频的原文仍在内容速览之后。')]
    fixture.insights = {'status': 'succeeded', 'keywords': ['上传音频'],
                        'summary': '上传音频的内容速览继续显示在正文上方。', 'chapters': [], 'error': None}
    page = fixture.page
    try:
        page.goto(args.base + '/tasks/realtime-layout-test')
        page.wait_for_load_state('networkidle')
        expect(page.locator('.summary-text')).to_have_text(fixture.insights['summary'])
        placement = page.locator('.insights-panel').evaluate('''el => ({
            in_transcript: !!el.closest('.transcript-panel'),
            summary_bottom: el.getBoundingClientRect().bottom,
            transcript_top: document.querySelector('.transcript-panel').getBoundingClientRect().top
        })''')
        assert not placement['in_transcript'], placement
        assert placement['summary_bottom'] <= placement['transcript_top'], placement
        assert not fixture.errors, fixture.errors
    finally:
        fixture.close()


with sync_playwright() as playwright:
    executable = args.executable
    if not executable and not Path(playwright.chromium.executable_path).is_file():
        installed = sorted((Path(os.environ.get('LOCALAPPDATA', '')) / 'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))
        if installed:
            executable = str(installed[-1])
    browser = playwright.chromium.launch(headless=True,
        args=['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
        **({'executable_path': executable} if executable else {}))
    try:
        metrics = check_navigation_layout_and_stop(browser)
        check_auto_speaker_updates_and_persistence(browser)
        check_auto_model_gating_and_recheck(browser)
        check_auto_identification_finishes_after_recording(browser)
        check_follow_and_mobile(browser)
        check_translation_and_interruption(browser)
        check_live_mode_changes(browser)
        check_speaker_identity_search_copy_and_reading(browser)
        check_translation_unavailable(browser)
        check_result_translation_fallback_and_copy(browser)
        check_translation_finishes_after_recording(browser)
        check_guarded_leave(browser)
        check_server_finishing(browser)
        check_live_parameter_navigation(browser)
        check_refresh_and_direct_link(browser)
        check_microphone_failure(browser)
        summary_layouts = {str(width): check_completed_realtime_overview(browser, width)
                           for width in (1440, 390)}
        check_uploaded_overview_stays_above_transcript(browser)
    finally:
        browser.close()

(output / 'verification.json').write_text(json.dumps({'passed': True, 'desktop_transcript': metrics,
    'realtime_summary_layouts': summary_layouts,
    'checks': ['start_navigation', 'continuous_microphone_and_pcm', 'partial_and_confirmed_text',
               'automatic_default_and_model_gating', 'automatic_voice_label_updates_and_persistence',
               'automatic_uncertain_and_failure_no_fabricated_labels', 'late_voice_labels_after_recording',
               'flush_and_last_sentence', 'mobile_layout', 'reader_scroll_position',
               'translation_updates_and_fallback', 'live_translation_mode_and_retry',
               'translation_unavailable', 'speaker_identity_colors_and_persistence',
               'speaker_switch_error_and_inflight_attribution', 'search_copy_and_reading_size',
               'result_translation_fallback_and_copy',
               'translation_finishes_after_recording',
               'interruption_preserves_text',
               'route_leave_guard', 'server_finishing_and_last_sentence', 'live_route_parameter_guard',
               'refresh_and_direct_link', 'microphone_denial',
               'realtime_overview_pending_processing_and_completed', 'overview_contains_final_sentence',
               'overview_polling_preserves_unsaved_edits',
               'saving_corrections_restarts_overview_polling',
               'server_duration_limit_auto_navigation_and_overview',
               'realtime_overview_below_last_paragraph_desktop_and_mobile',
               'overview_hide_show_and_reload_preference', 'uploaded_overview_remains_above_transcript']}, indent=2), encoding='utf-8')
print('Browser realtime checks passed: recording, final sentence, mobile, translation, guards, and completed overview placement, polling, hide/show and upload compatibility.')
