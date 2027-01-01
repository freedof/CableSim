# freedof CableSim 第三方依赖与分发范围

以下针对源码发行。原创代码、示例配置、原创文档和[工作台截图](media/workbench.png)、[SVG 动画](media/seabed.svg)、[MP4 视频](media/seabed.mp4)采用 Apache-2.0，见 [LICENSE](../LICENSE) 和 [NOTICE](../NOTICE)。

上述授权不替代第三方许可。截图中图标的署名见[第三方声明](../THIRD_PARTY_NOTICES.txt)。视频内嵌的 sRGB 色彩配置保留原有的 Google Inc. 2016 标记。

源码不内置已编译的求解器、浏览器依赖包、Python 环境、数据库、模型、代理服务器或容器镜像。
下表中的范围是安装约束，具体版本以目标环境安装记录为准，不表示把第三方代码改为 Apache-2.0。

## 网页构建

[入口](../tools/dynamics_solver_web_viewer/vendor.js)与 [npm 锁文件](../tools/dynamics_solver_web_viewer/package-lock.json)确定打包范围。
以下四个包进入浏览器，完整上游声明在 [THIRD_PARTY_NOTICES.txt](../THIRD_PARTY_NOTICES.txt)。

| 包 | 版本 | 许可与用途 |
| --- | --- | --- |
| [fflate](https://www.npmjs.com/package/fflate/v/0.8.4) | 0.8.4 | MIT，压缩包 |
| [jsonc-parser](https://www.npmjs.com/package/jsonc-parser/v/3.3.1) | 3.3.1 | MIT，配置解析 |
| [lucide](https://www.npmjs.com/package/lucide/v/0.468.0) | 0.468.0 | ISC，图标；[上游许可](https://github.com/lucide-icons/lucide/blob/0.468.0/LICENSE)同时标注了 [Feather](https://github.com/feathericons/feather/blob/v4.29.2/LICENSE) 的 MIT 来源，按 Lucide 随附的署名保留 |
| [three](https://www.npmjs.com/package/three/v/0.169.0) | 0.169.0 | MIT，三维数学 |

在前端目录执行 `npm ci`、`npm run build`。构建时校验安装包与许可原文；
`publish_frontend.py` 输出 LICENSE.txt、NOTICE.txt、THIRD_PARTY_NOTICES.txt，分发时与网页一起保留。
[esbuild](https://github.com/evanw/esbuild/blob/v0.25.12/LICENSE.md) 0.25.12 及其平台包（MIT）仅用于构建。

## 单独安装

| 环节 | 组件及许可来源 |
| --- | --- |
| 求解器、报告 | C++17 标准库与编译器、[CMake/CTest](https://cmake.org/licensing/)（BSD-3-Clause）、[Python](https://docs.python.org/3/license.html) 标准库（PSF 等）。命令行算例无需工作台。 |
| 工作台 | [Node.js](https://github.com/nodejs/node/blob/main/LICENSE)（MIT 及随附组件）、[MySQL Community Server](https://www.mysql.com/about/legal/licensing/)（GPLv2，独立数据库服务）、[PyMySQL](https://pypi.org/project/PyMySQL/) 带 rsa 扩展 ≥1.1.2、<2（MIT），[cryptography](https://cryptography.io/en/latest/#license)（Apache-2.0 OR BSD-3-Clause，登录依赖及模型配置）。见 [MySQL 安装清单](../tools/dynamics_solver_backend/requirements-mysql.txt)。 |
| 工具协议 | [jsonschema](https://pypi.org/project/jsonschema/) ≥4.18、<5（MIT），见[安装清单](../tools/dynamics_solver_agent/requirements-protocol.txt)。 |
| 可选助手 | [OpenCode 1.19.6](https://github.com/anomalyco/opencode/blob/v1.19.6/LICENSE)（MIT，独立进程），[MCP Python SDK 1.30.0](https://pypi.org/project/mcp/1.30.0/)（MIT）、[pywin32 312](https://pypi.org/project/pywin32/312/)（PSF，仅 Windows），安装清单见[工作台部署](workbench-deployment.md)。MCP 环境还使用 [httpx](https://www.python-httpx.org/)、[Starlette](https://www.starlette.io/)、[Uvicorn](https://www.uvicorn.org/)（均为 BSD-3-Clause）。外部模型接口另行配置，按服务提供方条款使用。 |
| Compose 本机构建 | Docker Engine 与 Compose 由用户提供。本地构建从 Python 和 Node.js 的 Debian Bookworm 基础镜像安装依赖、编译求解器并打包前端，另使用 MySQL 和 [Caddy](https://github.com/caddyserver/caddy/blob/master/LICENSE)（Apache-2.0）镜像。镜像摘要见公开版构建文件。源码包不分发容器镜像。 |
| 对照验证 | [MoorDyn-C 2.7.2](https://pypi.org/project/moordyn/2.7.2/)（上游标注 BSD），仅在[交叉对照](../tools/f14_moordyn/README.md)中单独安装；不链接进本项目求解器。 |
| 部分绘图与端到端测试 | [NumPy](https://numpy.org/doc/stable/license.html)（BSD-3-Clause）、[Matplotlib](https://matplotlib.org/stable/project/license.html)（Matplotlib 许可，基于 PSF）、[Playwright](https://github.com/microsoft/playwright-python/blob/main/LICENSE)（Apache-2.0，浏览器另计）。 |

助手插件依赖独立于前端。源码提供 `plugin/package.json` 与 `plugin/package-lock.json`，不附带 npm 模块或已安装的压缩包。插件与 SDK 固定为 1.19.6（MIT）。锁定的传递依赖按各包原许可使用，包括 MIT、ISC、Apache-2.0 及 json-schema 的 AFL-2.1 或 BSD-3-Clause 双许可。部署时核对锁文件的许可、来源、完整性与安装结果，保留安装包中的许可文件。未启用可选原生加速模块。升级插件、SDK 或覆盖版本时须重新审计并验证工具调用。

本清单不是二进制或镜像的许可清单。若另行制作可分发安装包，应从目标环境导出完整依赖树（含传递依赖和平台组件），逐项核对所带文件、随附许可及其他分发条件。升级依赖时同步更新本表、锁文件和浏览器许可原文。
