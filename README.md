# 牛客竞赛 XCPC 现场赛工具箱 | Nowcoder XCPC Toolkit

一套面向高校 **ACM / ICPC / CCPC 校赛、省赛及联合校赛** 的开源牛客竞赛现场工具集，覆盖 **赛前宣讲欢迎屏 → 赛中发气球派送 → 赛中实时直播大屏 → 赛后 ICPC 风格滚榜与颁奖礼** 全流程，支持按 **特定学校（精确/前缀/包含）** 与 **队伍/选手名前缀** 精准筛选（特别适合多校联合在牛客举办比赛、各校分别发气球/单独看本校榜与滚榜的场景）。

> **English Summary** — Scroll to [English Overview](#english-overview) below.

---

## 模块总览

| 模块 | 目录 | 技术栈 | 核心用途 |
| :--- | :--- | :--- | :--- |
| **1. 发气球桌面助手** | `balloon/` | Python + CustomTkinter | 实时监控牛客过题，按学校/队名前缀筛选，严格去重、双首杀标识、13+ 题配色管理、手动座位表、响铃与 HTML 打印单 |
| **2. ICPC 风格滚榜与颁奖工具** | `resolver/` | Python + CustomTkinter + Pillow | 高还原度 ICPC Tools Resolver 2.6 舞台、60FPS FLIP 爬榜动画、自适应分页、全屏豪华颁奖礼（逐个展示 + 铜银金总榜）、CLICS `.ndjson` & XCPCIO 双向导入导出 |
| **3. 教室机免安装直播大屏** | `live-screen/` | 纯 Windows PowerShell 5.1 + HTML5 | **零 Python / 零依赖**，拷贝到任意 Windows 10/11 机房电脑双击全屏运行；含赛前倒计时/邀请码显隐 + ICPC Live v3 风格实时榜与滚动提交队列 + 零 Cookie 榜单增量播报 + 封榜防剧透护盾 |

---

## 快速开始

### 环境要求
- **桌面发气球 / 滚榜工具**：Python 3.10+（推荐 Windows 10/11）
  ```bash
  pip install -r requirements.txt
  ```
- **教室机免安装直播大屏 (`live-screen/`)**：**无需安装 Python 或任何软件**，仅需 Windows 10/11 自带 PowerShell 5.1 与 Edge / Chrome。

### 启动方式
- **发气球助手**：双击 `scripts/start_balloon.bat`，或运行：
  ```bash
  python balloon/run_balloon.py
  ```
- **ICPC 滚榜与颁奖工具**：双击 `scripts/start_resolver.bat`，或运行：
  ```bash
  python resolver/run_resolver.py
  ```
- **教室机免安装直播大屏**：双击 `live-screen/start_live_screen.bat`（自动以无边框全屏启动 Edge/Chrome；按 `S` 打开设置面板配置比赛 ID、标题、邀请码与本校筛选）。
- **打包免安装 Windows `.exe`（给无 Python 的现场滚榜电脑使用）**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts/build_portable_exe.ps1
  ```

> 三个工具均内置 **离线模拟演示模式**，不联网、不填 Cookie 即可一键预览完整交互效果。

---

## 核心特性详解

### 1. 发气球桌面助手 (`balloon/`)
- **多规则精准筛选**：支持「学校精确」「学校前缀」「学校包含」「队名前缀」「队名包含」，支持 `OR / AND` 组合、忽略大小写、是否包含打星队（`STAR`）、自动排除违纪选手。
- **严格去重与断点持久化**：按 `(uid, problem_id)` 严格去重，状态原子写入 `data/balloon_state_{contest_id}.json`，重启不丢失已发记录。
- **双首杀标识**：同时区分 **★全站首杀** 与 **♦校内首杀**，支持新气球声响提示。
- **13+ 题气球配色与手动座位表**：支持单题点色块修改及批量气球配色管理；支持可视化手动编辑座位表、右键表格行秒改单队机位、导入/导出 CSV（模糊匹配自动兼容常见 `【校名】` 前缀）。
- **管理员后台联动与封榜控制**：可选开启「封榜透传 AC」（接入牛客管理员气球接口与 AC 列表，并自动同步官方已发标记）；若赛制规定封榜停发气球，保持关闭即可。
- **志愿派送工作流**：`Space` / `Enter` / 双击秒标已发，支持撤销、批量标记、导出 CSV 台账与浏览器可直接打印的 HTML 待发气球单。

### 2. ICPC Tools 风格滚榜与颁奖工具 (`resolver/`)
- **ICPC Tools Resolver 2.6 风格舞台**：
  - 纯黑 `#000000` / 深炭灰 `#282828` 无缝交替行条纹 + 双层题目状态胶囊（首杀深森林绿框、AC 亮绿、封榜待揭晓皇家蓝、WA 猩红、聚焦琥珀金闪烁）；
  - 60FPS FLIP 丝滑爬榜动画、自适应分页（如 6 队/页）、支持实时自定义比赛别名、自动匹配校徽。
- **全屏颁奖礼大屏 (`W` 键)**：
  - 铜奖 / 银奖 / 金奖分级序幕 → **获奖队伍逐个聚光灯展示**（支持从可选 `data/roster.json` 自动展示队员姓名） → 各奖项汇总页 → **三栏获奖荣誉总榜**；
  - 全面支持**鼠标左右键、空格、方向键与无线翻页笔 (`PageDown / PageUp`)**；`F11` 纯净全屏自动隐藏侧栏与底栏。
- **封榜滚榜三重防踩坑机制**：
  1. **官方离线 `.ndjson` 直导（推荐，零网络风险）**：比赛结束后从牛客后台导出 CLICS Event Feed `.ndjson`，点「导入 NDJSON/JSON」自动按本校规则筛选并保留自定义金银铜名额；
  2. **在线管理员双路穿透**：填入有效管理员 Cookie 自动并发拉取提交记录与后台真实 AC，不依赖公开榜解榜；
  3. **缺结果安全拦截**：若封榜格缺少真实判题结果，自动弹窗预警拦截，避免舞台误滚全红假 WA。
- **双向格式兼容**：支持导出筛选后的标准 ICPC Tools `.ndjson`、XCPCIO (`config.json / team.json / run.json`) 与本工具离线包 `.json`。

### 3. 教室机免安装直播大屏 (`live-screen/`)
- **纯 Windows 零安装**：PowerShell 5.1 内置 `HttpListener` 本地反代 + 单文件 `index.html`，自动调起 Edge/Chrome `--app --start-fullscreen` 无地址栏纯净全屏，并支持牛客 HTTP `Date` 服务端时钟自动校准。
- **赛前欢迎屏 ↔ 赛中直播榜自动切换**：
  - 赛前展示赛事标题、倒计时、比赛链接与邀请码（按 `L` 键在「检录欢迎卡」与「公布邀请码」间一键切换）；开赛整点自动切入直播榜。
- **零 Cookie 实时滚动提交队列**：
  - 公开赛无需 Cookie 即可拉取实时榜单；当牛客在正式赛进行中对游客隐藏 `status-list`（返回空列表）时，前端**自动切换为榜单增量追踪引擎**，实时捕捉全站/本校的新 AC、首杀（弹出顶部金色首杀横幅）、新增 WA 与 `FROZEN ?` 提交并滑入右侧队列播报。
- **客户端封榜防剧透护盾**：即便误在公开大屏填写了管理员 Cookie，封榜时段也会自动本地遮蔽封榜后过题与提交结果，绝不剧透。

---

## 自定义配置（校徽 / 队员名单 / 座位表）

本开源仓库不含任何特定高校或个人数据，你可以通过以下方式快速定制为你本校的专属赛事版本：

1. **自定义校徽与主办方徽标**：
   - 桌面滚榜工具：将主办方 PNG 放入 `logos/brand/`，将参赛学校校徽放入 `logos/organizations/<学校全称>/logo.png`（详见 `logos/README.md`）。
   - 教室机直播大屏：将徽标 PNG 与可选二维码 `qr.png` 放入 `live-screen/logos/`（详见 `live-screen/logos/README.md`）。
2. **自定义队员名单（颁奖大屏自动展示队员姓名）**：
   - 复制 `data/roster.example.json` 为 `data/roster.json`（直播大屏可同步放一份至 `live-screen/roster.json`），按实际队伍与队员修改即可。
3. **自定义座位表**：
   - 复制 `data/seats.example.csv` 为 `data/seats.csv`，或在发气球工具内直接点击「编辑座位表」可视化维护。

> 所有本地配置文件（`data/*settings*.json`、`data/roster.json`、`data/seats.csv`、`live-screen/config.json` 及 Cookie）均已加入 `.gitignore`，防止误提交敏感信息。

---

## 实测适配的牛客竞赛接口说明

| 用途 | 接口路径 | 说明 |
| :--- | :--- | :--- |
| 比赛元数据 | `GET https://ac.nowcoder.com/acm/contest/{id}` | 解析赛程 `startTime` / `endTime` / `rankFrozenMinute` |
| 题目列表 | `GET https://ac.nowcoder.com/acm/contest/problem-list` | 获取题号与题目标题 |
| 实时榜单 | `GET https://ac.nowcoder.com/acm-heavy/acm/contest/real-time-rank-data` | **`limit=0` 必填**，支持 `onlyContestRank=true` 与 `searchUserName` |
| 实时提交记录 | `GET https://ac.nowcoder.com/acm-heavy/acm/contest/status-list` | 管理员登录态下可分页拉取全量提交用于精准还原封榜 WA/AC |
| 管理员报名名单 | `GET https://ac.nowcoder.com/acm/contest/admin/participants/list` | 通过 `subjectId` 关联 `uid` 补全报名学校（内置 180s 缓存防限流） |
| 官方气球接口 | `GET https://www.nowcoder.com/problem/tracker/acm/submission/list` | 同步官方 `balloonSent` 状态与封榜期真实 AC |

---

## 快捷键速查

### 滚榜与颁奖工具 (`resolver/`)
- **鼠标左键 / `Space` / `→` / `Enter` / `f`**：下一步揭晓 / 颁奖下一张
- **鼠标右键 / `←` / `BackSpace` / `b`**：撤销上一步 / 颁奖上一张
- **`PageDown` / `PageUp` / 滚轮**：翻页（颁奖模式下兼容无线翻页笔切换下一位/上一位）
- **`W`**：开启/退出全屏颁奖大屏 ｜ **`F11`**：纯净全屏 ｜ **`D` / `Tab`**：隐藏/显示底栏
- **`A`**：自动滚榜/自动轮播 ｜ **`+` / `-`**：调速 ｜ **`0` / `r`**：重置 ｜ **`End`**：一键终榜

### 教室机直播大屏 (`live-screen/`)
- **`1` / `2`**：切换赛前欢迎屏 / 实时直播榜 ｜ **`L`**：隐藏/公布比赛邀请码
- **`F`**：切换本校筛选 / 全站总榜 ｜ **`M`**：模拟演示模式 ｜ **`S`**：设置面板 ｜ **双击顶栏**：全屏切换

---

## 运行测试

```bash
# Python 单元测试（核心解析、筛选、发气球去重、滚榜与 CLICS NDJSON 往返）
python tests/test_core.py

# 教室机直播大屏一键自检（Windows PowerShell）
powershell -ExecutionPolicy Bypass -File live-screen/self_test.ps1
```

---

## 免责声明与开源协议

- 本项目仅作为高校算法竞赛现场组织（发气球、公开榜单大屏展示、赛后滚榜颁奖）的辅助工具，不提供任何绕过权限或作弊功能；使用管理员功能时请妥善保管个人 Cookie 并在封榜期间遵守赛事保密规范。
- 本项目基于 [MIT License](LICENSE) 开源，欢迎高校 ACM 集训队与竞赛组织者 Fork、定制与提交 PR！

---

## English Overview

**Nowcoder XCPC Toolkit** is an open-source onsite contest toolkit for **Nowcoder (牛客竞赛)** ACM / ICPC / CCPC collegiate and multi-university programming contests, supporting fine-grained filtering by **school (exact / prefix / contains)** and **team/handle prefix**:

1. **Desktop Balloon Dispatcher (`balloon/`)** — Python + CustomTkinter. Monitors accepted submissions in real time, enforces strict `(uid, problem_id)` deduplication with atomic JSON persistence, distinguishes global & school First Blood, supports 13+ problem balloon palettes, editable seating charts (CSV import/export), optional admin freeze-passthrough, and printable HTML dispatch sheets.
2. **ICPC Tools 2.6 Resolver & Award Ceremony (`resolver/`)** — Python + CustomTkinter + Pillow. High-contrast ICPC Tools Resolver 2.6 stage with 60FPS FLIP animations, adaptive pagination, full-screen award ceremony (individual spotlights + tier summaries + Honor Roll with presenter remote support), and bidirectional CLICS `.ndjson` & XCPCIO import/export.
3. **Zero-Install Regional Broadcast Live Screen (`live-screen/`)** — Pure built-in Windows PowerShell 5.1 + single-file HTML5 (no Python/Node required). Launches Edge/Chrome in borderless fullscreen with pre-contest countdown & toggleable invite-code card, ICPC Live v3 scoreboard + scrolling submission queue, zero-cookie rank-delta feed fallback, and client-side freeze anti-spoiler protection.

### Quick Start (EN)
- Desktop tools: `pip install -r requirements.txt`, then run `python balloon/run_balloon.py` or `python resolver/run_resolver.py` (all tools include offline demo mode).
- Classroom broadcast screen (Windows 10/11): double-click `live-screen/start_live_screen.bat` and press `S` to configure contest ID, title, invite code, and school filter.
- License: [MIT License](LICENSE).
