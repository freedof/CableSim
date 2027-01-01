# 在本机启动工作台

只运行[命令行算例](../README.md#quick-start)不需要下列服务。
以下只适用于本机全新安装，不用于升级已有数据库或对外提供服务。三种方式任选一种；不要把不同安装的数据库、工作区和密钥混用。

## 方式一：一键启动与日常管理

准备好支持 `--wait` 的 Docker Compose、Linux x86-64 容器及 Python 3.9+（仅标准库）。Windows 使用运行中的 Docker Desktop 和 Windows Python；若找不到 `docker.exe`，脚本改用默认 WSL 发行版内的 Python 和 Docker。Linux 使用有本地 Docker 权限的普通终端。脚本不会安装系统软件、申请管理员权限或启用公网访问。首次构建需要网络和可写的解压目录。

在完整公开源码包的根目录操作。Windows 可直接双击，Linux 不要求 ZIP 保留执行位。

| 操作 | Windows | Linux | 作用 |
| --- | --- | --- | --- |
| 安装或启动 | `start.bat` | `bash start.sh` | 首次自动分配项目名、检查端口、构建并启动；已运行时只检查。无桌面时可加 `--no-open`。 |
| 首次领取密码 | `admin.bat` | `bash admin.sh` | 仅在私人终端查看，安全保存后输入 `OK` 删除初始副本。请勿录屏或转发。 |
| 智能助手 | `assistant.bat` | `bash assistant.sh` | 启停助手、查询和测试模型、更换配置、移除个人设置。可跳过。 |
| 查看状态 | `status.bat` | `bash status.sh` | 检查服务、求解器、登录要求及未完成任务数。 |
| 停止 | `stop.bat` | `bash stop.sh` | 保留数据卷。下次仍用启动脚本。 |
| 备份 | `backup.bat` | `bash backup.sh` | 暂停服务，备份五卷及安装配置，生成 SHA-256 校验文件；原先运行的服务随后恢复。 |
| 应用本地更新 | `update.bat` | `bash update.sh` | 在健康运行的安装上先备份，保留旧应用镜像标签，再从本地源码重新构建并启动。不会拉取项目代码或迁移旧库。 |

浏览器打开脚本输出的本机地址，默认 http://127.0.0.1:8765/ 。首次用 `manager` 登录并创建普通账号。首次启动前可按下文格式指定其他端口。不要修改已绑定的项目名、端口、管理员名或更换 Docker 引擎。不要用脚本接管已有的手动部署。

### 配置智能助手（可选）

默认只构建基础工作台，需要下载前端和后端依赖，但不下载助手主程序、不安装或审计其插件。管理员首次开启时，使用本机 Docker 默认构建器在当前镜像上追加助手和已审核的插件。准备期间仍可手工建模；如下载或审计失败，保留原服务和设置，网络恢复后再试。关闭助手只停用入口，保留已安装的依赖，便于再次开启。

1. 工作台启动后，在部署机的私人终端运行助手脚本。输入**工作台**账号和密码，不是系统或数据库密码。管理员选 3 只启用服务；想同时设置共享模型可直接选 2。仅启停服务会修改本安装的 `CABLESIM_ASSISTANT` 并短暂重启后端。请先保存草稿、结束对话；有未完成计算时拒绝切换。关闭服务不删除模型。
2. 普通用户只管理自己的模型。管理员选 1 也是只改自己的模型。选择“新建或更换”，按供应商和套餐选择地址，或输入完整的 HTTPS Chat Completions 地址。核对地址，填入账号可用的模型 ID。未经授权不要把工程数据交给外部服务。
3. 确认测试后，在隐藏输入框填写 API Key。不要放在命令行、地址、脚本或 `.env`。测试会使用模型额度，要求模型返回一次工具调用，不携带工程。测试通过后在同一会话五分钟内确认保存；拒绝保存或测试失败不替换已有模型。先前已确认的服务开关独立生效。
4. 刷新浏览器，打开“工程与工况 → 我的模型”核对个人设置。问助手“我能访问哪些工程？只查询。”，和当前账号实际工程列表比较。后续改模型不重启。更换地址要提供新密钥。再次运行可复测当前配置，或移除自己的配置；移除后使用工作区默认模型，没有默认模型则不可用。

脚本仅用于可信部署机。不需要把服务器终端或 Docker 权限授予普通用户；其他设备上的用户仍通过工作台页面配置个人模型。网络中断后先查看配置是否已生效，不要反复保存。

维护前请保存草稿、让其他用户退出，并留出足够磁盘空间。未完成计算、状态不明或卷不匹配时不要强行操作。备份位于 `.cablesim/backups/`，包含数据库、工程和敏感凭据，限本机用户访问，请加密保管，不要上传源码仓库。校验摘要不能代替恢复演练。

升级仅适用于明确兼容当前数据格式的源码。在原目录保留 `.env`、`.cablesim/`，先独立备份，再换入核对过的新源码并运行更新。失败时保留现场，检查状态，恢复匹配的源码和设置。请勿清空数据库或使用 `down -v`。不支持自动跨版本回滚。

## 方式二：手动使用 Docker Compose

适用于 Linux x86-64 容器，使用支持 `--wait` 的新版 Docker Compose。Windows 可使用已切换到 Linux 容器的 Docker Desktop。初次构建需要网络连接，以获取基础镜像、编译器和依赖。无需在宿主机单独安装 C++、MySQL、Python 或 Node.js。

在**公开源码包**解压后含 `compose.yaml` 的目录执行：

```bash
docker compose up -d --build --wait
docker compose ps -a
```

`edge`、`db`、`web` 是三个常驻服务。`keys` 和 `setup` 是一次性初始化步骤，退出码 0 表示成功。只有反向代理向宿主机发布回环端口，凭据和数据由本项目独立管理。

**首次登录**：在私人交互终端执行下列命令。默认管理员为 `manager`，随机密码不会出现在启动日志。安全保存后输入 `OK`，删除安装卷中的初始明文副本，登录口令仍然有效。不要录屏、重定向或分享该终端内容。

```bash
docker compose run --rm --no-deps setup admin
```

打开 http://127.0.0.1:8765/ ，使用管理员创建普通账号，再用普通账号建模。若已删除初始副本又遗失密码，请由有主机权限的维护人员使用账号管理工具恢复，不能通过重建数据库找回密码。

### 本地设置

可在首次部署前于同目录创建 `.env`。以下均为默认值，无需填写密码或模型密钥：

```dotenv
COMPOSE_PROJECT_NAME=freedof-cablesim-public
WORKBENCH_PORT=8765
CABLESIM_ADMIN=manager
CABLESIM_ASSISTANT=0
```

- 项目名决定卷的归属，应保持不变。测试第二套环境时，另取未使用的项目名和端口。端口取 1024 至 65535，避开 2019、3306 和 8080。管理员名仅首次有效。
- 智能助手默认关闭。手动部署时，先确认任务空闲并备份，在 `.env` 中将 `CABLESIM_ASSISTANT` 设为 1，再执行 `docker compose up -d --build --wait`。仅重启旧容器不会安装助手。构建失败时将开关改回 0，再按原配置启动。部署不会代填账号或密钥。当前使用本地任务调度，不包括多机计算池和依赖计算池的后台计划。
- 修改端口前确认无排队和运行任务，先用原配置执行 `docker compose down`，再修改并启动。日常停用用 `docker compose stop`，再启动用 `docker compose up -d --wait`。不要使用 `down -v` 或清理数据卷。

### 数据与排障

同一项目重复启动会核对已有工作区，不重置账号，不自动迁移旧库。停写、确认无在途任务并停服后，成套备份以下五个命名卷及本地配置；恢复时同时还原同一时刻的五个卷。不要单独还原数据库或换用空目录。

| 卷 | 用途 |
| --- | --- |
| mysql_data | 账号、权限、任务、草稿和工程索引 |
| app_data | 工程文件、结果、模型密钥与临时工作目录 |
| mysql_config | 建库凭据和初始化 SQL，仅数据库和凭据生成服务使用 |
| setup_config | 安装账号及首次登录资料，工作台不可读取 |
| app_config | 日常数据库账号凭据，不含建表权限 |

先运行 `docker compose ps -a`，必要时查看 `docker compose logs --tail 50 keys setup web`。凭据缺失、工作区不匹配、初始化中断时，停止并核对项目名、卷和备份。不要删卷重试。不要将日志、数据库、卷、安装目录中的本机配置提交到公开仓库。

## 方式三：Windows 或 Linux 原生运行

以下为 Windows PowerShell 和 [Linux Bash](#linux) 步骤。使用独立 Python 3.13 虚拟环境、Node.js 22 或 24、MySQL 8、已构建的 Release 求解器。
所有命令在源码根目录执行；依赖范围见[第三方依赖](dependencies.md)。

## 1. 构建网页

```powershell
npm.cmd --prefix tools/dynamics_solver_web_viewer ci
npm.cmd --prefix tools/dynamics_solver_web_viewer run build
python -m pip install -r tools/dynamics_solver_backend/requirements-mysql.txt
python -m pip install -r tools/dynamics_solver_agent/requirements-protocol.txt
$env:WORKBENCH_SOLVER_EXE = (Resolve-Path build/quickstart/Release/dynamics_solver_run_case.exe).Path
```

## 2. 新建空库和文件目录

请数据库管理员先创建独立的空库和库内专用账号。初始化需要 SELECT、INSERT、UPDATE、DELETE、CREATE、REFERENCES、ALTER；日常账号只保留所需数据操作权限。
不要使用已有数据库、已有文件目录或把密码写进脚本。连接到非回环地址时还要配置可信 CA。

```powershell
$env:CABLESIM_HOME = Join-Path $env:LOCALAPPDATA "CableSim/demo"
$env:WORKBENCH_MYSQL_HOST = "127.0.0.1"
$env:WORKBENCH_MYSQL_PORT = "3306"
$env:WORKBENCH_MYSQL_DATABASE = "cablesim_demo"
$login = Get-Credential -Message "新建空库的专用账号"
$env:WORKBENCH_MYSQL_USER = $login.UserName
$env:WORKBENCH_MYSQL_PASSWORD = $login.GetNetworkCredential().Password
Remove-Item Env:WORKBENCH_USER_ID -ErrorAction SilentlyContinue
```

仅首次执行 `init`，按提示设置新工作台管理员密码。首次安装包含登录、草稿、记忆和个人技能表。再次启动前恢复环境变量，复用原库和工作区。

```powershell
python setup_cablesim.py init
```

## 3. 启动

```powershell
python setup_cablesim.py check
python setup_cablesim.py start
```

浏览器打开终端显示的本机地址（默认 http://127.0.0.1:8765/ ），登录后在账号管理中新建普通账号。用普通账号完成[首个工况](../tools/dynamics_solver_web_viewer/README.md)。请同时备份数据库、工作区与单独保存的模型密钥目录。退出后关闭终端以清除会话环境。

<a id="linux"></a>
## Linux 单机启动

在源码根目录、普通用户环境下，按第 2 节要求先准备独立空库与专用账号。以下示例使用 Bash、Python 3.13、CMake、GCC、Node.js 和已启动的 MySQL 8，替换数据库名称与用户名。不要把管理员口令写进命令行。

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r tools/dynamics_solver_backend/requirements-mysql.txt -r tools/dynamics_solver_agent/requirements-protocol.txt
npm --prefix tools/dynamics_solver_web_viewer ci
npm --prefix tools/dynamics_solver_web_viewer run build
cmake -S work/dynamics_solver_cpp -B build/quickstart -DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE="$VIRTUAL_ENV/bin/python"
cmake --build build/quickstart --parallel 4
ctest --test-dir build/quickstart --output-on-failure -j 4
export WORKBENCH_SOLVER_EXE="$PWD/build/quickstart/dynamics_solver_run_case"
export WORKBENCH_DB=mysql WORKBENCH_MYSQL_HOST=127.0.0.1 WORKBENCH_MYSQL_PORT=3306
export WORKBENCH_MYSQL_DATABASE=cablesim_demo WORKBENCH_MYSQL_USER=cablesim_demo
read -rsp 'MySQL password: ' WORKBENCH_MYSQL_PASSWORD
echo
export WORKBENCH_MYSQL_PASSWORD
export CABLESIM_HOME="$HOME/CableSim/demo"
unset WORKBENCH_USER_ID
```

首次建站执行第一条命令。日常启动只执行后两条：

```bash
python setup_cablesim.py init
python setup_cablesim.py check
python setup_cablesim.py start
```

启动命令和登录方式同第 3 节。再次使用时激活已有环境并恢复上述环境变量，不重复初始化。结束后退出专用终端。

原生部署使用相同的 `WORKBENCH_PORT`、`CABLESIM_ADMIN` 和 `CABLESIM_ASSISTANT`，通过进程环境变量传入，不自动加载 Compose 的 `.env`。工作区、临时目录和密钥目录默认分别为 `CABLESIM_HOME` 下的 `workspace`、`scratch`、`model-keys`，可通过原有的 `WORKBENCH_WORKSPACE`、`WORKBENCH_SCRATCH` 和 `WORKBENCH_MODEL_KEY_DIR` 单独指定非嵌套的绝对路径。

## 原生运行的可选助手

Compose 的助手镜像在构建阶段准备插件，无需在运行容器内执行 npm。以下命令仅用于原生部署。使用运行服务的系统账号，在源码根目录执行一次（建议 Node.js 22.22.2 以上的 22.x 和 npm 10）：

```powershell
py -3 tools/dynamics_solver_assistant/plugin_bundle.py install
py -3 tools/dynamics_solver_assistant/plugin_bundle.py check
```

```sh
python3 tools/dynamics_solver_assistant/plugin_bundle.py install
python3 tools/dynamics_solver_assistant/plugin_bundle.py check
```

安装需要访问 npm 官方源，执行依赖审计、按锁文件安装、核验完整包摘要。默认目录为当前账号的本地应用数据目录下的 `freedof/CableSim/plugins`，也可在安装和服务端同时设置绝对路径 `WORKBENCH_ASSISTANT_BUNDLE_DIR`。不要使用工程目录或会话目录。共享部署只让安装账号写入，服务账号只需读取。

出现依赖错误时检查可用空间和读取权限，将上面的 `install` 换成 `repair` 再运行，随后新建对话。修复失败保留原包。审计不可用、发现高危问题或摘要不符时请核对版本和网络，不要直接替换摘要。容器部署应重新构建受信版本并按升级流程切换，不要改写运行容器。会话启动不安装依赖，使用模型仍需联网。

手工建模和计算不需要模型。使用助手需额外安装 `tools/dynamics_solver_assistant/requirements.txt` 和 [OpenCode 1.19.6](https://github.com/anomalyco/opencode/releases/tag/v1.19.6)。在服务进程中将 `WORKBENCH_OPENCODE_EXE` 设为该程序的绝对路径，可复用已安装的对应版本，无需迁移工程。程序启动时会核对[平台与二进制摘要](../tools/dynamics_solver_assistant/local.py)。
在服务端配置 `CABLESIM_ASSISTANT=1`，可通过管理员界面设置模型，或从受保护的环境提供 `CABLE_AGENT_URL`、`CABLE_AGENT_MODEL` 和 `CABLE_AGENT_API_KEY`。只向授权的模型端点发送可共享的工况与数据。
助手不可用时先检查运行时路径、平台及模型设置。源码不含预设账号、模型密钥、站点数据或服务器镜像。
