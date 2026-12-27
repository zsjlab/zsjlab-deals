# zsjlab-deals · 全品类羊毛收集站（中英双语版）

零密钥、零第三方依赖、纯 Python 3.12 标准库的公开羊毛与福利聚合站，每 4 小时通过 GitHub Actions 自动抓取 **38 个公开源**并增量翻译为中文，输出纯静态页面到 `deploy` 分支供 Cloudflare Pages 托管（`deals.zsjlab.com`）。

## 架构特点
- **零密钥 / 零 Cookie / 零代理**：不存储任何账号凭据、API Key 或私有配置。
- **7 大频道 × 5 种形态**：AI/算力、VPS/云、社区线报、App/软件、游戏喜加一、书/课限免、数码日用；全量收录不删帖，真假自判。
- **增量中文翻译缓存**：通过 `wool_translate.py` 仅翻译新增英文条目并缓存于 SQLite（中文原帖直接跳过），主标题中文显示、下方保留原文对照，支持中英双语搜索与屏蔽词。
- **X (Twitter) 快捷直搜条**：点击跳转你本地已登录浏览器直搜实时羊毛。
- **本地状态持久化**：静态站收藏 / 已看 / 忽略 / 屏蔽词保存在浏览器 `localStorage`；实时自托管模式（`wool_server.py`）保存在 SQLite。

## 文件说明
- `sources.json`：38 个实测可用公开源清单（增删源直接编辑此文件）
- `wool_store.py`：SQLite WAL 数据层（去重合并、收藏/已看、保星修剪、双语检索）
- `wool_translate.py`：免密钥批量增量中文翻译器（带断行错位兜底与重试）
- `wool_collect.py`：并发多协议采集器（Atom / RSS / GamerPower JSON / Epic JSON）
- `wool_ui.py`：双模式暗黑交互工作台（零外链、纯 DOM `textContent` 防 XSS）
- `wool_server.py`：自托管 HTTP 服务与静态页构建入口（`--build-static`）
- `.github/workflows/update-deals.yml`：每 4 小时自动构建并推送单提交 `deploy` 分支

## 部署到 Cloudflare Pages（`deals.zsjlab.com`）
1. 在 GitHub 创建空仓库 `zsjlab/zsjlab-deals` 并推送 `main` 分支：
   ```powershell
   git remote add origin https://github.com/zsjlab/zsjlab-deals.git
   git push -u origin main
   ```
2. 触发一次 Actions（`main` 推送后自动运行）生成 `deploy` 分支。
3. 在 Cloudflare Pages 新建项目关联 `zsjlab/zsjlab-deals`：
   - **Production branch**：`deploy`
   - **Build command**：留空
   - **Build output directory**：`/`
   - 绑定自定义域名：`deals.zsjlab.com`
