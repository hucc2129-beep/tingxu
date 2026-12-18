from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
import io, wave, json, time, re

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'images'
results=[]
now=1794103200
texts=['我们希望把课堂与讨论录音整理得更轻松。先让系统自动生成文字，再按时间定位回听，核对关键术语和人名。',
       '界面应该把上传进度与转写状态分开，避免用户看到百分之百后误以为文字已经完成。出现失败时，需要告诉用户可以怎样继续。',
       '结果页保留原始文字，校对内容另行保存。导出前检查是否已经保存，并从历史记录中再次打开，确认记录能够继续使用。']
segments=[{'id':i+1,'position':i,'start_ms':i*40000,'end_ms':(i+1)*40000,'speaker':f'发言人 {i%2+1}','original':t,'edited':None,'language':'zh','translation_zh':None,'translation_en':None,'translation_status':'none','translation_error':None} for i,t in enumerate(texts)]
task={'id':'report-demo','title':'课程讨论 · 交互演示数据','kind':'file','status':'succeeded','language':'zh','display_mode':'original','speakers':'auto','speaker_count':2,'duration':120,'created_at':now,'finished_at':now+120,'error':None,'has_audio':True,'has_timestamps':True,'revision':0,'segments':segments,'insights':{'status':'succeeded','keywords':['录音整理','回听校对','状态反馈'],'summary':'讨论围绕课堂与小组录音的整理展开：通过自动转写降低逐字听写负担，利用章节和时间标记定位原音频；上传进度与识别状态需要分别反馈，校对后保存修改，再导出并从历史记录继续使用。','chapters':[{'segment_id':i+1,'position':i,'start_ms':i*40000,'title':t,'summary':s} for i,(t,s) in enumerate([('自动成文与回听','明确课堂记录的核心任务。'),('状态反馈与异常处理','区分上传完成和转写完成。'),('保存、导出与回访','保留原文，确保校对结果可继续使用。')])],'error':None}}
buffer=io.BytesIO()
with wave.open(buffer,'wb') as w:
    w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000);w.writeframes(b'\x00\x00'*8000*120)

def mock(route):
    path=urlsplit(route.request.url).path
    if path=='/api/auth/me':data={'id':'report-user','username':'原型演示'}
    elif path=='/api/capabilities':data={'upload':True,'realtime':True,'translation':False,'insights':True,'diarization':True,'timestamps':True,'max_file_mb':100,'max_duration_minutes':5,'realtime_max_minutes':30,'model_name':'Qwen3-ASR-Flash-Filetrans'}
    elif path=='/api/tasks':data={'items':[task,{**task,'id':'report-demo-2','title':'课堂复习 · 交互演示数据','status':'processing','duration':90}],'total':2,'stats':{'total':2,'seconds':210,'completed':1}}
    elif path=='/api/tasks/report-demo':data=task
    elif path.endswith('/audio-url'):data={'url':'/report-silence.wav','expires_in':3600}
    else:route.fulfill(status=404,json={'detail':'仅用于截图的示例接口'});return
    route.fulfill(json=data)

def audio_fixture(route):
    data=buffer.getvalue();headers={'Content-Type':'audio/wav','Accept-Ranges':'bytes'}
    requested=re.fullmatch(r'bytes=(\d+)-(\d*)',route.request.headers.get('range',''))
    if requested:
        start=int(requested[1]);end=min(int(requested[2]) if requested[2] else len(data)-1,len(data)-1)
        if start>end:route.fulfill(status=416,headers={**headers,'Content-Range':f'bytes */{len(data)}'});return
        route.fulfill(status=206,headers={**headers,'Content-Range':f'bytes {start}-{end}/{len(data)}'},body=data[start:end+1])
    else:route.fulfill(headers=headers,body=data)

