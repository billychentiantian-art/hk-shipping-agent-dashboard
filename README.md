# 香港远洋船代市场份额与加油锚地动态看板（WIO SHIPPING 专属）

本项目自动对接**香港海事处（Marine Department）**官方开放数据 XML 接口，聚焦**香港远洋船舶（Ocean-Going Vessels）**及**锚地加油/短停市场**，通过定时抓取去重沉淀历史数据，生成直观的交互式 HTML 汇报看板。

## 一、立即本地查看（零配置）

1. 直接双击打开 `docs/index.html` 即可查看已抓好的最新真实数据。
2. 每次汇报前想刷新最新数据，双击运行 `一键更新并打开看板.bat`（或终端执行 `python scripts/fetch_mardep.py`），会自动拉取海事处最新 XML 并追加沉淀到历史库。

## 二、3 分钟免费部署成“全自动更新在线网址”（推荐发给老板）

部署到 GitHub Pages 后，系统将**每 6 小时自动抓取一次香港海事处官网**（每天香港时间 02:15、08:15、14:15、20:15），无需开电脑，老板手机/电脑点开固定链接就能看最新市场份额！

1. 在 GitHub 上新建一个仓库（例如 `hk-shipping-agent-dashboard`，可设为 Public 免费使用 GitHub Pages）。
2. 将本文件夹全部文件推送到该仓库的 `main` 分支：
   ```bash
   git init
   git add .
   git commit -m "init: HK MARDEP shipping agent dashboard"
   git branch -M main
   git remote add origin https://github.com/<你的用户名>/hk-shipping-agent-dashboard.git
   git push -u origin main
   ```
3. 在 GitHub 仓库页面开启 **Pages**：
   - 点击 **Settings** → 左侧 **Pages**
   - **Source** 选 `Deploy from a branch`，Branch 选 `main`，目录选 **`/docs`**，点击 **Save**。
   - 等待约 1 分钟，即可获得永久访问链接：`https://<你的用户名>.github.io/hk-shipping-agent-dashboard/`
4. 确认 **Actions** 自动更新已开启：
   - 点击仓库顶部的 **Actions** → 选中 **Auto Update Hong Kong MARDEP Vessel Data** → 可点击右侧 **Run workflow** 手动测试一次。

## 三、目录说明

- `scripts/fetch_mardep.py`：核心抓取与去重分析脚本（纯 Python 标准库，零外部依赖）
- `docs/index.html`：交互式数据看板（支持一键切换加油锚地/非班轮/全港口径、点击柱条钻取竞品、一键导出 Excel）
- `docs/data.js` & `docs/data.json`：前端数据文件（由脚本自动更新）
- `data/history_calls.json`：持续积累的远洋船历史靠港数据库
- `data/hk_shipping_agents_calls.csv`：可直接用 Excel 打开的原始明细表（UTF-8 BOM）
- `.github/workflows/update-mardep.yml`：GitHub Actions 每 6 小时自动定时任务
