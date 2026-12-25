# 开源项目调研记录

开发 `galtranslate` 之前调研了 20 个同类/相关开源仓库（元数据与公共 README 于 2026-12-22 收集）。这里记录它们的主要特点以及对本项目的启发。各项目版权归其作者所有，本仓库不包含它们的代码或 README 全文。

| 项目 | 主要特点 / 启发 |
|---|---|
| [nozomi-9527/rpgmaker-hanhua](https://github.com/nozomi-9527/rpgmaker-hanhua) | RPG Maker 一键汉化：把 MTool 译文写回本体；MV/MZ 写 JSON、旧版走 rvpacker；分段桥接、字体注入、术语表、断点续译、QA 报告、校对表、构建脚本与 exe 打包。启发了「写回本体 + 独立成包 + QA + 校对」的完整流程 |
| [MoriTranslates/rpgmaker-translator](https://github.com/MoriTranslates/rpgmaker-translator) | 支持 MV/MZ/VX Ace/2000/2003/Ren'Py/Tyrano/Wolf 等；本地或云端模型；事件/说话人感知、性别与 `\N[n]` 处理、双层术语表、数据库/对话两阶段、断点自动保存、成本统计。启发了「上下文 + 术语 + 批量断点」的设计 |
| [GoDev87/rpgmaker-translator](https://github.com/GoDev87/rpgmaker-translator) | MV/MZ 日语→英语，本地 Ollama 方案；与上一个项目功能高度相似，用于对照本地/离线与云端接口的取舍 |
| [RPG-Maker-Translator/RPG-Maker-Translator](https://github.com/RPG-Maker-Translator/RPG-Maker-Translator) | Ruby 实现，XP/VX/VX Ace；含 RGSS 解密/打包思路；记录「脚本按日文选项文字查找字符串导致需跳过」等已知坑。启发了 XP 数据管线的取舍与「脚本不硬改」 |
| [MizaGBF/RPGMTL](https://github.com/MizaGBF/RPGMTL) | Web UI；支持 JSON/JS/CSV/Ruby Marshal/RGSSAD/RPY/MED/KAG 等多格式；相同原文自动传播且可逐条取消关联；README 强调设置里明文 API Key 与 Patch/Fix 代码的风险 |
| [JaimeDevCode/RPGMakerTranslator](https://github.com/JaimeDevCode/RPGMakerTranslator) | 一条命令翻译 MV/MZ；Google 免费翻译 + 离线 MarianMT；图片 OCR/修复/重绘、rpgmvp 解密、插件补丁、换行插件、转义安全、断点续译、CSV 导入导出、多行上下文 |
| [kemsig/rpgmaker-mv-ai-translate](https://github.com/kemsig/rpgmaker-mv-ai-translate) | MV 的 AI 翻译：提取对话/选项/描述/名称，保护 `\C[4]`/`\N[1]`/`\!` 等控制符，动态分批、哈希缓存、半批重试、非破坏式输出副本、`--dry-run`。启发了占位符保护、校验与分批重试 |
| [nt7011/RPG-Maker-Live-Translator](https://github.com/nt7011/RPG-Maker-Live-Translator) | 运行时注入钩子实现实时翻译，不改游戏文件；需升级 NW.js、含多处兼容性修复。我们选择了写入原生数据并生成独立补丁的静态路线，减少运行时兼容风险 |
| [dihuangdebitebi/RPG_Translator](https://github.com/dihuangdebitebi/RPG_Translator) | 离线包：MV/MZ 实时翻译（CDP 钩子）+ 整包批量翻译工具合集；用于对照「实时」与「离线批量」两种形态 |
| [SomiaWhiteRing/WindyTranslator](https://github.com/SomiaWhiteRing/WindyTranslator) | RPG Maker 2000/2003 一键翻译，Rust/Slint 发布版与审校 UI，PIL 图片 OCR→翻译流程 |
| [pmrowla/pylivemaker](https://github.com/pmrowla/pylivemaker) | LiveMaker 3 资源读写：从 exe/dat 提取文件、LSB 转 XML、提取/编译 LNS 脚本并回写。用于 LiveMaker 可行性探测；因该作文本为 CP932，中文需字体/编码补丁，暂未接入 |
| [TTitanUA/liveMaker_translate_tools](https://github.com/TTitanUA/liveMaker_translate_tools) | 基于 pylivemaker 的 CLI：project → game → translate → 回写打补丁；TODO 里提到菜单字符串与 GUI 缺口 |
| [kingokksa/LiveMaker-translate](https://github.com/kingokksa/LiveMaker-translate) | 教程型仓库：Translator++ 配 pylivemaker 插件、字体混淆/替换工具、AI 翻译器链接。启发了 LiveMaker 的字体层方案调研 |
| [dreamsavior/TranslatorPlusPlus](https://github.com/dreamsavior/TranslatorPlusPlus) | 游戏本地化 CAT 框架：多引擎、表格 UI、控制序列保护、术语表、AI 草稿与审校、协作 |
| [neavo/KeywordGacha](https://github.com/neavo/KeywordGacha) | 用 AI 分析文本自动生成术语表；启发了人名表/术语表与自动候选的设计 |
| [HIllya51/LunaTranslator](https://github.com/HIllya51/LunaTranslator) | 视觉小说实时翻译器（剪贴板/OCR/HOOK，部分引擎嵌入翻译）。代表运行时翻译路线，与本项目静态补丁路线互补 |
| [KatyushaScarlet/RGSS-Extractor](https://github.com/KatyushaScarlet/RGSS-Extractor) | C# 解密 `.rgssad/.rgss2a/.rgss3a`；用于核对 RGSS 归档格式 |
| [luxrck/rgssad](https://github.com/luxrck/rgssad) | Rust 实现的 rgssad/rgss2a/rgss3a 解包；其 `open_rgssad / write_entries_rgssad` 算法说明是本项目 `jgl/rgssad.py` 的主要格式参考（RGSSAD v1，magic 0xDEADCAFE，逐字魔数推进） |
| [thiliapr/RPGMakerMVTranslator](https://github.com/thiliapr/RPGMakerMVTranslator) | MV/MZ 文本提取与文档 |
| [SilverArtisan-DEV/RM-Tools](https://github.com/SilverArtisan-DEV/RM-Tools) | MV/MZ 翻译辅助工具集 |

## 结论与取舍

- **静态数据管线优先于运行时钩子**：对齐 MV/MZ/XP 原生数据格式、生成可单独分发与还原的补丁，兼容性风险更小，也便于长期维护存档。
- **把上下文与术语带进每个请求**：这是解决专有名词、敬称、角色语气与长文本指代问题的关键。
- **安全回写**：占位符保护 + 逐条校验 + 失败不落库 + 补丁前 SHA 校验与备份还原。
- **明确的边界**：脚本内硬编码字符串、LiveMaker 字体编码层单独列为后续工作，不在 v0.1 中冒险自动改写。
