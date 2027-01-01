# F05-1：由给定船体运动得到导缆口运动

这一步由船带动缆，不由缆反推船的运动。平台参考点可以选在质心，也可以是另一个已知位置，但安装偏移和位姿表必须使用同一个参考点。收放速度仍是材料通过导缆口的速度；船向上抬，不等于绞车把缆收短。

## 怎么输入

在 `case.json` 的 `boundary.tow_point.motion` 指定 `kind: "platform-pose"`。完整输入见[纯平移](translation.json)、[纯转动](rotation.json)和[升沉收放](heave_hold.json)。

- `offset_body`：从平台参考点指向安装点的船体坐标，单位 m，固定在船上。
- `samples[].time`：时间，单位 s。至少两个点，从 0 起严格递增并覆盖计算终点，不做运动外推。
- `samples[].position`：平台参考点在世界坐标中的位置，单位 m，世界 z 向上。
- `samples[].rpy_rad`：右手系横滚、俯仰、偏航角，单位 rad。船体向量转到世界系的次序是先绕 x、再绕 y、最后绕 z。角序列须连续展开；同一角相邻采样点的变化量须小于 π。比如航向从 179° 经过 180° 到 181°，不能输入成 179° 到 −179°。

**怎么算：** 导缆口位置 = 平台参考点位置 + 转到世界坐标的安装偏移。对同一条轨迹求一阶和二阶导数，得到速度和加速度；这样转弯时会自然包含切向速度和向心加速度。平台平移和三个角分别使用自然三次样条，不把欧拉角的变化率直接当作空间角速度。端点的六个输入分量二阶导数为零，**不代表平台在端点静止**。位姿模式不同时接受另一套拖点位置、速度或 CSV 轨迹。

在零时刻按真实缆口位置放置整根缆，并给受约束节点赋缆口速度和加速度；不强行把运动速度赋给所有自由节点。旧的点轨迹输入、收放速度指令和拓扑事件算法不变。

## 三项验证

| 工况 | 独立对照 | 本次 Release 实测 |
| --- | --- | --- |
| 平台只平移，缆长 3 m | 另跑一次旧的匀速拖点，逐步比较所有节点的位置和所有边的张力 | 最大位置差 2.24×10⁻¹⁶ m；最大张力差 0 N |
| 平台参考点不动，仅以 0.3 rad/s 转动 | 对半径 0.60 m 的安装点，逐步查圆弧、切向速度、向心加速度；再把偏移改为零 | 圆弧位置最大误差 2.49×10⁻¹⁶ m 以内；速度 0.18 m/s，加速度 0.054 m/s²；零偏移点不动。全程没有收放材料 |
| [F02 往返](../f02_uniform_current/three-node-hold-cycle.md)叠加周期升沉 | 0.3 m/s 来流，放三、停 30 s、收三、再停 30 s；逐步比对缆口坐标、参考长度、节点身份及事件时刻 | 两个停缆段，缆口升沉峰峰值均为 0.08 m，水中参考长度分别保持 4.125 m 和 3 m；末态材料节点序列复原 |

第三项把全局步长从 1.25 ms 减到 0.625 ms，同时将事件局部步长控制系数减半。全行程参考长度相对规定行程的最大绝对误差分别为 4.02×10⁻¹²、4.33×10⁻¹² m 以内。35–35.5 s 起收窗口的缆口张力峰分别为 33.160、33.176 N，末时分别为 26.16614、26.16613 N。张力是本工况的计算读数，不是独立实缆标定。位姿采样给定的升沉周期为 10 s，样条经过 ±0.04 m，不是假定为解析正弦。

在仓库根目录复算：

```powershell
ctest --test-dir work/dynamics_solver_cpp/build-msvc -C Release -R f05 --output-on-failure
work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe --case-config work/dynamics_solver_cpp/cases/f05_platform_pose/heave_hold.json --output work/dynamics_solver_cpp/run_f05_platform/heave
python tools/dynamics_solver_report/render_report.py --input work/dynamics_solver_cpp/run_f05_platform/heave --output work/dynamics_solver_cpp/run_f05_platform/heave/report.html
```
