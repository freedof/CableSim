# 架构设计

本文介绍浏览器、工作台服务、计算任务和 C++ 求解器之间的数据流与职责边界。

按具体工况选择内力模型，见[四种单元选型说明](element-selection-guide.md)，其中区分了正式入口、专项验证和未支持的组合。

## 浏览器与服务器的分工

浏览器负责建模、确认操作和回放结果，服务端负责配置校验、计算和数据管理。计算临时目录和长期文件存储相互独立。可选计算池通过执行网关传送输入并接收结果，浏览器通过 HTTP 查询任务并用 SSE 订阅进度。参见[工作台部署](workbench-deployment.md)。

可选的后台计划由受管助手服务推进。MySQL 保存审批和执行回执。助手通过工作台业务接口提交操作，计算由服务端调度。执行身份和可用工具由服务端确定，浏览器不持有后台执行凭据。

```text
多个用户的浏览器（输入、确认、三维与曲线展示）
    │ HTTPS：工程编号、版本、任务、结果查询
    ▼
后端 API（可多实例）─── 助手（可关闭，与人工操作共用业务接口）
    │
    ├── 身份、工程授权、任务和调度 ── MySQL
    └── 配置、求解、结果分析和报告 ── 服务器文件存储
                   │
             计算池：执行端 A / B / … 各自启动 C++ 求解器
```

例如用户在电脑 A 提交一组湿缆算例后关机，服务器继续完成已受理的计算。用户在电脑 B 登录，按权限找到同一个任务，查看缆口张力曲线。两台电脑都不需要安装求解器、挂载服务器目录或下载整份历史文件。

- **MySQL 管理关系和状态。** 如谁能看这个工程、一次计算用了哪个版本、有哪些可用结果。**服务器磁盘保存文件内容。** 如 `case.json`、输入附件、运行快照、原始 CSV、日志和报告。两者通过稳定编号、文件清单和摘要关联。
- **求解器接口不变。** 后台执行进程准备独立目录，调用原 C++ 程序并核对产物。用户身份、数据库连接、队列、模型密钥和网络协议都不进入求解器或 `case.json`。
- **管理服务和计算服务器分开。** 一个任务队列服务多个用户和多台计算服务器。先用一个执行端验证，再接入第二台验收并发和掉线。各机临时盘只供计算；正式文件进入所有授权服务可访问的统一存储。多人访问与多机计算分别验收，现有本机入口不直接对外开放。

部署前请分别核对数据库访问权限、求解器路径和服务端工作区。

## 分层路线

当前 C++ 工程采用以下分层：

```text
apps / CLI
  -> DynamicsSolver
  -> SimulationState + SolverCase
  -> Topology / PropertyField / BoundaryCondition / EnvironmentField
  -> ForceAssembler + InternalModel
  -> TimeIntegrator
  -> Diagnostics + ResultWriter
```

核心原则是：调度、状态、物理模型、时间推进、边界条件、环境采样和输出协议彼此解耦。

## 主要目录

```text
work/dynamics_solver_cpp/
  include/dynamics_solver/core      基础类型、状态、配置、诊断
  include/dynamics_solver/model     拓扑、属性场、内部模型
  include/dynamics_solver/physics   环境场、边界条件、外力模型
  include/dynamics_solver/time      时间积分策略
  include/dynamics_solver/io        CSV/JSON 输出
  src/                              上述接口实现
  apps/                             demo 和参数化运行入口
  tests/                            CTest 测试和验证入口
```

辅助目录：

```text
tools/dynamics_solver_report/       通用 3D HTML 报告工具
tools/dynamics_solver_backend/      工程、任务与结果服务
tools/dynamics_solver_web_viewer/   浏览器界面和 HTTP 入口
tools/dynamics_solver_assistant/    可选智能助手
examples/                          可复算的入门配置
docs/                              选型、推导和验证说明
```

## 模块职责

| 模块 | 职责 | 不应负责 |
| --- | --- | --- |
| `DynamicsSolver` | 生命周期、单步调度、模块编排 | 具体力公式、文件格式细节 |
| `SimulationState` | 求解器内部状态，接近 SoA 的节点/边数组 | 输入解析、业务展示 |
| `SolverCase` | 策略枚举和运行参数 | 单步计算细节 |
| `LineTopology` | 节点/边连接、固定长度、未来 active length | 水动力公式、时间积分 |
| `PropertyField` | 按节点/边/弧长提供 EA、质量、湿重、Cd 等属性 | 外力装配 |
| `EnvironmentField` | 静水、常量流、未来剖面流/网格流采样 | Morison 公式 |
| `BoundaryCondition` | 固定拖点、未来规定运动/6DOF/收放缆约束 | 线缆内力模型 |
| `ForceAssembler` | 外力统一装配 | 推进时间、修改拓扑 |
| `InternalModel` | 轴向、未来弯曲/扭转/约束内力 | 环境采样、输出文件 |
| `TimeIntegrator` | 显式、半隐式、IMEX 轴向隐式或未来隐式推进 | 物理项归属判断 |
| `ResultWriter` | 输出 `case/line/edges/summary/history` 文件 | 求解器状态演化 |

