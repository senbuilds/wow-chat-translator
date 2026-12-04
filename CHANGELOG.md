# 更新日志 · Changelog

程序安装包在官网下载：<https://runelingo.com>（启动器里点「检查更新」可以直接升级）。游戏插件也在 [CurseForge](https://www.curseforge.com/wow/addons/chatbridge-translator)。
日期按 UTC。改名前的版本叫 ChatBridge / 魔兽聊天翻译。

## 2.0.7 / 插件 2.20（2026-12-04）
- 每次登录或重载后打开翻译页，在收到第一条聊天之前，页中间都会显示提示卡，写明要在电脑上打开 RuneLingo 并点「启动」。以前 30 分钟内收到过聊天就不显示，程序没开时也看不到任何提示。程序开着时，这张卡会被程序自己的「已连上」提示盖住。
- 修正：重新打开游戏后翻译页位置变了，刚点「启动」时译文会先显示在上次的位置（例如下面的聊天框上）。现在程序等插件发来这一次的位置再显示，插件每 5 秒发一次位置。
- 游戏插件列表里显示 RuneLingo 的图标。
- Each time the translation page is opened, a notice asks you to open RuneLingo on your computer and click Start until the first message arrives. Fixed translations briefly appearing at the old page position right after clicking Start. The addon now has an icon in the addon list.

## 2.0.6 / 插件 2.19（2026-12-04）
- 色块位置可以选：启动器「游戏设置」里新增「色块位置」，可选游戏画面的左上角、右上角、左下角或右下角（默认左上角）。如果装了其他也在屏幕角落显示色块的插件，两条色块重叠时程序会读不到，换一个角即可。改完要在游戏里输入 /reload。
- 翻译页背景可以选三档：右键聊天框上的「翻译」按钮，在设置窗口里选半透明（和以前一样）、较深或不透明。选不透明后，翻译页盖在游戏聊天框上时不会再透出下面的文字。
- 去掉了翻译页底部的深色条和上面的下载提示。「查看用量」移到了右键设置窗口里；看用量时左键点「翻译」按钮回到译文。翻译程序没开时点「查看用量」，页上会写明用量由电脑上的程序显示。
- 状态说明改为显示在游戏聊天框里：登录后和第一次打开翻译页时各提示一次，翻译页一直没有译文时该怎么做。输入 /cb 还会显示色块现在在哪个角。
- 后台已经有一个翻译进程在运行时，点「启动」不会再只显示「未启动」，而是写明原因。
- 信号被挡住、有消息没读到的提示，会说明是游戏画面的哪个角。
- 修正：英文界面下「游戏设置」里的游戏版本名显示不全。
- You can now choose which corner of the game screen the colour strip uses (Settings → Strip position), pick a light, dark or solid background for the translation page (right-click the Translate button), and the dark bar at the bottom of the page is gone.

## 2.0.5 / 插件 2.18（2026-12-04）
- 插件不再占用 `/rl` 命令。很多玩家和其他插件把 `/rl` 当作重载界面（`/reload`）的简写，2.17 把它用作了本插件的命令，造成冲突。本插件的命令仍然是 `/cb`、`/chatbridge` 和 `/runelingo`。
- 程序匿名上报的连接状态里，把「没读到的消息数」分成两个数：游戏在前台时没读到的，和切出游戏或最小化时没读到的。这样我们能分清哪些是真正需要修的问题。上报的仍然只有数字，不含聊天内容。
- 插件更新后要在游戏里输入 /reload（或重新登录）才生效。
- The addon no longer registers `/rl`, which many players use as a shortcut for `/reload`. Use `/cb` or `/runelingo` instead.

## 2.0.4（2026-12-03）
- 修正：启动器窗口最小化期间，如果里面的内容高度发生了变化，还原时窗口偶尔会缩成只剩一条标题栏。现在窗口大小不对时会自动恢复。
- Fixed the launcher window occasionally shrinking to just its title bar when restored after being minimized.

## 2.0.3（2026-12-03）
- 修正「角色没有启用插件」的误报：以前会检查电脑上所有账号的所有角色，别的账号有角色没勾选插件，就会一直提示你去启用。现在只看最近玩过的那个角色，提示里也写明「如果现在玩的是这个角色」。
- 收不到插件信号时，先说屏幕上实际看到的情况（信号被挡住、读到的画面是黑的），再说角色的启用记录。
- 游戏画面被系统整体放大时（例如在游戏程序的兼容性设置里把高 DPI 缩放交给了系统），以前读不到插件的信号，现在可以读到，翻译页的位置也会跟着对齐。
- 同时开着几个游戏窗口时，以前只看第一个；现在在一个窗口上读不到信号，会换到另一个窗口再试。
- 排障信息里多记录游戏窗口的 DPI 和缩放方式，方便定位「读不到信号」的原因。
- Fixed a false "addon not enabled" hint caused by characters on other accounts; the addon signal can now be read when the game window is scaled up by Windows or when several game windows are open.

