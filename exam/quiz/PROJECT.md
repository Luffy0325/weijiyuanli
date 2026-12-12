# STM32 微机原理交互刷题系统 — PROJECT

## 1. 项目定位

本项目将《基于ARM的微机原理与接口技术——STM32嵌入式系统架构、编程与应用》期末考纲范围（第 1、2、3、5、6、7、8、9 章）整理为**四套彼此独立的练习模块**：
1. **进阶题（`bank/`，293 题，`CHxx-nnn`）**：融合 5 套模拟试卷客观题、复习讲义教材习题与进阶辨析应用；
2. **基础题（`bank_basic/`，280 题，`Bxx-nnn`）**：严格立足 `notes/review/`，聚焦基础概念直问与标准直接计算，面向零门槛记忆与自查；
3. **判断题（`bank_tf/`，160 题，`TFxx-nnn`）**：严格立足 `notes/review/`，难度简单到中等，聚焦核心概念、常用寄存器位与典型易错点正误辨析；
4. **代码题（`code_bank/`，15 题，`CODE-xx`）**：覆盖老师布置作业、教材/讲义原例题及 5 套模拟卷编程大题，提供「流程排序 → 固件库/寄存器选择 → 分步编写（含侧边三层宝宝式引导提示）→ 完整验收」四阶段交互练习。

四套题统一遵守严格 `notes/review/*.md` 实际章节标题出处校验，并编译为**单文件四套交互刷题网页**（`stm32_quiz.html`，左侧题目组导航 + 右侧主工作区），配套本地轻服务（`quiz_server.py` + `.bat`），支持独立切换套题、代码题草稿与通关同步、一键删题写回源文件及重建网页。

## 2. 目录结构

```text
exam/quiz/
├── AGENTS.md                        # 子项目执行边界、Schema 契约与校验命令
├── PROJECT.md                       # 本项目架构与功能说明
├── README.md                        # 使用说明与章节分布表
├── build_quiz.py                    # 校验/构建 stm32_quiz.html 与四套汇总总表
├── quiz_server.py                   # 本地 HTTP 服务（v3）：分套删题/恢复、代码题进度与防回退并发控制
├── 启动刷题(支持删题同步).bat       # Windows 一键启动同步刷题入口
├── template.html                    # 单页应用前端模板（含 __QUIZ_DATA_PLACEHOLDER__）
├── stm32_quiz.html                  # 构建产物：独立离线/同步双模四套刷题网页
├── 题库总表.md                      # 构建产物：进阶题（套题一）汇总表
├── 题库总表_基础套.md               # 构建产物：基础题（套题二）汇总表
├── 题库总表_判断题.md               # 构建产物：判断题（套题三）汇总表
├── 题库总表_代码题.md               # 构建产物：代码编写（15题）汇总表
├── quiz_progress.json               # 运行时 v3 进度库（按 set1 / set2 / set3 / codeProgress 隔离并保留会话）
├── quiz_progress.bak.json           # 自动滚动备份（每次成功写入前快照上一版）
├── .deleted_trash.json              # 运行时删题备份回收站（支持按套题一键撤销恢复）
├── bank/                            # 进阶题唯一数据源（01~03, 05~09 共 8 章）
├── bank_basic/                      # 基础题唯一数据源（01~03, 05~09 共 8 章）
├── bank_tf/                         # 判断题唯一数据源（01~03, 05~09 共 8 章）
└── code_bank/                       # 代码题数据源（01_homework / 02_textbook / 03_mock_exams）
```

## 3. 双 Agent 编写与交叉审核分工

### 第一套（综合巩固题 `bank/`）

| 章节文件 | 章节名称 | 编写负责 | 交叉审核 |
| :--- | :--- | :--- | :--- |
| `01_基础知识.md` | 第1章 微机基础知识 | Antigravity | Codex |
| `02_Cortex-M3处理器.md` | 第2章 ARM Cortex-M3 处理器 | Codex | Antigravity |
| `03_STM32控制器.md` | 第3章 STM32 嵌入式微控制器 | Antigravity | Codex |
| `05_ARM微控制器开发.md` | 第5章 ARM 微控制器开发过程 | Codex | Antigravity |
| `06_GPIO.md` | 第6章 GPIO 通用输入/输出接口 | Antigravity | Codex |
| `07_中断和事件.md` | 第7章 中断和事件 | Codex | Antigravity |
| `08_定时器.md` | 第8章 定时器 | Antigravity | Codex |
| `09_串行通信.md` | 第9章 串行通信 | Codex | Antigravity |

> 注：第一套全库 293 题的 `- **来源**：` 已按 `notes/review/*.md` 真实章节标题分批重新核对校准（Codex 负责 `01/03/06/08`，Antigravity 负责 `02/05/07/09`），题干、选项与答案保持 100% 不变。

### 第二套（基础直白题 `bank_basic/`）

| 章节文件 | 章节名称 | 编写负责 | 交叉审核与修订 |
| :--- | :--- | :--- | :--- |
| `01_基础知识.md` | 第1章 微机基础知识 | Codex | Antigravity |
| `02_Cortex-M3处理器.md` | 第2章 ARM Cortex-M3 处理器 | Antigravity | Codex（交叉审校并修订） |
| `03_STM32控制器.md` | 第3章 STM32 嵌入式微控制器 | Codex | Antigravity |
| `05_ARM微控制器开发.md` | 第5章 ARM 微控制器开发过程 | Antigravity | Codex（交叉审校并修订） |
| `06_GPIO.md` | 第6章 GPIO 通用输入/输出接口 | Codex | Antigravity |
| `07_中断和事件.md` | 第7章 中断和事件 | Antigravity | Codex（交叉审校并修订） |
| `08_定时器.md` | 第8章 定时器 | Codex | Antigravity |
| `09_串行通信.md` | 第9章 串行通信 | Antigravity | Codex（交叉审校并修订） |

