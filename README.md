# 古籍数字化修复管理平台

图书馆登记古籍、管理修复工序与扫描批次，追踪每册从入库到数字化的全流程。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              23个模块配置（20个业务模块 + 3个子台账）
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/ledger.py    工序交接回执、材料余量、财务回查接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 古籍登记 | `book` | 古籍 | 书名、著者、版本年代 |
| 修复工序 | `restore` | 修复单 | 古籍编号、损坏描述、修复方案、修复师、当前经办人 |
| 工序经办交接 | `restore_handover` | 工序交接单 | 回执号、原经办人、接手人、已完成工作、实际领用、剩余工序 |
| 材料领用 | `material_requisition` | 材料领用单 | 领用单号、经办人、申请/实领/待领金额、实领明细 |
| 材料核销 | `material_writeoff` | 材料核销单 | 核销单号、项目、交接回执号、实领明细、受理/扣款 |
| 纸页检测 | `paper_test` | 检测记录 | 古籍编号、页号、纤维成分 |
| 扫描批次 | `scan_batch` | 扫描批 | 古籍编号、扫描页数、分辨率 |
| 版本比对 | `version_diff` | 比对记录 | 古籍编号、对照版本、异文条数 |
| 库房管理 | `storage` | 库房位置 | 库房编号、架号、层号 |
| 调阅记录 | `lend` | 调阅单 | 古籍编号、调阅人、调阅目的 |
| 专家鉴定 | `expert` | 鉴定单 | 古籍编号、鉴定领域、指派专家 |
| 损坏报告 | `damage` | 损坏记录 | 古籍编号、损坏类型、发现日期 |
| 数字发布 | `publish` | 数字版本 | 古籍编号、文件大小、开放范围 |
| 编目扩展 | `catalog` | 编目条目 | 古籍编号、分类号、主题词 |
| 读者反馈 | `feedback` | 反馈记录 | 古籍编号、反馈内容、反馈人 |
| 经费项目 | `grant` | 项目档案 | 项目编号、项目名称、经费来源、金额 |
| 展览策划 | `exhibit` | 展览活动 | 展览主题、展品数量、开展日期 |
| 保险登记 | `insurance` | 保险单 | 古籍编号、保险公司、保额 |
| 释读记录 | `transcript` | 释读稿 | 古籍编号、原文段落、释读结果 |
| 温湿度监控 | `temp_monitor` | 环境数据 | 库房编号、记录时间、温度 |
| 缩微拍摄 | `microfilm` | 缩微胶卷 | 古籍编号、胶卷编号、拍摄帧数 |
| 装帧修复 | `bind_repair` | 装帧记录 | 古籍编号、装帧类型、修复材料 |
| 应急方案 | `emergency` | 应急记录 | 方案名称、适用场景、演练日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 工序经办交接与材料费用

工序交接、材料领用与核销是修复单/项目下的子台账，随业务产生，
不占用“业务模块”统计口径（`/api/overview` 与 `/api/health` 仍为 20 个模块）。

- 修复单只保存一个修复师；`当前经办人` 初始等于修复师，交接生效后才切换。
- 交接动作：`原经办人确认`/`提交交接申请` → `接手确认` → 生成回执号；
  中断（`中断交接`）后同原经办人、同接手人重复提交复用同一交接单，只生成一次生效回执。
- 一份未完成工序同一时刻只有一个当前经办人；待接手时同一修复单不能再发起其他交接。
- `当前经办` 权限（提交、确认、中断）与 `财务` 权限（受理、扣款）分别核对，
  动作接口可带 `operator` 与 `role`。
- 交接区分已完成工作、实际领用材料与剩余工序。已实领明细、在途核销保持原经办人，
  剩余待领项改由接手人确认实际领用及费用。
- 实领明细一经登记即事实，后手不能改写；核销金额只能等于所选实领明细合计，
  未实领的待领金额不进入核销，同一明细不能重复核销。

专用接口：

| 接口 | 用途 |
| --- | --- |
| `GET /api/repair/{id}/handover-receipt` | 按修复单取交接回执（未生效时返回待办交接单） |
| `GET /api/repair/{id}/materials` | 已完成工作、实际领用、剩余工序分开展示 |
| `GET /api/material/{id}/balance` | 领用单余量、待领确认人与实领明细 |
| `GET /api/material/{id}/finance` | 财务按实领明细回查费用归属与核销记录 |
| `GET /api/material/writeoff/receipt/{回执号}` | 经费项目页按交接回执受理实际材料核销 |
| `GET /api/repair/{id}/finance-view` | 修复单级视图：在途核销、待领责任人、交接历史 |