## 2.0.2（2026-12-02）
- 新增「开始使用」清单：额度、打开游戏、游戏内插件、开始翻译四步，卡在哪一步就在那一步写明原因和做法。第一次翻译成功后自动收起，以后只有连不上游戏时才再出现。
- 收不到插件信号时，程序会判断具体原因：游戏是在安装插件之前打开的、正在运行的游戏不是装了插件的那个版本或目录（可以一键装过去）、某个角色没有启用插件、游戏窗口最小化、信号被左上角的东西挡住、读到的画面是黑的。
- 找游戏窗口不再只看窗口标题，也认游戏程序本身；其他语言的游戏客户端不会再一直停在「等游戏打开」。
- 还没领免费额度时，游戏里的提示改成告诉你去哪里领；连上后没人说话时，提示可以先在聊天框打一句话按 Ctrl+T 试试。
- 反馈问题时可以选择「附带排障信息」：版本、系统、游戏和插件的连接过程、出错的位置，不含聊天内容、角色名和兑换码。提交前可以查看会发送的全部内容；这份记录平时只存在你的电脑上。
- New "Getting started" checklist with specific reasons when the game or addon can't connect; the game window is now found for every client language; feedback can optionally include troubleshooting info (never chat content).

## 2.0.1（2026-12-01）
- 程序和安装界面改用新网址 runelingo.com（还是同一个服务，余额不变）；从旧版升级时配置里的旧地址自动换成新的。
- 打开程序就自动开始翻译，不用再点「启动」；领过免费额度后，按钮变成「购买兑换码」。
- The app now uses runelingo.com; translation starts automatically when the app opens.

## 2.0.0 / 插件 2.17（2026-12-01）
- 改名为 RuneLingo（原名 ChatBridge / 魔兽聊天翻译）。安装目录、配置、余额都不变，旧版点「检查更新」即可升级。
- 支持魔兽世界全部 9 种客户端语言互译：简体中文、繁体中文、英语、韩语、德语、法语、西班牙语、葡萄牙语、意大利语、俄语。
- 第一次打开时选择「我的语言」和「服务器语言」；程序和游戏内插件的界面跟随你选择的语言。
- 新官网 <https://runelingo.com>，有 10 种语言的页面。
- Renamed to RuneLingo. Translation between all 9 WoW client languages; the app and the in-game addon follow the language you choose.

## 1.4.7 / 插件 2.14（2026-11-28）
- 翻译页现在也显示你自己发出去的密语（「→对方: 你说的话」），一场密语对话不再只看得到对方那一半。自己的话不翻译、不扣额度。
- 用 `/cb off` 关掉翻译、或者一个频道都没勾选时，「翻译」按钮会变成暗红色并写着「已关闭」/「未选频道」，展开翻译页时也会提示怎么打开。以前这时一切看起来正常，只是没有译文。
- 把「翻译」按钮拖到屏幕左边或底边时，翻译页会自动往右挪 / 改到按钮上方，不再有一部分跑到屏幕外。
- 修正：翻译页创建到一半出错时，这次登录就一直没有「翻译」按钮；现在下次过加载画面会重建。
- 修正：带物品链接的消息偶尔会排到后来的消息后面。
- 插件更新后要在游戏里输入 /reload（或重新登录）才生效。
- Your own outgoing whispers now appear on the translation page; the button shows when translation is turned off or no channel is selected; the page can no longer end up off-screen; message order is kept while an item name is loading.

## 1.4.6 / 插件 2.13（2026-11-28）
- 修正：翻译页里已经有译文了，中间那张「翻译程序已连上，等待聊天…」的提示卡有时还盖在上面。
- 修正：还没人说话时点「用量」，提示卡会盖在用量数字上。
- 修正：先开游戏、后开翻译程序时，要等到有人说话才显示翻译页；重载界面后「用量」按钮要点两次。现在插件每 20 秒和程序对一次状态，对不上最多 20 秒自己恢复。
- 修正：按 Ctrl+T 的话太长时，以前会悄悄截掉后半句并清空输入框；现在会提示分成两句，原文留着。
- 修正：拖动翻译页时界面被隐藏（Alt+Z、过场动画），翻译页可能直到重载都不再显示。
- 每次过加载画面（进副本、换大陆）不再重复打印「已加载」那句提示。
- 插件更新后要在游戏里输入 /reload（或重新登录）才生效。
- Fix: the "waiting for chat" card could stay on top of translated messages or the usage page; the addon now re-syncs its state with the desktop app every 20 s; over-long Ctrl+T text is no longer silently cut.

