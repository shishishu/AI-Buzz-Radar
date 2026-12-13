# AI Buzz Radar · v2.0

AI Buzz Radar 面向对 Agent 感兴趣的读者。打开首页，先扫三篇官方博客的核心发现；切到「专栏」，可以沿着现场记录和出处读懂一次对谈。[阅读日报](https://shishishu.github.io/radar/#daily) · [进入专栏](https://shishishu.github.io/radar/#column)

## 日报怎样选三篇

每天北京时间 **09:00** 检查 Anthropic 的工程与研究博客、OpenAI 官方博客，以及 Google 和 DeepMind 官方博客中与 Gemini 相关的文章。三家共享三个推荐位，同一家可以同时入选多篇。

1. **找候选。** 读取最近 31 天的官方目录，按原文 URL 去重，找出新出现或目录信息有变化的候选文章。
2. **读原文。** 新增或目录有变化的候选不超过六篇时全部精读，超过六篇时用本地 Codex CLI 粗排，最多精读六篇。同时重新审视窗口内其余未在榜候选，提名最多六篇旧稿，优先精读最能补足主题的一篇，再从余下提名中选一篇探索。探索优先此前未精读或最久未读的文章，同等条件按检查日期抽样。每项替换都要指出它值得取代哪篇、读者能多了解什么，并用原文中的事实说明取舍。
3. **按需更新。** 新旧稿用同一标准评估：对 Agent 开发者的重要性、具体新见解、原文证据及边界、实践价值，以及相对在榜文章的新增视角。有一篇值得换，就只换一篇。当日没有合适的新稿，继续展示现有三篇，首页分别显示最近一次成功检查的日期和上次实际换稿的日期。

卡片按最近一次换稿标记「首次入选」「连续入选」或「再次推荐」，历史包含旧版日报。仅完成例行检查时沿用上次换稿的标记。点击日报配图可在页内查看内嵌原图。卡片默认展示内容摘要，用一小段交代原文的问题、新发现或新思路，以及支撑它的机制或证据，只加粗一处核心发现。延伸思考从文中一个具体发现出发，说明一个值得追问的取舍、开放问题或趋势，并点出哪些观察能帮助判断。展开可读延伸思考和原文；原文有图能解释机制、关系或有意义的对照时，选用一张。数据图应让读者看到摘要数字之外的规律或适用边界。日报默认中文，支持切换英文。[英文日报](https://shishishu.github.io/radar/?lang=en#daily)

订阅源或单篇原文读取失败时，任务先重试一次，再用其余读到的材料继续。首页在检查日期旁显示「部分检查」，选稿记录列出失败的订阅源或原文。所有订阅源均失败时保留上次结果和检查日期，等待例行任务重试。入选稿的配图重试后仍无法取得时，先发布正文，并记录配图错误。

## 专栏怎样做

日报与专栏共用纯白底色、深蓝灰正文、蓝色链接、无衬线字体和正文行距。首页下滑超过一屏后显示回顶按钮，返回时保留当前栏目、语言和卡片展开状态。

专栏按题更新，把分散材料串成可核查的叙述。首篇《姚顺雨回到姚班》从现场板书切入，对照媒体整理的问答、照片和研究材料。正文就近标注出处，来源索引区分原始材料和转载，尚未核实的说法也会说明。[阅读姚顺雨清华对谈](https://shishishu.github.io/radar/yao-tsinghua-2026-11-18-v1.3.html)

专栏可同步为「野生智能体」的公众号与知乎文章。同题沿用同一编号、底稿和封面。[公众号发布目录](doc/wechat-publications.md) · [知乎发布目录](doc/zhihu-publications.md) · [公众号出稿手册](doc/wechat-column-guide.html) · [知乎出稿手册](doc/zhihu-column-guide.html)

## 本地预览与选稿

直接在仓库根目录启动静态预览，即可查看已生成的双标签首页。[打开本地预览](http://127.0.0.1:8765/)

```bash
python3 -m http.server 8765 --bind 127.0.0.1 --directory examples
```

生成日报需要 Python 3.12、uv 和已登录的 Codex CLI。在仓库根目录安装依赖，运行当天检查，再查看选稿记录。

```bash
uv sync --locked --python 3.12
uv run --locked radar edition
uv run --locked radar selection --format markdown
```

首版记录包含 2026 年 12 月 1 日召回的 102 条候选及最终三篇。此后每次完成检查，程序将候选、送审理由和替换决定写到生成主机的 `selection-records/official/YYYY-MM-DD.json`，同目录的 Markdown 记录列出筛选漏斗和取舍。可用 `radar selection --day YYYY-MM-DD` 读取指定日期的记录。[首版选稿记录](editorial/official-start.json) · [筛选规则与提示词](src/ai_buzz_radar/official.py)

## 定时运行与发布

日报 Agent 由 Python 编排采集与发布，Codex 负责编辑判断。架构文档说明组件关系、状态存储、上下文与工具调用。[预览日报 Agent 架构 v1.0](https://htmlpreview.github.io/?https://github.com/shishishu/AI-Buzz-Radar/blob/main/doc/radar-agent-architecture.html)

在生成主机上安装 systemd 用户定时器。主机需要能够运行 Codex CLI，并具备向个人 GitHub Pages 仓库推送的权限。

```bash
.venv/bin/python scripts/install_edition_timer.py
systemctl --user list-timers ai-buzz-radar-edition.timer
journalctl --user -u ai-buzz-radar-edition.service -n 30
```

定时任务先在本地保存选稿结果，再将最近检查日期发布到 GitHub Pages 并校验线上页面。GitHub 连接短暂中断时，发布步骤会重新连接，同日重跑沿用已保存的选稿。日报的「部分检查」可展开查看读取失败的来源或原文数。如果来源在同一天恢复，可运行 `.venv/bin/python scripts/run_scheduled_edition.py --retry-partial` 补查。补查以当天已选稿件为起点。订阅源都已读通时，只补评未读到的原文。上一轮选稿记录保存在 `selection-records/official/revisions/`。只有实际换稿才更新内容日期并生成对应日期页。[定时任务入口](scripts/run_scheduled_edition.py) · [发布与校验](src/ai_buzz_radar/pages.py)

## 版本记录

2026 年 12 月 1 日发布 **Radar v2.0**，首页启用「日报 / 专栏」双标签。同日收录的姚顺雨专题沿用它自己的稿件版本 **v1.3**。[预览从 v0.1 到 v2.0 的版本演进](https://htmlpreview.github.io/?https://github.com/shishishu/AI-Buzz-Radar/blob/main/doc/product-evolution.html)
