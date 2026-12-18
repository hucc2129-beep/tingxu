# 实时自动区分发言人

自动模式使用实际 16 kHz 单声道 PCM 声音，先由 3D-Speaker CAMPPlus 模型生成声纹向量，再按会话内的余弦相似度聚类。文字内容、出现顺序和轮流发言次数不参与身份判断。

模型是 Sherpa ONNX 官方模型发布中的中英双语版本：

- 名称：`3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx`
- 大小：28,281,165 字节，约 27 MiB。
- 来源：[官方模型发布](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models)
- SHA256：`53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b`
- 运行依赖：`sherpa-onnx==2.0.2`、`numpy==2.2.6`，支持 Windows CPython 3.13，无需 GPU 或 PyTorch。

在项目根目录准备依赖和模型：

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe deploy/prepare_speaker_model.py
```

模型默认保存在 `.models/speaker-recognition/`，准备脚本会检查固定 SHA256，再原子替换目标文件。运行时不会临时下载模型；未安装依赖或未准备模型时，应提示自动区分不可用。

首页、实时创建接口均默认 `speakers: "auto"`。`REALTIME_SPEAKER_ENABLED` 默认 `true`，`REALTIME_SPEAKER_MODEL_PATH` 可指定模型位置；相对路径从项目根目录解析。Docker 的后端只读挂载 `.models/`，部署前在宿主机执行准备脚本即可。模型与依赖未就绪时，自动选项提示准备服务，选择手动或单人不受影响。

应用保留最多 40 秒的内存音频窗口，按 Qwen VAD 的语音时间范围截取，单次模型最多使用其中 8 秒。文字段落先保存，再以 `speaker_status: pending` 开始分析；成功后写入真实编号、`identified` 状态，通过 `speaker_update` 更新页面。无法确定时保持无标签和 `uncertain` 状态。结果页也会获取结束后返回的分析结果。不会保存语音片段或跨会话声纹。

每次会话仅保留自己的声纹中心与稳定编号，默认最多 6 人。输入不足约 1 秒、过于安静、严重削波或与多个声纹相似时，返回待判断状态。新声音至少需要约 1.5 秒的有效样本；已有声音的相似度必须达到 0.60，并领先第二候选至少 0.08。相似度低于 0.42 的长语音可以建立新编号，处于不确定区间则保持待判断，不强制贴标签。

单次声纹推理最多使用 8 秒声音，CPU 推理线程数固定为 1，同一后端同时最多两个任务进入声纹工作线程，实际模型计算串行执行。模型由所有会话共享，聚类信息在会话间隔离。真实内存和延迟取决于 CPU 与语音长度，模型文件大小并不等于运行内存占用。

适配器在首次导入 NumPy 和 Sherpa 之前，默认设置 `OPENBLAS_NUM_THREADS=1` 和 `OMP_NUM_THREADS=1`，避免多核电脑上的数学库线程栈占用过多内存；已有明确环境配置会保留。部署环境也建议设置这两项，特别是应用的其他模块可能提前导入 NumPy 时。

这种在线方法适用于轮流发言；重叠说话、极短答复、远场噪声和同一个人明显改变发声状态会降低准确性。界面应保留待判断的段落和手动修正，自动编号不代表验证过的真实姓名。

单元测试：

```powershell
Push-Location backend
..\.venv\Scripts\python.exe -m pytest tests/test_speaker_recognition.py -q
Pop-Location
```

测试涵盖相同/不同声纹的稳定编号、不确定与短语音、人数上限、无效向量、静音与削波、实际 PCM 输入、推理长度上限，以及缺少模型和推理错误。注入向量的单元测试验证聚类与边界行为，真实声纹质量需要真实说话人录音另行验证。

2026-11-22：17 项适配器单元测试通过。使用同一官方发布中的 Fangjun、Leijun 公开录音做真实模型验证：各自两段声音维持编号 1 和 2，重复播放 Fangjun 恢复编号 1；同人相似度约 0.805 和 0.732，二人之间约 0.169–0.282。另一个说话人的边界相似度约 0.463 保持待判断，没有强行产生第三人。静音和 0.5 秒样本未分配编号。限制数学库线程后的 Windows 子进程实测：私有内存约 116 MiB，驻留内存峰值约 136 MiB，预热后的单段推理约 0.03–0.10 秒；默认数学库线程时私有内存约 727 MiB。这些少量公开样本不代表真实课堂的准确率，子进程内存也不等于完整 Web 服务内存。验证数据位于 `.test-data/diarization-public/embedding-verification.json`。
