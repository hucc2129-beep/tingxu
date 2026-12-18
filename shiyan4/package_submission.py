from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parent
files=[ROOT/'实验四报告_听序.docx',ROOT/'实验四报告_听序.pdf',ROOT/'提交说明.md',ROOT/'交互检查记录.json',ROOT/'排版检查.json']
files+=list((ROOT/'prototypes').glob('*.html'))
files+=[p for p in (ROOT/'images').glob('*.png') if not p.name.startswith('report_page_')]
with zipfile.ZipFile(ROOT/'实验四提交材料_听序.zip','w',zipfile.ZIP_DEFLATED) as z:
    for file in files:z.write(file,file.relative_to(ROOT))
print(f'Packaged {len(files)} files into submission ZIP.')
