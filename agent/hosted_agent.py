"""ROS Doctor — Agentverse HOSTED agent (single file).

Paste this whole file into the Agentverse hosted-agent editor
(agentverse.ai -> Agents -> Create agent -> Hosted agent) and press Run.

What it does: paste a ROS/ROS2 error message in chat and ROS Doctor
replies with the likely cause and step-by-step fix commands
(bilingual 中文 / English, auto-detected). It speaks the Agent Chat
Protocol (AgentChatProtocol 0.3.0) so ASI:One users and other agents
can talk to it directly. Built for Merry Shipmas 2026 (Fetch.ai main
challenge + Nebius Power-Up). Web version:
https://muse.ai/s/ros-doctor-jxr72ynuxoxrxcx0/eAOlVjA7BXAMYyVDmuJXMb-stZeYJlIF7LQydAC2lFE

This is the single-file hosted twin of the local multi-file agent
(agent.py + diagnose.py + rules.py + nebius.py). Behavior is identical:
13-category rule engine first; when rule confidence is low AND a
NEBIUS_API_KEY environment variable is set, a Nebius Token Factory
open model adds a supplementary analysis. Without the key (or if the
call fails) the agent answers with rules only — it never breaks.

Hosted notes:
  - Agent(name="ros-doctor") takes no seed/mailbox arguments here:
    Agentverse hosted provides identity and mailbox.
  - Optional env vars (set them in the Agentverse dashboard, never in
    code): NEBIUS_API_KEY, NEBIUS_MODEL
    (default model: meta-llama/Llama-3.3-70B-Instruct — verify the id
    against the models enabled for your Nebius project).
  - Imports: stdlib + uagents only at module level. The Nebius call
    uses the `openai` package when available and falls back to stdlib
    urllib otherwise, so no extra packages need installing.
"""


from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field

from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    EndSessionContent,
    TextContent,
    chat_protocol_spec,
)


# ====================================================================
# Rule library (13 categories, from rules.py / web v0)
# ====================================================================

