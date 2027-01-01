# 数值验证范围

[回归入口](testing.md)覆盖通用模型及输入输出。下列结果分别约束不同问题，不能互相替代：

- [选型边界](element-selection-guide.md)：质量离散、轴向本构、弯曲及其可用组合。
- [平台位姿](../work/dynamics_solver_cpp/cases/f05_platform_pose/README.md)：给定位姿到导缆口运动，不含船体反馈。
- [收放缆](../work/dynamics_solver_cpp/cases/f02_uniform_current/three-node-hold-cycle.md)：给定行程、节点事件和材料输运。
- [海床摩擦](../work/dynamics_solver_cpp/cases/f08_normal_contact/adjacent-stick-slip.md)：相邻贴床节点的黏滑切换。
- [二次杆](../work/dynamics_solver_cpp/cases/f18_wet_pair/three.md)：跨内应变与节点事件。
- [独立软件对比](../tools/f14_moordyn/README.md)：同网格对照和网格加密是两项不同检查，不代替实验验证。
