<img src="app/build/icon.svg" width="72" alt="">

# AutoRobot

AutoRobot 让 AI 模型设计能 3D 打印的小型机器人。你用文字描述想要的机器人，模型来设计；每一版都过同一套检查和仿真，全部通过后，就得到可以直接打印的文件。

    描述 -> 设计 -> 检查和仿真 -> 打印文件

模型用工具修改一份参数化设计，或者为每个打印件写一段简短的建模脚本。脚本在 Autodesk Fusion 里运行，也可以在内置的几何内核里运行。模型提交设计，看检查报告，再改，直到全部检查通过，或者到了你设的上限。

[English](README.md)

![AutoRobot 里的一个设计](docs/images/design.png)

## 开始使用

### 用安装包

[Releases](https://github.com/MingshanHe/AutoRobot/releases) 里有 Windows（x64）的安装程序，以及给 Apple 芯片、macOS 14 或更新版本的 Mac 用的磁盘映像。两者都自带 Python，不用再装别的。它们都没有用证书签名，所以第一次启动时系统会提醒：

- Windows 显示“Windows 已保护你的电脑”。点**更多信息**，再点**仍要运行**。
- Mac 上把 AutoRobot 拖进“应用程序”再打开，macOS 会拒绝。然后打开**系统设置 > 隐私与安全性**，往下找到并点**仍要打开**。

Windows 上可以在**设置 > 关于**里更新。Mac 上下载新的磁盘映像，覆盖旧的。

### 从源码运行

需要 Windows 或 macOS、[Python 3.12](https://www.python.org) 和 22 或更新版本的 [Node.js](https://nodejs.org)。

Windows：

```powershell
git clone https://github.com/MingshanHe/AutoRobot
cd AutoRobot
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
.\AutoRobot.cmd
```

Mac：

```bash
git clone https://github.com/MingshanHe/AutoRobot
cd AutoRobot
bash scripts/setup.sh
open AutoRobot.command
```

安装脚本会在用户文件夹的 `.venvs/autorobot` 里建一个 Python 环境，并装好窗口要用的 Electron。拉取新版本后再运行一次即可。Mac 上没有 Python 3.12 时，如果装了 [uv](https://docs.astral.sh/uv/)，脚本会用它取一个。

不开窗口也能用，在浏览器或命令行里都行。Mac 上的 Python 是 `~/.venvs/autorobot/bin/python`。

```powershell
$py = "$HOME\.venvs\autorobot\Scripts\python.exe"
& $py -m autorobot serve
& $py -m autorobot create "a link that one servo swings from side to side"
& $py -m autorobot run swing-link --model scripted
& $py -m autorobot --help
```

`create` 一条命令走完全程：按你的描述设计、检查、仿真，通过后写出打印文件。它需要一个已填好密钥的模型，见[模型和密钥](#模型和密钥)。`run` 运行 `tasks/` 里的一个示例。

你的项目、标准库、模块和设置都在用户文件夹的 `.autorobot` 里。

## 第一次用

不用注册，也不用密钥，就能先看一遍。模型选**脚本回放**，打开示例**单舵机摆杆**。它不是 AI，只是把一份做好的设计按步骤重放一遍，让你看到一次运行是怎么走的。

要做自己的设计，先在**设置 > AI 模型**里连接一个模型。

1. 描述机器人和它要做到的事。加上能测的目标，例如路径、负载、时间或重量。
2. 开始运行。你可以看着它做，中途给它留言，或者去做别的事。关掉 App，运行会暂停。
3. 检查没过时，问题会标在零件上。可以让模型改，也可以自己改尺寸。
4. 全部通过后，导出打印文件，里面有物料表和装配说明。

## 检查什么，不检查什么

每一版都由单独的程序检查。模型能看到报告，但改不了检查。

| 检查 | 看什么 |
| --- | --- |
| 结构 | 引用、参数和关节范围是否有效 |
| 几何 | 每个打印件是不是一个封闭的实体 |
| 装配 | 螺丝孔是否对齐，闭环能否合上，起始姿态有没有重叠 |
| 可打印 | 壁厚、尺寸、支撑、配合间隙 |
| 仿真 | 力矩、跟踪误差、全程碰撞，以及你的目标，用 MuJoCo 计算 |

检查通过，不等于实物一定能用。AutoRobot 做过的验证是自动测试和脚本回放。下面这些**还没有**试过，或者只试过一点：

- 用真实的模型运行。Claude Opus 5.5 设计过一个简单的机器人（一个舵机带一根摆杆），跑了两次。OpenAI、Gemini 和其他服务的接口只对着模拟的回答测过。
- 真实的 Autodesk Fusion。零件脚本只在里面跑过简单的零件。用来生成原生特征的 Fusion 模块只对着模拟的接口测过，默认关闭。
- 真实的打印。打印机配置里的公差是经验值，要等你量过自己的打印机才准。
- 和真实的 GitHub 同步。只对着模拟的 GitHub 测过。
- Windows 10。目前只在 Windows 11 上用过。
- 安装包。Mac 的磁盘映像在一台 Mac 上构建过，里面的 App 能启动，也跑完了脚本示例；但没有像普通用户那样下载后安装。Windows 的安装程序由 GitHub 构建，打包好的 App 在那里启动过一次；还没有人安装过，App 内更新也没有试过。
- macOS 只试过启动。在 Apple 芯片的 macOS 26 上测试全部通过，窗口能打开。真实模型的运行、Fusion 和切片软件还没有在 Mac 上试过。

另外要知道：

- 内置舵机的安装尺寸、刚度和摩擦都是估计值。**打印前先量自己的舵机**，再改标准库里的数值。
- 零件外形比较简单。特征能做方块、板、圆柱、连杆和孔；零件脚本对方块、杆和圆柱做合并、切除和求交，并可以打孔。不能导入 STEP 或 STL。
- 齿轮和同步带可以当零件放进去，但不参与仿真。
- 不检查强度和应力。
- 示例“小型机器人”（整台会走的机器人）还在计划中，现在不能运行。

## 模型和密钥

Claude、OpenAI 和 Gemini 已经内置。其他服务走 OpenAI 兼容的地址，本机模型通过 Ollama 或 vLLM 使用。在**设置 > AI 模型**里填密钥，再点**测试**，就能看到它可以用哪些模型。

密钥存在 Windows 凭据管理器里，Mac 上存在登录钥匙串里，不同步，不写进日志，保存后也不再显示。`ANTHROPIC_API_KEY` 这类环境变量同样有效。

运行产生的费用由你付给模型服务商。可以设费用、版本数、轮数和时间的上限。没有价格的模型显示“费用未知”，只按 token 数限制。

## Harness：改它的工作方式

模型周围的一切都是模块：设计格式和设计工具、模型读到的内容、何时继续何时停、检查和仿真，以及通过之后能做什么。每个模块都能关掉、修改或替换，内置的也一样。改过的那份存在 `.autorobot/modules`，原版不动，随时能恢复。改过检查的运行会有标记。

一个模块就是一个文件夹，里面有 `module.yaml` 和 Python 文件，[英文版](README.md#harness-change-how-it-works)里有一个完整的小例子。在 App 的 Harness 页可以用模板新建。

模块和 App 的权限相同。只安装你信任的人写的模块。

## 同步

同步是可选的，还没有和真实的 GitHub 试过，请先做一份备份。在**设置 > GitHub** 粘贴令牌，选一个你自己的**私有**仓库。选了公开仓库，AutoRobot 会拒绝。会同步的有设置、标准库、模块、项目、设计和报告。密钥、网格和仿真数据留在本机。和模型的完整对话只有在你打开那一项后才会同步。

怎样生成令牌、会上传什么、两台电脑改了同一处时怎么办，见[同步、备份和回收站](docs/sync.md)（英文）。

## 隐私

- AutoRobot 没有自己的服务器，没有账号，也不收集使用数据。
- 运行时，你的描述、目标、附上的文件、草稿、报告和留言会发给你选的模型服务商。不发送密钥、文件夹路径和其他项目。
- 错误报告是一个文件，由你导出，由你决定发给谁。

## 源码

跑测试用 `& $py -m pytest -q`。

| 文件夹 | 内容 |
| --- | --- |
| `autorobot/` | 核心：运行、检查、几何、设计工具、仿真、模型接口、同步 |
| `app/` | 窗口（Electron）和页面 |
| `modules/` | 内置模块 |
| `library/`、`printers/`、`tasks/` | 零件、打印机配置和示例 |
| `scripts/` | 环境安装脚本、安装包的构建脚本，以及改源码时用的小工具 |

讲框架的报告见 [docs/report.html](docs/report.html)（英文，例子是视频），下载后用浏览器打开。想参与修改，先看 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证

[Apache-2.0](LICENSE)。AutoRobot 用到了别人写的软件和字体，见 [NOTICE](NOTICE)。