### 第三套（判断辨析题 `bank_tf/`）

| 章节文件 | 章节名称 | 编写负责 | 交叉审核与修订 |
| :--- | :--- | :--- | :--- |
| `01_基础知识.md` | 第1章 微机基础知识 | Antigravity | Codex（交叉审核并修订） |
| `02_Cortex-M3处理器.md` | 第2章 ARM Cortex-M3 处理器 | Codex | Antigravity |
| `03_STM32控制器.md` | 第3章 STM32 嵌入式微控制器 | Antigravity | Codex（交叉审核并修订） |
| `05_ARM微控制器开发.md` | 第5章 ARM 微控制器开发过程 | Codex | Antigravity |
| `06_GPIO.md` | 第6章 GPIO 通用输入/输出接口 | Antigravity | Codex（交叉审核并修订） |
| `07_中断和事件.md` | 第7章 中断和事件 | Codex | Antigravity |
| `08_定时器.md` | 第8章 定时器 | Antigravity | Codex（交叉审核并修订） |
| `09_串行通信.md` | 第9章 串行通信 | Codex | Antigravity |

## 4. 核心网页功能设计

- **左侧四套题独立切换（互不合并）**：
  - 左侧固定导航栏（移动端自动折叠到顶部）提供「进阶题 / 基础题 / 判断题 / 代码题」切换，实时展示每套进度条与完成数；
  - 切换套题前自动保存当前套题的练习 `session` 或代码草稿，除全局偏好 `hideBlankOptions` / `hintsOpen` 外互不干扰。
- **判断题界面与快捷键**：
  - 选中判断题套题后，界面自动隐藏「原填空先遮选项」「乱序选项」及「原填空专项」筛选，以双列大按钮展示 `✓ 正确` / `✗ 错误`，并支持 `1 / T / Y` 选正确、`2 / F / N` 选错误。
- **代码编写（宝宝式分步引导）**：
  - 按老师作业（`CODE-01~04`）、教材原题（`CODE-05~09`）、模拟卷编程（`CODE-10~15`）分类筛选；
  - 四阶段引导：打乱流程排序（拖拽/箭头/点击交换）→ 自选固件库函数或直接操作寄存器 → 分步写代码（必须本步校验通过才解锁下一步，右侧可自由展开/收起思路引导、函数原型/寄存器位图、参考代码三层提示）→ 完整程序验收对比。
- **同步删题与离线双模（set-aware）**：
  - 双击 `启动刷题(支持删题同步).bat` 打开本地服务页后，顶部显示「同步模式」，点击每题右上角「🗑 删除本题」携带 `setId` 与题号发往 `/api/delete`，仅更新对应套题的源文件（`bank/*.md` 或 `bank_basic/*.md`）、备份至 `.deleted_trash.json` 并立即重编 `stm32_quiz.html` 与两张总表；撤销时通过 `/api/restore` 携带 `setId` 原位恢复；
  - 直接双击 `stm32_quiz.html` 为「离线模式」，屏蔽状态同样按 `setId` 分套写入浏览器 `localStorage`。
- **做题主视图与讲义出处**：一次只展示当前 1 题（选前不剧透答案与来源）；选中后展开答案、解析以及精确到 `notes/review/` 文件与层级标题的「讲义出处」面包屑。
- **动态洗牌与闭卷开关**：抽题轮内无放回随机、每次独立重排 `A/B/C/D` 顺序；开启「原填空先遮选项」后先只看题干主动回忆再展开选项。
- **即时判题反馈与错题本**：点击选项即锁定正误高亮；答错自动入当前套题错题本，在错题本中答对 1 次自动移出并提供「仍保留在错题本」一键撤回。
- **v3 防丢存档与并发保护**：
  - 浏览器 `localStorage`（`stm32_quiz_v1`）及后端 `quiz_progress.json` 均升级为 v3 结构，启动时自动将旧版 v1/v2 单套存档无损迁入 `sets.set1`；
  - 联网启动先拉取服务端 v3 存档并与本地逐套合并（按更多 `attempts` / 并集保留），再恢复或渲染界面，消除旧版“先启动后同步”导致覆盖的竞态；
  - 服务端加锁（`PROGRESS_LOCK`）并校验 `baseRevision`（冲突返回 `409 STALE_PROGRESS`）与单套防回退保护（任一套 `attempted` 数量变少且未授权 `allowShrink` 时返回 `409 SHRINK_GUARD`），每次写入前滚动保存 `quiz_progress.bak.json`；
  - 监听 `visibilitychange`（切后台）与 `pagehide`（关闭/刷新），通过 `navigator.sendBeacon("/api/progress", ...)` 或 `keepalive` 抢救未落盘修改；
  - 顶部状态条实时反馈保存状态并提供失败重试/保留服务端记录；重置进度默认仅作用于当前套题并写明套题名称二次确认，「重置全部套题」独立二次确认后传入 `allowShrink: true` 与 `replaceSets`。
