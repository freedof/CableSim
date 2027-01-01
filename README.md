# freedof CableSim

**水下缆索动力学求解器与三维仿真工作台** · C++17 · [Apache 2.0](LICENSE) · [English](README.en.md)

CableSim 用于计算水下缆索在水流、拖点运动和收放过程中的形态与受力。你可以用 JSON 定义工况，在本地运行求解器并生成离线三维报告，也可以在 Web 工作台中建模、回放和对比多组结果。

[快速开始](#quick-start) · [算例库](#examples) · [数值验证](#validation) · [工作台](#workbench) · [开发文档](#development)

![10 米缆索在横流中从左向右摆动，左图显示缆形和末端轨迹，右图同步显示末端到海床的距离](docs/media/seabed.svg)

**横流中的触底与离床**　10 m 缆索的一端固定，另一端随 1.25 m/s 的横流摆动。左图虚线是自由端轨迹，右图阴影标出了末端有法向接触力的采样时段（5.26–6.81 s）。动画按计算得到的节点位置绘制。

[查看 30 秒触底慢放（MP4）](docs/media/seabed.mp4) · [查看工况参数](examples/seabed.json) · [复算并检查触底时刻](examples/README.md#seabed)

<a id="quick-start"></a>
## 快速开始

先算一根上端固定、下端自由的 10 m 竖缆。水流沿 X 轴正向流动，流速为 0.5 m/s。算例用 20 个单元模拟前 5 s 的运动，记录缆形和张力。

以下步骤使用 **CMake 3.26**、支持 **C++17** 的编译器和 **Python 3.8**。求解器独立运行，报告工具只用 Python 标准库。这个例子无需数据库、账号或大模型服务。

在仓库根目录打开 **Windows PowerShell**。以下命令使用 Visual Studio 2019 的 C++ 工具链。使用其他版本时，请把生成器名称换成 `cmake --help` 列出的对应版本。

```powershell
cmake -S work/dynamics_solver_cpp -B build/quickstart -G "Visual Studio 16 2019" -A x64
cmake --build build/quickstart --config Release --target dynamics_solver_run_case --parallel 4

$solver = ".\build\quickstart\Release\dynamics_solver_run_case.exe"
& $solver --case-config examples/vertical/flow.json --output build/flow
python tools/dynamics_solver_report/render_report.py --input build/flow --output build/flow/report.html
Invoke-Item build/flow/report.html
```

打开报告，观察自由端如何向下游偏移。也可以直接读 `build/flow/summary_history.csv` 中的 `fairlead_tension`，它表示固定端旁第一段缆的轴向张力。

| 核对项 | 本例参考值 |
| --- | ---: |
| 计算步数 / 保存帧数 | 5,000 / 501 |
| 保存帧中的首段最大张力 | 19.8288 N，出现在 0.20 s |
| 5 s 时的首段张力 | 11.9627 N |
| 5 s 时的自由端坐标 (X, Y, Z) | (1.90912, 0, −9.48703) m |

每 10 个计算步保存一帧。要检查峰值对时间步的敏感性，可以把步长减半，保持相同的保存间隔。[对比横流、静水、静力初始化和时间步加密四组结果 →](examples/README.md)

<a id="examples"></a>
## 算例库

| 想研究的问题 | 模型与方法 | 可复算示例 |
| --- | --- | --- |
| 为什么静水中的缆索也会出现启动张力峰值？ | 静力平衡初始化与直接起算 | [10 m 竖缆](examples/README.md#vertical) |
| 船体转向、升沉时，导缆口如何运动？ | 由平台位姿和安装偏移计算边界运动 | [平台运动](work/dynamics_solver_cpp/cases/f05_platform_pose/README.md) |
| 收放时增删节点会怎样影响张力和动量？ | 动态拓扑、状态重映射、事件前后对照 | [放缆、停缆、回收、保持](work/dynamics_solver_cpp/cases/f02_uniform_current/three-node-hold-cycle.md) |
| 相邻两点同时贴床时，哪一点先滑动？ | 法向接触、静动摩擦与切向冲量耦合 | [两点黏滑](work/dynamics_solver_cpp/cases/f08_normal_contact/adjacent-stick-slip.md) |
| 拉伸刚度随应变变化时，如何计算轴向力？ | 分段线性力–应变曲线、非线性 IMEX 迭代 | [材料模型与输入](work/dynamics_solver_cpp/README.md) |

内核支持集中质量线、轴向与含弯曲的离散弹性杆模型，以及二次杆单元。轴向隐显分裂积分使用[块三对角求解器](work/dynamics_solver_cpp/src/time/block_tridiagonal_solver.cpp)。[查看 IMEX 实现](work/dynamics_solver_cpp/src/time/imex_axial.cpp) · [推导与离散方法](docs/拖曳缆IMEX求解器推导.md)

**选型边界**　不同单元支持的水动力、收放与接触组合各有范围。例如平台算例采用给定位姿，未计算缆索反力引起的船体运动。需要同时模拟收放、抗弯和大范围贴床滑动时，请先核对[单元选型与验证范围](docs/element-selection-guide.md)。

<a id="validation"></a>
## 数值验证

算例分别检查静力平衡、接触状态切换、重构前后的物理量变化，并与 MoorDyn-C 2.7.2 做交叉对照。

| 验证问题 | 结果与适用范围 |
| --- | --- |
| [静水平衡](examples/README.md#vertical) | 10 m 竖缆的水中净重为 10 N，静力初始化后支点竖向反力约 10 N，首段张力约 9.75 N。 |
| [摩擦起滑](work/dynamics_solver_cpp/cases/f08_normal_contact/adjacent-stick-slip.md) | 两点贴床算例中，理论起滑时刻为 2.1125 s。步长为 0.25 ms 时，首次报告滑动的步末为 2.1130 s。 |
| [触底峰值](tools/f14_moordyn/README.md) | 另一个 3 m 竖缆算例中，24 段、步长 0.03125 ms 时，CableSim 和 MoorDyn-C 的峰值分别为 0.630255 N 和 0.630727 N。 |

触底算例在同一步长下从 12 段加密到 24 段，CableSim 的峰值仍变化约 29%。两款软件在同一网格下读数接近，尚不足以证明网格收敛。以上为数值验证，工程载荷预测还需要相应的物理实验与标定。

运行默认回归测试前，先构建全部测试目标。外部对标需要另装 MoorDyn，见[复算步骤、完整参数和已知超限项](tools/f14_moordyn/README.md)。外部对标不计入 CTest 通过率。

```powershell
cmake --build build/quickstart --config Release --parallel 4
ctest --test-dir build/quickstart -C Release --output-on-failure -j 4
```

<a id="workbench"></a>
## 三维仿真工作台

![工作台中的竖缆模型、张力曲线与智能助手](docs/media/workbench.png)

工作台支持几何建模、网格与材料配置、工况管理、三维回放和结果对比。可选的 AI 助手可以根据自然语言准备工况、调用求解器并辅助分析。

**公开源码包**：准备 Docker Compose（Linux x86-64 容器）和 Python 3.9+，解压后在含 `compose.yaml` 的根目录操作。Windows 双击 `start.bat`，Linux 执行 `bash start.sh`。首次启动会构建求解器、工作台和独立 MySQL，后续沿用原数据。

首次在私人终端运行 `admin.bat` 或 `bash admin.sh` 领取管理员登录信息。打开 http://127.0.0.1:8765/ ，登录后新建普通账号。智能助手可选，默认关闭。Windows 双击 `assistant.bat`，Linux 执行 `bash assistant.sh`，由管理员启用服务，再配置个人或工作区默认模型。操作范围、测试与备份见[本机部署与数据保留](docs/workbench-deployment.md)。

[工作台使用说明](tools/dynamics_solver_web_viewer/README.md) · [部署指南](docs/workbench-deployment.md) · [独立报告工具](tools/dynamics_solver_report/README.md)

<a id="development"></a>
## 开发文档与反馈

- 从 [DynamicsSolver](work/dynamics_solver_cpp/include/dynamics_solver/dynamics_solver.h) 查看单步推进、状态与诊断接口，或阅读[整体架构](docs/architecture.md)。
- 在 [C++ 工程](work/dynamics_solver_cpp/) 中查看模型、外力装配、积分器和测试。[验证记录](docs/testing.md)列出了具体算例的验收条件。
- 反馈计算问题时，请附可公开的最小 JSON、版本、平台、运行命令和预期结果。涉及收放或接触时，请注明发生时间及输出采样间隔。请勿提交密钥、账号信息或未授权的工程数据。

## 许可证

freedof CableSim 的原创代码、示例配置、原创文档及三份演示素材（[工作台截图](docs/media/workbench.png)、[触底与离床动画](docs/media/seabed.svg)、[演示视频](docs/media/seabed.mp4)）采用 [Apache License 2.0](LICENSE)（SPDX 标识 `Apache-2.0`）。项目署名见 [NOTICE](NOTICE)。

第三方组件沿用各自的许可证。见[依赖、版本和分发范围](docs/dependencies.md)及前端打包组件的[许可全文](THIRD_PARTY_NOTICES.txt)。分发前端资源时，请一并提供这些声明。