RULES = [
    {
        "id": 'gpg-key',
        "severity": 'high',
        "patterns": [
            'NO_PUBKEY',
            'EXPKEYSIG',
            'signature verification failed',
            'public key is not available',
            'key .* has expired',
            'GPG error',
        ],
        "en": {
            "title": 'ROS GPG key missing or expired',
            "cause": 'apt cannot verify packages from the ROS repository because the signing key is missing or expired. Common after an OS upgrade or when the key was added with the deprecated apt-key flow.',
            "fixes": [
                {"t": 'Install the current ROS archive keyring:', "c": 'sudo curl -sSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key -o /usr/share/keyrings/ros-archive-keyring.gpg'},
                {"t": 'Verify the key fingerprint before trusting it (never skip this):', "c": 'gpg --show-keys /usr/share/keyrings/ros-archive-keyring.gpg'},
                {"t": 'Make sure the ROS source line references that keyring with signed-by, then refresh:', "c": 'sudo apt update'},
                {"t": 'Remove the stale key added by old apt-key flows if apt still complains:', "c": 'sudo rm -f /etc/apt/trusted.gpg.d/ros.gpg'},
            ],
        },
        "zh": {
            "title": 'ROS GPG 密钥缺失或过期',
            "cause": 'apt 无法验证 ROS 仓库的软件包，因为签名密钥缺失或已过期。常见于系统升级后，或密钥是用旧版 apt-key 流程添加的。',
            "fixes": [
                {"t": '安装当前 ROS 仓库密钥环：', "c": 'sudo curl -sSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key -o /usr/share/keyrings/ros-archive-keyring.gpg'},
                {"t": '信任前先核对密钥指纹（这一步不要省）：', "c": 'gpg --show-keys /usr/share/keyrings/ros-archive-keyring.gpg'},
                {"t": '确认 ROS 源的配置行用 signed-by 指向该密钥环，然后刷新：', "c": 'sudo apt update'},
                {"t": '若 apt 仍报错，删掉旧 apt-key 流程留下的过期密钥：', "c": 'sudo rm -f /etc/apt/trusted.gpg.d/ros.gpg'},
            ],
        },
    },
    {
        "id": 'apt-source-404',
        "severity": 'high',
        "patterns": [
            'does not have a Release file',
            '404\\s+Not Found',
            'Failed to fetch',
            'Repository .* is not signed',
            'The repository .* no longer has a Release',
        ],
        "en": {
            "title": 'APT source broken (404 / missing Release file)',
            "cause": "The ROS apt source points at a repository that doesn't exist for your Ubuntu codename — e.g. jammy packages requested on noble — or the mirror is incomplete.",
            "fixes": [
                {"t": 'Check your Ubuntu codename:', "c": 'lsb_release -cs'},
                {"t": 'Rewrite the ROS 2 source with the matching codename:', "c": 'echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] http://packages.ros.org/ros2/ubuntu $(lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/ros2.list'},
                {"t": 'Refresh and watch for remaining errors:', "c": 'sudo apt update'},
                {"t": 'If a mirror 404s, switch back to packages.ros.org or a complete mirror, then retry.'},
            ],
        },
        "zh": {
            "title": 'APT 源失效（404 / 缺 Release 文件）',
            "cause": 'ROS 的 apt 源指向了与你的 Ubuntu 代号不匹配的仓库（例如在 noble 上请求 jammy 的包），或镜像源不完整。',
            "fixes": [
                {"t": '查看你的 Ubuntu 代号：', "c": 'lsb_release -cs'},
                {"t": '用匹配的代号重写 ROS 2 源：', "c": 'echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] http://packages.ros.org/ros2/ubuntu $(lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/ros2.list'},
                {"t": '刷新并留意剩余报错：', "c": 'sudo apt update'},
                {"t": '若某个镜像 404，切回 packages.ros.org 或完整的镜像再重试。'},
            ],
        },
    },
    {
        "id": 'rosdep-fail',
        "severity": 'medium',
        "patterns": [
            'rosdep experienced an error',
            'cannot download default sources list',
            'could not have their rosdep keys resolved',
            'rosdep.*(failed|error)',
            'ERROR: the following packages',
        ],
        "en": {
            "title": 'rosdep init / update / resolution failure',
            "cause": "rosdep can't fetch its rule database or resolve a dependency key. Usually network/proxy trouble, a missing rosdep init, or a package whose system dependency has no rosdep rule.",
            "fixes": [
                {"t": 'Initialize rosdep once (skip if it says already initialized):', "c": 'sudo rosdep init'},
                {"t": 'Update the rule database:', "c": 'rosdep update'},
                {"t": 'Install workspace dependencies, skipping unresolvable ones:', "c": 'rosdep install --from-paths src --ignore-src -r -y'},
                {"t": 'If downloads time out, check proxy/DNS — rosdep needs raw.githubusercontent.com reachable.'},
            ],
        },
        "zh": {
            "title": 'rosdep 初始化 / 更新 / 解析失败',
            "cause": 'rosdep 拉不到规则库或解析不了某个依赖键。通常是网络/代理问题、没做 rosdep init，或某个系统依赖没有 rosdep 规则。',
            "fixes": [
                {"t": '初始化 rosdep（提示已初始化可跳过）：', "c": 'sudo rosdep init'},
                {"t": '更新规则库：', "c": 'rosdep update'},
                {"t": '安装工作空间依赖，跳过无法解析的：', "c": 'rosdep install --from-paths src --ignore-src -r -y'},
                {"t": '若下载超时，检查代理/DNS——rosdep 需要能访问 raw.githubusercontent.com。'},
            ],
        },
    },
    {
        "id": 'build-error',
        "severity": 'high',
        "patterns": [
            'CMake Error',
            'Could NOT find (?!a connection)',
            'fatal error: .*No such file or directory',
            'make: \\*\\*\\* .* Error',
            'colcon.*(failed|error)',
            'catkin_make.*(failed|error)',
            'undefined reference to',
        ],
        "en": {
            "title": 'catkin / colcon build failure',
            "cause": 'The build stopped on a missing dependency, a missing header, or a CMake configuration problem. The last lines are usually fallout — the first CMake Error is the real one.',
            "fixes": [
                {"t": 'Install missing dependencies first:', "c": 'rosdep install --from-paths src --ignore-src -r -y'},
                {"t": 'Clean stale build artifacts and rebuild:', "c": 'rm -rf build devel install log && colcon build'},
                {"t": 'For ROS 1 workspaces:', "c": 'rm -rf build devel && catkin_make'},
                {"t": 'Source the workspace after a successful build:', "c": 'source install/setup.bash   # ROS 2 · source devel/setup.bash for ROS 1'},
                {"t": '"Could NOT find <pkg>" means that package isn\'t installed or isn\'t sourced — install ros-$ROS_DISTRO-<pkg> or build it in the same workspace.'},
            ],
        },
        "zh": {
            "title": 'catkin / colcon 构建失败',
            "cause": '构建因依赖缺失、头文件缺失或 CMake 配置问题中断。最后几行通常是连锁反应——第一条 CMake Error 才是真凶。',
            "fixes": [
                {"t": '先补齐缺失依赖：', "c": 'rosdep install --from-paths src --ignore-src -r -y'},
                {"t": '清理旧构建产物后重建：', "c": 'rm -rf build devel install log && colcon build'},
                {"t": 'ROS 1 工作空间用：', "c": 'rm -rf build devel && catkin_make'},
                {"t": '构建成功后 source 工作空间：', "c": 'source install/setup.bash   # ROS 2 · ROS 1 用 source devel/setup.bash'},
                {"t": '出现 Could NOT find <pkg> 说明该包没装或没被 source——安装 ros-$ROS_DISTRO-<pkg> 或在同一工作空间构建它。'},
            ],
        },
    },
    {
        "id": 'python-module',
        "severity": 'medium',
        "patterns": [
            'ModuleNotFoundError',
            'ImportError',
            'No module named',
            'ModuleNotFound',
        ],
        "en": {
            "title": 'Python module not found / version mismatch',
            "cause": "The Python interpreter running your node can't see the module. Classic causes: wrong Python version for the distro (Noetic=3.8, Humble=3.10, Jazzy=3.12), package installed for a different interpreter, or the workspace isn't sourced so PYTHONPATH misses it.",
            "fixes": [
                {"t": 'Check which Python is running:', "c": 'python3 --version && which python3'},
                {"t": 'Install the module for that interpreter:', "c": 'python3 -m pip install <module-name>'},
                {"t": 'Source ROS and your workspace so PYTHONPATH includes built packages:', "c": 'source /opt/ros/$ROS_DISTRO/setup.bash && source install/setup.bash'},
                {"t": 'Avoid mixing conda/system Pythons with ROS — use the system python3 the distro was built for.'},
            ],
        },
        "zh": {
            "title": 'Python 模块找不到 / 版本不匹配',
            "cause": '运行节点的 Python 解释器看不到该模块。常见原因：Python 版本与发行版不匹配（Noetic=3.8、Humble=3.10、Jazzy=3.12）、包装给了另一个解释器、或工作空间没 source 导致 PYTHONPATH 缺路径。',
            "fixes": [
                {"t": '确认正在用的 Python：', "c": 'python3 --version && which python3'},
                {"t": '给这个解释器装模块：', "c": 'python3 -m pip install <module-name>'},
                {"t": 'source ROS 与工作空间，让 PYTHONPATH 包含已构建的包：', "c": 'source /opt/ros/$ROS_DISTRO/setup.bash && source install/setup.bash'},
                {"t": '不要把 conda/系统 Python 与 ROS 混用——用该发行版构建时对应的系统 python3。'},
            ],
        },
    },
    {
        "id": 'tf-error',
        "severity": 'medium',
        "patterns": [
            'Could not find a connection',
            'LookupException',
            'ExtrapolationException',
            'tf2.*exception',
            'frame .* does not exist',
            'transform.*not available',
        ],
        "en": {
            "title": 'tf transform lookup failure',
            "cause": "A node asked for a transform between frames that aren't connected (yet), or the transform is too old/new for the requested time. Often a missing static transform publisher, a wrong frame name, or use_sim_time mismatch.",
            "fixes": [
                {"t": "Draw the tf tree to see what's actually connected:", "c": 'ros2 run tf2_tools view_frames   # ROS 1: rosrun tf view_frames'},
                {"t": 'Watch live transforms:', "c": 'ros2 topic echo /tf   # ROS 1: rostopic echo /tf'},
                {"t": 'Check frame names match exactly (leading slashes and typos count), and that a static_transform_publisher or robot_state_publisher is running.'},
                {"t": 'With simulated time, make sure every node has use_sim_time=true and /clock is publishing — extrapolation errors usually mean clock trouble.'},
            ],
        },
        "zh": {
            "title": 'tf 变换查找失败',
            "cause": '节点请求的两个坐标系之间没有连通的变换，或变换时间太旧/太新。常见于缺少静态变换发布者、坐标系名字写错、或 use_sim_time 不一致。',
            "fixes": [
                {"t": '画出 tf 树看实际连通情况：', "c": 'ros2 run tf2_tools view_frames   # ROS 1: rosrun tf view_frames'},
                {"t": '查看实时变换：', "c": 'ros2 topic echo /tf   # ROS 1: rostopic echo /tf'},
                {"t": '核对坐标系名字完全一致（前导斜杠和拼写都算），并确认 static_transform_publisher 或 robot_state_publisher 在运行。'},
                {"t": '用仿真时间时，确保所有节点 use_sim_time=true 且 /clock 在发布——外推错误通常是时钟问题。'},
            ],
        },
    },
    {
        "id": 'gazebo-fail',
        "severity": 'medium',
        "patterns": [
            'gzserver',
            'gazebo.*(failed|error|exited)',
            'Failed to load plugin',
            'libgazebo',
            'Unable to load model',
            'gzclient',
        ],
        "en": {
            "title": 'Gazebo fails to start',
            "cause": "Gazebo or its ROS plugins aren't installed for your distro, a stale gzserver is holding the port, or the machine/VM lacks 3D acceleration for the GUI client.",
            "fixes": [
                {"t": 'Install the Gazebo ROS integration for your distro:', "c": 'sudo apt install ros-$ROS_DISTRO-gazebo-ros-pkgs'},
                {"t": 'Kill stale Gazebo processes, then retry:', "c": 'killall gzserver gzclient 2>/dev/null; echo done'},
                {"t": 'In a VM or headless box, run the server without GUI:', "c": 'gzserver --verbose'},
                {"t": "Source Gazebo's setup if models/plugins aren't found:", "c": 'source /usr/share/gazebo/setup.sh'},
            ],
        },
        "zh": {
            "title": 'Gazebo 启动失败',
            "cause": '你的发行版没装 Gazebo 或其 ROS 插件、旧 gzserver 占着端口、或机器/虚拟机缺少 GUI 客户端需要的 3D 加速。',
            "fixes": [
                {"t": '安装对应发行版的 Gazebo ROS 集成包：', "c": 'sudo apt install ros-$ROS_DISTRO-gazebo-ros-pkgs'},
                {"t": '杀掉残留的 Gazebo 进程再重试：', "c": 'killall gzserver gzclient 2>/dev/null; echo done'},
                {"t": '虚拟机或无头环境只跑服务端：', "c": 'gzserver --verbose'},
                {"t": '模型/插件找不到时 source Gazebo 环境：', "c": 'source /usr/share/gazebo/setup.sh'},
            ],
        },
    },
    {
        "id": 'master-refused',
        "severity": 'high',
        "patterns": [
            'Unable to communicate with master',
            'Failed to contact master',
            'Connection refused.*11311',
            'rosmaster.*(error|failed)',
            '\\[rospy\\.internal\\]',
        ],
        "en": {
            "title": 'Cannot reach the ROS master (roscore)',
            "cause": "The node can't contact rosmaster — roscore isn't running, ROS_MASTER_URI points elsewhere, or multi-machine networking (ROS_IP / hostname / firewall) blocks port 11311.",
            "fixes": [
                {"t": 'Start roscore in its own terminal first:', "c": 'roscore'},
                {"t": 'Check where nodes think the master is:', "c": 'echo $ROS_MASTER_URI'},
                {"t": "On multi-machine setups set ROS_IP to this machine's reachable address:", "c": "export ROS_IP=$(hostname -I | awk '{print $1}')"},
                {"t": 'Confirm the master port is reachable:', "c": 'nc -zv localhost 11311'},
            ],
        },
        "zh": {
            "title": '连不上 ROS master（roscore）',
            "cause": '节点联系不上 rosmaster——roscore 没启动、ROS_MASTER_URI 指向别处，或多机网络（ROS_IP/主机名/防火墙）挡住了 11311 端口。',
            "fixes": [
                {"t": '先在单独终端启动 roscore：', "c": 'roscore'},
                {"t": '查看节点以为 master 在哪：', "c": 'echo $ROS_MASTER_URI'},
                {"t": '多机场景把 ROS_IP 设为本机可达地址：', "c": "export ROS_IP=$(hostname -I | awk '{print $1}')"},
                {"t": '确认 master 端口可达：', "c": 'nc -zv localhost 11311'},
            ],
        },
    },
    {
        "id": 'permission-tty',
        "severity": 'medium',
        "patterns": [
            'Permission denied.*\\/dev\\/tty',
            'could not open port',
            '\\/dev\\/ttyUSB',
            'dialout',
            'Permission denied.*serial',
        ],
        "en": {
            "title": 'Serial device permission denied (/dev/ttyUSB*)',
            "cause": "Your user isn't in the dialout group, so opening the USB serial device (lidar, IMU, Arduino…) is refused.",
            "fixes": [
                {"t": 'Add your user to the dialout group:', "c": 'sudo usermod -aG dialout $USER'},
                {"t": 'Log out and back in (group changes need a new session), then verify:', "c": 'groups | grep dialout'},
                {"t": 'Check the device node and its owner:', "c": 'ls -l /dev/ttyUSB*'},
                {"t": 'Avoid chmod 777 as a permanent fix — it resets on replug and hides the real issue.'},
            ],
        },
        "zh": {
            "title": '串口设备权限被拒（/dev/ttyUSB*）',
            "cause": '你的用户不在 dialout 组里，打开 USB 串口设备（激光雷达、IMU、Arduino 等）被拒绝。',
            "fixes": [
                {"t": '把用户加入 dialout 组：', "c": 'sudo usermod -aG dialout $USER'},
                {"t": '注销重新登录（组变更需要新会话），然后验证：', "c": 'groups | grep dialout'},
                {"t": '查看设备节点及其属主：', "c": 'ls -l /dev/ttyUSB*'},
                {"t": '不要把 chmod 777 当长期方案——重新插拔就失效，还掩盖真正的问题。'},
            ],
        },
    },
    {
        "id": 'apt-package-not-found',
        "severity": 'medium',
        "patterns": [
            'Unable to locate package',
            'has no installation candidate',
            'E: Package .* is not available',
        ],
        "en": {
            "title": 'APT cannot locate the package',
            "cause": "Package lists are stale, the universe repository is disabled, or the package name doesn't exist for your distro (ROS package names embed the distro: ros-humble-…, ros-noetic-…).",
            "fixes": [
                {"t": 'Refresh package lists first:', "c": 'sudo apt update'},
                {"t": "Enable the universe repository if it's off:", "c": 'sudo add-apt-repository universe && sudo apt update'},
                {"t": 'Search for the exact name:', "c": 'apt search ros-$ROS_DISTRO- | head -30'},
                {"t": 'Double-check the distro in the name matches echo $ROS_DISTRO.'},
            ],
        },
        "zh": {
            "title": 'APT 找不到软件包',
            "cause": '软件包列表过期、universe 仓库未启用，或该包名在你的发行版不存在（ROS 包名带发行版前缀：ros-humble-…、ros-noetic-…）。',
            "fixes": [
                {"t": '先刷新软件包列表：', "c": 'sudo apt update'},
                {"t": 'universe 未启用时打开它：', "c": 'sudo add-apt-repository universe && sudo apt update'},
                {"t": '搜索确切包名：', "c": 'apt search ros-$ROS_DISTRO- | head -30'},
                {"t": '核对包名里的发行版与 echo $ROS_DISTRO 一致。'},
            ],
        },
    },
    {
        "id": 'not-sourced',
        "severity": 'high',
        "patterns": [
            'rosrun: command not found',
            'ros2: command not found',
            'roscore: command not found',
            'catkin_make: command not found',
            'colcon: command not found',
            'rostopic: command not found',
        ],
        "en": {
            "title": 'ROS commands not found — shell not sourced',
            "cause": "ROS is installed but this shell never sourced its setup file, so rosrun/ros2/colcon aren't on PATH. Every new terminal needs it (or a ~/.bashrc entry).",
            "fixes": [
                {"t": 'Source ROS now:', "c": 'source /opt/ros/$ROS_DISTRO/setup.bash'},
                {"t": 'If $ROS_DISTRO is empty, source by name, e.g.:', "c": 'source /opt/ros/humble/setup.bash'},
                {"t": 'Make every new terminal do it automatically:', "c": 'echo "source /opt/ros/humble/setup.bash" >> ~/.bashrc'},
                {"t": 'For workspace packages, also source the workspace overlay:', "c": 'source ~/ros2_ws/install/setup.bash   # ROS 1: source ~/catkin_ws/devel/setup.bash'},
            ],
        },
        "zh": {
            "title": 'ROS 命令找不到——shell 未 source',
            "cause": 'ROS 装好了，但这个 shell 没 source 它的 setup 文件，rosrun/ros2/colcon 不在 PATH 里。每个新终端都需要 source（或写进 ~/.bashrc）。',
            "fixes": [
                {"t": '立即 source ROS：', "c": 'source /opt/ros/$ROS_DISTRO/setup.bash'},
                {"t": '若 $ROS_DISTRO 为空，按名字 source，例如：', "c": 'source /opt/ros/humble/setup.bash'},
                {"t": '让每个新终端自动生效：', "c": 'echo "source /opt/ros/humble/setup.bash" >> ~/.bashrc'},
                {"t": '工作空间里的包还要 source 工作空间 overlay：', "c": 'source ~/ros2_ws/install/setup.bash   # ROS 1: source ~/catkin_ws/devel/setup.bash'},
            ],
        },
    },
    {
        "id": 'slow-mirror-disk',
        "severity": 'low',
        "patterns": [
            'No space left on device',
            'Hash Sum mismatch',
            'Connection timed out',
            'Temporary failure resolving',
            'Ign:.*(ros|ubuntu)',
            'Could not resolve host',
        ],
        "en": {
            "title": 'Slow / failing downloads or disk full',
            "cause": 'apt downloads stall on a slow mirror, DNS fails, the hash of a partial download mismatches, or the disk filled up mid-install.',
            "fixes": [
                {"t": 'Check free disk space first:', "c": 'df -h /'},
                {"t": 'Clear partial downloads and retry:', "c": 'sudo apt clean && sudo apt update'},
                {"t": 'Test DNS and reachability:', "c": 'ping -c2 packages.ros.org'},
                {"t": 'Switch the Ubuntu/ROS mirror to a fast regional mirror, then apt update again — mirror choice is the usual cure for timeouts.'},
            ],
        },
        "zh": {
            "title": '下载慢 / 失败或磁盘满',
            "cause": 'apt 下载卡在慢镜像、DNS 解析失败、半截下载的哈希对不上，或安装中途磁盘满了。',
            "fixes": [
                {"t": '先查磁盘剩余空间：', "c": 'df -h /'},
                {"t": '清理半截下载后重试：', "c": 'sudo apt clean && sudo apt update'},
                {"t": '测试 DNS 与连通性：', "c": 'ping -c2 packages.ros.org'},
                {"t": '把 Ubuntu/ROS 源换成快速的区域镜像再 apt update——超时问题通常靠换源解决。'},
            ],
        },
    },
    {
        "id": 'workspace-package-not-found',
        "severity": 'medium',
        "patterns": [
            "package '[^']+' not found",
            'Resource not found:',
            'rospack.*not found',
            'Package .* not found in workspace',
            'Failed to find.*package',
        ],
        "en": {
            "title": 'Workspace package not found at runtime',
            "cause": "The package exists in your workspace but the shell doesn't know about it: the workspace wasn't built, or its overlay setup.bash wasn't sourced after building.",
            "fixes": [
                {"t": 'Build the workspace:', "c": 'colcon build   # ROS 1: catkin_make'},
                {"t": 'Source the overlay in every terminal that runs it:', "c": 'source install/setup.bash   # ROS 1: source devel/setup.bash'},
                {"t": 'Verify the package is discoverable:', "c": 'ros2 pkg list | grep <pkg>   # ROS 1: rospack find <pkg>'},
                {"t": 'Check the name in package.xml matches what you typed — typos here are silent killers.'},
            ],
        },
        "zh": {
            "title": '运行时找不到工作空间包',
            "cause": '包在工作空间里，但 shell 不知道它的存在：工作空间没构建，或构建后没 source overlay 的 setup.bash。',
            "fixes": [
                {"t": '构建工作空间：', "c": 'colcon build   # ROS 1: catkin_make'},
                {"t": '每个要运行它的终端都 source overlay：', "c": 'source install/setup.bash   # ROS 1: source devel/setup.bash'},
                {"t": '验证包能被找到：', "c": 'ros2 pkg list | grep <pkg>   # ROS 1: rospack find <pkg>'},
                {"t": '核对 package.xml 里的包名与你输入的一致——这里的拼写错误最阴险。'},
            ],
        },
    },
]