## 当前策略状态

项目面向水下缆索动力学，可计算静水悬垂、均匀流拖曳、给定拖点运动、放缆与回收、平面或网格海床接触及摩擦，输出缆形和张力等时程。并非任意组合都支持：以[求解入口](../work/dynamics_solver_cpp/apps/run_case.cpp)和[组合验证记录](solver-verification-roadmap.md)为准。项目能力、某个算例实际开启的功能、助手本轮可调用的工具是三件不同的事。

## 缆索单元与适用工况

按 `model.element` 分四种基础模型。前三种是直线段，整根缆可以通过多段转折而下垂；第四种通过独立 JSON 入口求解曲线。详见[单元选型说明](element-selection-guide.md)。

| 基础模型 | 适用问题 | 限制 |
| --- | --- | --- |
| `centerline-lumped` 集中质量线 | 固定长度、静水悬垂或定常来流下的整体缆形和拖点张力基线 | 无抗弯内力；名称不限制只能用集中质量 |
| `der-axial` 纯轴向 DER | 轴向受力为主的拖曳、规定速度的湿缆收放 | 无抗弯内力；贴床时动态拆合仅有受限组合 |
| `der-axial-bending` 带弯曲 DER | 由相邻直段转角计算抗弯力，适合局部弯曲、端弯矩、跨沟和海床接触；已验证开阔水域规定速度湿缆收放 | 需非零 EI 才有抗弯力；不等于支持弯曲收放同时贴床 |
| `quadratic-rod` 二次曲线杆 | 跨内弯曲与张力分布；正式湿缆入口为固定缆口、定长静水、无海床 | 静水湿缆往返属专项验证，不是通用动态收放入口 |

四种基础模型均有 `-bilinear` 抗压变体，不另算基础类型。只受拉不保证松弛区保长。完整截面扭转、预留的 DerFull 和 CosseratRod 不属已实现单元。

**湿缆收放的入口与证据**分开看。正式入口可以只支持特定条件；“专项验证”指需使用专用试验入口，不是指验证算例数量少。下表只描述湿缆收放，不能用它给整个单元定性。

| 基础模型 | 湿缆收放入口 | 已验证的例子及边界 |
| --- | --- | --- |
| `centerline-lumped` | 正式入口 | [0.02 m/s 均匀流、停缆 30 s 的往返](../work/dynamics_solver_cpp/cases/f02_uniform_current/centerline-mass-cycle.md)使用抗压变体，对比集中与一致质量；不含海床 |
| `der-axial` | 正式入口 | [0.3 m/s 均匀流、规定速度、无海床三放三收](../work/dynamics_solver_cpp/cases/f02_uniform_current/three-node-hold-cycle.md)；不据此外推有流贴床 |
| `der-axial-bending` | 正式入口 | [EI>0、开阔水域、规定速度收放](../work/dynamics_solver_cpp/cases/f02_uniform_current/der-bending-wet-cycle.md)，等张力释放，直接回收转角不超过 2°；不含贴床或渐变网格 |
| `quadratic-rod` | 专项验证 | [静水三放三收](../work/dynamics_solver_cpp/cases/f18_wet_pair/three.md)使用专用试验入口，水中参考长度为 3 → 4.35 → 3 m；没有有流往返的验证依据 |

**定长湿缆是另一条路线。** 二次曲线杆的正式湿缆入口限固定缆口、固定长度、静水、无海床。[3 m 静水卸载](../work/dynamics_solver_cpp/cases/f18_fixed_wet/README.md)使用抗压变体，只改变末端牵引，不收放缆。定长指水中参考长度不变，缆仍可变形。上表专项往返的起止长度虽然一样，中途放出了 1.35 m，不能套用定长入口的限制或把它当成定长算例。

## 质量离散与轴向本构

