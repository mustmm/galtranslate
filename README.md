# galtranslate

**日文游戏汉化辅助工具：图形界面 + 大模型翻译 + 独立汉化补丁。**

`galtranslate`（原 JGame Localizer）面向个人汉化与学习场景：扫描 RPG Maker 游戏中的可见文本，结合「游戏上下文 + 人名表 + 术语表 + 前后句」交给 OpenAI 兼容的大模型翻译，经人工校对与质量检查后，一键导出**可单独分发、可应用、可还原的汉化补丁 ZIP**。翻译数据、术语表、QA 报告与备份全部保存在本地。

> 当前版本：**v0.1.0**（首个公开版本） · 许可证：MIT · 平台：Windows（Tkinter GUI） · Python ≥ 3.10（已在 3.14 测试）

---

## 特性

- **重上下文机器翻译**：每个请求都带上作品说明（游戏上下文）、人名表、术语表、文本来源与前后句参考；支持任何 OpenAI 兼容接口，默认 DeepSeek。
- **逐条校验，失败不落库**：对话控制符（`\C[3]`、`\I[65]`、`\N[1]`…）与占位符受保护，翻译前后数量/编号必须一致；同原文跨文件复用译文但去重键包含控制符真实内容，避免 `\V[1]`/`\V[2]` 被误合并。
- **图形界面**：项目与 API 设置、上下文与术语维护（含自动候选）、分批翻译与续译、校对与 QA、补丁构建/应用/还原，共 5 个页签。
- **独立补丁包**：把通过校验的译文回写为修改后的游戏文件，连同 SHA-256 清单与应用/还原脚本一起打包；应用前自动备份，可一键恢复。
- **质量检查（QA）**：未译/失败、占位符不一致、残留假名、异常长度、术语一致性提示，输出文本与 JSON 报告。
- **引擎覆盖**：RPG Maker MV / MZ / XP（含 RGSSAD 读取与打包）；LiveMaker、Unity、VX Ace 可识别并给出说明。
- **纯本地项目数据**：`projects/` 默认不入库，仓库不会包含任何游戏译文、补丁或 API Key。

## 支持的引擎

| 引擎 | 识别 | 提取 / 翻译 / 回写 / 补丁 | 说明 |
|---|---|---|---|
| RPG Maker MV | ✅ | ✅ | 完整管线（`www/data/*.json` + `www/js/plugins.js` 插件参数）。已在商业长度作品上完成端到端试点 |
| RPG Maker MZ | ✅ | ✅ | 与 MV 共用同一套 JSON 管线（`data/*.json` + `js/plugins.js`）；尚未单独做全量试点 |
| RPG Maker XP / VX | ✅ | ✅ | 自写 RGSSAD v1/v2 解密器 + Ruby Marshal 读写；XP 已实测，VX 未单独实测 |
| RPG Maker VX Ace | ✅ | — | 仅识别（`.rgss3a` / RGSSAD v3 尚未实现） |
| LiveMaker | ✅ | — | 仅识别。该引擎常见 CP932 双字节文本，中文显示需要配套编码/字体方案，文本管线尚未接入 |
| Unity | ✅ | — | 仅提示（不在数据管线内） |

### RPG Maker MV / MZ 提取范围

- **数据库**：Actors / Classes / Skills / Items / Weapons / Armors / Enemies / States 的名称、昵称、描述、战斗消息等；System 的术语、消息、命令、标题、地图名（取自 MapInfos）等。
- **事件**：地图事件、公共事件、敌群事件中的对话（101 / 401 / 405）、选项（102）、滚动文本（105）、插件指令（357）及脚本中已知的文本显示类调用（谨慎拆分，不改脚本逻辑）。
- **插件**：`plugins.js` 参数中含日文的值；插件名与参数名不翻译，避免破坏插件查找；插件命令只切分可识别的显示文本。
- **保护规则**：`\C[3]`、`\I[65]`、`\N[1]` 等控制符、纯 ASCII/控制符尖括号标签（如 `<WordWrap>`、`<\V[501]>`）、`{...}` 模板、`%1` / `%x` / `_name` 占位符与换行均受保护。含日文的尖括号说话人名（如 `<街道の旅人A>`）是可见文本，会参与翻译。

### RPG Maker XP / VX 提取范围

