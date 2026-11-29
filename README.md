# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/handover.py  批量移交、半径更正、剖面送审接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/section_handover.py  区段移交单纳入/幂等/退回规则
│   ├── app/services/profile_review.py    送审受理里程、覆盖冲突、待核清单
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
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探测线 | 测线编号、所属项目、起止里程、有效半径、资料可复核 |
| 区段移交单 | `section_handover` | 区段移交单 | 移交批次、测线编号、起止里程、有效半径、处理资料 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 约定

- 全部模块共享前端工作台和一套资源路由。各模块的业务规则位于 `backend/app/services/`。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 物探测线 → 区段移交 → 剖面送审

物探测线处理完成后，通过 `POST /api/section_handover/batch` 批量移交给剖面编绘，
每张区段移交单携带测线起止里程、有效半径和处理资料。规则：

- 只有本剖面所属工程、状态为“已处理”的正式测线可纳入；备注提到的其他工程测线
  仅作参照，登记时直接拒收（返回在 `拒收` 列表）。
- 同一批次同一条测线重复提交只写入一批候选记录（返回在 `重复` 列表）。
- 后到测线更正有效半径走 `POST /api/section_handover/{id}/correct-radius`，
  并同步回写测线；交叠段后到测线优先，不重复计算。
- 剖面送审 `POST /api/profile_section/{id}/submit-review` 关联移交单，响应同时返回
  `可受理里程`、`覆盖冲突`（可引用 / 只可出其余部分 / 需要重新核对）和 `待核清单`。
- 同一地面区段在已提交/已审核剖面中只有一份生效解释，重复引用的里程不受理。
- 处理资料不可复核的区段进入待核清单、回到物探处理；重新处理后再次送审即可引用新结果。