[F25-3c.2 分段轴向材料](testing.md#f25-3c2)：`LineProperty` 保存常数 EA 或共享的只读拉力表。均质线直接用基础属性；固定分段线按原长在初始化时生成边到材料段的映射，常数段读 `edge_EA`，曲线段在当前应变处查力、切线和储能。试算与回滚共享不可变绑定，不依赖空间坐标或上次命中的区间。非线性 IMEX 按当前轴向力和材料切线装配刚度；带弯曲 DER 仍使用原来的 EI 与铰点算法。曲线不支持单次线性化或半隐式欧拉。

[F25-3c.3 定长二次曲线杆](testing.md#f25-3c3)：二次杆复用同一不可变曲线和逐点材料响应，但仍用控制点隐式迭代，不借用直线单元的刚度矩阵。对每跨或查询子区间先检查两端伸长比和内部最小切线，再按松紧和材料斜率变化划分积分区间。控制点内力、储能和跨平均力共用这套积分。只有新曲线路径会对越界试探回退，原数值 EA、弯曲项和水动力积分不变。

质量离散决定怎样算惯性。直线模型的 `model.mass_discretization` 可选 `lumped`（集中到节点）或 `consistent`（相邻节点惯性联立），受积分器及收放路线约束。二次杆定长湿缆要求一致质量。附加质量是水的惯性贡献，不是另一种缆索单元。

轴向本构决定拉压响应。四种基础模型加 `-bilinear` 后用 `model.compression_ratio` 设置抗压与抗拉刚度比，0 只受拉，1 拉压等刚度。它不是最小长度约束，也不改变 EI。二次杆的 `model.axial_strain` 支持两点拟合 `two-point-linear`、逐点 `pointwise`、线性投影 `linear-projection`；这是应变算法，具体可用性依入口而定。

## 时间积分选项

直线单元主入口的 `model.integrator` 有 `semi-implicit-euler`（半隐式欧拉，基础步进）和 `imex-axial`（轴向刚度隐式处理，常规路线弯曲力显式装配）。二者不是单元类型。规定材料输运等组合要求 IMEX。二次杆使用独立推进流程，不能直接套用直线单元的积分器菜单。步长和输出间隔不同，稳定步进也不代表精度已验证。

直线缆的“求解与输出 → 历史输出 → 输出间隔”对应 `output.history_interval`，是非负整数，单位是已接受步，不是秒。0 关闭常规间隔输出；事件窗口可能另有输出。等步长时常规帧间隔为步数乘以 `time.dt`，实际帧以记录的时间戳为准。不要为了调节保存频率改变积分步长。[面板名称](../tools/dynamics_solver_contracts/case_schema.js) · [表单定义](../tools/dynamics_solver_contracts/case_fields.js) · [输出逻辑](../work/dynamics_solver_cpp/apps/run_case.cpp)

## 外载荷与水环境选项

直线缆可施加节点集中力（N）、按弧长区间的分布力（N/m）及节点弹簧阻尼连接。集中力和分布力支持随时间缩放，如斜坡、正弦。分布力默认距口固定，`reference=material` 则随材料移动。湿重、切向及法向水阻、附加质量和线性阻尼是独立物理项。支持静水与均匀定常流。二次杆定长湿缆支持物理末端集中力，不支持照搬直线缆的任意节点和分布载荷。

节点弹簧的 `rest_length` 是独立于缆材原长的非负长度，缺省为 0。弹性项沿锚点到节点的连线，受拉时指向锚点、受压时背离锚点；阻尼项仍按完整相对速度计算。时间函数同时缩放两项。实际装配与外载荷诊断共用 `addSpringDamperForces`。

## 拖点与海床边界选项

直线缆拖点可固定或给定运动，如匀速、简谐、CSV 轨迹，或由给定平台位姿与安装偏移计算导缆口运动（`platform-pose`），不反求船体运动。连接可用铰接或施加端弯矩，后者须有抗弯能力。平面或网格海床可提供法向接触与切向粘滑摩擦。固定长度贴床验证不能直接外推到收放过程中在接触区增删节点。

## 轴向隐式积分

第四阶段进入可拉伸 DER-compatible 轴向模型 + IMEX 轴向隐式时间推进：

```text
element model: DerAxial
integrator:    ImexAxial
stiff part:    轴向拉伸内力和轴向刚度块
soft part:     湿重、Morison 阻力、线性阻尼；4B 的 DER 弯曲力作为显式柔项接入，后续接触也仍作为显式柔项接入
solver:        3x3 块三对角 Thomas 求解
```

这一阶段不采用 XPBD 作为主路径，也不施加不可伸长约束。线缆保持可拉伸，张力来自轴向应变 `EA * strain` 或对应的通用内力/隐式残差诊断。4B 使用 `DerAxialBendingModel` 增加 `EI`、DER 曲率二元组和显式弯曲内力，但隐式矩阵仍只装配轴向刚度块。XPBD 仅保留为未来可微仿真或 embodied 场景的可能升级出口。
4B 输出节点级 `bending_fx/y/z` 和 `bending_force` 作为显式弯曲内力诊断；它不进入隐式块三对角矩阵。

## 收放缆拓扑事件与时间步

湿缆还可显式选择 `retrieval_merge_policy: "direct-2deg"`。在同材料、节点可删除的前提下，直接按两条有向切线的三维转角判定：不超过 2° 删点，超过则拒绝。保留材料动量的速度映射、参考长度与质量检查，并记录张力及结构/附加水的动量和动能跳变；不做收支试合边。本策略与旧的共线试算互斥，不影响放缆或窗口内的可选粗化。

湿缆直接回收的 `water_retrieval_trial` 可在严格映射不可用时对同材质、共线受拉的局部单元先试算，复用轴向本构及一致惯性的动量、动能积分。普通步、放缆和默认严格回收不使用此预算；全缆装配、动量复核和失败步回滚仍属于原求解流程。

可选的[导缆口渐进网格](../work/dynamics_solver_cpp/cases/8c_fairlead_mesh/README.md)由收放缆拓扑管理，以当前参考弧长确定局部目标边长，仅在缆口事件时维护近端窗口，不改变远端材料节点或 IMEX/水动力模型。尺寸选择不能覆盖形态、附件或已有的湿缆回收保护。

`LineTopology` 可以建议当前接受步的实际步长，但不直接调用积分器，也不修改内力、水动力、接触或边界条件模型。统一调度顺序为：

```text
LineTopology::recommendedStepSize
  -> LineTopology::updateActiveSet
  -> BoundaryCondition / PropertyField / ForceAssembler
  -> TimeIntegrator(actual_dt)
  -> contact correction
  -> LineTopology::finalizeStep
  -> diagnostics
```

连续的第一边参考长度变化在 `updateActiveSet` 中完成；节点释放或回收等离散事件延迟到接受子步末端，由 `finalizeStep` 执行。这样拓扑事件发生在明确的时间边界上，其他模块只看到完整且一致的节点/边状态。事件局部子步默认关闭；开启时仅改变统一调度器传给各模块的 `actual_dt`，不改变各物理模块接口和方程。

节点事件发生时，`LineTopology` 只报告事件类型并修改连接关系；`DynamicsSolver` 负责在事件前后通过既有模块重新刷新属性、运动学、质量矩阵、外力和内力。动力残差使用事件前加速度映射到新拓扑后的结果定义，检查节点增删是否改变原有动力状态，而不是把运动中的缆误判为必须满足静力平衡。自由节点的存储加速度在诊断后按新拓扑装配力重新计算，但 IMEX 的下一步仍由位置、速度和统一装配路线推进。

可选的 `TopologyEventStabilizer` 属于时间推进侧的数值过渡模块，不属于物理 `ForceAssembler`。它读取事件后局部映射加速度与力一致加速度的差，去掉质量加权平均分量后形成零合力修正，并在有限轴向往返传播时间内光滑衰减。这样不会把收放缆专用分支写进湿重、水动力、接触、边界条件或单元内力模型；默认关闭时不改变既有算例。

收放缆释放另有默认关闭的 `payout_release_strain_rate_mapping_enabled` 实验选项，补入移动分点坐标的导数，使两条子边继承父边几何应变率。2026-09-06 复核更正：旧的集总动量统计混用了导缆口几何速度和材料速度，其非零跳变量不能直接解释成物理冲量；采用一致的材料速度场积分时，该共线拆边映射保持材料动量和动能。但只修改映射仍不等于修复连续放缆方程。

### 材料输运与一致惯性

F02 的规定速度收放可使用空间均匀且时间恒定的非零流。环境通过 `uniformSteadyCurrent()` 声明流速，必须与配置一致；不可用单点采样推断全域恒定。水动力诊断采用材料速度相对水速，缆本身的动量、外功和入流材料通量仍在地面参考系。一致质量块、首边输运加速度和 IMEX 不变，不包含波浪或时变流体加速度。[F02-1](../work/dynamics_solver_cpp/cases/f02_uniform_current/README.md) 不启用跨点；[F02-2](../work/dynamics_solver_cpp/cases/f02_uniform_current/single-event-pair.md) 显式启用湿缆事件，复用均匀网格的等张力拆边和 `direct-2deg` 合边。[F02-3](../work/dynamics_solver_cpp/cases/f02_uniform_current/three-node-round-trip.md) 核对连续放三收三；[70 s 完整往返](../work/dynamics_solver_cpp/cases/f02_uniform_current/three-node-hold-cycle.md)补验两段停缆，F02 已在上述范围完成。未验证长期多圈，不放行有流的渐变重构、按载荷拆边或恒张力控制。

输入的 `release_split_policy` 独立于时间积分器。默认等张力保持原流程；显式选择按载荷分配时，在 `finalizeStep` 后、属性与边界刷新完毕、事件诊断和加速度重算之前处理。试算沿原父边移动新节点，使用 `assembleCurrentForces` 和同一 `LineInertia` 计算映射加速度的切向残差，不复制湿重、水动力或用户载荷公式。只接受共线、同轴向刚度且两侧受拉的单次拆边；试移越界、松弛或不收敛则保留原映射并记录原因。独立审计工具保留原实验实现作为对照，不链接入主求解器。

默认关闭的 `payout_material_transport_enabled` 将以下改动作为同一路线启用，不叠加事件残差平滑器：

- `LineInertia` 统一提供结构一致质量矩阵、第一移动边的材料输运惯性项，以及相同定义下的材料动量/动能积分。只增加相邻块，保留块三对角结构。
- `PayoutRetrievalTopology` 仍只处理第一边长度、连接关系和事件映射；新节点速度/加速度由移动材料坐标求导，事件后仍统一重装配受力。
- `ImexAxialIntegrator` 在新模式下迭代步末轴向受力和松弛/受拉状态，保留外力显式装配。可单独以 `imex_axial_nonlinear_enabled` 开启该积分改进，或用 `consistent_mass_enabled` 对照质量离散。
- `ForceAssembler` 路线不变。水阻力和线性阻尼在导缆口使用材料速度采样，边界条件仍规定导缆口几何运动；没有把边界运动改成材料流速。
- `DynamicsSolver` 负责事件材料守恒审计，以及外力、约束反力和材料通量共同作用下的连续动量/功率收支。旧混合速度诊断保留，新字段分开输出。

材料输运要求均匀结构线密度、`DerAxial + EI=0 + ImexAxial` 和事件局部子步。旧配置仅支持连续非负放缆；8A-4 显式开启双向输运后，可给定有符号的常值或连续斜坡速度。[F08-1](../work/dynamics_solver_cpp/cases/f08_normal_contact/README.md)只开放静水、固定缆口、无跨点湿缆的平床法向接触。法向罚力仍经 ForceAssembler 进入 IMEX；一致质量块不变，接触净功按接受步独立检查。[F08-2](../work/dynamics_solver_cpp/cases/f08_normal_contact/single-event-pair.md)允许远端保持法向接触时，缆口按等张力释放、direct-2deg 回收；拓扑模块在事件映射前确认受影响节点均在床面以上。[F08-3](../work/dynamics_solver_cpp/cases/f08_normal_contact/single-stick-pair.md)在单个远端材料点接触时使用一致质量矩阵解切向冲量，并按材料节点保留锚点。[F08-4](../work/dynamics_solver_cpp/cases/f08_normal_contact/adjacent-stick-slip.md)在关闭湿缆拓扑事件时允许相邻两点贴床：基于同一质量矩阵联立求两点的粘滑冲量，再统一更新速度和位置。[F08-5](../work/dynamics_solver_cpp/cases/f08_normal_contact/adjacent-stick-events.md)在实际拆合时检查双点均粘着且位于重构区以外，不在普通推进步禁止双点滑动。三个及以上接触点、不相邻双点、双点中有滑动时拆合、重构区触床、事件残差平滑及速度跳变仍不支持。固定长度/零放缆对照必须使用相同的质量离散和积分选项。

8C-1 在静水中开放一致质量附加水惯性，限固定长度或首边连续变长/变短。每条边用当前切向和参考长度构造结构加附加水的方向质量块；一个 IMEX 步内冻结方向，首边的材料加速度修正使用同一张量，不叠加旧的集总附加质量。结构材料收支把附加水惯性反力列为缆的外力，单独报告水的等效动量和动能，不把水当作通过导缆口的缆材料。不是随方向转动的完整势流能量模型，不含流体加速度项。材料输运启用附加质量时，默认在首个节点事件前停止。8C-2a 可显式允许局部同向共线的等张力拆边及等伸长比、材料速度可由两端精确插值的直接合边。事件两侧以相同材料速度场和参考长度重建方向质量块，在同一物理时刻校验结构与附加水的独立收支；不满足则恢复上一接受步。8C-2b 进一步允许在保留既有折角的前提下沿父边等张力插点，仅放宽释放的相邻边共线检查；重算惯性、速度映射和事件收支均沿用前述路线。冻结回收只比较候选，没有放宽动态删点条件。[8C-2b 冻结对照](../work/dynamics_solver_cpp/cases/8c2b_water_corner/README.md)。[8C-2a 范围与验算](../work/dynamics_solver_cpp/cases/8c2a_collinear_water/README.md)。详见 [8C-1 算例](../work/dynamics_solver_cpp/cases/8c1_added_mass/README.md)。

**8A-4 缆口张力控制。** 控制器读取最近一次接受的第一边轴向张力（初次读取初始构型），输出一个控制周期末的目标速度。执行器按限加速度线性过渡到这个速度；各力学子步仍走同一条材料输运、内外力装配和 IMEX 路径，并在控制采样时刻对齐。控制器不对全缆做试算；普通 IMEX 的内部非线性迭代照常工作。控制周期与拆边、合边无关。给定速度和反馈速度不能同时驱动一条缆。

收缆只在第一边达到最小参考长度时合边。保持水中参考长度、保留节点的位置与 ID，以及入口边界条件；按新旧分片线性材料速度积分之差修正首个保留自由节点的速度，使事件本身不增加净材料动量。非共线或非仿射状态下不能据此推断动能、弹性能或局部张力也连续；仍记录事件收支，并拒绝回收带外部附件的节点。

上述为默认 `direct`。可选 `adaptive-arc` 在同一个接受步事件边界检查 AC 弦是否会使受拉的 AB、BC 变为松弛；如有风险，三个等 EA 受拉边、无分布附件且共面时，在局部平面搜索材料分点 Q，保留 AD 两端和两段原路径弧长，尽量减小同一材料点最大位移。Q 替代 B、C 并获得新 ID，其速度通过局部材料动量守恒求得；新参考长度用于下一次事件定位。C 有节点附件、几何退化或不满足适用条件时回退直接合边并记录原因；B 有附件仍拒绝回收。不改变积分器、边界、水动力或放缆拆边。该策略不强制张力或能量连续。

2026-10-28 修复后的推进约定：

- 非线性迭代以相对惯性预测的位移修正为未知量，在局部平移坐标内计算内力。残差容差使用力的量级，不再随绝对空间坐标和 `1/dt^2` 放大；原有单次线性 IMEX 路线不变。
- `DynamicsSolver::step` 保存可复用的公共状态快照。积分器返回失败或模块抛出标准异常时，恢复最后已接受的 `SimulationState` 和诊断，并锁定失败状态。模块私有缓存不承诺回滚，因此禁止在同一对象上重试，须重新创建求解器；尚未实现自动缩步重试。
- 总 `max_steps` 包含手工调用的步数；未到终点就耗尽步数返回失败。时钟采用补偿累加和机器精度级终点对齐，避免浮点累计误差造成假失败。
- 即使上一事件的细化窗口仍然有效，也继续预测下一次节点跨越，并截断实际步长到该事件时刻。CLI 自动步数预算还为事件对齐和细化窗口入口增加余量；用户显式给定的 `max_steps` 不被扩大。
- CLI 对失败返回非零退出码；导出最后已接受的结果，并在 `summary.json` 中明确记录 `run_status/completed/run_message`，末帧历史与最终 CSV 保持一致。报告可读取部分结果供排障，但将运行完成检查标为失败。

材料输运的守恒检查见[复算脚本](../work/dynamics_solver_cpp/scripts/check_8a3_material_transport.py)。此路线不更改张力本构，不锁定单元长度，也不通过额外阻尼压低峰值；它仍是分段直线轴向单元，不是二阶曲线单元。

## 边界条件组合规则

将给定平台位姿和船上安装偏移转换成一个 `TowPointTrajectory`。工厂仍返回给 `PrescribedTowPointBoundary` 使用的轨迹；初始化和每个求解步都用同一套运动定义。位置含旋转后的力臂，速度和加速度取自同一插值的解析导数。力装配、IMEX、材料输运和收放事件没有平台专用分支。不积分平台动力学，也不回传缆力或力矩。见[配置约定和三项对照](../work/dynamics_solver_cpp/cases/f05_platform_pose/README.md)。

### 运动惯性与载荷绑定

- 规定运动边界在 `prepareStepKnownDofs` 中分别提供几何位移和本步平均加速度 `constrained_step_acceleration = (v_next - v_current) / dt`。IMEX 的轴向刚度使用已知位移，一致质量的非对角块使用已知加速度；二者不能混用。步末仍同步轨迹的精确位置、速度和瞬时加速度。线性和非线性 IMEX 均遵守此约定，集总质量的旧运动边界结果保持原路线。
- `SimulationState::node_id` 保存节点身份，初始 ID 等于输入节点编号，释放节点使用新 ID；输入集中力和弹簧的 `node` 始终解析为初始节点身份。节点 0 仍表示几何导缆口，不把它误当作固定材料点。`ForceAssembler` 不判断收放缆工况，只通过状态映射查找施力位置。初始无效编号不会因后续节点增多而自动生效。
- 当前身份映射只解决已有节点附件的跟随，不等于完整的卷筒材料编号/历史恢复。无附件节点可回收；若要回收仍有集中力或弹簧的节点，明确失败并恢复最后接受状态，等待后续定义甲板侧附件模型。不把附件转移到邻点，也不静默删除它。
- 跨节点事件定位不依赖轴向波速是否存在；`EA=0` 时仍按参考长度积分对齐跨越时刻，只是不启用波传播时间细化。释放拆分保留全部暴露长度；非子步旧路线一次跨多个节点时循环拆分，不通过长度上限钳制丢弃材料。

分布力的加载区间可相对缆口固定，也可随材料移动：以初始缆口为材料坐标零点，向自由末端为正。设实际初始和当前在水参考长度为 L₀、L，则原材料位置 s 在当前距口坐标中为 s + (L − L₀)。L₀ 来自实际初态（首边可能短于标称网格），L 取当前参考弧长，不取节点间的变形长度。插入或删除节点不改变材料标记；不以 ID 表示区间边界。固定长度时偏移为零。两种模式均按同一节点代表区间的重叠长度装配并汇总诊断，不改变水动力或时间积分。

### 通用组合约定

进入运动边界、拖点连接和收放缆阶段后，边界条件必须继续保持为运动学约束模块，而不是新的物理力模型。

- `BoundaryCondition` 只规定约束节点的运动状态，例如位置、速度、加速度或释放/约束状态；不计算张力、弯曲力、阻力、湿重或其他物理内力/外力。
- `InternalModel` 只读取当前 `SimulationState` 中的位置、速度和必要材料参数；不判断拖点来自固定约束、规定运动、平台运动还是收放缆。
- `ForceAssembler` 仍是外力统一装配路线；边界条件不能绕过它单独装配流体力、阻尼、重力或浮力。
- `TimeIntegrator` 只尊重 `constrained` 节点集合：约束节点不参与自由未知量求解，或求解后由统一边界步骤重新同步。
- 运动边界必须由统一 step 调度在 step 前后施加，不能让某个积分器单独处理拖点运动，否则会破坏不同积分器之间的一致性。
- 新边界类型必须能够和现有求解路线组合，包括 `CenterlineLumped + SemiImplicitEuler`、`DerAxial + ImexAxial`、`DerAxialBending + ImexAxial`。
- 验证应覆盖固定拖点回归、规定运动拖点轨迹跟随，以及边界条件与不同内力模型/积分器组合后的基本稳定性。

## 拖点连接条件与端部弯曲力矩边界

5B 重新定义为拖点连接条件与端部弯曲力矩边界，不做平台 6DOF / 拖点力臂输入。平台运动输入后续可作为 5A 规定运动拖点边界的上层坐标转换接入；5B 当前优先解决拖点除了平动位置约束之外如何传力、传矩，以及不同单元类型是否支持这些连接能力。

拖点边界需要拆成两个配置维度：

```text
BoundaryConditionKind:
  FixedTowPoint
  PrescribedTowPoint
  CsvTowPoint
  future: PlatformTowPoint

TowConnectionKind:
  Pinned
  AppliedBendingMoment
  future: ClampedTangent
  future: FairleadPulley
```

- `BoundaryCondition` 只回答“拖点怎么动”：约束节点的位置、速度和加速度。固定拖点是独立边界类型，等价于位置常量、速度为零、加速度为零；它不应被塞进能力枚举。
- `TowConnectionModel` 或等价连接模块回答“拖点怎么传力/传矩”：铰接只传力，端部弯曲力矩通过等效节点力施加，未来夹持或导缆器连接再扩展。
- 不应把运动方式和连接方式组合成大枚举，例如 `FixedPinnedTowPoint`、`CsvClampedTowPoint`。正确组合是 `FixedTowPoint + Pinned`、`CsvTowPoint + AppliedBendingMoment` 等。
- 连接载荷应通过 `ForceAssembler` 统一进入右端，不能由某个积分器或边界条件类私自装配。

5B 第一版连接范围：

- `Pinned`：铰接/球铰/万向连接语义，只传递端部力或张力，不传递连接弯矩；可与当前所有已实现路线组合。
- `AppliedBendingMoment`：给定拖点端弯曲力矩，只支持 `DerAxialBending + ImexAxial`；当前节点没有显式转角自由度，因此第一版通过拖点附近节点的等效力偶表达输入弯矩。
- 暂不实现 `ClampedTangent`、绕缆轴扭矩、`FairleadPulley` / 导缆器 / 滑轮连接、平台-缆双向耦合或完整 6DOF 夹持边界。

能力匹配应在求解器创建期完成，不匹配时抛配置错误，不能静默忽略：

```text
BoundaryCapability:
  TranslationalConstraint
  PrescribedKinematics
  AxialTensionOutput
  EndpointBendingMoment
  EndpointTangentConstraint
  EndpointTwistMoment
```

当前能力矩阵：

| 单元/模型 | 固定/运动拖点 | 轴向张力 | 端部弯曲力矩 | 端部切向约束 | 扭矩 |
| --- | --- | --- | --- | --- | --- |
| `CenterlineLumped + SemiImplicitEuler` | 支持 | 支持诊断 | 不支持 | 不支持 | 不支持 |
| `DerAxial + ImexAxial` | 支持 | 支持 | 不支持 | 不支持 | 不支持 |
| `DerAxialBending + ImexAxial` | 支持 | 支持 | 5B 第一版支持 | 暂不支持 | 不支持 |
| future `DerFull` / `CosseratRod` | 支持 | 支持 | 支持 | 支持 | 支持 |

典型匹配规则：

- `FixedTowPoint` 需要 `TranslationalConstraint`。
- `PrescribedTowPoint` / `CsvTowPoint` 需要 `TranslationalConstraint + PrescribedKinematics`。
- `Pinned` 需要端部张力或等效端部力诊断能力。
- `AppliedBendingMoment` 需要 `EndpointBendingMoment`。
- `CenterlineLumped + AppliedBendingMoment` 和 `DerAxial + AppliedBendingMoment` 必须创建期失败；`DerAxialBending + AppliedBendingMoment` 才允许运行。

端部弯曲力矩的第一版表达方式：

```text
sum(f_i) ~= 0
sum((x_i - x_tow) x f_i) ~= M_applied
```

也就是用拖点附近节点的等效节点力表达输入弯矩中的首段法向弯曲分量，并输出有效弯曲分量、恢复力矩和恢复误差。若输入弯矩含有沿缆轴的扭转分量，当前 5B 不表达该分量；后续如果引入完整 DER / Cosserat 截面姿态自由度，再把端部弯矩升级为更自然的截面力矩或夹持边界条件。

5B 输出诊断应至少覆盖：

```text
tow_connection_kind
tow_applied_moment_x/y/z
tow_recovered_moment_x/y/z
tow_moment_error
tow_equivalent_force_norm
```

如需要定位节点级施加情况，可进一步输出拖点附近节点的 `tow_equiv_fx/y/z`。这些字段变化必须同步 `ResultWriter`、报告工具和测试。

## 接触与海床边界

第六阶段 6A 进入接触 / 海床边界。第一版目标是平面海床 `z = seabed_z` 的最小工程闭环，而不是完整接触力学框架。

接触应作为独立物理模块接入，不能写进某个内力模型、时间积分器或特定算例分支：

```text
Environment / BoundaryCondition
  -> 给定流场、拖点和约束节点运动

ForceAssembler
  -> 湿重 / 水动力 / 阻尼
  -> TowConnectionModel
  -> ContactModel / SeabedContact

InternalModel
  -> 轴向张力 / 显式弯曲内力

TimeIntegrator
  -> 按现有路线推进
```

6A/6B/6C 当前范围：

- 支持平面海床 `seabed_z` 和 6B 规则网格数值海床 `seabed_grid_path`。
- 接触检测以节点为单位：当节点 `z < seabed_z` 时认为发生穿透。
- 法向接触力采用罚函数形式：`f_n = k_contact * penetration - c_contact * v_n`，并截断为非负法向支撑。
- 6C 切向摩擦默认关闭；开启后法向接触仍由 `SeabedContactForce` 作为外力装配，切向 stick/slip 在时间步积分和边界同步后的海床接触约束阶段处理。
- 静摩擦 stick 阶段保存节点级切向粘着锚点，使用维持锚点所需等效切向力 `|F_required| <= mu_s * N` 作为保持粘着的判据，并实际修正节点切向位移和速度；超过上限或已有可识别切向滑移时进入动摩擦 slip，slip 阶段按 `mu_k * N` 对切向速度做有限修正。
- 在床面正交基 B 中，用节点逆质量得到切向响应 W = Bᵀ M⁻¹ B。保持锚点和重新粘着分别按位置偏差及待消除的切向速度反求冲量。滑动时在半径 μk N Δt 的冲量圆盘内求最大耗散解；用完整 M⁻¹ 更新速度，以实际切向冲量除以 Δt 输出摩擦力。坡面上冲量无床面法向分量，但各向异性惯性可使速度修正带有法向分量；法向仍由罚力处理，不另加硬约束。
- 接触输出至少包括：接触节点数、最大穿透深度、最大总接触力、最大法向接触力、最大摩擦力、最大切向滑移速度、最大切向驱动力、最大摩擦利用率、stick/slip 节点数和节点级接触力。
- 接触关闭或无穿透时必须对既有算例零影响。

6C 后续摩擦增强待办：

- 当前 stick-slip 第一版采用积分后位置/速度修正表达切向粘着和动摩擦，接触力诊断为等效修正力；尚未把法向接触、轴向隐式残差和摩擦约束放进同一个全耦合互补问题。
- 当前粘着锚点是节点级历史状态，尚未处理接触点在复杂地形上的滞回、滚动接触重定位或单元内部接触采样；若后续需要更严格路径相关粘着，可继续扩展。

6A 需要避免的做法：

- 不要把海床处理写成 `position.z = max(position.z, seabed_z)` 这种静默几何钳位，除非它被明确实现为约束投影方法并输出相应反力诊断。
- 不要在 `InternalModel` 中判断海床，因为海床是外部环境/接触边界，不是线缆自身内力。
- 不要为了单个静水落底算例写特殊分支；接触应能与 `CenterlineLumped`、`DerAxial` 和 `DerAxialBending` 组合。

6A 验证应覆盖：

- 无接触工况回归，证明接触模块关闭或无穿透时不改变旧结果。
- 静水落底工况，检查最大穿透深度受控、接触力非负、缆形态不继续穿透海床。
- 来流 + 海床工况，检查接触区、张力和形态变化合理。
- 报告工具显示接触节点、接触力曲线和海床平面。

## 潜艇绕流与环境场输入

潜艇绕流、尾流和外部 CFD/RANS 数据属于 `EnvironmentField` 的输入来源，不应嵌入线缆内力模型或时间积分器。这里说明接口边界，不代表已实现外部时空流场导入。

- 第一版潜艇影响应拆成两条输入：平台/潜艇运动通过 `BoundaryCondition` 驱动拖点，潜艇平均绕流和尾流修正通过 `EnvironmentField` 改变局部流速。
- RANS 不应与缆求解器强绑定在线耦合。优先使用离线 RANS 计算平均速度场、湍动能和耗散尺度，再通过查表场或低阶尾流模型供 `EnvironmentField.sample(x, t)` 采样。
- 低阶平均尾流模型可先作为工程闭环入口，例如 `SubmarineMeanWakeField` 使用椭球体/回转体参数、速度亏损、尾流宽度和扩散率描述平均流速修正。
- RANS 输出的 `k`、`epsilon` 或 `omega` 可用于构造尾流脉动统计参数，但 RANS 本身不应被解释为真实瞬态涡解析。若需要非定常尾涡校准，应作为 URANS/LES/DES 或试验数据的后续专题。
- 对缆求解器而言，静水、常量流、解析尾流、RANS 查表场和统计扰动都应统一表现为局部流体采样结果。`ForceAssembler` 只根据缆相对流速装配水动力，不判断流场来源。
- 输出协议后续如加入局部流速、相对流速、湍流强度或尾流区域标记，应同步更新 `ResultWriter`、报告工具和测试策略。

## 架构约束

- 新物理项优先通过 `ForceAssembler`、`InternalModel` 或新策略接入。
- 新时间推进方法通过 `TimeIntegrator` 接口接入。
- 新边界输入通过 `BoundaryCondition` 接口接入。
- 新环境采样通过 `EnvironmentField` 接口接入。
- 输出字段变化必须保持 `ResultWriter` 和报告工具同步。
- 验证算例不能在 solver core 中引入特殊物理分支。