with sync_playwright() as p:
    browser=p.chromium.launch(headless=True,executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    context=browser.new_context(viewport={'width':1440,'height':1000})
    page=context.new_page(); errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    page.route('**/api/**',mock)
    page.route('**/report-silence.wav',audio_fixture)
    for view in ['history','tasks/report-demo']:
        page.goto('http://127.0.0.1:5173/'+view,wait_until='networkidle')
        page.evaluate("""()=>{const b=document.createElement('div');b.textContent='课程交互演示 · 页面由实际项目渲染，文字、音频和任务为本地示例数据';b.style.cssText='background:#edf2ec;color:#50674e;text-align:center;padding:10px;font-size:14px;border-bottom:1px solid #dce5d8';document.querySelector('header').after(b)}""")
        key='history_demo' if view=='history' else 'result_demo'
        page.screenshot(path=str(OUT/f'tingxu_{key}.png'),full_page=True)
    page.locator('.insights-panel').screenshot(path=str(OUT/'tingxu_insights_crop.png'))
    page.locator('.transcript-panel').screenshot(path=str(OUT/'tingxu_transcript_crop.png'))
    page.locator('.export-card').screenshot(path=str(OUT/'tingxu_export_crop.png'))
    page.wait_for_function('document.querySelector("audio")?.readyState >= 1',timeout=10000)
    page.get_by_role('button',name='播放章节：状态反馈与异常处理',exact=True).click()
    page.wait_for_function('document.querySelector("audio")?.currentTime >= 40',timeout=10000)
    results.append({'check':'实际结果页章节定位（本地音频与数据）','passed':True})
    page.get_by_role('button',name='暂停',exact=True).click()
    page.get_by_role('button',name='隐藏速览',exact=True).click()
    page.get_by_role('button',name='显示速览',exact=True).click()
    results.append({'check':'实际页面速览显示与隐藏','passed':True})
    context.close()

    page=browser.new_page(viewport={'width':1440,'height':1000})
    for name,stem,states in [('oTranscribe_中保真原型.html','competitor',['home','import','editor','history','export']),('听序_中保真原型.html','tingxu',['home','realtime','upload','result','history'])]:
        base=(ROOT/'prototypes'/name).as_uri()
        for state in states:
            page.goto(base+'#'+state,wait_until='load')
            assert page.locator('#'+state).is_visible()
            page.screenshot(path=str(OUT/f'wire_{stem}_{state}.png'),full_page=True)
        results.append({'check':f'{name} 五个页面可访问','passed':True})
        if stem=='tingxu':
            page.goto(base+'#upload');page.locator('#uploadconsent').check()
            page.get_by_role('button',name='开始转写 →',exact=True).click()
            page.wait_for_url('**#result');page.locator('#text').fill('校对后的课堂讨论原型文字。')
            page.get_by_role('button',name='导出文件',exact=True).click()
            assert '请先保存' in page.locator('#notice').inner_text()
            page.locator('#save').click()
            with page.expect_download() as dl:page.get_by_role('button',name='导出文件',exact=True).click()
            dl.value.save_as(str(OUT/'prototype_export_demo.txt'))
            page.get_by_role('link',name='返回历史记录 →',exact=True).click()
            assert page.locator('#history').is_visible()
            results.append({'check':'听序原型：上传→结果→校对→保存→导出→历史','passed':True})
        else:
            page.goto(base+'#home');page.get_by_role('link',name='开始听写 →',exact=True).click();page.get_by_role('link',name='进入听写工作区 →',exact=True).click()
            page.locator('#text').fill('人工键入的访谈稿件。');page.get_by_role('link',name='稿件历史',exact=True).click();page.get_by_role('link',name='恢复到编辑区',exact=True).click();page.get_by_role('link',name='导出 →',exact=True).click()
            with page.expect_download() as dl:page.get_by_role('button',name='纯文本 TXT',exact=True).click()
            dl.value.save_as(str(OUT/'competitor_prototype_export_demo.txt'))
            results.append({'check':'竞品原型：介绍→导入→听写→备份恢复→导出','passed':True})
    page.set_viewport_size({'width':390,'height':844})
    page.goto((ROOT/'prototypes'/'听序_中保真原型.html').as_uri()+'#home')
    assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
    results.append({'check':'听序原型 390px 宽度无横向溢出','passed':True})
    browser.close()
results.append({'check':'本地演示页面运行时异常','passed':not errors,'errors':errors})
(ROOT/'交互检查记录.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(results,ensure_ascii=False,indent=2))
