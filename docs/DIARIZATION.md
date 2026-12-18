# 上传音频自动识别发言人

“发言人数”的默认选项由“暂不体验”改为“自动识别”。无需指定人数，识别后每段显示“发言人 1、发言人 2…”标签，结果顶部显示识别到的人数。单人仍可选择，两人对话和多人讨论的手动指定选项暂时停用。

## 配置与请求

本机 `.env` 已加入 `ASR_DIARIZATION_MODEL=paraformer-v2`。服务器需要在自己的 `.env` 加入相同设置，并重启后端；发布包不包含本机配置或密钥。

```dotenv
ASR_BASE_URL=https://dashscope.aliyuncs.com/api/v1
ASR_PROTOCOL=dashscope_file
ASR_MODEL=qwen3-asr-flash-filetrans
ASR_DIARIZATION_MODEL=paraformer-v2
ASR_SUPPORTS_TIMESTAMPS=true
ASR_SUPPORTS_DIARIZATION=false
MAX_DURATION_MINUTES=20
```

自动模式使用 Paraformer 和同地域的现有 `ASR_API_KEY`，发送 `input.file_urls`、`channel_id:[0]`、`diarization_enabled:true`。不发送人数参考参数 `speaker_count`，由算法判断。单人使用主 `ASR_MODEL`，所有段落按用户声明标记为发言人 1。若主模型自身支持分离，也可留空独立模型设置并显式启用 `ASR_SUPPORTS_DIARIZATION`。

参数依据阿里云 [Paraformer 录音文件识别 RESTful API](https://help.aliyun.com/zh/model-studio/paraformer-recorded-speech-recognition-restful-api)。文档说明自动人数无需提供 `speaker_count`，分离适用于单声道；对多声道录音和重叠讲话，仍需在目标环境核验结果。

供应商返回的 `sentences[].speaker_id` 映射为按首次出现排序的显示标签，非连续 ID 不会导致“发言人 5”跳号。缺失、负值或无效 ID 保持无标签，不凭文字轮换发言人，也不推断身份或姓名。人数按已保存的非空标签统计；没有有效标签时显示“未能区分发言人”。标签可校对，TXT 和 SRT 导出继续保留标签与真实时间戳。

新任务接口的默认 `speakers` 为 `auto`；旧客户端的 `none` 仍兼容，旧记录不重新调用识别接口。自动服务未配置时，提交前提示选择单人，后端也拒绝创建自动识别任务，避免消耗上传。两人和多人手动参数目前返回 422。任务的供应商配置快照记录实际使用的模型，已有供应商任务 ID 可继续查询，重启不会自动再次提交。

## 2026-11-05 验证

- 后端 61 项测试通过，覆盖自动模式选择 Paraformer、不设置固定人数、单人继续选择 Qwen3、真实 ID 的稳定标签、缺失 ID、默认任务创建、段落与人数持久化、时间戳和导出、停用手动人数以及未配置自动服务时不消耗上传。
- 前端组件 7 项测试及 TypeScript / Vite 生产构建通过。
- 无界面 Chromium 使用本地 API 测试数据，验证默认选项、手动两人／多人禁用、上传请求提交 `auto`、结果中的两人标签和人数、刷新后的显示。长文本和播放器回归检查同时通过。
- 通过应用供应商适配器，用现有 233.93 秒录音执行一次真实 `paraformer-v2` 自动识别，返回 74 个带时间戳的段落、4 组说话人标签。测试结果保存于本机 `.test-data/auto-speakers-live-result.json`，未修改原有历史记录、未再次生成概要、未进入发布包。

最后一项说明服务能返回分离结果，并不证明真实人数恰好是 4 人。录音没有人工逐段标注，尚未进行人数准确率和分离质量验收；短语、杂音、相似声音及重叠讲话可能影响算法分组。ECS 部署和新上传到 OSS 的完整浏览器链路未在本次重新验收。
