from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'images'
FONT=ImageFont.truetype(r'C:\Windows\Fonts\msyh.ttc',22)

def crop(source,dest,box):
    im=Image.open(OUT/source);im.crop(box).save(OUT/dest)

crop('tingxu_home.png','tingxu_home_report.png',(110,125,1320,950))
crop('tingxu_upload.png','tingxu_upload_report.png',(140,360,1440,1190))
im=Image.open(OUT/'tingxu_login.png');crop('tingxu_login.png','tingxu_login_crop.png',((im.width-480)//2,270,(im.width+480)//2,800))
im=Image.open(OUT/'tingxu_register.png');crop('tingxu_register.png','tingxu_register_crop.png',((im.width-480)//2,270,(im.width+480)//2,800))
crop('tingxu_result_example.png','tingxu_bilingual_report.png',(445,1020,1310,1450))
crop('tingxu_result_demo.png','tingxu_result_top_report.png',(100,135,1340,930))
crop('tingxu_edit.png','tingxu_edit_report.png',(145,165,1300,310))
crop('tingxu_edit.png','tingxu_edit_body.png',(445,1000,1310,1450))
for state in ['home_zh','import','editor','history','export']:
    im=Image.open(OUT/f'otranscribe_{state}.png')
    if state=='home_zh':box=(200,35,1240,760)
    elif state=='import':box=(270,45,1210,575)
    elif state=='editor':box=(0,0,1440,450)
    elif state=='history':box=(250,60,1290,740)
    else:box=(250,60,1290,680)
    im.crop(box).save(OUT/f'otranscribe_{state}_report.png')

for stem,states,labels in [('competitor',['home','import','editor','history','export'],['C1 产品介绍','C2 音频导入','C3 听写编辑','C4 稿件历史','C5 导出稿件']),('tingxu',['home','realtime','upload','result','history'],['P1 工作台','P2 实时转写','P3 上传音频','P4 结果校对','P5 历史记录'])]:
    if not (OUT/f'wire_{stem}_home.png').exists():continue
    canvas=Image.new('RGB',(1360,1320),'#ffffff');d=ImageDraw.Draw(canvas)
    for i,(state,label) in enumerate(zip(states,labels)):
        x=20+(i%2)*680;y=20+(i//2)*430
        d.text((x,y),label,font=FONT,fill='#30343b')
        im=Image.open(OUT/f'wire_{stem}_{state}.png');im.thumbnail((640,360))
        canvas.paste(im,(x,y+40));d.rectangle((x,y+40,x+im.width,y+40+im.height),outline='#c0c4c9',width=2)
    canvas.save(OUT/f'wire_{stem}_storyboard.png')

canvas=Image.new('RGB',(1500,470),'white');d=ImageDraw.Draw(canvas)
font=ImageFont.truetype(r'C:\Windows\Fonts\msyh.ttc',21)
font2=ImageFont.truetype(r'C:\Windows\Fonts\msyh.ttc',18)
rows=[('oTranscribe：人工听写流程',['选择录音','播放与回退','人工逐字输入','手动时间标记','导出稿件']),('听序：自动转写与校对流程',['选择录音及设置','自动转写成文','章节定位与回听','校对并保存','导出及历史回访'])]
for r,(title,steps) in enumerate(rows):
    y=25+r*220;d.text((30,y),title,font=font,fill='#283c35')
    for i,step in enumerate(steps):
        x=30+i*292;box=(x,y+55,x+260,y+135)
        d.rounded_rectangle(box,radius=9,fill='#edf4ef' if r else '#f0f1f3',outline='#a9b9ae' if r else '#b7bdc5',width=2)
        d.text((x+18,y+80),step,font=font2,fill='#30343b')
        if i<4:d.line((x+266,y+95,x+286,y+95),fill='#707781',width=2);d.polygon([(x+286,y+95),(x+277,y+90),(x+277,y+100)],fill='#707781')
canvas.save(OUT/'core_flow.png')
print('Report image crops and flow figure prepared.')