# ====================================================================
# Diagnosis core (from diagnose.py)
# ====================================================================

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

_COMPILED = [
    (rule, [re.compile(p, re.IGNORECASE) for p in rule["patterns"]])
    for rule in RULES
]

# Generic troubleshooting checklist shown when no rule matches.
# Mirrors the web v0 fallback order: version -> distro -> source -> apt -> rosdep.
FALLBACK = {
    "en": {
        "title": "No known pattern matched — generic ROS troubleshooting checklist",
        "steps": [
            "Check your versions: `lsb_release -a`, `python3 --version`, and confirm the Ubuntu release matches your ROS distro (18.04→Melodic, 20.04→Noetic, 22.04→Humble, 24.04→Jazzy/Kilted).",
            "Confirm the environment is sourced in THIS terminal: `source /opt/ros/<distro>/setup.bash` (and your workspace `install/setup.bash` / `devel/setup.bash`).",
            "Refresh package metadata: `sudo apt update` and watch for 404 / GPG errors in the output.",
            "Re-run dependency resolution: `rosdep update && rosdep install --from-paths src --ignore-src -r -y`.",
            "Rebuild cleanly and capture the FIRST error line, not the last: `colcon build` (ROS 2) or `catkin_make` (ROS 1).",
            "Paste the first error block back to ROS Doctor — the first error is usually the real cause; later lines are fallout.",
        ],
    },
    "zh": {
        "title": "未命中已知规则 —— 通用 ROS 排查清单",
        "steps": [
            "先查版本：`lsb_release -a`、`python3 --version`，确认 Ubuntu 版本与 ROS 发行版对应（18.04→Melodic、20.04→Noetic、22.04→Humble、24.04→Jazzy/Kilted）。",
            "确认当前终端已 source 环境：`source /opt/ros/<distro>/setup.bash`（以及工作空间的 `install/setup.bash` / `devel/setup.bash`）。",
            "刷新软件源：`sudo apt update`，留意输出中的 404 / GPG 报错。",
            "重跑依赖解析：`rosdep update && rosdep install --from-paths src --ignore-src -r -y`。",
            "干净重建并抓住第一条报错（不是最后一条）：ROS 2 用 `colcon build`，ROS 1 用 `catkin_make`。",
            "把第一段报错再发给 ROS Doctor —— 第一条错误通常是真因，后面的多是连带反应。",
        ],
    },
}

