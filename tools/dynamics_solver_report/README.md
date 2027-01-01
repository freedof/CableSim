# freedof CableSim · Dynamics Solver Report

通用结果可视化与验证报告工具。当前只依赖 Python 标准库，读取 solver 输出目录并生成一个自包含 `report.html`。

## 输入

使用可调抗压的 `-bilinear` 单元时，张力曲线只显示拉力。曲线为零不等于没有受压；须从对应结果 CSV 的 `axial_force_N` 查看有符号轴力（N，负值为压）。旧工况的输出约定不变。

`PlatformPose` 报告沿用规定运动拖点；红色缆口标记跟随当前输出帧的第 0 个节点。`case.json` 中的 `tow_point_position` 是导缆口的初始世界位置，不是平台参考点或之后每帧的缆口位置。

结果元数据中的 `water_bent_release_enabled` 表示已开启水中事件并选择等张力拆边，不是对旧输入字段的回显。收缆事件的 `last_retrieval_merge=water-projected` 表示通过了可选的共线湿缆试算；近端、远端和合并张力，以及缆体/水动量和动能的事件差值仍使用已有历史字段。

启用渐进网格后，配置摘要中的 `fairlead_mesh` 和末态 `summary.json` 的 `fairlead_window_splits/merges` 是可选字段；它们是窗口内维护计数，不等于穿过导缆口的节点数。报告仍读取实际节点坐标，不按配置的 `ds` 重建均匀网格。

最小输入文件集合：

```text
case.json
summary.json
line.csv
edges.csv
```

这些文件由 `dynamics_solver_run_case` 生成。

收放缆结果若输出 `node_id`，数值检查会验证末态和每一帧的 ID 是不重复的非负整数。报告按帧内序号连接节点，不按 ID 重新排序。旧文件无该列时跳过此项；检查通过不代表材料质点回到原位。

新版本 `summary.json` 另含 `run_status/completed/run_message`。报告将 `failed` 或 `incomplete` 的运行完成检查标为失败，但允许查看最后已接受的部分结果以便排障；不能把可播放视为计算完成。旧输出没有这些字段时仍兼容读取。

如果输出目录中同时存在下列历史文件，报告会自动启用瞬态播放：

```text
summary_history.csv
nodes_history.csv
edges_history.csv
```

历史文件由 `dynamics_solver_run_case --history-interval N` 生成，并包含 `t=0` 初始帧。

## 使用

```powershell
python tools\dynamics_solver_report\render_report.py `
  --input work\dynamics_solver_cpp\run_case_check\out_current_0p5_100s `
  --output work\dynamics_solver_cpp\run_case_check\out_current_0p5_100s\report.html
```

## 当前能力

报告默认以中文打开。缆形和当前帧读数下方是全宽时程图；“横轴范围”可从完整时段切换为当前帧附近的时间窗，两张图同步缩放。F09 连续放缆报告还可用“释放窗口”直接切换到某次释放的毫秒级前后对照。局部图只连已保存的帧，窗口内只有一帧时只画点。可切换立体、侧视、俯视和缆口局部视角，逐帧定位；沿缆分布、收放时程、参数与数值检查按需展开。原始 JSON 和数据目录名保留原文。静态输出只显示末态，不补造历史帧。

轴向与弯曲模型的回放分两张图：首段轴向张力取边 0 的 `tension`；缆口节点的弯曲恢复力取节点 0 的 `bending_force`（合力大小），不是导缆口总反力。若同时记录三个弯曲力分量，还可选“垂直首边的分量大小”：在每帧扣除弯曲力沿当时首边方向的投影，再取大小。两图共用帧和事件时刻，纵轴独立，单位均为 N。没有弯曲力记录时不补零作图。

F09 的圆弧缆回放把同材料细网格张力叠在本方案上；切换方案时保留目标时刻，若没有该帧则选最接近的实际帧并显示实际时间。八组张力颜色使用同一范围，零高程参考面默认关闭，不能据此判断缆是否出水。

