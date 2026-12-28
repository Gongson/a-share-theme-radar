# 热点雷达 · 行业与概念题材量化看板

基于 V1.1《A股行业与概念热点指标字典》的核心 43 项日频指标，把“相对强度、参与广度、成交关注、龙头接力、持续性与拥挤风险”拆开，再用可调权重合成为 Hot。样式沿用原「情绪罗盘」的深色玻璃面板、环形评分卡、热点矩阵与指标卡片语言。

**公网看板：** https://gongson.github.io/a-share-theme-radar/

公网版本由 GitHub Pages 托管，GitHub Actions 每天北京时间 07:00 左右自动使用 Tushare 数据更新并重新部署。

## 快速启动

环境：Node.js 24+；数据管线需要 Python 3 + `numpy`。

```powershell
cd D:\AI工作区\DSH\自上而下量化看板\theme-radar
node server.mjs
# 打开 http://127.0.0.1:8790/
```

也支持 `npm run start`（无第三方运行时依赖）。

服务读取 `data/dashboard.json`，并在首页注入同一份快照。浏览器里的互动调整都在客户端重算，不回写服务器。

## 当前真实快照

- 数据源：Tushare Pro 10000 积分档。
- 数据截至：**2026-12-28**；历史 260 个交易日（2025-12-03 → 2026-12-28）。
- 观察池：概念题材 462 个、申万一级 31 个、申万二级 131 个（按最新完整快照计数）。
- 概念：东方财富 `dc_index` / `dc_member`；最近 25 个交易日使用每日成分快照。
- 行业：`index_member_all` 的纳入/剔除日期重建时点成分（PIT）。
- 本次抓取：1565 次调用、0 次重试、约 235 秒；缓存约 51 MB（`data/cache/raw_snapshot.pkl.gz`）。
- 核心指标：第 1–6 类 43 项；Hot、确认条件、状态分类与拥挤风险 C 均可计算。
- 新闻层：V1.1 第 7 类 12 项暂为预留，不进入 Hot 或看板计算。

## 数据管线

Token 只从 `.env` 或环境变量读取，不写入代码、前端或日志：

```powershell
# 在 theme-radar 或上一级工作区放置 .env：
# TUSHARE_TOKEN=...

$py = "C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
$env:PYTHONUTF8 = "1"
& $py pipeline\fetch_raw.py --days 260 --recent 25
& $py pipeline\compute_dashboard.py
```

- `fetch_raw.py` 默认按北京时间 21:00 判断截止日，并验证最近候选交易日确实有日线数据；也可以 `--asof YYYYMMDD`。
- 原始缓存不进入版本库（`.gitignore` 已忽略 `data/cache/`）。
- 计算脚本只读取本地缓存并写出 `data/dashboard.json`，不调用 Tushare。
- 抓取后刷新页面即可；如果服务已运行，页面右上角刷新按钮会重读 `dashboard.json`。

## GitHub Pages 自动更新

### 已配置的运行方式

- 仓库：公开仓库 `Gongson/a-share-theme-radar`。
- 工作流：`.github/workflows/daily-pages.yml`。
- 定时：`23:00 UTC`，即次日北京时间 **07:00**（GitHub Actions cron 使用 UTC；服务器不实行夏令时）。
- 手动：`Actions → Daily theme radar → Run workflow`；向 `main` 推送 `pipeline/`、`public/` 等代码变更时也会自动部署。
- Secret：`TUSHARE_TOKEN`。抓取步骤只通过环境变量读取，不写入代码、前端、报告或日志。
- Pages：`Settings → Pages → Build and deployment → Source` 使用 **GitHub Actions**。

每次运行依次执行：

1. `fetch_raw.py`：抓取 260 个交易日行情、行业/概念成分、涨跌停和资金流等原始快照。
2. `compute_dashboard.py`：计算 43 项指标、Hot、确认条件、状态与拥挤风险 C。
3. `build_static.py`：导出自包含静态看板和每日 Markdown 报告。
4. 提交 `reports/latest.md` 与 `reports/archive/<交易日>.md`，保持定时工作流活跃。
5. 上传 Pages artifact 并部署。任何一次抓取、计算或构建失败时不会用不完整数据覆盖线上站点。

部署产物位于 `dist/`，不提交到仓库：

- `index.html`：内联 CSS、JS 与当前快照的完整静态页面。
- `dashboard.json`：可直接下载的当前快照。
- `.nojekyll`：关闭 Jekyll 处理。

为什么日报提交到仓库而不是提交每日 `dashboard.json`：当前快照约 7.5 MB，逐日提交会让仓库快速膨胀。因此 Pages 每次从 Actions artifact 发布最新数据，仓库只保留体积很小的日报与归档。定时工作流每天产生一次提交，可避免公开仓库因 60 天无活动而被 GitHub 暂停 schedule。

数据更新说明：北京时间 21:00 前运行时，默认截止日取前一自然日；管线随后检查最近候选交易日的日线数据并回退，因此周一早晨、周末和节假日会自然沿用上一个交易日。GitHub 的定时任务可能有几分钟的排队延迟；公网看板的刷新按钮会重新载入已发布快照，真正的重抓由 Actions 完成。

### 从零复现部署