LABELS = {
    "en": {
        "matched": "Matched",
        "cause": "Likely cause",
        "fixes": "Fix steps",
        "severity": {"high": "high", "medium": "medium", "low": "low"},
        "header": "ROS Doctor diagnosis",
        "llm_header": "Supplementary AI analysis (Nebius open model)",
        "empty": "Paste a ROS/ROS2 error message and I will diagnose it. "
                 "Example: an apt GPG error, a rosdep failure, a tf lookup exception.",
    },
    "zh": {
        "matched": "命中特征",
        "cause": "可能原因",
        "fixes": "修复步骤",
        "severity": {"high": "高", "medium": "中", "low": "低"},
        "header": "ROS Doctor 诊断结果",
        "llm_header": "AI 补充分析（Nebius 开放模型）",
        "empty": "把一段 ROS/ROS2 报错发给我，我来帮你诊断。比如 apt 的 GPG 错误、rosdep 失败、tf 变换异常。",
    },
}


@dataclass
class Match:
    rule_id: str
    severity: str
    hits: list[str] = field(default_factory=list)
    rule: dict = field(default_factory=dict)

    @property
    def hit_count(self) -> int:
        return len(self.hits)


@dataclass
class Diagnosis:
    matches: list[Match]
    text: str

    @property
    def fallback(self) -> bool:
        return not self.matches

    @property
    def needs_llm(self) -> bool:
        """True when rule confidence is low and an LLM supplement helps.

        No match at all, or a single weak (low-severity, one-pattern) hit.
        """
        if not self.matches:
            return True
        top = self.matches[0]
        return top.severity == "low" and top.hit_count == 1