- 生成单文件 HTML，离线可打开；
- 3D 线缆中心线查看，支持鼠标旋转和滚轮缩放；
- 有历史 CSV 时显示时间滑块和播放/暂停控制，默认显示第一帧；
- 播放到最终帧时停留 3 秒再循环；
- 动态播放时同步更新 3D 线形、张力/拉伸率/曲率着色和沿弧长曲线；
- `PayoutRetrieval` 工况允许历史帧节点数和边数随释放/回收事件变化，并检查每帧仍满足 `edge_count = node_count - 1`；
- 收放缆工况显示水中参考长度、第一边参考长度、活动节点数和节点释放/回收事件数；单独绘制缆口单元（`edge 0`）张力时间曲线，并提供缆口单元、邻接单元（`edge 1`）和全缆最大张力对比；
- 线段可按 `tension`、`strain` 或 `curvature` 着色；其中 `curvature` 为相邻节点曲率平均值；
- 绘制沿弧长曲线：张力、拉伸率（应变）、曲率、速度、长度误差；
- 显示固定拖点、约束节点、坐标轴、来流方向，可切换 `z=0` 零高程参考面；
- 显示 `case.json` / `summary.json` 摘要；
- 执行基础检查：文件、有限值、边/节点数量、边连接、张力、应变、边长；
- 对固定拓扑历史帧执行数量一致性检查，对动态拓扑执行逐帧连接数量检查，并统一检查时间顺序；
- 固定长度静水工况自动叠加 `T(s)=w(L-s)` 解析张力曲线；动态收放缆工况不使用这一固定长度解析叠加；
- 常量来流工况检查是否收敛、是否所有边保持受拉。

## 边界

8C-1 在已有摘要后追加 `consistent_water_momentum_x/y/z`（kg·m/s）和 `consistent_water_kinetic_energy`（J），仅表示静水一致质量路线的等效水惯性；不计入缆的材料质量或湿重，不代表报告自动检查了缆和水的总能量守恒。

8C-2a 的 `summary.json` 和 `summary_history.csv` 另提供最近事件的 `topology_event_material_mass_jump`（kg）、`topology_event_water_momentum_jump`（差向量的范数，kg·m/s）和 `topology_event_water_kinetic_energy_jump`（有符号，J）。看释放/回收应取事件计数增加的行；未启用水事件时水跳变量填零，并非测得的水收支。

`adaptive-arc` 收缆结果仍按各帧实际节点/边播放。摘要的 `last_retrieval_merge` 和 `last_retrieval_direct_extension`（m）是最近一次事件选择及试算弦的伸长量，不是每帧状态曲线；缺少这些列的旧结果不需转换。

回收事件可用 `output.retrieval_history_window_s` 保存局部高频帧。摘要 CSV/JSON 的 `retrieval_near_tension`、`retrieval_far_tension` 和 `retrieval_merged_tension` 是最近一次回收的同刻快照，不是三条连续张力曲线；当前帧应读 `fairlead_tension` 或边历史，窗口间没有保存帧时勿推断中间响应。

8A-4 闭环算例仍可用原有帧播放。控制器信号请查 `summary_history.csv`：`fairlead_tension` 是当前接受帧的首边实际张力，`control_sample_tension` 是最近一次反馈采样值，`control_speed_command` 是控制周期末的速度目标。不要将控制采样数当作机械步数，也不要把所有缩短的接受步都解释为节点释放：求解器还会对齐控制周期和速度换向。

放缆拆分策略可在输入 JSON 中选择。报告继续按列名读取节点、边和摘要历史；附加的 `release_split_result`、位移和三个张力快照不是每一帧的瞬时张力。若仅保存释放附近窗口，非采样时间没有真实帧，不应据此判断全程峰值。

应变率兼容映射的配置项和三个 `topology_event_*strain_rate*` 字段为可选扩展；报告仍按既有节点、边和张力历史读取，不会把应变率自动转换成张力或修改几何。材料输运路线另输出事件材料动量/动能跳变及连续动量/能量收支误差；旧混合速度的动量字段保留，不应直接当作物理冲量。当前 3D 报告没有专门绘制这些事件应变率和守恒曲线，需查阅 `summary_history.csv` 和 `events.csv`。`material_balance_available=false` 时连续收支未启用；能够读取报告不等于物理正确性验证。

这个工具不调用 C++ solver 内部类，不改变求解器核心。它只依赖输出协议。后续可继续扩展多线、接触、6DOF、事件标记和多工况对比。
