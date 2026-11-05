# 医学题库智能解析

[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

自有源码采用 [AGPL-3.0-only](LICENSE)，第三方组件保留各自许可，详见 [第三方说明](THIRD_PARTY_NOTICES.md)。

这是一个独立的 Windows 桌面程序（当前版本 2.2.8，Vue 3 + Qt WebEngine）。它为用户导入的医学教材 PDF 建立检索库，为 JSON/Excel 题目生成带教材证据的解析，匹配成功且生成成功即自动通过（A/B 均通过），支持当前题目集一键全部通过，明确人工批准持久保留，再导出标准 JSON/XLSX 或增量文件。导出在后台运行并显示进度；模型、协议、中转地址和高级参数可自定义，详见 [模型服务配置指南](docs/MODEL_SERVICES.md)。程序不会连接或修改其他题库网站。

在“题目管理”选择导入批次后，可点击“整批生成／重新生成解析”。预览显示全部题目、已有解析及已审核数量；确认云端调用费用、选择教材后，整个批次进入生成任务。导入自带的旧解析不会让题目被跳过，也不会作为新解析的生成依据。

教材库新增“高级 OCR 复核”：指定单个物理页，比较原图、当前 OCR 和 Qwen 高级视觉模型结果；明确确认后才调用收费接口，本机保存历史，不自动改写索引。详见 [云端 OCR](docs/CLOUD_OCR.md)。

文件导入遇到“题干末尾混入一个缺失选项”时，会尝试按保守规则拆回原选项，不生成或猜测文字；有适配或异常时，在文件导入区下方显示原文和即时处理表单。可补选项、保存后重新校验，也可删除本次导入项并撤销删除。全部保留题通过后才确认入库；原文件及已入库题目不变。未提交处理仅在当前软件会话中保留，关闭软件前请完成导入。

## 功能

- 教材 PDF 可单本或批量（每批最多 100 本）导入；优先读取文件名和文字层，扫描页按需调用云端 OCR 识别名称、学科、版次，预览后确认。损坏／加密 PDF 单独报错，重复路径跳过，不覆盖原记录，不自动建立索引。
- 导入后自动在持久后台任务中遍历全书页眉／页脚并以连续编号校准印刷页码；未确认页只保留 PDF 页定位。必要时使用云端 OCR，可能产生费用；逐页缓存可恢复，仍可手工修正。校准不重建正文向量，也不退回成功题审核状态。
- 默认使用 PyMuPDF 轻量文字层提取和 `qwen3.5-ocr` 云端识别；不再捆绑 Docling、RapidOCR、ONNX Runtime、PyTorch 或本地模型。每页成功即保存断点，失败或截断不作为空白成功；所有页和向量校验通过后才替换索引。已有同向量空间索引可继续检索，不自动重建。详见 [云端 OCR](docs/CLOUD_OCR.md) 和 [更新日志](CHANGELOG.md)。
- SQLite FTS5 BM25 + embedding 候选检索，DashScope Rerank 排序；失败回退至 embedding，综合门槛须经过黄金集标定。
- 支持 DeepSeek、Claude、Gemini 及自定义 API 生成解析、标签、考点和知识卡；设置页提供模型测试与版本／构建标识。
- JSON/Excel 导入、字段映射、重复 ID 和必填字段校验。
- 多文件批量导入、来源模板、精确去重和冲突拦截；后台进度与取消、异常分页和字段表单，保留高级 JSON 编辑。入库提交阶段不可取消。
- 兼容按章节 JSON：自动展开 `[{章节, 题目:[...]}]`，识别 `ID/题型/题干/选项/答案/解析` 中文字段，并由文件名推断学科。
- 原始题目文本智能整理：支持粘贴或读取 TXT、Markdown、DOCX，本地识别失败时可调用 DeepSeek，预览补全后再导入。
- 智能整理结果按“待调整 / 可导入”分组；支持先导入全部有效题，再批量设置剩余题目的学科、题型、章节或难度。
- 独立后台任务，支持暂停、继续、取消、失败重试和重启恢复。
- 三栏人工审核，可编辑解析、查看证据片段和教材 PDF 原页。
- 人工审核题目列表支持 Ctrl/Shift 多选、本页全选、批量设置学科及仅重新生成所选题目。
- 导出完整题目 JSON、精简解析映射和问题报告。
- 复习考点补齐：为已生成题目批量生成 1～3 条考点（标题+复习正文），UI「补齐考点」按钮或 CLI `study-points`。
- 生成内容可选：生成时可勾选解析/标签/考点（CLI `--only`），导出支持按学科拆分（UI 复选框 / CLI `--split-by-subject`）。

## 首次运行

```powershell
cd medical-explanation-studio
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python desktop_app.py
```

也可以右键使用 PowerShell 运行 `run_desktop.ps1`。启动后在“设置”页录入 DeepSeek 和 DashScope 密钥。密钥由 Windows 凭据管理器保存，不写入配置文件或数据库。

> 如果旧配置文件中曾保存过真实密钥，请先在对应平台撤销并重新生成密钥。

## 使用顺序

1. 在“教材库”点击“批量导入教材”，多选 PDF，等待本地识别后核对名称、学科、版本和分段页码，取消勾选不需要的教材，再确认导入。也可使用“添加 PDF 教材”手工添加。已有教材点击“自动校准页码”即可重新预览并应用；若历史结构化引用页码改变，相关题目回到待复核，解析原文不自动改写。手工连续编号可在“编辑”中填写对应关系，例如“PDF 第 527 页对应课本第 488 页”。
2. 选择教材并执行“建立 / 更新索引”。无文本图片页会自动调用 OCR。
3. 已有标准数据可直接选择 JSON 或 Excel；杂乱题目可点击“智能整理题目”，粘贴文本或读取 TXT、Markdown、DOCX。
4. 导入后启动解析任务，在“任务中心”查看进度。
5. 默认自动校验满足严格条件的 A 级证据题，异常题在审核工作台人工复核。自动校验不等于独立验证医学结论；可关闭自动审核。
6. 在“导出中心”同时生成 MedLearning v2 JSON 与五工作表 XLSX；解析映射仅作为旧工具兼容文件。

教材批量预览每页显示 10 本，顶部与底部操作区保持可见；跨页勾选和修改会保留，“确认导入”提交所有页的已选教材。Windows 默认使用界面软件渲染兼容模式，降低滚动花屏风险，不影响教材解析／OCR 的计算配置。开发排障可在启动进程中设置 `MEDEXPLAIN_UI_RENDERER=auto` 恢复自动渲染选择；不需要修改系统显卡设置。

教材导入／页码校准与建立索引是独立步骤。“已映射 N 页”不代表已建立检索索引。索引任务运行、完成、失败或暂停时，教材卡片会自动刷新，也可点击“刷新状态”。有备用解析或异常时会明确提示，不视为完全正常的索引。2.1.2 修复 Docling 原生加载器的中文路径兼容问题；不改原文件或物理页码，也不自动重建已有索引。旧降级结果保留，用户可在升级后逐本选择“重试异常索引”（重新向量化可能产生云端费用）。

题目至少需要 `id`、`subject`、`question`、`answer`；选择题还需要两个以上 `options`。v2 未知字段会放入 `extensions` 保真保存。`explanationBlocks` 是解析正文权威来源，`knowledgePoints`、`tags`、`suggestedTags` 各最多 3 条。

## 数据位置

- 数据库：`%LOCALAPPDATA%\MedExplainStudio\med_explain.db`
- 日志与临时目录：`%LOCALAPPDATA%\MedExplainStudio`
- 默认导出：`%USERPROFILE%\Documents\医学题库解析`

卸载程序默认保留上述业务数据。

## 自动化 CLI

桌面端和 CLI 共用同一数据库及业务服务：

```powershell
python main.py library-add --name "内科学教材" --subject "内科学" --path "D:\教材\内科学.pdf" --page-offset 39
python main.py scan --library-id 1
python main.py import --questions "D:\题库\内科学.json" --name "内科学题库"
python main.py generate --set-id "题目集ID"
python main.py report --set-id "题目集ID"
python main.py export --set-id "题目集ID" --output-dir ".\output"
```

## 测试与打包

后续安装包固定采用 **轻量 EXE 启动器 + 同目录 BIN 数据包**，不含本地 AI 模型。交付与验收要求见 [Windows 打包与交付规范](docs/PACKAGING.md)。

```powershell
python -m pytest
.\build_windows.ps1 -SkipLocalInstall
```

`build_windows.ps1` 运行 Python／前端测试和类型检查，将便携程序、分盘安装器、源码快照、模型清单及验收报告保存到独立的 `release/MedExplainStudio-<版本>-<时间戳>/`。示例使用 `-SkipLocalInstall`，只构建不安装；省略该参数会备份并原位升级本机程序。安装前须正常退出软件，保留真实业务数据；缺少独立网页项目时，跨项目测试会明确跳过。

日常测试无需云密钥，不调用真实云服务；安装解析探针使用模拟云客户端，不代表真实 OCR 准确率。参与开发及敏感信息报告方式见 [CONTRIBUTING.md](CONTRIBUTING.md) 和 [SECURITY.md](SECURITY.md)。

云端处理范围：教材文本发送至 DashScope 生成向量／重排；扫描、复杂双栏、强制 OCR 和页码识别的相关页图发送至 Qwen OCR，疑难页接力和原页视觉补充可发送至 DeepSeek；题目和检索证据发送至所选官方或中转服务。程序不发送遥测数据。模型权限与价格以对应服务控制台为准。