def match_rules(text: str) -> list[Match]:
    """Return rule matches for `text`, most severe / most hits first."""
    matches: list[Match] = []
    if not text:
        return matches
    for rule, patterns in _COMPILED:
        hits: list[str] = []
        for pattern in patterns:
            m = pattern.search(text)
            if m:
                hits.append(m.group(0))
        if hits:
            matches.append(
                Match(rule_id=rule["id"], severity=rule["severity"],
                      hits=hits, rule=rule)
            )
    matches.sort(key=lambda m: (SEVERITY_ORDER[m.severity], -m.hit_count))
    return matches


def diagnose(text: str) -> Diagnosis:
    return Diagnosis(matches=match_rules(text or ""), text=text or "")


def detect_lang(text: str) -> str:
    """'zh' if the text contains CJK characters, else 'en'."""
    return "zh" if re.search(r"[\u4e00-\u9fff]", text or "") else "en"


def format_diagnosis(diag: Diagnosis, lang: str = "en",
                     llm_supplement: str | None = None) -> str:
    """Render a Diagnosis as chat-friendly Markdown."""
    lang = lang if lang in LABELS else "en"
    labels = LABELS[lang]

    if not diag.text.strip():
        return labels["empty"]

    lines: list[str] = [f"## {labels['header']}", ""]

    if diag.fallback:
        fb = FALLBACK[lang]
        lines.append(f"### {fb['title']}")
        lines.append("")
        for i, step in enumerate(fb["steps"], 1):
            lines.append(f"{i}. {step}")
    else:
        for match in diag.matches:
            loc = match.rule[lang]
            sev = labels["severity"][match.severity]
            lines.append(f"### {loc['title']}  [{sev}]")
            lines.append("")
            hits = "; ".join(f"`{h}`" for h in match.hits)
            lines.append(f"- **{labels['matched']}**: {hits}")
            lines.append(f"- **{labels['cause']}**: {loc['cause']}")
            lines.append(f"- **{labels['fixes']}**:")
            for i, fix in enumerate(loc["fixes"], 1):
                lines.append(f"  {i}. {fix['t']}")
                if fix.get("c"):
                    lines.append(f"     ```bash\n     {fix['c']}\n     ```")
            lines.append("")

    if llm_supplement:
        lines.append(f"### {labels['llm_header']}")
        lines.append("")
        lines.append(llm_supplement.strip())
        lines.append("")

    return "\n".join(lines).strip()