- 自写 RGSSAD 读取/打包（v1、v2），Ruby Marshal 数据用 `rubymarshal` 解析，并提供**引用表修复版 SafeWriter** 解决原版 Writer 未登记字符串/浮点/类对象等导致 `@` 引用错位的问题（39 个 Data 文件往返深度比较全部一致）。
- 地图事件 101/401 对话、102 选项；Actors / Classes / Enemies / States 名称；Skills / Items / Weapons / Armors 名称与描述；System 的 UserDef 词表（`@str`、`@atk`、`@skill`、`@weapon` 等 17 项）与属性元素列表。
- 限制：`Scripts.rxdata` 中脚本内硬编码字符串（含输入表、逻辑比较等）**暂不翻译**。

## 安装

```powershell
# 需要 Python 3.10+（Windows 官方安装包自带 Tkinter）
git clone https://github.com/mustmm/galtranslate.git
cd galtranslate
pip install -r requirements.txt
python app.py
```

依赖：`requests`、`rubymarshal`（LiveMaker 探测脚本可选使用 `pylivemaker`，主程序不依赖）。

## 快速开始（图形界面）

1. **① 项目与 API 设置**：点「新建项目（选择游戏目录）…」选择游戏根目录（RPG Maker MV/MZ 根目录或含 `Game.rgssad` 的目录）→ 自动识别引擎并提取文本。填写 API Key、API 地址、模型名、并发/批量等，点「测试连接」。
   - Key 仅保存在本地 `projects/<slug>/settings.json`（明文，已加入 `.gitignore`），不会进入补丁包或代码。
   - 默认接口 `https://api.deepseek.com`、模型 `deepseek-v4-pro`、temperature 0.3、并发 6、每批约 12~16 条；任意 OpenAI 兼容端点均可改。
2. **② 上下文、人名表、术语表**：填写「游戏上下文」（世界观、专有名词、语气与文体要求），维护人名表与术语表；也可用「自动候选」从原文短句/常见词生成候选再一键加入。每个模型请求都会携带它们。
3. **③ 翻译**：分批并发翻译，逐批落盘，可中断续译；支持「仅重试失败条目」与条数上限；完全相同的原文自动复用译文。
4. **④ 校对与 QA**：按种类/状态筛选、搜索、直接修改译文并标记人工校对；可清空单条译文退回重译；一键运行 QA 生成 `qa_report.txt/.json`。
5. **⑤ 汉化补丁**：一键构建独立 ZIP；可应用到项目游戏目录，或选择任意补丁 ZIP + 游戏目录应用；自动备份原文件，可查看备份列表并一键还原。

## 质量控制的实现

- 每个请求携带：系统说明 + 游戏上下文 + 人名表 + 术语表 + 条目来源（文件/事件/角色提示）+ 同组上一句译文参考 + 受保护占位符模板。
- 模型返回逐条 JSON（id → 译文），解析宽容（代码围栏、前后缀），逐条校验占位符与假名残留后落库。
- 网络失败与限流退避重试 3 次；401/402/403/404/422 等配置错误立即全局停止并提示。
- 相同原文跨文件复用（dedupe），但去重键包含受保护控制符的真实内容；同名术语自动传播。
- 质检页签与 `qa` 命令覆盖：漏译/失败、占位符不一致、残留假名、长度异常、术语一致性提示；所有结果落盘。
- 历史项目维护命令：`repair-invalid`（重置控制符校验不通过的旧译文）、`repair-speakers`（重置旧版把尖括号说话人名当保护标签的对话）。
- 已知模型偶发语义级误译（例如把「軽減」译成「增加」）工具无法自动判别，建议抽查后用校对页重译。

## 独立汉化补丁

`python scripts/cli.py build-patch projects/<slug>` 会在 `projects/<slug>/exports/` 生成一个可直接分发的 ZIP：

```
files/...            修改后的游戏文件（MV/MZ：data/*.json、www/js/plugins.js；XP：Game.rgssad）
patch_info.json      格式版本、引擎、条目统计、每个文件的 original_sha256 / patched_sha256 / size
apply_patch.bat/.ps1      Windows 双击应用脚本（自动识别 www\data 或 data\System.json 根；XP 由界面或参数指定游戏根）
restore_patch.bat/.ps1    还原脚本
README.txt           面向补丁使用者的说明
```

- 应用时校验原文件 SHA-256；原文件已改动默认阻止（界面可勾选强制覆盖）。写入前自动备份到 `_jgl_backup/<时间戳>/`，失败操作会尽量回滚。
- 恢复：界面或 CLI 可列出备份并还原到任意一次应用前的状态。
- 补丁 ZIP 不含 `settings.json` 与 API Key。

## 命令行

