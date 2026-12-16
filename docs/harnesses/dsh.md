# DSH（DeepSeek Harness）

在 [DSH](https://www.deepseek.com/en/harness/)（DeepSeek 的 agent harness，有桌面版和 `dsh web` 网页版）里用 MaaPilot 的做法。通用的规矩在 `AGENTS.md` 和 skills 里，这里只写 DSH 自己的。
DSH 还是开发者预览版（11-04 是 v0.2.2-rc.1），以后可能有不兼容的改动；下面按这个版本的仓库和文档写，有的做法还没在真机上验证过：照着做不通时告诉用户，按 `docs/harnesses/README.md` 的通用做法来。

| 项 | 做法 |
|---|---|
| 说明文件 | `AGENTS.md`（DSH 直接读，从项目根目录读到工作目录）。`CLAUDE.md` 也会读，但 DSH 不认 `@AGENTS.md` 这种引入，会把它当成一行普通文字，不影响 |
| skills | `.agents/skills/`（DSH 直接读，不用信任项目） |
| 启动检查 | 没有启动钩子：`AGENTS.md` 让你开头自己跑一次 `maapilot doctor --brief` |
| 权限 | 没有按命令的规则。**MaaPilot 的工作区要用"完全权限"**（输入框下面的权限选择）：默认的"工作区内修改"沙箱里，MAA 启动不了 adb、写不了自己的缓存目录（在项目外），每跑一次 MAA 都要用户批准一次越界，定时日常没人点就卡住。`guard allow` 不会弹确认，`private/skland.json` 也拦不住，靠你守 `AGENTS.md`；程序自己的对账照样在 |
| PATH | 没有钩子放 `.venv/bin`：`maapilot` 提示找不到时整个会话写 `.venv/bin/maapilot <命令>`。Windows 上 DSH 用 PowerShell 跑命令，写 `.venv\Scripts\maapilot.exe <命令>` |
| 定时 | `schedule_create` / `schedule_list` / `schedule_edit`，每个时间点一个每天重复的定时，发回这个会话（见下）；DSH 要开着 |
| 长命令 | 放后台（`run_in_background`），结束时 DSH 会叫醒你；前台最长 10 分钟，超时了会自动转成后台接着跑，不会被杀掉 |
| 读图 | 默认模型 `deepseek-flash` 能看图（`read_image`）；`deepseek-v4-pro` 看不了。setup 时先截一张图看看，看不了就请用户换回能看图的模型 |

## setup 时要多做的

- 用桌面版（或 DSH 网页版：0.2.3-alpha.4 上能用）。`dsh web` 在 0.2.2-rc.1 上一打开就卡在"预览版说明"弹窗，用不了；`--profile headless`（跑一次就退出）没有定时，定时日常做不了。
- 模型：桌面版用 DeepSeek 账号登录就行。0.2.3-alpha.4 起 `dsh web` 也能用 DeepSeek 账号（模型下拉框里的"DeepSeek 账号"一组）；
  更早的版本、headless 不共用这份登录，要另外设 `DEEPSEEK_API_KEY` 或在 Models 页填 key。key、登录都请用户自己弄，你不要碰。
- 打开的工作目录要是 MaaPilot 项目文件夹本身（项目根目录按最近的 `.git` 找）。
- 请用户在这个工作区把权限切到"完全权限"，**最好在这个工作区跑第一条命令之前就切**（沙箱模式下跑命令会给项目文件夹加低完整性标签，见下「Windows：项目文件夹被加上低完整性标签」）。说清：不切的话每次跑 MAA 都要点同意，定时日常会卡住；切了以后 DSH 能读写电脑上的任何文件，所以只在 MaaPilot 这个工作区开，别的工作区保持默认。
- Windows 上按下面那一节查一次项目文件夹有没有低完整性标签，有就请用户去掉。
- 装运行环境、装 maa-cli 时，有的命令要在项目文件夹外写东西（例如下载缓存），DSH 会问要不要越界：告诉用户这是装运行环境、点同意。
- 跟用户说清：到点时 DSH 要开着。桌面版关掉窗口只是缩到托盘，定时照样跑；从托盘退出 DSH，定时就停了。

## Windows：项目文件夹被加上低完整性标签（重要）

DSH 的 Windows 沙箱要往工作区写东西时，会给工作区文件夹一次加三样：沙箱身份（`S-1-4-…`）的修改权限、`Everyone` 不许删子项、**低完整性（Low）标签**（DSH 代码里的 `grantWrite`）。
之后切成"完全权限"，标签也还留在文件夹上。Windows 会让从带"低"标签的文件夹里启动的程序都以低完整性运行，所以项目里的 `.venv` Python、`maa.exe` 都写不了项目外普通权限的地方：
- MAA 启动时写 `%LOCALAPPDATA%\loong\maa\cache\StageActivityV2.json` 失败（`os error 5`，拒绝访问），`maa` 命令全部退出码 1；
- **不只 DSH**：别的 harness（Claude Code、Codex……）在这台电脑上跑 MaaPilot 也一样失败，包括它们的定时日常。

查：MaaPilot 会自己查。被加上了，启动检查（`doctor --brief` 的 `low_integrity`）、`doctor` 的 `integrity` 项都会写明原因和命令，`maa` 命令也会直接报 `low_integrity`（退出码 5），不用再去排查 MAA 的报错。
手动看：`icacls "<项目文件夹>"`，输出里有 `Mandatory Label\Low Mandatory Level` 就是被加上了。
修：告诉用户原因，请用户在自己的 PowerShell 里跑（或用户同意后你在普通权限的 shell 里跑；MaaPilot 自己这时已经是低完整性，改不回来）：

```powershell
icacls "<项目文件夹>" /setintegritylevel "(OI)(CI)M"
```

（`(OI)(CI)M` 要带引号，不然 PowerShell 把括号当表达式。）改完 `icacls "<项目文件夹>\.venv\Scripts\python.exe"` 应该显示 `Medium`。只改标签，不动文件和读写权限；另外两样不影响 MaaPilot，不用动。
DSH 再在沙箱模式下对这个工作区跑命令，会把标签重新加上：所以这个工作区一直用"完全权限"。

还在沙箱模式时，文件夹可能还没被加上标签，但 DSH 跑的命令本身就是低完整性：MaaPilot 这时报的是"以低完整性运行（项目文件夹本身没有标签）"，icacls 没用，请用户把这个工作区切成"完全权限"再重新开始。

## 定时日常

DSH 的每天重复定时不过期、不推迟，所以**每个时间点建一个每天重复的定时**（`docs/harnesses/README.md`「定时日常怎么定」），不用一次性接力：

- 建：`schedule_create`，四项都要填：
  - `title`：`MaaPilot 日常 04:40`；
  - `prompt`：`定时日常（04:40）：按 skill maapilot-daily 做；这是每天重复的定时，不用再建`（时间写这一个的）；
  - `rrule`：两行，`DTSTART;TZID=<时区>:<日期>T044000`、`RRULE:FREQ=DAILY`，例如 `DTSTART;TZID=Asia/Shanghai:20261110T044000` 换行 `RRULE:FREQ=DAILY`。时区写用户电脑的 IANA 时区（先看一下现在的时间和时区），日期写下一次的那天；
  - `target`：`this_session`（发回这个会话，结果就在这里）。不要用 `new`、`new_once`：那样每次在别的会话里跑。
- 列：`schedule_list`（列出所有会话的定时）。建之前先列一遍，同一个时间点已经有了就不再建；建完再列一遍，核对时间对上了再告诉用户。
- 改时间、删掉：`schedule_edit`，`action` 写删除，`id` 写要删的那个；再按新时间建。
- 定时日常醒来时只确认各时间点的定时都在，不再建。
- DSH 的规矩是只在用户明确要求时建、改定时：setup 时问过用户几点跑、用户同意了再建。
- 到点时你正在做别的事，提示会排队，做完再送进来。
- DSH 关着的时候不会叫醒你；重新打开后，每个定时只补发最近错过的一次。这时候日常可能在别的时间点跑：照常跑完，汇报里说明是补跑的。
- 偶尔可能重复送达同一次提示：醒来时先 `maapilot daily status`，这一次的日常已经在跑或刚跑完的，就不要再跑。

## 侧栏的「游戏画面」

装了 MaaPilot 的 DSH 插件（`plugins/dsh`）时，DSH 右侧栏有「游戏画面」标签：模拟器的实时画面，下面是一排面板：日常、进行中的目标、最近操作，还能加理智与剿灭、官方活动和你建的面板。
有要用户处理的事（日常停下交回、没收尾、对账停机）或该知道的事（目标快到期、还没说过的官方消息和新版本）时，面板最上面有一条提示，点了把一句话填进输入框，照平常的请求处理。
目标的进度条按干员、仓库的快照算；写着「还没读到」的项（多半是专精）快照里没有，用户问起就在游戏里读一次那个干员的练度。
- 装：用户要这个标签时，跟用户说要改 DSH 的配置、改完要重启 DSH，用户同意后 `maapilot plugin install dsh`（装进所有带界面的 DSH 配置，`--profile <名字>` 只装一个），
  照结果里的 `lines` 告诉用户哪几个要重启。`maapilot plugin status dsh` 看装了没有、路径对不对；换了 MaaPilot 文件夹再跑一次 `install` 就改过来。卸载：`maapilot plugin remove dsh`，卸完标签上会显示没有可用的查看方式，关掉就行。
- 打开标签时插件自己启动后端 `maapilot monitor`，没人看 10 分钟自己停：你不用跑它，也不用设开机启动。它只读，不拿锁，和日常同时开着没关系。
- 面板上的按钮、点目标、点失败的操作，都只是把一句话填进输入框；用户发出来才算请求，照平常的请求处理（设、改定时照上面「定时日常」）。
- 面板可以收起、排顺序、加减，这些用户自己在面板上点（只记在他的浏览器里），你不用管。用户要你加一个面板（"加个面板看聚合剂和遥的练度"）：
  从 `docs/cli.md`「panel」的数据里挑几行，跑 `maapilot panel add --title "<标题>" --row "<名字>=<数据>"`（要改就带上 `--id`，不要了 `maapilot panel remove <编号>`），
  再用玩家的话说加了什么（"加了「养成」面板：聚合剂数量、遥的练度"），新面板会出现在最下面。没有对应数据的，说清楚现在看不了哪一项。
- 用户说看不到画面：先看有没有这个标签（没有就是插件没装进这个 DSH，或者装了还没重启 DSH：`maapilot plugin status dsh`）；有标签但说暂时无法显示，多半是插件配置里的启动命令、项目路径不对，或者运行环境没装；
  说请确认模拟器已启动，就是连不上模拟器，按 `maapilot doctor` 查。只有截图没有视频不影响使用。

## 其他

- 用户偏好写进 `private/memory/`（`AGENTS.md`「用户偏好」），DSH 的记忆功能不用。