# ====================================================================
# Nebius Token Factory supplement (from nebius.py)
# ====================================================================



# OpenAI-compatible endpoint for Nebius Token Factory.
NEBIUS_BASE_URL = "https://api.tokenfactory.nebius.com/v1/"

# Default open model. VERIFY against the models enabled for your Nebius
# project in the console; override via NEBIUS_MODEL env var.
DEFAULT_MODEL = "meta-llama/Llama-3.3-70B-Instruct"

SYSTEM_PROMPTS = {
    "en": (
        "You are ROS Doctor, an expert on ROS 1 / ROS 2 environment and "
        "runtime errors (apt/GPG issues, rosdep, catkin/colcon builds, tf, "
        "Gazebo, sourcing problems). Given an error message that a rule "
        "engine could not confidently classify, give: (1) the most likely "
        "cause, (2) numbered fix steps with exact shell commands, "
        "(3) one quick verification command. Be concise and specific. "
        "If the message is not about ROS, say so briefly."
    ),
    "zh": (
        "你是 ROS Doctor，精通 ROS 1 / ROS 2 的环境与运行报错（apt/GPG 问题、"
        "rosdep、catkin/colcon 构建、tf、Gazebo、source 问题）。给定一段规则引擎"
        "无法确信分类的报错，请给出：(1) 最可能的原因；(2) 带确切 shell 命令的"
        "编号修复步骤；(3) 一条快速验证命令。简洁、具体。如果报错与 ROS 无关，"
        "请简要说明。"
    ),
}


