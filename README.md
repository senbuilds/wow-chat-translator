# RuneLingo

**Real-time chat translator addon for World of Warcraft, built for WoW Forever.** Messages from other players are translated into your language as they
arrive and shown on a page next to the in-game chat box; what you type can be translated into your realm's language with
`Ctrl+T` before you send it. It understands the abbreviations and slang players actually use (oom, pst, LoS, brez, рл, 힐러).

**Now on Mac.** RuneLingo runs on Windows 10 / 11 and on macOS 14 or later (Apple silicon). Most WoW chat translators that
translate full sentences need a Windows program. [Mac setup guide](https://runelingo.com/en/wow-chat-translator-mac.html)

Formerly **ChatBridge**. Website and download: <https://runelingo.com/en/> · [Changelog](CHANGELOG.md) ·
[CurseForge](https://www.curseforge.com/wow/addons/chatbridge-translator) ·
[Wago](https://addons.wago.io/addons/runelingo) ·
[WoWInterface](https://www.wowinterface.com/downloads/info27338-RuneLingo-Real-TimeIn-GameChatTranslatorOpenSource9Languages.html) ·
[Install guide (Chinese)](https://runelingo.com/guide/install.html)

Guides: [Set up the WoW Forever chat translator in 3 minutes](https://runelingo.com/en/guide/wow-forever-chat-translator.html) ·
[WoW chat slang in Chinese, Korean and Russian](https://runelingo.com/en/guide/wow-chat-slang-chinese-korean-russian.html)

Guides in other languages: [한국어](https://runelingo.com/ko/guide/) · [Русский](https://runelingo.com/ru/guide/) ·
[Deutsch](https://runelingo.com/de/guide/) · [Français](https://runelingo.com/fr/guide/) ·
[Español](https://runelingo.com/es/guide/) · [Português](https://runelingo.com/pt/guide/) ·
[Italiano](https://runelingo.com/it/guide/) · [简体中文](https://runelingo.com/guide/) · [繁體中文](https://runelingo.com/hant/guide/)

- **All 9 client languages**: Simplified Chinese, Traditional Chinese, English, Korean, German, French, Spanish, Portuguese,
  Italian and Russian. Any language can be translated into any other.
- **Open source, GPL-3.0**: the in-game addon, the Windows and macOS programs and the installer scripts are all in this repository.
- **Bring your own model (BYOK)**: point the program at any OpenAI-compatible API (OpenAI, Gemini, DeepSeek, a local Ollama or
  LM Studio…) and translation goes straight to your model. Nothing is sent to our service and no credit is used.
- **Windows 10 / 11 and macOS 14 or later (Apple silicon).** Tested on WoW Forever (Interface 16001); other game versions have not been tested thoroughly.
  The macOS version covers text chat translation; Discord voice subtitles are Windows only for now.

## How it works

Game addons cannot go online. The addon in `addon/ChatBridge` encodes incoming chat as a small colour strip in the top-left
corner of the game window. The desktop program in `app/` reads the pixels of that strip from the screen, decodes the chat,
translates it and draws the translation over the addon's page in the game.
The program **only reads screen pixels**: it does not read game memory or change game files. When it pastes a translation for
you it simulates one `Ctrl+V`; you press Enter yourself.

## Two translation sources

1. **Hosted service (default).** Run by the maintainer and tuned for WoW slang. A new computer gets 200 free messages; after
   that it is pay-as-you-go (US$5 covers about 12,500 messages, estimated from average message length). The server code,
   prompts and glossaries are **not** in this repository.
2. **Your own model (free).** Click "Your own model" in the launcher and enter the API address, key and model name. The key is
   stored only in the config file on your computer. This mode uses a generic prompt without our WoW glossary.

## Run from source / build

Windows and Python 3.12. The macOS app is built on a Mac with `python mac/build_mac.py`.

```
python app/main.py              # launcher
python app/main.py --overlay    # translation window only
pip install pyinstaller pillow opencc
python build.py                 # build; output goes to dist/
```

Addon tests: `pip install lupa`, then `python tests/test_addon.py`.

Release installers are currently built by the maintainer from this source with `build.py` and are not code-signed yet, so
Windows SmartScreen shows a warning on first run. The same build can be reproduced with GitHub Actions
(`.github/workflows/build.yml`).

## Privacy

- The hosted service receives only the sentence to translate and an anonymous device ID. Chat content is not stored.
- With your own model, chat is sent only to the address you entered.
- Feedback can optionally include troubleshooting info (versions, connection history, error locations). It never contains
  chat content, character names or redeem codes, and you can view exactly what will be sent before sending.
- The program checks for updates on launch (this can be turned off during installation).
  Full policy: <https://runelingo.com/en/privacy.html>

## Code signing policy

Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).
(The application is under review; installers are unsigned until it is approved.)

- Committers and reviewers: [senbuilds](https://github.com/senbuilds)
- Approvers: [senbuilds](https://github.com/senbuilds)
- Privacy policy: <https://runelingo.com/en/privacy.html> (shown in the installer; the update check can be turned off there,
  and the hosted translation service can be replaced with the user's own model in the launcher).

## License

GPL-3.0, see [LICENSE](LICENSE). This project is not affiliated with Blizzard Entertainment. World of Warcraft is a trademark
of Blizzard Entertainment.

---

## 中文说明

**RuneLingo 魔兽聊天翻译**（原名 ChatBridge）是一款魔兽世界实时聊天翻译工具。别人的发言自动翻译成你的语言，显示在游戏聊天框旁的
「翻译」页；你输入的文字按 `Ctrl+T` 翻译成服务器语言后发出。支持魔兽世界全部 9 种客户端语言互译，内置术语库，缩写和黑话按游戏里的意思翻。

- 官网与下载：<https://runelingo.com> · 教程：[安装](https://runelingo.com/guide/install.html) ·
  [免费接 Gemini](https://runelingo.com/guide/free-gemini.html) · [魔兽黑话缩写大全](https://runelingo.com/guide/wow-slang.html)
- **开源**：游戏插件、Windows 和 macOS 程序、安装脚本都在本仓库，GPL-3.0。服务端代码、提示词和术语库不在本仓库。
- **自带模型**：在程序里点「自带模型」，填任何 OpenAI 兼容接口的地址、密钥和模型名，翻译直接发到你自己的模型，不经过线上服务、不消耗额度；
  密钥只保存在你自己电脑的配置文件里。自带模型不包含线上服务的术语库。
- **线上服务**：新电脑免费翻译 200 条；之后按量付费，US$5 约可翻译 12,500 条消息（按平均句长估算），额度不会过期。
- **安全**：程序只读取屏幕角落一小条色块的像素，不读取游戏内存，也不修改游戏文件。是否封号最终由暴雪决定，我们无法作出保证。
- 支持 Windows 10 / 11 和 macOS 14 及以上（Apple 芯片）；魔兽世界「无限」是实测过的版本。