## 1.4.5（2026-11-28）
- 修正：1.4.3 和 1.4.4 里，启动器底部的「找回余额」「自带模型」「检查更新」「繁體中文」点了没反应（只有「反馈问题」能点）。顶部「有新版本」横幅上的「立即更新」一直能用，可以用它升级到这一版。
- 自带模型：逐家对照官方文档更新了服务商预设。DeepSeek 改用 `deepseek-flash`（`deepseek-chat` 已于 2026-07 停用）、OpenAI 改用 `gpt-6-luna`、Gemini 改用 `gemini-3.5-flash-lite`（`gemini-2.5-flash` 2026-12-01 停用）、智谱改用免费的 `glm-4.7-flash`；以前按预设保存的旧模型名会自动换成现在的，不用自己改。
- 自带模型：新一代模型默认「先思考再回答」，翻聊天用不着，现在会自动关掉，更快也更省；译文里不再夹带「Translation:」之类的解释。
- 自带模型窗口加了醒目提醒：魔兽专业词汇（黑话）的翻译是线上翻译服务专门训练出来的能力，自带模型没有，翻得准不准由你选的模型决定。
- 兑换框空着点「兑换」会有提示；翻译页拉得很窄时，等待提示不再被截断。
- Fix: footer links in the launcher did nothing in 1.4.3 / 1.4.4. Bring-your-own-model presets updated to each provider's current models (retired model names are mapped automatically) with "thinking" turned off for chat translation.

## 1.4.4（2026-11-28）
- 反馈窗口分成两页：「我的反馈」列出你提过的每个问题（新回复、已回复、等回复、已解决一眼看清），点哪条就看哪条的对话、单独回复这一条；「提新问题」新开一条。有新回复时打开就停在那一条。
- The feedback window now has two tabs: "My feedback" lists every ticket with its own conversation and reply box; "New issue" opens a new one.

## 1.4.3 · 插件 2.12（2026-11-28）
- 「反馈问题」变成工单：不用再留邮箱。我们会在 48 小时内在这里回复；有回复时，启动器的「反馈问题」会变红，游戏里的翻译页也会提示。看到回复后可以接着说。以前在程序里提交过的反馈也能看到回复。
- 哪个角色没启用 ChatBridge 插件，启动器会直接说是哪个角色、怎么打开。
- 翻译页等待聊天时说明：综合 / 交易频道默认不翻，右键「翻译」按钮可以勾上。
- 插件：切出游戏时露出来的提示卡不再一口咬定「翻译程序没开」。
- Feedback is now a ticket: no e-mail needed; we reply inside the app within 48 hours (the launcher and the in-game page tell you). The launcher names any character with the addon disabled.

## 1.4.2 · 插件 2.11（2026-11-27）
- 翻译页里能看到自己说的话了：用 Ctrl+T 发的，显示你打的中文和发出去的英文；直接打的字原样显示。自己的话不送去翻译，不算条数。
- 启动器会显示翻译接上游戏没有：还没找到游戏窗口时显示「等游戏打开」，找到了但没收到插件信号时显示「等插件信号」。超过 3 分钟还接不上，会提示该怎么办。
- Your own messages now show in the translation page (not translated, not counted). The launcher shows whether the translator has found the game window and the addon, and tells you what to do if it stays stuck.

## 1.4.1 · 插件 2.10（2026-11-27）
- 繁体：译文和队友的原话不再被台湾用词表重复替换（之前 gnome 会显示成「哥布林」、troll 显示成「食人妖」）。
- 按 Ctrl+T 发话不用再排在收到的消息后面；聊天刷屏时也不会把你要发的那句丢掉。
- 自动粘贴更稳：翻得慢（超过 6 秒）或者你一直按着键时只复制、不替你按 Ctrl+V；连按两次只贴最后一次。
- 物品链接：带随机后缀的装备名字完整显示；发话时新旧两种颜色写法的链接都能保留。
- 战网密语显示是谁发的；密语的独立窗口里也能用 Ctrl+T。
- 自带模型：换服务商时不会把上一家的密钥带过去；模型没返回内容、报错时提示更清楚。
- 额度用完后充值，翻译会自己恢复，不用重开。
- 更新和卸载更稳：下载时不能重复点；更新没装上会弹提示并保留旧版；安装路径带空格也能卸干净。
- 程序不会重复打开两个；配置文件不会被写坏。
- 游戏左上角被挡住时只提醒一次，不再每次都出红字。
- Fixes: Traditional Chinese double-substitution, Ctrl+T queueing, auto-paste timing, item link suffixes, Battle.net whisper names, updater and uninstaller robustness.