1. 在 GitHub 新建公开仓库 `a-share-theme-radar`。
2. 在仓库 `Settings → Secrets and variables → Actions` 新建 `TUSHARE_TOKEN`。
3. 在 `Settings → Pages` 把 Source 设为 **GitHub Actions**。
4. 将本项目推送到 `main`，或在 `Actions → Daily theme radar` 手动运行一次。
5. 等待 `build` 与 `deploy` 两个 job 变绿后访问 `https://<用户名>.github.io/a-share-theme-radar/`。

如果修改仓库名或启用自定义域名，同步修改 `build_static.py` 的 `DEFAULT_SITE_URL` 和工作流中的 `PUBLIC_SITE_URL`，否则报告里的在线看板链接会指向旧地址。

## 观察池与口径

### 行业

- 申万一级 / 二级均在各自观察池内计算 Q 分位。
- 使用 `index_member_all` 的 `in_date / out_date` 重建每日时点成分；最新行业分类为当前成分。

### 概念题材

- 用东方财富概念板块 `dc_index`（idx_type=概念板块）构建概念池，`dc_member` 获取最近 25 个交易日每日成分。
- 剔除明显的行情筛选器、持仓统计、纯风格标签与选股事件标签（例如“昨日首板、百日新高、基金重仓、破净、微盘、红利股、久不分红、定增股、控制权变更”等），保留产业、政策、技术、事件和新兴主题。
- 按当前成分交集/并集 Jaccard ≥ 0.5 聚类；默认只显示主题簇主，`只看主题簇主` 可以关闭以查看同簇子题。
- 有效成分数 < 8 的概念不进入计算池；窄基（<10）会带有“窄基”提示。

### 基准与 P_vhist

- 主基准：全 A 等权（沪深，不含北交所）。
- `E^adj` 用全 A 自由流通市值加权基准近似，**不是**严格的行业/风格匹配基准。
- 行业 P_vhist 使用 PIT 成员的 250 日成交占比历史。
- 概念 P_vhist 的 250 日历史采用**当前成分回看**（成分漂移限制）；最近 25 日 E5 / 排名与其他分项使用每日成分快照。这一点在页面数据状态中写明。

### 其他

- 样本包含 ST；ST 只在 `limit_list_d` 涨停/炸板统计中不提供（Tushare 接口特性），其他广度指标包含 ST。
- 未单独剔除上市首日。
- 大单分类来自 `moneyflow`，是数据商算法分类，仅作辅助。
- 新闻层未接入：Tushare 10000 档不包含外部新闻、公告、研报权限；V1.1 的四项控制（事件去重、来源可信度、交易日对齐、去重求和与标准化）已在指标字典中定义，看板中只有预留说明与静态口径，不展示伪造的新闻数值。

## 交互调整

- 观察池：概念题材 / 申万一级 / 申万二级。
- 权重预设：V1.1 默认、强度优先、广度优先、成交优先、题材短线。
- 五维权重滑杆：实时归一化并重算 Hot、排名、确认状态、矩阵与热度前列。
- 确认门槛滑杆：S^R / S^B / S^A / S^P，以及 C 拥挤警戒线；确认条件还固定检查 E^−k、N^+ 与量价配合。
- 过滤：只显示确认热点、只看主题簇主、只看可靠样本、最小有效成分、搜索。
- 排序与展示：按 Hot、各分项、5日超额或 C 排序；Top 10–100 或全部。
- 联动：点击排行榜、热度前列或矩阵气泡，更新焦点卡、6 个环形评分、焦点龙头、20 日 E5 轨迹与指标明细。

“恢复 V1.1 默认”会重置权重、门槛与过滤条件，但保留当前观察池类型。

## 页面结构

1. 总览：当前焦点、六个环形评分、所选标的摘要。
2. 热点榜：参数实验室 + 可排序排行榜。
3. 热点矩阵：S^R × S^B 二维气泡图、热度前列、焦点龙头、20 日相对强度轨迹。
4. 指标明细：按六类展示所选标的适用的 36（行业）或 43（题材）项指标。
5. 方法：口径、确认规则、限制与数据状态。

## 文件

```text
theme-radar/
├─ server.mjs                    零依赖本地 HTTP 服务
├─ package.json                  npm run start
├─ .github/workflows/
│  └─ daily-pages.yml            每日 07:00 抓取、计算并部署 Pages
├─ pipeline/
│  ├─ fetch_raw.py               Tushare 抓取与原始缓存
│  ├─ compute_dashboard.py       43 项指标、Hot/确认/状态/指标卡片
│  └─ build_static.py            单文件静态导出与每日报告
├─ public/
│  ├─ index.html
│  ├─ styles.css
│  └─ app.js
├─ data/
│  ├─ dashboard.json             前端快照（生成，不入库）
│  └─ cache/raw_snapshot.pkl.gz  本地原始缓存（不入库）
├─ reports/
│  ├─ latest.md                  每日报告（由 Actions 提交）
│  └─ archive/<交易日>.md        历史报告
├─ dist/                         Pages 产物（生成，不入库）
└─ README.md
```

## 免责声明

仅用于市场情绪、行业轮动与概念题材结构的量化研究，不构成投资建议、荐股或收益承诺。所有阈值、权重与状态判断均应独立复核。