```powershell
python scripts/cli.py detect "D:\Games\SomeGame"
python scripts/cli.py create "D:\Games\SomeGame"      # 建项目 + 提取
python scripts/cli.py info projects/<slug>
python scripts/cli.py set-setting projects/<slug> api_key <KEY> model deepseek-v4-pro workers 6
python scripts/cli.py translate projects/<slug> [--phases name,text] [--limit N] [--only-failed] [--verbose]
python scripts/cli.py qa projects/<slug>
python scripts/cli.py repair-invalid projects/<slug>
python scripts/cli.py repair-speakers projects/<slug>
python scripts/cli.py export-csv projects/<slug>
python scripts/cli.py build-patch projects/<slug>
python scripts/cli.py apply projects/<slug> [--patch zip] [--force]
python scripts/cli.py restore projects/<slug>
python scripts/cli.py backups projects/<slug>
```

## 试点实测（脱敏）

在一款 RPG Maker MV 作品中完成端到端验证（该作的原文、译文与补丁均保留在作者本地，未随仓库发布）：

| 指标 | 结果 |
|---|---|
| 提取文本 | 31823 条 / 975164 字符 |
| 译出 | 31814 条（其中跨文件复用 3595 条），9 条失败保留原文 |
| QA | 错误 9、警告 234（约 97 处为小 `っ/ッ` 语气声，多数为拟声片段，少数为未译残留）、提示 674（术语一致性，信息级） |
| 成品补丁 | 37 个被修改文件（36 个 data JSON + `www/js/plugins.js`），写入 31690 条译文、47 处插件参数 |
| 补丁往返 | 临时副本上应用 37/37 成功、SHA-256 校验通过；还原后 37/37 与原始文件哈希一致 |
| 单元测试 | 9 项通过（`python -X utf8 -m unittest discover -s tests -q`） |

**尚未进行**实际游戏画面级通关验证；语义级误译需人工校对。试点数据也表明静态质量检查能够拦截占位符/控制符问题，但语义仍需人工抽查。

## 已知限制与路线图

- **LiveMaker 汉化**：需要引擎编码/字体层方案（例如 glink 类思路）后才能接入文本管线，当前仅做识别。
- **XP 脚本硬编码字符串**：计划以白名单方式提取 `Scripts.rxdata` 中可见文本，并跳过输入表/逻辑比较、保护 `#{}` 插值。
- **MZ 与 VX 全量实测**：引擎复用同一套管线，但尚无全量试点数据。
- **界面与发布形态**：仅 Windows 实测（Tkinter 界面）；打包为单文件 exe 尚未提供；真实游戏窗口内的自动化通关截图未包含。
- **校对导出**：正在考虑带上下文的 Excel/CSV 审校表。

## 隐私与数据

- API Key 仅存本地 `projects/<slug>/settings.json`（明文）。不要分享该目录或文件；`.gitignore` 已忽略 `projects/`。
- 只有你配置的 API 接口会收到待译文本；可改为本地 OpenAI 兼容服务。
- 所有补丁应用前均进行 SHA-256 校验并备份到 `_jgl_backup/`；工具不会静默联网改动本地游戏。
- 请仅对自己有权处理或用于学习研究的游戏内容使用本工具；因译文质量或补丁造成的存档/文件问题，请先备份原游戏。

## 免责声明

使用、复制、修改或分发本项目（galtranslate）前，请仔细阅读本声明。**一旦使用或分发本项目，即视为已理解并同意以下内容**；如不同意，请立即停止使用并删除所有副本。