def get_api_key() -> str | None:
    return os.getenv("NEBIUS_API_KEY") or None


def get_model() -> str:
    return os.getenv("NEBIUS_MODEL") or DEFAULT_MODEL


def build_messages(error_text: str, rule_summary: str, lang: str = "en") -> list[dict]:
    """Pure request construction (unit-testable without network)."""
    lang = lang if lang in SYSTEM_PROMPTS else "en"
    user_parts = []
    if rule_summary:
        user_parts.append(f"Rule-engine summary: {rule_summary}")
    user_parts.append(f"Error message:\n```\n{error_text[:4000]}\n```")
    return [
        {"role": "system", "content": SYSTEM_PROMPTS[lang]},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]


def build_client(api_key: str | None = None):
    """Create an OpenAI client pointed at Nebius Token Factory.

    Imported lazily so diagnose-only usage needs no third-party packages.
    """
    from openai import OpenAI

    key = api_key or get_api_key()
    if not key:
        raise RuntimeError(
            "NEBIUS_API_KEY is not set. Export it or put it in a .env file "
            "(never commit real keys)."
        )
    return OpenAI(base_url=NEBIUS_BASE_URL, api_key=key)


def _supplementary_via_urllib(error_text, rule_summary, lang, model=None):
    """Stdlib fallback for the Nebius call (no openai package needed)."""
    import json
    import urllib.request

    key = get_api_key()
    if not key:
        return None
    payload = json.dumps(
        {
            "model": model or get_model(),
            "messages": build_messages(error_text, rule_summary, lang),
            "max_tokens": 1024,
            "temperature": 0.2,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        NEBIUS_BASE_URL.rstrip("/") + "/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"]
    return str(content) if content else None


def supplementary_diagnosis(
    error_text: str,
    rule_summary: str = "",
    lang: str = "en",
    client=None,
    model: str | None = None,
) -> str | None:
    """Ask the Nebius open model for a supplementary diagnosis.

    Returns None when no API key is configured (and no client injected),
    so callers fall back to rule-only output. Prefers the `openai`
    client (Nebius Token Factory is OpenAI-compatible); if that package
    is unavailable, falls back to a stdlib urllib request. Any failure
    returns None — the rule-only answer still goes out.
    """
    if client is None:
        if not get_api_key():
            return None
        try:
            client = build_client()
        except ImportError:
            try:
                return _supplementary_via_urllib(
                    error_text, rule_summary, lang, model=model
                )
            except Exception:
                return None

    response = client.chat.completions.create(
        model=model or get_model(),
        messages=build_messages(error_text, rule_summary, lang),
        max_tokens=1024,
        temperature=0.2,
    )
    content = response.choices[0].message.content
    return str(content) if content else None


# ====================================================================
# Agent + Chat Protocol wiring (from agent.py, hosted form)
# ====================================================================

MAX_INPUT_CHARS = 8000

HELP_TEXT = {
    "en": (
        "Hi, I'm ROS Doctor 🩺 Paste a ROS/ROS2 error message and I'll "
        "diagnose it with causes and fix commands.\n\n"
        "I cover: GPG key errors, apt source 404s, rosdep failures, "
        "catkin/colcon build errors, Python module mismatches, tf lookup "
        "failures, Gazebo startup failures, ROS master connection refused, "
        "serial-port permissions, missing packages, unsourced workspaces, "
        "slow mirrors / full disks, and missing workspace packages.\n\n"
        "Tip: paste the FIRST error block — later lines are usually fallout."
    ),
    "zh": (
        "你好，我是 ROS Doctor 🩺 把一段 ROS/ROS2 报错发给我，我会给出病因和修复命令。\n\n"
        "我能处理：GPG 密钥错误、apt 源 404、rosdep 失败、catkin/colcon 构建错误、"
        "Python 模块不匹配、tf 变换失败、Gazebo 启动失败、ROS master 连接被拒、"
        "串口权限、软件包找不到、工作空间未 source、镜像慢/磁盘满、工作空间包找不到。\n\n"
        "小提示：贴第一段报错最准，后面的通常是连带反应。"
    ),
}

GREETINGS = {"", "hi", "hello", "hey", "help", "你好", "您好", "帮助", "在吗"}


# Agentverse hosted runtime manages identity, mailbox and port,
# so no seed / port / mailbox arguments are passed here.
agent = Agent(name="ros-doctor")

protocol = Protocol(spec=chat_protocol_spec)


def _rule_summary(diag) -> str:
    if diag.fallback:
        return "No rule matched."
    return "; ".join(
        f"{m.rule_id} (severity={m.severity}, hits={m.hit_count})"
        for m in diag.matches
    )


async def answer(text: str) -> str:
    """Core reply logic, separated from transport for testability."""
    text = (text or "")[:MAX_INPUT_CHARS]
    lang = detect_lang(text)
    if text.strip().lower() in GREETINGS:
        return HELP_TEXT[lang]

    diag = diagnose(text)
    supplement = None
    if diag.needs_llm and get_api_key():
        try:
            # OpenAI client is synchronous; keep the event loop free.
            supplement = await asyncio.to_thread(
                supplementary_diagnosis,
                text,
                _rule_summary(diag),
                lang,
            )
        except Exception:
            supplement = None  # rule-only answer still goes out
    return format_diagnosis(diag, lang=lang, llm_supplement=supplement)


@protocol.on_message(ChatMessage)
async def handle_message(ctx: Context, sender: str, msg: ChatMessage):
    await ctx.send(
        sender,
        ChatAcknowledgement(acknowledged_msg_id=msg.msg_id),
    )

    text = ""
    for item in msg.content:
        if isinstance(item, TextContent):
            text += item.text

    try:
        response = await answer(text)
    except Exception as err:  # never leave the user without a reply
        ctx.logger.exception("Diagnosis failed: %s", err)
        response = (
            "Sorry, something went wrong while diagnosing that. "
            "Please try again with the first error block."
        )

    await ctx.send(
        sender,
        ChatMessage(
            content=[
                TextContent(type="text", text=response),
                EndSessionContent(type="end-session"),
            ]
        ),
    )


@protocol.on_message(ChatAcknowledgement)
async def handle_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    ctx.logger.info(
        f"Got an acknowledgement from {sender} for {msg.acknowledged_msg_id}"
    )


# publish_manifest=True publishes AgentChatProtocol so Agentverse and
# ASI:One can discover that this agent speaks the chat protocol.
agent.include(protocol, publish_manifest=True)

if __name__ == "__main__":
    agent.run()
