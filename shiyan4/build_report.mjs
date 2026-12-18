import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(import.meta.url);
const runtime='C:/Users/Huchenchao/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules';
const {Document,Packer,Paragraph,TextRun,Table,TableRow,TableCell,ImageRun,Header,Footer,PageNumber,AlignmentType,HeadingLevel,WidthType,BorderStyle,ShadingType}=require(path.join(runtime,'docx'));
const ROOT=path.dirname(fileURLToPath(import.meta.url));
const pages=[];
const p=text=>({type:'p',text});
const h=text=>({type:'h',text});
const note=text=>({type:'note',text});
const fig=(file,caption,maxHeight=300)=>({type:'image',file,caption,maxHeight});
const table=(headers,rows,widths)=>({type:'table',headers,rows,widths});
const add=(title,items)=>pages.push({title,items});

add('集美大学《人机交互与设计心理学》课程实验报告',[
 {type:'cover'},
]);
add('一、总述',[
 h('1.1 项目定位与设计目标'),
 p('本组项目“听序 TINGXU”是一款面向课堂学习、访谈整理和小组讨论的语音转写网站，项目口号为“让声音成文，让表达有序”。用户既可以通过麦克风实时记录，也可以上传已有录音；转写完成后，在同一工作流程中查看分段文字、识别发言人、回听校对、保存修改并导出记录。'),
 p('本次实验围绕“把一段录音整理成可复用文字”展开。设计重点是减少逐字听写的负担，让任务状态清晰可见，并把查找、回听、校对和导出连接起来。自动生成的内容仍需人工核验，项目优势主要体现在操作流程和信息组织。'),
 h('1.2 竞品选择与报告范围'),
 p('选用 oTranscribe 作为间接竞品。它与听序都服务于录音文字整理，但其公开工作区主要采用“播放录音＋人工输入”的工作方式，功能边界较基础，适合作为人工听写流程的对照。该选择能够突出听序在自动成文、发言人整理和章节定位方面的便利，也便于借鉴竞品的键盘控制和简洁编辑区。'),
 p('本报告依次介绍竞品五个核心任务视图及真实界面、听序五个中保真页面及高保真界面、完整任务流程、异常反馈、AI 辅助设计与实验总结。另附两份离线可点击原型，分别支持竞品和听序的核心任务演示。'),
 h('1.3 小组分工'),
 table(['成员','主要任务','对应成果'],[
  ['姓名1：________\n学号1：________','竞品观察与原型重建；听序工作台、实时和上传页面梳理；Prompt整理。','竞品五视图原型；听序P1—P3；报告第1、2章。'],
  ['姓名2：________\n学号2：________','听序结果与历史页面梳理；校对导出流程；截图与交互检查。','听序P4—P5；结果、历史高保真说明；报告第3、4章。'],
 ],[1700,4750,3456]),
 note('姓名、学号按要求留空。分工及个人总结为可替换稿，提交前按组员实际承担的任务填写。'),
 h('1.4 原型与截图说明'),
 p('竞品截图来自 oTranscribe 官网实际交互；听序截图来自 http://127.0.0.1:5173/。带“交互演示数据”标识的结果和历史图由实际项目页面渲染，使用本地示例接口和静音音频展示布局，不计入用户历史，也未调用云端识别。中保真图则来自本次制作的离线 HTML 原型。'),
]);
add('二、竞品交互原型',[
 h('2.1 oTranscribe 的页面组织'),
 p('oTranscribe 以同一工作区中的状态切换组织任务。为便于原型设计，将产品介绍、音频导入、听写编辑、稿件历史和导出面板分别抽象为五个可导航页面；它们对应五种核心任务视图，并非官网五个独立网址。'),
 fig('wire_competitor_storyboard.png','图2-1 竞品五个中保真页面总览（本次依据真实界面重建）',380),
 table(['编号','页面目标','主要操作与反馈'],[
  ['C1 产品介绍','理解产品用途','点击“开始听写”，进入音频导入。'],
  ['C2 音频导入','指定本地音视频','选择文件、查看文件名，再进入编辑区。'],
  ['C3 听写编辑','边听边输入稿件','播放/回退、倍速、人工输入和插入时间标记。'],
  ['C4 稿件历史','恢复稿件备份','保存或恢复当前稿件的本地版本。'],
  ['C5 导出稿件','输出已整理文字','选择文本格式，下载后可返回编辑区。'],
 ],[1250,2400,6256]),
 p('完整核心流程为：进入产品 → 选择录音 → 播放并人工听写 → 插入时间标记 → 导出稿件。原型另保留历史恢复路径，让用户在输出前找回已保存的稿件内容。'),
]);
add('2.2 竞品真实界面：介绍与导入',[
 fig('otranscribe_home_zh_report.png','图2-2 oTranscribe 官网介绍界面（真实截图，简体中文）',245),
 p('介绍页突出免费、键盘播放控制、交互式时间标记、浏览器保存与文本导出。“开始转录”把用户引向主要任务，学习成本较低。其功能介绍以文字列表为主，缺少可直接理解的完整结果示例。'),
 fig('otranscribe_import_report.png','图2-3 oTranscribe 的音频导入视图（真实截图）',245),
 p('导入视图集中提供本地音视频选择和 YouTube 入口，并说明浏览器支持的格式。它不要求用户选择识别模型、发言人数或显示模式，设置简单；但后续文本由用户人工输入，导入录音并不等于得到转写结果。'),
 note('本次比较聚焦本地录音任务。未使用 YouTube 或 Google Drive 授权，不评价这些外部服务的可用性。'),
]);
add('2.3 竞品真实界面：听写与历史恢复',[
 fig('otranscribe_editor_report.png','图2-4 oTranscribe 听写编辑区（真实界面，文字由人工键入）',225),
 p('上方工具条提供播放、前后跳转、倍速、时长和文件名；中间是稿件编辑区，右侧放置加粗、斜体、时间标记、历史和导出入口。播放控制与输入放在同一页，减少播放器与文档之间的切换，值得听序借鉴。'),
 p('在本次观察到的工作区中，没有自动语音识别或发言人自动整理入口。用户需要反复播放、理解并输入文字，还需要主动插入时间标记；键盘熟练程度和人工听写能力会影响任务负担。右侧辅助工具颜色较浅，也可能影响首次发现。'),
 fig('otranscribe_history_report.png','图2-5 oTranscribe 稿件历史面板（真实截图）',225),
 p('历史面板说明每五分钟自动备份、最多保留一百份，并允许 Ctrl+S 手动保存。本次通过手动保存看到了“恢复”入口。这是当前稿件的本地版本备份；听序的历史页则组织多份转写任务，并显示名称、时间与状态，两者用途不同。'),
]);
add('2.4 导出界面与竞品对比结论',[
 fig('otranscribe_export_report.png','图2-6 oTranscribe 导出面板（真实截图）',240),
 p('竞品的导出面板提供 Markdown、纯文本、oTranscribe 格式及 Google Drive 入口，输出动作清晰。它解决“把人工整理好的稿件带走”的问题，但听写和结构整理仍由用户承担。'),
 table(['比较维度','oTranscribe','听序'],[
  ['录音转为文字','导入后人工听写输入。','提供上传识别与实时识别入口。'],
  ['定位与回听','手动插入时间标记，配合播放快捷键。','按转写段落或章节时间定位。'],
  ['发言人整理','在文本中人工标注。','自动区分结果可显示，标签可校对。'],
  ['内容浏览','以稿件正文为中心。','关键词、概要、章节与正文结合。'],
  ['历史管理','当前稿件的浏览器备份。','按名称、时间、任务状态管理记录。'],
  ['导出','TXT、Markdown、.otr 等入口。','TXT；具有有效时间戳时可用 SRT。'],
  ['使用条件','本地处理、无需识别调用；官方说明免费。','依赖网络与云服务，有时长及调用限制。'],
 ],[1950,3950,4006]),
 p('因此，听序适合需要快速获得结构化初稿的课堂和讨论任务；oTranscribe 仍适合愿意人工听写、重视本地处理和键盘操作的用户。本实验不据此声称听序的识别准确率、处理速度或隐私条件全面优于竞品。'),
]);
add('三、系统高保真原型设计',[
 h('3.1 信息架构与五个中保真页面'),
 p('听序采用“工作台—结果—历史”的主导航结构。中保真原型将工作台拆分为首页、实时转写、上传音频三个任务页面，再加入结果校对和历史记录，共五个可导航页面；登录作为辅助弹窗。高保真网站中，实时与上传共享首页标签页，保持任务切换的一致性。'),
 fig('wire_tingxu_storyboard.png','图3-1 听序五个中保真页面总览（可点击原型另附）',380),
 table(['编号','核心页面','与高保真网站的对应'],[
  ['P1','工作台首页','首页品牌、功能说明与两条任务入口。'],
  ['P2','实时转写','首页“实时转写”标签及录音反馈区。'],
  ['P3','上传音频','首页“上传音频”标签与上传设置。'],
  ['P4','结果校对','/tasks/{id}，承载内容速览、回听、校对及导出。'],
  ['P5','历史记录','/history，承载多任务查看、搜索与状态筛选。'],
 ],[1000,2400,6506]),
 p('中保真阶段先确认组件顺序与页面跳转，用灰阶区分主要动作和辅助信息；高保真阶段沿用项目的绿色主色、留白和文字层级，将录音与文字的对应关系作为界面中心。'),
]);
add('3.2 工作台与实时转写',[
 fig('tingxu_home_report.png','图3-2 听序工作台与实时转写设置（本地网站真实截图）',420),
 p('首页先用标题解释产品用途，再给出“实时转写”和“上传音频”两个主入口。左侧设置区负责操作，右侧示例负责展示输出形态，用户不必开始录音就能理解分段、发言人及双语呈现方式。示例区有明确标记。'),
 p('实时设置按“源语言—显示方式—音频授权—开始转写”排列。授权未勾选时按钮不可用；录音过程中按钮变为“结束转写”，显示时长和文字更新；结束时以“正在保存最后一句”说明仍需等待，避免用户提前关闭页面。'),
 p('实时确认文字与尚未确认的文字需要区别呈现。遇到断线或权限失败，应保留已确认文字，并告诉用户如何处理。实时功能默认只保存文字，授权提示旁明确说明不保存录音。'),
 note('当前能力接口显示实时转写已配置；本次报告制作未启动真实麦克风或调用云端识别。站内既有验证记录可作为协议接通依据，不能替代实体麦克风验收。'),
]);
add('3.3 上传音频与设置反馈',[
 fig('tingxu_upload_report.png','图3-3 听序上传音频表单（本地网站真实截图）',390),
 p('上传页面按“选择音频—音频语言—发言人模式—显示方式—授权—开始转写”组织设置。拖拽区域和文件选择入口同时可见，选择后显示文件信息，让用户在提交前确认正在处理哪一段录音。'),
 p('当前应用显示上限为 100 MB、5 分钟。发言人模式默认自动识别，单人作为另一可用选项；两人、多人的手动选项尚未开放，不把它们描述为已支持的能力。自动识别结果允许人工改名，人数和身份仍需用户核对。'),
 p('上传进度表示文件传输，转写状态表示识别处理。文件上传到百分之百后仍可能处于排队或转写中，界面需要继续给出状态信息；失败提示应指出格式、限制、网络等具体原因，并提供重选文件或重试的下一步。'),
 p('与竞品的“选择文件后开始人工听写”相比，该页面增加必要设置，但把后续逐字输入转变为对自动生成初稿的校对。默认值和不可用选项解释用于控制额外设置带来的负担。'),
]);
add('3.4 登录、注册与历史记录',[
 fig('tingxu_login_crop.png','图3-4 登录弹窗局部（真实截图，账号信息未填写）',190),
 p('登录以弹窗呈现，保留工作台背景；用户名和密码都有可见标签、长度提示，且提供切换注册及关闭入口。提交中的按钮需要说明正在处理，验证失败时错误信息留在表单中，减少用户记忆负担。'),
 fig('tingxu_history_demo.png','图3-5 历史记录页面（实际项目渲染，本地示例任务）',285),
 p('历史页提供记录总数、累计时长、已完成数量，列表显示名称、任务类型、语言、创建时间和文字状态。搜索与“全部/进行中/已完成/未完成”筛选共同支持回访，点击记录继续校对，点击“新建转写”返回工作台。'),
 p('未登录时展示登录入口；没有记录时引导首次转写；没有搜索结果时建议换关键词。删除前说明文字和音频会一并删除并要求确认，处理中任务不开放删除操作，降低误操作成本。'),
]);
add('3.5 结果页与内容速览',[
 fig('tingxu_result_top_report.png','图3-6 结果页标题、任务状态及内容速览（实际项目渲染，示例数据）',355),
 p('结果页顶部集中放置记录名称、任务状态、任务类型、语言和发言人数，使用户先确认当前记录。内容速览依次展示关键词、概要和章节时间线，从整体概括逐步过渡到可操作的定位入口。'),
 p('关键词帮助用户确认主题，概要支持展开全文，章节卡片与时间均可点击定位音频。速览可以整体显示或隐藏，让需要逐段校对的用户减少信息干扰；章节跳转依赖真实有效的段落时间，不估算不存在的音频位置。'),
 p('内容不足时，关键词、概要和章节保持空状态并说明原因。短示例页面实际显示“对话较短，暂无速览内容”，这比强行生成看似完整的概要更便于用户判断结果的可靠程度。概要服务失败不阻断转写正文。'),
 p('本图使用本地示例段落展示较长录音的界面。截图中明确标注演示来源；本次检查以静音音频验证章节定位反馈，不据此评价摘要质量或真实识别性能。'),
]);
add('3.6 回听、校对、保存与导出',[
 fig('tingxu_transcript_crop.png','图3-7 分段正文、发言人和时间标记（实际组件，示例数据）',295),
 p('正文按段落组织，段落前显示时间标记和可校对的发言人名称；播放时突出当前段落。搜索先缩小需要核对的内容，再点击时间回听，可减少在整段录音中反复拖动的负担。原始识别文字另行保留，校对不会覆盖原始结果。'),
 fig('tingxu_edit_report.png','图3-8 修改后的“有未保存的修改”状态与保存入口（真实示例页操作）',85),
 p('修改记录名称、发言人或正文后，页面提示未保存；离开时提醒，导出前要求先保存。原文被修改后，已有译文可能失效，需要标记待更新，防止导出旧译文。'),
 table(['操作','设计反馈','作用'],[
  ['保存修改','保存中、成功提示及修改状态更新。','确认校对结果已保留。'],
  ['导出内容','选择原文、译文或双语。','让输出与阅读目的对应。'],
  ['导出格式','TXT；缺少时间戳时禁用 SRT。','不把普通文字伪装成可靠字幕。'],
  ['导出失败','显示原因并允许修正后重试。','保留当前文本，避免重复劳动。'],
 ],[1650,4200,4056]),
]);
add('3.7 双语示例、移动端与能力边界',[
 fig('tingxu_bilingual_report.png','图3-9 交互示例页的中英双语局部（预置演示文字）',230),
 p('双语展示把中文和英文按同一段落配对，并提供原文、译文和双语切换。用户可按任务选择阅读方式；导出内容同样沿用这三个名称，减少理解不同术语的负担。'),
 table(['项目','当前观察或限制'],[
  ['上传、实时、速览、发言人区分','本次读取本地能力接口，均显示已启用。'],
  ['翻译','能力接口显示未配置；首页翻译选项不可用。'],
  ['双语图','/tasks/example 的预置交互示例，不证明真实翻译已接通。'],
  ['时间戳与音频','没有音频时不开放回听；缺少时间戳时不生成可跳转位置。'],
  ['服务依赖','云端识别需要网络和相应配置；应用限制与实际效果需继续验收。'],
 ],[2550,7356]),
 h('移动端适配'),
 p('在 390 px 宽度的首页截图中，桌面双栏改为纵向布局，操作区先于示例区，导航与按钮保留可见标签。本次检查确认该首页未横向溢出。完整长图附在 images/tingxu_mobile.png；其他页面和实体设备仍需逐页检查。'),
 p('下一轮优化应关注上传页的窄窗口布局、长文字的阅读密度和浅色辅助文本的辨认程度，并在真实课堂噪声下检查麦克风权限、尾句保存及断线反馈。'),
]);
add('3.8 完整核心任务流程与异常处理',[
 fig('core_flow.png','图3-10 同一录音整理任务的操作流程对比',225),
 p('听序的核心流程从用户选择任务开始：进入上传页面，选择录音并确认设置，勾选音频授权后开始转写；系统显示传输及识别状态，成功后进入结果；用户阅读速览、定位回听并校对，保存后导出，最后从历史记录再次打开。'),
 p('五页面原型以示例进度完成上传到结果的跳转，并保留未保存提醒、保存成功、文件下载和历史回访。高保真站点也可以直接通过“查看示例”体验校对与导出。原型的进度与文字仅用于验证流程，不执行真实识别。'),
 table(['异常或分支','用户需要看到的反馈','可继续的操作'],[
  ['未授权或未登录','说明缺少音频授权，或打开登录弹窗。','授权后继续；登录后返回当前任务。'],
  ['文件超限或格式错误','指出不符合哪项限制。','重选或处理符合限制的录音。'],
  ['上传完成、识别尚未完成','继续显示排队/转写中状态。','等待或去历史页查看。'],
  ['麦克风拒绝或断线','提示权限/连接原因，保留已确认文字。','调整权限或创建新会话。'],
  ['译文或概要失败','说明原文仍可使用。','单独重试，或先导出原文。'],
  ['有未保存修改','提醒先保存再导出或离开。','保存当前修改。'],
  ['回听失败','播放器给出刷新地址或重试入口。','重试回听，正文仍可查看。'],
 ],[2700,4100,3106]),
]);
add('3.9 AI 辅助设计与 Prompt 筛选',[
 p('本次使用 Codex 辅助分析实验要求、整理真实页面状态、生成两份中保真 HTML 原型、组织报告图文并执行浏览器交互检查。高保真图来自已有听序项目；本报告不把既有网站界面归因于本次调用，也不声称使用过未实际使用的 Stitch、Figma 等工具。'),
 h('初始 Prompt：从任务而非装饰出发'),
 note('“为课堂、访谈和小组讨论录音整理设计听序的中保真可点击原型。包含工作台、实时转写、上传音频、结果校对和历史记录五个页面。用户先选任务，再确认语言及发言人设置，转写后查看内容速览、回听、校对、保存、导出。用灰阶强调信息层级，所有主要按钮有可见标签，保留真实项目的命名和能力限制。”'),
 p('该 Prompt 同时约束对象、使用场景、页面目标、组件布局、导航和完成条件，避免只要求“做一个漂亮页面”而遗漏任务状态。竞品 Prompt 则约束为依据官网复现人工听写工作区，不额外添加自动识别、自动摘要或任务云同步。'),
 h('修订 Prompt：把易遗漏的状态补入'),
 note('“补充未勾选授权的阻止反馈、上传与识别状态区别、结果页未保存提醒，以及先保存再导出。翻译未配置时不可用；无有效时间戳时禁用字幕。结果与历史使用明确标注的示例数据。原型应能从上传进入结果，编辑并保存，下载文件，再从历史重新打开。”'),
 table(['筛选或修订点','采用的处理','得到的效果'],[
  ['竞品与项目边界容易混淆','将竞品定义为人工听写对照。','对比围绕同一用户任务，有明确边界。'],
  ['只画页面，缺少结束条件','加入保存、下载和历史回访。','任务可走到完成状态。'],
  ['所有功能被默认视为已接通','读取本地能力接口，并标记双语示例。','说明与当前可用状态一致。'],
  ['输入修改后直接输出','增加未保存检查及反馈。','降低遗漏校对结果的风险。'],
  ['图文难以区分来源','区分真实界面、中保真图和示例数据。','读者能判断各图证明什么。'],
 ],[3100,3400,3406]),
 p('最终保留能说明任务结构和反馈的布局，删除不支持核心任务的装饰性元素。使用浏览器检查跳转和下载，而不是仅凭截图判断原型已完成。'),
]);
add('3.10 交互检查与设计评价',[
 h('本次检查结果'),
 p('检查以自动化浏览器操作完成，未招募真实用户，未统计完成时间或识别准确率。相关记录见“交互检查记录.json”；示例操作不会写入用户原有记录或触发真实转写调用。'),
 table(['检查对象','执行内容','结果与范围'],[
  ['竞品真实页面','介绍、导入、人工键入、时间标记、备份、导出面板。','五个关键界面截图完成。'],
  ['听序真实示例页','原文编辑、保存修改、TXT 下载。','示例文件已下载；不含真实音频。'],
  ['两份中保真原型','分别访问全部五页面并完成核心跳转。','五页面与核心流程均检查。'],
  ['听序原型保护反馈','未保存时尝试导出，再保存、下载及历史回访。','未保存提醒与后续流程检查。'],
  ['结果页实际组件','使用本地段落和静音音频验证章节定位、速览切换。','验证界面行为；不评价云端质量。'],
  ['窄屏布局','390 px 首页与听序中保真首页。','检查横向溢出；完整长图附后。'],
 ],[2400,4100,3406]),
 h('人机交互原则的应用'),
 p('状态可见性：把录音中、保存中、排队和完成等状态写成文字，不只改变颜色。符合用户语言：统一使用“转写”“保存修改”“导出文件”和“历史记录”。错误预防：授权确认、删除确认、未保存提示和不可用选项说明。识别优于回忆：用文件名、任务类型、发言人和时间标记帮助用户判断上下文。'),
 h('仍需完成的真实用户验证'),
 p('后续邀请同学完成“上传录音—找到指定一句—校正术语—导出并回访”四项任务，记录是否完成、具体错误、困惑点和操作时间；分别观察首次使用者与熟练用户。当前没有此类实测数据，不把原型检查结果写成“用户满意度提高”或具体效率百分比。'),
]);
add('四、实验总结',[
 h('4.1 姓名1：________ 实验总结'),
 p('在竞品观察与前端任务页面的梳理中，我认识到交互原型需要表达“用户如何完成任务”，不能只展示静态界面。oTranscribe 把播放器和文字编辑放在同一处，说明基础功能也可以通过操作整合改善体验；听序则在自动生成初稿的基础上，继续组织回听、校对与输出。'),
 p('使用 AI 时，我先明确课堂与访谈场景、五个核心页面、组件顺序以及可用功能，再要求输出原型。对生成内容的筛选重点是入口是否清楚、任务是否有结束条件、按钮命名是否一致。增加授权反馈和上传状态说明后，原型更接近真实任务，而不仅是一组可以跳转的页面。'),
 p('遇到的主要问题是页面状态与独立网址不完全对应，容易把同一工作区的弹窗误写成多个官网页面。我通过任务视图进行抽象，并在报告中解释原型与真实网站的映射。此外，竞品优势和局限需要同时保留，不能为了突出项目而增加未经观察的缺点。下一步应更系统地检查窄屏布局和辅助文字的可读性。'),
 h('4.2 姓名2：________ 实验总结'),
 p('在结果、历史与导出流程的整理中，我体会到信息结构直接影响校对体验。概要和关键词帮助用户理解整体，时间标记和章节让用户进入具体片段，而保存与导出反馈决定用户能否确认任务已完成。结果页应既方便修改，也让用户始终知道原始文字仍被保留。'),
 p('AI 可以快速组织段落、绘制流程和补充异常分支，但不能替代对程序当前能力的核验。我根据实际能力接口将真实翻译与预置双语示例区分开，并为截图中的示例任务加上明确说明。检查时加入“修改后直接导出”的分支，再要求先保存，避免演示只覆盖顺利操作。'),
 p('截图过程中，需要展示已有页面而不影响真实用户数据。我使用实际前端配合本地示例接口展示长录音布局，并以静音音频验证章节定位；这些检查只能证明界面行为，不能证明识别或概要质量。下一步应使用获得授权的真实录音和同学的任务观察验证回听效率、错误提示与实体麦克风体验。'),
 h('4.3 小组收获与后续方向'),
 p('本实验完成了从用户任务、Prompt、五页面原型到高保真说明和交互检查的闭环。听序的差异主要在自动成文与后续整理的连贯性。后续应优先补充真实使用观察、逐页窄屏检查、翻译服务验证与异常场景验收，再依据证据优化界面。'),
 note('以上个人总结按两人分工编写，姓名留空；组员可按实际工作补充或调整。'),
]);
add('附录：交付文件、演示路线与资料来源',[
 h('A. 原型文件与使用方式'),
 table(['文件','用途'],[
  ['实验四报告_听序.docx','可编辑的正式报告，保留模板的封面字段与四章结构。'],
  ['实验四报告_听序.pdf','同内容排版预览，便于检查图文和展示。'],
  ['prototypes/听序_中保真原型.html','双击即可打开，五页面导航及完整任务演示。'],
  ['prototypes/oTranscribe_中保真原型.html','竞品五任务视图重建，人工听写和导出流程。'],
  ['images/','真实截图、示例界面、中保真总览及流程图原图。'],
  ['交互检查记录.json','自动化检查范围和结果。'],
 ],[4650,5256]),
 h('B. 建议的 5—8 分钟演示路线'),
 p('约1分钟介绍组员、分工、听序定位及竞品选择；约1.5分钟演示竞品的导入、人工听写和导出，说明操作负担；约3分钟演示听序原型的上传、结果、校对、保存、导出和历史回访，并打开真实网站展示高保真页面；约1分钟说明 Prompt 修订、异常反馈和当前限制。'),
 p('课程要求另包括汇报视频和成员介绍。本次交付为报告、原型及截图，可直接使用可点击原型演示；录制视频需由组员按实际分工完成。'),
 h('C. 资料与证据来源'),
 p('［1］实验说明：“实验四交互原型设计.docx”；报告结构依据“实验四报告模板.docx”。模板封面学期和实验日期保留为第1学期、2026.10.26；本次观察与报告整理日期为2026.11.08。'),
 p('［2］oTranscribe 官网：https://otranscribe.com/。本次切换简体中文并实际操作导入、编辑、备份和导出面板；界面截图见图2-2至图2-6。'),
 p('［3］听序本地网站：http://127.0.0.1:5173/；交互示例：http://127.0.0.1:5173/tasks/example；当前能力接口：/api/capabilities。'),
 p('［4］项目既有资料：README.md、docs/REALTIME_VERIFICATION.md、docs/DIARIZATION.md、docs/INSIGHTS.md。已有验证结果仅在其明确范围内引用。'),
 note('本报告中竞品及项目所需截图均已取得，无需另补竞品图片。封面的姓名、学号和成绩栏保持空白。'),
]);