## 1.4.0 · 插件 2.9（2026-11-26）
- 队伍里的接话翻得更准：翻小队 / 团队 / 副本 / 密语时，会参考同一场对话刚才的几句（最多 3 句、2 分钟内）。公共频道、公会、说 / 喊不带。这几句只用来帮忙看懂，翻完就丢，不多扣额度。
- 物品 / 技能链接显示成你客户端里的名字：老外发的 [Arcanite Reaper] 在中文客户端里直接是 [奥金斧]（繁体客户端是台服译名）。
- 发话时可以带物品链接：聊天框里 Shift+点击插入的链接，按 Ctrl+T 翻译后还是能点的链接。
- 自带模型：直接选服务商（DeepSeek、OpenAI、Gemini、Claude、通义千问、智谱、硅基流动、OpenRouter、本机 Ollama / LM Studio），粘贴密钥就能用。
- 繁体：游戏名统一叫「永恆」。
- 有新版本时提示更显眼：启动器顶部出现横幅和「立即更新」按钮，游戏里的翻译页也会提示一句。
- Party replies use the last few lines as context; item/spell links show your client's localized names; links survive Ctrl+T; provider presets for bring-your-own-model.

## 1.3.5（2026-11-26）
- 翻译页会提示漏读：游戏画面左上角被别的窗口挡住、游戏最小化或卡顿时，程序没读到的聊天会提示「漏了几条」，并计入匿名连接统计。
- The translation page now tells you when chat lines were missed (game corner covered, minimized or stuttering).

## 1.3.4 · 插件 2.8（2026-11-26）
- 新增繁体中文：程序、游戏插件按 Windows 系统语言自动用简体或繁体，启动器底部可以手动切换；繁体用台湾的说法，图标是「譯」。
- 繁体模式下，游戏内翻译用台湾玩家的说法和台服译名（補師、滅團、奧格瑪、死亡礦坑……）；打繁体中文按 Ctrl+T 也能翻成英文。
- 队友插件的自动播报（Questie 任务进度、DBM、Details 等）不再翻译，也不显示在翻译页，不扣额度。
- Traditional Chinese (Taiwan wording) for the app, the addon and the translations; addon broadcast spam is skipped.

## 1.3.3（2026-11-25）
- 在「游戏设置」里用「浏览…」选完游戏目录、或者换游戏版本时，插件会自动装上。
- The addon is installed automatically after choosing the game folder or switching game version.

## 1.3.2（2026-11-25）
- 修正：游戏里「还能翻多少条」按你实际的单价算（之前买的额度显示少了）。
- Fix: the in-game "lines left" uses the server's per-account number.

## 1.3.1（2026-11-25）
- 第一次打开启动器、找到游戏时自动装好插件，不用再点「安装插件」。
- The addon is installed automatically on first launch.

## 1.3.0（2026-11-25）
- 启动器换了新界面：ChatBridge 标题、状态条、余额和游戏两张卡片；兑换和游戏设置放进小窗口。
- New launcher layout.

## 1.2.9（2026-11-25）
- 兑换框可以填推广码（绑定后送一份额度）。
- Promo codes in the redeem box.

## 1.2.8（2026-11-24）
- 启动器里可以直接「反馈问题」，可选附带诊断信息（版本、连接情况、各频道消息数，不含聊天内容）。
- 匿名报告连接状态（只有数字），用来统计「装好了却用不起来」的情况；界面和官网风格统一。
- In-app feedback with optional diagnostics; anonymous connection status; new look.

## 1.2.7（2026-11-24）
- 新电脑可以领取免费 200 条（30 天内有效）；正式名称 ChatBridge Translator。
- Free 200-line trial for new PCs.

## 1.2.6 · 插件 2.7（2026-11-16）
- 程序没开时，翻译页中间显示醒目的提示卡。
- A clear notice in the middle of the page when the app is not running.

## 1.2.5 · 插件 2.6（2026-11-16）
- 程序没开时，提示去官网下载。
- Point to the download page when the app is not running.

## 1.2.4 · 插件 2.5（2026-11-15）
- 背包、地图、专业等游戏窗口盖住翻译页时，译文自动让开；「已连上」的提示只显示一次。
- Translations step aside when a game window covers the page.

## 1.2.3（2026-11-14）
- 游戏里不再显示价格和兑换框；「用量」显示还能翻多少条。
- No prices or redeem box inside the game; usage shows lines left.

## 1.2.2（2026-11-14）
- 「翻译程序没开」的提示只在程序真的没开时显示。

## 1.2.1（2026-11-14）
- 翻译页半透明、鼠标滚轮翻看之前的消息、名字按职业染色；游戏先开、程序后开也能贴合翻译页。

## 1.2.0（2026-11-14）
- 首次公开：游戏插件 + Windows 程序，可以用线上翻译服务，也可以接自己的 OpenAI 兼容模型。
- Initial public release.
