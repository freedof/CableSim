# 同一直线单元的湿缆往返：集中质量与一致质量

两组共同输入：`centerline-lumped-bilinear`，受压/受拉刚度比 0.1，EA=10000 N，EI=0；
3 m 水平初始、网格 0.5 m、末端沿 +x 在 0.25 s 内加载至 25 N，湿重 1 N/m；
来流沿 +x 为 0.02 m/s，法向/切向附加质量系数 1/0.25。5 s 放出 1.125 m，
停到 35 s，再用 5 s 收回 1.125 m，继续保持到 70 s，参考长度回到 3 m。
保持的是放缆长度，不是把所有缆节点固定住。

在正式输入的 `model` 内设置 `mass_discretization: "lumped"` 或 `"consistent"`；
不与旧字段 `consistent_mass_enabled` 混填。省略新字段不改变原有输入的质量选择。
主对照使用相同 IMEX 和名义步长 1.25 ms；另跑原半隐式 Euler 作积分器对照。
三组均经历三次释放、三次回收。以下为每 20 个接受步记录一次的 4504 帧读数。

| 计算组 | 缆口采样峰值 | 峰时 | 70 s 缆口张力 | 70 s 最低 z |
| --- | ---: | ---: | ---: | ---: |
| 集中质量 / IMEX | 30.4286 N | 35.4184 s | 25.1552 N | -0.179799 m |
| 一致质量 / IMEX | 30.3975 N | 35.4135 s | 25.1552 N | -0.179799 m |
| 集中质量 / 原半隐式 Euler | 32.8818 N | 4.00783 s | 25.1552 N | -0.179799 m |

主对照逐帧核对步号、时刻、节点和距口参考坐标再比较：同材料节点最大间距
1.320 mm（3.05365 s），缆口张力最大同帧差 0.2158 N（0.15 s），
不同于两组各自峰值之差 0.0311 N。第三组说明积分器也会影响瞬态，不代表实缆真值。

**拆边时怎样读动能：** 拆边保留沿原边的线性材料速度场，但用端点质量求动能，
增加一个端点后离散动能不必相等。第一次拆边，集中质量 / IMEX 的缆体和水动能差分别为
-1.42e-5、-6.37e-5 J；一致质量两项均在 2e-17 J 内。求解器检查重映射前后
同一线性场的积分，并按实际选用的惯性单独记录离散跳量，不把它记成水阻耗能。
回收沿用不超过 2° 的直接合边，本例不主张动能严格守恒，也不据此判断长期多圈精度。

在 `work/dynamics_solver_cpp` 下复现，原始输入与结果按组分目录：

```powershell
python cases/f02_uniform_current/centerline_mass_cycle.py build-msvc/Release/dynamics_solver_run_case.exe run_centerline_mass_cycle_0p02
python cases/f02_uniform_current/report_centerline_mass.py run_centerline_mass_cycle_0p02
```

打开输出目录中的 `report.html`，默认只叠加两组 IMEX 缆形和张力；紫色 Euler 对照可选。