fs.writeFileSync(path.join(ROOT,'报告内容.json'),JSON.stringify(pages,null,2));
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const COVER=`<div class="cover"><div class="course">2026—2027 学年 · 第1学期</div><h1>交互原型设计</h1><div class="brand">听序 <span>TINGXU</span></div><p class="slogan">让声音成文，让表达有序。</p><dl><dt>指导老师</dt><dd>杨宝容</dd><dt>实验日期</dt><dd>2026.10.26</dd><dt>学号1</dt><dd>______________________</dd><dt>姓名1</dt><dd>______________________</dd><dt>成绩</dt><dd>______________________</dd><dt>学号2</dt><dd>______________________</dd><dt>姓名2</dt><dd>______________________</dd><dt>成绩</dt><dd>______________________</dd></dl><p class="small">竞品：oTranscribe　｜　项目：听序语音转写网站</p></div>`;
const htmlItem=item=>{
 if(item.type==='cover')return COVER;
 if(item.type==='p')return `<p>${esc(item.text)}</p>`;
 if(item.type==='h')return `<h3>${esc(item.text)}</h3>`;
 if(item.type==='note')return `<div class="note">${esc(item.text)}</div>`;
 if(item.type==='image')return `<figure><img src="images/${esc(item.file)}" style="max-height:${item.maxHeight}px"><figcaption>${esc(item.caption)}</figcaption></figure>`;
 if(item.type==='table')return `<table><thead><tr>${item.headers.map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead><tbody>${item.rows.map(row=>`<tr>${row.map(x=>`<td>${esc(x).replaceAll('\n','<br>')}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
};
const HTML=`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>实验四报告 · 听序</title><style>
@page{size:A4;margin:0}*{box-sizing:border-box}body{margin:0;background:#e8ece9;font-family:"Microsoft YaHei","SimSun",sans-serif;color:#25342d;font-size:13px;line-height:1.65}.paper{background:white;width:210mm;height:297mm;margin:18px auto;padding:17mm 17mm 18mm;position:relative;overflow:hidden}.running{font-size:10px;letter-spacing:.3px;color:#78857d;border-bottom:1px solid #dce5df;padding-bottom:6px;margin-bottom:14px}h2{font-size:21px;line-height:1.4;margin:0 0 15px;color:#253c32;font-weight:700}h3{font-size:15px;margin:16px 0 7px;color:#355b48}p{margin:7px 0 11px;text-align:justify}table{border-collapse:collapse;width:100%;font-size:11.3px;line-height:1.55;margin:12px 0;table-layout:fixed}th,td{border:1px solid #cfd9d2;padding:7px 8px;vertical-align:top;overflow-wrap:anywhere}th{background:#edf3ef;text-align:left;font-weight:600}figure{margin:10px 0 12px;text-align:center}figure img{width:auto;max-width:100%;object-fit:contain;display:block;margin:auto}figcaption{font-size:10px;color:#758279;margin-top:6px;line-height:1.5}.note{background:#f1f5f2;border-left:3px solid #a7beae;padding:10px 12px;font-size:11.5px;line-height:1.7;margin:11px 0}.page-number{position:absolute;bottom:10mm;left:17mm;right:17mm;display:flex;justify-content:space-between;border-top:1px solid #e0e7e2;padding-top:6px;font-size:10px;color:#758279}.cover{text-align:center;padding-top:27px}.cover .course{font-size:15px;color:#718074;letter-spacing:2px}.cover h1{font-size:34px;font-weight:700;margin:35px 0 22px}.brand{font-size:44px;letter-spacing:7px;color:#317a66;font-weight:650}.brand span{font-size:16px;letter-spacing:4px}.slogan{text-align:center;font-size:16px;color:#65766a}.cover dl{display:grid;grid-template-columns:100px 250px;gap:16px 12px;margin:50px auto 35px;width:370px;text-align:left;font-size:14px}.cover dt{font-weight:600}.cover dd{margin:0}.small{text-align:center;color:#78857d;font-size:12px}.paper.cover-page h2{text-align:center;font-size:17px}.paper.cover-page .running{visibility:hidden}@media print{body{background:white}.paper{margin:0;break-after:page}.paper:last-child{break-after:auto}}
</style>${pages.map((page,i)=>`<section class="paper ${i===0?'cover-page':''}"><div class="running">集美大学《人机交互与设计心理学》 · 实验四 · 听序</div><div class="page-content"><h2>${esc(page.title)}</h2>${page.items.map(htmlItem).join('')}</div><div class="page-number"><span>交互原型设计 · 2026.11.08 整理</span><span>${i+1} / ${pages.length}</span></div></section>`).join('')}</html>`;
fs.writeFileSync(path.join(ROOT,'实验四报告_预览.html'),HTML);

function textRuns(text,opts={}){return String(text).split('\n').flatMap((line,i)=>[...(i?[new TextRun({break:1})]:[]),new TextRun({text:line,...opts})]);}
function para(text,opts={}){return new Paragraph({children:textRuns(text),spacing:{after:120,line:315},...opts});}
function imageDims(file,maxHeight){const b=fs.readFileSync(file);const w=b.readUInt32BE(16),hh=b.readUInt32BE(20);const factor=Math.min(635/w,maxHeight/hh);return{width:Math.round(w*factor),height:Math.round(hh*factor)};}
function wordTable(item){const widths=item.widths??item.headers.map(()=>Math.floor(9906/item.headers.length));widths[widths.length-1]=9906-widths.slice(0,-1).reduce((a,b)=>a+b,0);const border={style:BorderStyle.SINGLE,size:4,color:'CDD8D0'};return new Table({width:{size:9906,type:WidthType.DXA},columnWidths:widths,rows:[item.headers,...item.rows].map((row,i)=>new TableRow({cantSplit:true,tableHeader:i===0,children:row.map((value,j)=>new TableCell({width:{size:widths[j],type:WidthType.DXA},borders:{top:border,bottom:border,left:border,right:border},shading:{fill:i===0?'EDF3EF':'FFFFFF',type:ShadingType.CLEAR},margins:{top:70,bottom:70,left:90,right:90},children:[new Paragraph({children:textRuns(value,{size:19,bold:i===0}),spacing:{after:0,line:260}})]}))}))});}
const children=[];
for(const [index,page] of pages.entries()){
 children.push(new Paragraph({text:page.title,heading:HeadingLevel.HEADING_1,pageBreakBefore:index>0,alignment:index===0?AlignmentType.CENTER:AlignmentType.LEFT,spacing:{before:0,after:200}}));
 for(const item of page.items){
  if(item.type==='p')children.push(para(item.text));
  if(item.type==='h')children.push(new Paragraph({text:item.text,heading:HeadingLevel.HEADING_2,spacing:{before:170,after:100}}));
  if(item.type==='note')children.push(new Paragraph({children:textRuns(item.text,{size:20,color:'5B6F61'}),spacing:{before:100,after:130,line:280},shading:{fill:'F1F5F2',type:ShadingType.CLEAR},indent:{left:100,right:100}}));
  if(item.type==='table'){children.push(wordTable(item));children.push(new Paragraph({spacing:{after:70},children:[]}));}
  if(item.type==='image'){
   const file=path.join(ROOT,'images',item.file);if(!fs.existsSync(file))throw new Error('Missing image '+file);
   children.push(new Paragraph({alignment:AlignmentType.CENTER,spacing:{before:50,after:40},children:[new ImageRun({type:'png',data:fs.readFileSync(file),transformation:imageDims(file,item.maxHeight),altText:{title:item.caption,description:item.caption,name:item.file}})]}));
   children.push(new Paragraph({alignment:AlignmentType.CENTER,children:[new TextRun({text:item.caption,size:18,color:'78847C'})],spacing:{after:120,line:240}}));
  }
  if(item.type==='cover'){
   children.push(para('学年：2026—2027学年　　学期：第1学期',{alignment:AlignmentType.CENTER,spacing:{before:380,after:320}}));
   children.push(new Paragraph({alignment:AlignmentType.CENTER,children:[new TextRun({text:'实验名称：交互原型设计',size:38,bold:true})],spacing:{before:100,after:330}}));
   children.push(new Paragraph({alignment:AlignmentType.CENTER,children:[new TextRun({text:'听序 TINGXU',size:54,bold:true,color:'317A66'})],spacing:{after:200}}));
   children.push(para('让声音成文，让表达有序。',{alignment:AlignmentType.CENTER,spacing:{after:350}}));
   children.push(para('指导老师：杨宝容',{alignment:AlignmentType.CENTER}));
   children.push(para('实验日期：2026.10.26',{alignment:AlignmentType.CENTER,spacing:{after:330}}));
   for(const label of ['学号1','姓名1','成绩','学号2','姓名2','成绩'])children.push(para(`${label}：____________________________`,{alignment:AlignmentType.CENTER,spacing:{after:210}}));
   children.push(para('竞品：oTranscribe　｜　项目：听序语音转写网站',{alignment:AlignmentType.CENTER,spacing:{before:200,after:100}}));
  }
 }
}
const doc=new Document({creator:'听序项目组',title:'实验四报告：听序交互原型设计',description:'oTranscribe竞品对比、五页面中保真原型及听序高保真设计',styles:{default:{document:{run:{font:{ascii:'Arial',hAnsi:'Arial',eastAsia:'宋体'},size:22},paragraph:{spacing:{line:315,after:120}}}},paragraphStyles:[{id:'Heading1',name:'Heading 1',basedOn:'Normal',next:'Normal',quickFormat:true,run:{font:{ascii:'Arial',hAnsi:'Arial',eastAsia:'黑体'},size:32,bold:true,color:'253C32'},paragraph:{outlineLevel:0,keepNext:true}},{id:'Heading2',name:'Heading 2',basedOn:'Normal',next:'Normal',quickFormat:true,run:{font:{ascii:'Arial',hAnsi:'Arial',eastAsia:'黑体'},size:26,bold:true,color:'355B48'},paragraph:{outlineLevel:1,keepNext:true}}]},sections:[{properties:{page:{size:{width:11906,height:16838},margin:{top:1000,bottom:1000,left:1000,right:1000,header:480,footer:480}}},headers:{default:new Header({children:[new Paragraph({children:[new TextRun({text:'集美大学《人机交互与设计心理学》 · 实验四 · 听序',size:17,color:'78857D'})],border:{bottom:{style:BorderStyle.SINGLE,size:4,color:'DCE5DF',space:4}},spacing:{after:60}})]})},footers:{default:new Footer({children:[new Paragraph({alignment:AlignmentType.CENTER,children:[new TextRun({text:'交互原型设计　｜　第 ',size:17,color:'78857D'}),new TextRun({children:[PageNumber.CURRENT],size:17}),new TextRun({text:' 页',size:17,color:'78857D'})]})]})},children}]});
await fs.promises.writeFile(path.join(ROOT,'实验四报告_听序.docx'),await Packer.toBuffer(doc));
console.log(`Generated DOCX and HTML: ${pages.length} planned pages; ${pages.reduce((s,p)=>s+p.items.filter(x=>x.type==='image').length,0)} figures.`);