1. **工具性质**：本项目是一套通用的文本提取、批量机器翻译与补丁打包辅助工具，不内置、不托管、也不分发任何游戏本体、汉化译文、汉化补丁、盗版资源，亦不包含激活、破解或绕过技术保护措施的功能。开源仓库不包含任何游戏文本、译文或 API Key。
2. **用户责任**：使用者应自行确认其处理、复制、翻译或分发游戏文本及相关资源的行为符合所在地区法律法规、原游戏最终用户许可协议以及其他第三方权利。不得将本工具用于侵犯著作权、商标权、传播盗版、规避技术措施或其他违法、侵权用途。因使用者行为产生的任何法律责任与纠纷均由使用者自行承担，与本项目作者及贡献者无关。
3. **第三方服务**：机器翻译由使用者自行配置的第三方模型服务（如 DeepSeek 或其他 OpenAI 兼容端点）提供。翻译结果的内容、准确性、可用性以及数据上传与隐私处理均受该服务条款约束；因 API 调用产生的费用、接口中断、限流或数据风险由使用者自行评估并承担。
4. **补丁与备份风险**：对游戏文件的任何修改都存在导致游戏损坏、崩溃、存档不兼容或丢失的风险。请在使用前自行完整备份游戏目录、存档与配置。自动备份（`_jgl_backup/`）仅为辅助功能，不构成对备份完整性、可恢复性或适用性的保证。因强行覆盖、未备份、操作失误或补丁本身引发的问题，作者及贡献者不承担责任。
5. **无关联声明**：所有游戏名称、商标、标识、角色与文本的版权均归其各自权利人所有。本项目与任何游戏开发商、发行商无关联，未获其赞助、认可或授权。文中提及的第三方开源项目归各自作者所有，本项目不对其内容、许可或行为负责。
6. **责任限制**：在适用法律允许的最大范围内，本项目作者及贡献者对使用或无法使用本工具而产生的任何直接、间接、附带、特殊、惩罚性或后果性损害（包括但不限于数据丢失、文件损坏、设备故障、利润或商誉损失、API 费用、第三方索赔）不承担任何责任，无论是否已被告知此类损害的可能性。
7. **无担保**：本软件按「现状」（AS IS）提供，不附带任何明示或默示的担保，包括但不限于适销性、特定用途适用性与不侵权担保。完整许可条款见 [LICENSE](LICENSE)。
8. **声明解释**：本声明不改变、也不限制 MIT 许可证已明确授予的权利；若本声明与适用法律存在冲突，以适用法律为准。作者保留对本声明及项目文档的更新权利。

**English summary**: galtranslate is a general-purpose localization helper. It ships no game assets, translations, patches, or keys, and is provided “AS IS” without warranty of any kind. You are responsible for ensuring that your use complies with applicable laws and the rights of game publishers and authors. Third-party translation services, API costs, data handling, and any game file or save damage are your responsibility. The authors and contributors are not liable for any direct or indirect damages arising from use of this software, to the maximum extent permitted by law. This project is not affiliated with or endorsed by any game developer or publisher.

## 目录结构

```
galtranslate/
├─ app.py                  GUI 入口
├─ requirements.txt
├─ jgl/
│  ├─ engine.py            引擎识别
│  ├─ extract_mv.py        RPG Maker MV/MZ 提取与回写
│  ├─ extract_xp.py        RPG Maker XP/VX 提取与回写
│  ├─ rgssad.py            RGSSAD 读取/打包（v1/v2）
│  ├─ rubyfix.py           rubymarshal 引用表修复版 Writer
│  ├─ glossary.py          人名表/术语表与候选提取
│  ├─ project.py           项目/设置/译文存储/QA 导出
│  ├─ translator.py        LLM 批处理翻译器（OpenAI 兼容）
│  ├─ qa.py                译文校验与报告
│  ├─ patch.py             补丁构建/应用/备份恢复
│  ├─ util.py              日文检测、占位符保护、JSON 宽容解析
│  └─ ui.py                Tkinter 图形界面
├─ scripts/cli.py          命令行入口
├─ tests/test_core.py      核心单元测试
├─ docs/REFERENCES.md      开源项目调研记录
├─ CHANGELOG.md
└─ LICENSE
```

运行后生成的 `projects/` 目录包含：`project.json`、`units.json`、`translations.json`、`glossary.json`、`settings.json`、`qa_report.*`、`_work/`、`exports/`。

## 致谢与参考的开源项目

开发前调研了 20 个同类开源仓库，详见 [docs/REFERENCES.md](docs/REFERENCES.md)：`nozomi-9527/rpgmaker-hanhua`、`MoriTranslates/rpgmaker-translator`、`GoDev87/rpgmaker-translator`、`RPG-Maker-Translator/RPG-Maker-Translator`、`MizaGBF/RPGMTL`、`JaimeDevCode/RPGMakerTranslator`、`kemsig/rpgmaker-mv-ai-translate`、`nt7011/RPG-Maker-Live-Translator`、`dihuangdebitebi/RPG_Translator`、`SomiaWhiteRing/WindyTranslator`、`pmrowla/pylivemaker`、`TTitanUA/liveMaker_translate_tools`、`kingokksa/LiveMaker-translate`、`dreamsavior/TranslatorPlusPlus`、`neavo/KeywordGacha`、`HIllya51/LunaTranslator`、`KatyushaScarlet/RGSS-Extractor`、`luxrck/rgssad`、`thiliapr/RPGMakerMVTranslator`、`SilverArtisan-DEV/RM-Tools`。`luxrck/rgssad` 的格式说明是 RGSSAD 实现的主要参考。

## 许可证

[MIT](LICENSE) © 2026 mustmm
