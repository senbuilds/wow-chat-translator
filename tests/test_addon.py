"""在 Lua 5.1 里用假的魔兽接口加载插件，模拟聊天事件，再用小程序的解码器读色块，核对两边一致。

运行：python tests/test_addon.py   （需要 pip install lupa）
"""
import locale
import os
import sys

import lupa.lua51 as lua51

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
import codec  # noqa: E402

STUBS = r"""
frames, printed, now = {}, {}, 0
local function widget()
    local w = { scripts = {}, events = {}, shown = true }
    local mt = {}
    mt.__index = function(t, k)
        return function() end          -- 没单独实现的方法都是空操作
    end
    setmetatable(w, mt)
    w.SetScript = function(self, name, fn) self.scripts[name] = fn end
    w.RegisterEvent = function(self, e) self.events[e] = true end
    w.Show = function(self) self.shown = true end
    w.Hide = function(self) self.shown = false end
    w.SetColorTexture = function(self, r, g, b, a) self.color = { r, g, b }; self.alpha = a end
    w.SetPoint = function(self, p, _, _, x, y) self.x, self.y = x, y; self.point = p end
    w.SetScale = function(self, s) self.scale = s end
    w.IsShown = function(self) return self.shown end
    w.IsVisible = function(self) return self.shown end
    w.GetLeft = function(self) return rawget(self, "l") end
    w.GetTop = function(self) return rawget(self, "t") end
    w.GetWidth = function(self) return rawget(self, "w") end
    w.GetHeight = function(self) return rawget(self, "h") end
    w.GetEffectiveScale = function(self) return rawget(self, "es") or 1 end
    w.GetRect = function(self)
        local l, t, wd, ht = rawget(self, "l"), rawget(self, "t"), rawget(self, "w"), rawget(self, "h")
        if not (l and t and wd and ht) then return nil end
        return l, t - ht, wd, ht
    end
    w.CreateFontString = function(self) return widget() end
    w.CreateTexture = function(self, _, layer)
        local t = widget(); t.layer = layer
        local list = rawget(self, "textures") or {}
        rawset(self, "textures", list)
        list[#list + 1] = t
        return t
    end
    return w
end
function CreateFrame(kind, name)
    local f = widget(); f.name = name
    frames[#frames + 1] = f
    return f
end
WorldFrame = widget()
UIParent = widget()
ChatFrame1 = widget()
IsControlKeyDown = function() return ctrl end
IsAltKeyDown = function() return false end
ChatFrame1EditBox = widget()
ChatFrame1EditBox.hooks = {}
ChatFrame1EditBox.text = ""
ChatFrame1EditBox.chatBridgeHooked = false   -- 假框体的未知字段默认是函数，这里显式置假
ChatFrame1EditBox.HookScript = function(self, name, fn) self.hooks[name] = fn end
ChatFrame1EditBox.GetText = function(self) return self.text end
ChatFrame1EditBox.SetText = function(self, t) self.text = t end
function boxtext() return ChatFrame1EditBox.text end
function typebox(t) ChatFrame1EditBox.text = t; ChatFrame1EditBox.hooks.OnTextChanged(ChatFrame1EditBox, true) end
function presskey(k, c) ctrl = c; ChatFrame1EditBox.hooks.OnKeyDown(ChatFrame1EditBox, k); ctrl = false end
function GetPhysicalScreenSize() return 1920, 1080 end
function GetTime() return now end
function UnitName() return "Senhu" end
function Ambiguate(n) return (n:gsub("%-.*", "")) end
function print(...) printed[#printed + 1] = table.concat({ ... }, " ") end
SlashCmdList = {}
secrets = {}
function issecretvalue(v) return secrets[v] == true end

function fire(event, ...)
    for _, f in ipairs(frames) do
        if f.scripts.OnEvent and (f.events[event]) then f.scripts.OnEvent(f, event, ...) end
    end
end
function tick(dt)
    now = now + dt
    for _, f in ipairs(frames) do
        if f.scripts.OnUpdate then f.scripts.OnUpdate(f, dt) end
    end
end
function strip_shown() return frames[1].shown end
function strip_scale() return frames[1].scale end
function strip_count() return #frames[1].textures end
function snapshot()
    local out = {}
    for _, t in ipairs(frames[1].textures) do
        if t.layer == "ARTWORK" then
            out[#out + 1] = t.x; out[#out + 1] = t.y
            out[#out + 1] = t.color[1]; out[#out + 1] = t.color[2]; out[#out + 1] = t.color[3]
        end
    end
    return out
end
"""


def read_strip(lua):
    """把假框体上的色块画成像素函数，交给真正的解码器。"""
    if not lua.eval("strip_shown()"):
        return None
    flat = list(lua.eval("snapshot()").values())
    grid = {}
    for i in range(0, len(flat), 5):
        x, y, r, g, b = flat[i:i + 5]
        grid[(int(x) // codec.CELL, int(-y) // codec.CELL)] = tuple(int(round(c * 255)) for c in (r, g, b))

    def pixel(x, y):
        return grid[(x // codec.CELL, y // codec.CELL)]

    return codec.decode(pixel)


def main():
    # Python 启动时会把字符分类设成系统区域（英文 Windows 是 cp1252），Lua 的 %s、%c 会跟着变，
    # 把中文 UTF-8 里的 0x85、0x9D 之类当成空白/控制字符。游戏里的 Lua 用的是 C 区域，这里对齐。
    locale.setlocale(locale.LC_CTYPE, "C")
    lua = lua51.LuaRuntime(unpack_returned_tuples=True, encoding=None)
    lua.execute(STUBS.encode())
    with open(os.path.join(ROOT, "addon", "ChatBridge", "ChatBridge.lua"), "rb") as f:
        lua.execute(f.read())
    fire, tick = lua.eval("fire"), lua.eval("tick")
    lua.execute(b"ChatBridge.BEAT_EVERY = 1e9")      # 心跳（每 20 秒重发位置）先关掉，下面各段按帧数核对；最后单独测它

    fire(b"ADDON_LOADED", b"ChatBridge")
    fire(b"PLAYER_ENTERING_WORLD")
    assert abs(lua.eval("strip_scale()") - 768 / 1080) < 1e-9, "缩放应让 1 单位 = 1 物理像素"
    assert lua.eval("strip_count()") == codec.COLS * codec.ROWS + 1

    seen = []

    def pump(seconds=1.0):
        t = 0.0
        while t < seconds:
            tick(0.02)
            t += 0.02
            got = read_strip(lua)
            if got and (not seen or seen[-1] != got):
                seen.append(got)

    # 登录后立刻发一次，加载画面结束后隔 1 秒、4 秒再各补发一次（共三轮）
    pump(6.0)
    assert [p for _, p in seen] == [b"@\t" + lua.eval("ChatBridge.VERSION") + b"\tSenhu", b"W\t0\t"] * 3, seen
    fire(b"LOADING_SCREEN_DISABLED")
    pump(6.0)
    assert len(seen) == 10, len(seen)

    # 翻译页：打开后把物理像素位置发给小程序；挪动聊天框会自动再发；关掉发 0
    lua.execute(b"""
        for _, f in ipairs(frames) do
            if f.name == "ChatBridgePanel" then f.l, f.t, f.w, f.h, f.es = 10, 300, 400, 200, 0.8 end
        end""")
    toggle = lua.eval("ChatBridge.TogglePage")
    toggle()
    pump(0.8)
    assert seen[-1][1] == b"W\t1,11,743,450,207,207,0\t", seen[-1]
    lua.execute(b'for _, f in ipairs(frames) do if f.name == "ChatBridgePanel" then f.l = 110 end end')
    pump(1.0)
    assert seen[-1][1] == b"W\t1,124,743,450,207,207,0\t", seen[-1]
    n = len(seen)
    pump(1.5)
    assert len(seen) == n, "位置没变就不该重复发"

    # 游戏窗口（比如专业窗口）盖到翻译页上：发 0 让译文先藏起来；窗口关了自动恢复。不挨着的窗口不影响
    lua.execute(b"TradeSkillFrame = CreateFrame('Frame', 'TradeSkillFrame'); "
                b"TradeSkillFrame.l, TradeSkillFrame.t, TradeSkillFrame.w, TradeSkillFrame.h = 200, 400, 300, 300")
    pump(0.8)
    assert seen[-1][1] == b"W	0	", seen[-1]
    lua.execute(b"TradeSkillFrame:Hide()")
    pump(0.8)
    assert seen[-1][1] == b"W	1,124,743,450,207,207,0	", seen[-1]
    lua.execute(b"CharacterFrame = CreateFrame('Frame', 'CharacterFrame'); "
                b"CharacterFrame.l, CharacterFrame.t, CharacterFrame.w, CharacterFrame.h = 900, 700, 300, 300")
    pump(0.8)
    assert seen[-1][1] == b"W	1,124,743,450,207,207,0	", "不挨着的窗口不该藏译文"
    lua.execute(b"CharacterFrame:Hide()")

    # 中间提示卡（还没收到过聊天时显示）：位置跟在矩形后面发给小程序，让它在同一位置盖上自己的卡
    lua.execute(b"for _, f in ipairs(frames) do if f.name == 'ChatBridgeCard' then "
                b"f.l, f.t, f.w, f.h, f.es = 124, 232, 372, 52, 0.8 end end")
    pump(0.8)
    assert seen[-1][1] == b"W	1,124,743,450,207,207,0,16,77,419,59	", seen[-1]
    lua.execute(b"ChatBridge.sawChat = true; ChatBridge.UpdateCard()")     # 收到聊天后卡收起
    pump(0.8)
    assert seen[-1][1] == b"W	1,124,743,450,207,207,0	", seen[-1]
    n = len(seen)
    toggle()
    pump(0.8)
    assert seen[-1][1] == b"W\t0\t", seen[-1]

    # 「只翻队友」默认开：说话、公会不发，小队和密语照发
    before = len(seen)
    fire(b"CHAT_MSG_SAY", b"city noise", b"Stranger")
    fire(b"CHAT_MSG_GUILD", b"guild chatter", b"Gm")
    fire(b"CHAT_MSG_YELL", b"LOUD", b"Stranger")
    fire(b"CHAT_MSG_PARTY", b"team talk", b"Mate")
    fire(b"CHAT_MSG_WHISPER", b"psst", b"Friend")
    pump(1.0)
    got = [p.decode() for _, p in seen[before:]]
    assert got == ["P\tMate\tteam talk", "H\tFriend\tpsst"], got

    # 按频道订阅：单独勾上「公会」后公会消息才发；右键设置窗口能建出来、能开关
    before = len(seen)
    set_sub = lua.eval("ChatBridge.SetSub")
    set_sub(b"G", True)
    fire(b"CHAT_MSG_GUILD", b"guild now on", b"Gm")
    fire(b"CHAT_MSG_SAY", b"still off", b"Stranger")
    set_sub(b"P", False)
    fire(b"CHAT_MSG_PARTY", b"party now off", b"Mate")
    pump(1.0)
    got = [p.decode() for _, p in seen[before:]]
    assert got == ["G\tGm\tguild now on"], got
    lua.eval("ChatBridge.ToggleSettings")()
    assert lua.eval('(function() for _, f in ipairs(frames) do if f.name == "ChatBridgeSettings" then return f.shown end end end)()') is True
    assert not any(b"\xe6\xb2\xa1\xe5\xbb\xba\xe6\x88\x90" in bytes(p) for p in lua.eval("printed").values()), "设置窗口建失败了"
    lua.eval("ChatBridge.ToggleSettings")()
    # 第一次装插件：聊天框里说一次要装电脑程序和下载地址；再进世界不重复说
    def site_lines():
        return sum(b"runelingo.com" in bytes(p) for p in lua.eval("printed").values())
    assert site_lines() == 1, site_lines()
    assert lua.eval("ChatBridgeDB.welcomed") is True      # 记下来了，下次进世界不再说
    lua.eval("ChatBridge.ApplyPreset")(b"team")
    assert lua.eval("ChatBridgeDB.subs.P") is True and lua.eval("ChatBridgeDB.subs.G") is False

    # 后面的用例测全部频道（公共频道先关着）
    lua.eval("ChatBridge.ApplyPreset")(b"all")
    set_sub(b"C", False)

    cases = [
        (b"CHAT_MSG_SAY", "hi", "Allin-Ethereum", "S\tAllin\thi"),
        (b"CHAT_MSG_PARTY", "lfm 1 healer |cffffffff|Hitem:1234::::|h[Glowing Staff]|h|r pst", "Bob",
         "P\tBob\tlfm 1 healer [Glowing Staff] pst"),
        (b"CHAT_MSG_PARTY_LEADER", "治疗没蓝了，等一下再拉 {rt8}", "队长", "P\t队长\t治疗没蓝了，等一下再拉 {rt8}"),
        (b"CHAT_MSG_RAID_WARNING", "x" * 600, "Rl", "X\tRl\t" + "x" * (codec.MAX_PAYLOAD - 5)),
        (b"CHAT_MSG_WHISPER", "  a || b  ", "Zed-Area52", "H\tZed\ta | b"),
    ]
    for event, text, sender, expect in cases:
        before = len(seen)
        fire(event, text.encode(), sender.encode())
        pump(0.6)
        assert len(seen) == before + 1, (event, seen[before:])
        assert seen[-1][1] == expect.encode(), (seen[-1][1].decode(errors="replace"), expect)

    # 公共频道（默认关）、空文本都不该发；自己说的话要发，名字后面带「这是我」的记号（\x1f 职业色 \x1e）
    before = len(seen)
    fire(b"CHAT_MSG_SAY", b"my own line", b"Senhu-Ethereum")
    fire(b"CHAT_MSG_CHANNEL", b"WTS stuff", b"Trader")
    fire(b"CHAT_MSG_SAY", b"|T123:0|t", b"Icon")
    pump(0.6)
    assert [p for _, p in seen[before:]] == [b"S\tSenhu\x1f\x1e\tmy own line"], seen[before:]
    before = len(seen)

    # 秘密值：只发「读不到」的通知，10 秒内只发一次
    lua.execute(b'secrets["SECRETTEXT"] = true')
    fire(b"CHAT_MSG_INSTANCE_CHAT", b"SECRETTEXT", b"Someone")
    fire(b"CHAT_MSG_INSTANCE_CHAT", b"SECRETTEXT", b"Someone")
    pump(0.6)
    assert len(seen) == before + 1 and seen[-1][1].startswith(b"!\tI\t"), seen[before:]
    # 2.25：一起带上当时开着哪几种限制、在不在首领战、地图编号；查询接口报错、返回秘密值时那一项留空，通知照发
    for setup, expect in (
            (b"""C_RestrictedActions = { IsAddOnRestrictionActive = function(k) return k == 0 or k == 5 end }
                 IsEncounterInProgress = function() return false end
                 GetInstanceInfo = function() return "x", "party", 1, "", 5, 0, false, 229 end""", b"05,0,229"),
            (b"""C_RestrictedActions = { IsAddOnRestrictionActive = function(k) if k == 0 then error("x") end return k == 1 end }
                 IsEncounterInProgress = function() return true end
                 secrets[229] = true""", b"1,1,"),
            (b"""C_RestrictedActions = nil; IsEncounterInProgress = nil; GetInstanceInfo = nil; secrets[229] = nil""", b",,")):
        lua.execute(setup)
        pump(11)
        before = len(seen)
        fire(b"CHAT_MSG_INSTANCE_CHAT", b"SECRETTEXT", b"Someone")
        pump(0.6)
        got = [p for _, p in seen[before:] if p.startswith(b"!")]
        assert got == [b"!\tI\t" + expect], (got, expect)

    # 连发 5 条，全部按顺序收到，序号连续
    before = len(seen)
    for i in range(5):
        fire(b"CHAT_MSG_GUILD", ("burst %d" % i).encode(), b"Gm")
    pump(2.0)
    got = [p.decode() for _, p in seen[before:]]
    got = [m for m in got if not m.startswith("W\t")]      # 定时报的翻译页位置不算
    assert got == ["G\tGm\tburst %d" % i for i in range(5)], got
    seqs = [s for s, _ in seen[before:]]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs))), seqs

    # 队列发完后色块要收起来
    pump(0.6)
    assert not lua.eval("strip_shown()")

    # 斜杠命令
    slash = lua.eval("SlashCmdList.CHATBRIDGE")
    before = len(seen)
    slash(b"test")
    slash(b"channel")
    fire(b"CHAT_MSG_CHANNEL", b"WTS stuff", b"Trader")
    slash(b"")
    pump(1.0)
    got = [p.decode() for _, p in seen[before:]]
    assert got[0].startswith("T\tChatBridge\t") and got[1] == "C\tTrader\tWTS stuff", got

    # 发消息：聊天框里打中文，Ctrl+T 或末尾两个分号触发
    typebox, presskey, boxtext = lua.eval("typebox"), lua.eval("presskey"), lua.eval("boxtext")
    before = len(seen)
    typebox("治疗没蓝了，等一下再拉".encode())
    presskey(b"T", False)          # 没按 Ctrl：不触发
    assert boxtext() != b""
    presskey(b"T", True)
    assert boxtext() == b""
    typebox("谢谢大家;;".encode())
    assert boxtext() == b""
    typebox("打得好；；".encode())
    typebox(b"plain typing; no trigger")
    assert boxtext() == b"plain typing; no trigger"
    pump(1.5)
    got = [p.decode() for _, p in seen[before:]]
    assert got == ["Q\t\t治疗没蓝了，等一下再拉", "Q\t\t谢谢大家", "Q\t\t打得好"], got

    # 用量页：点「用量」切过去（翻译页自动打开，内容区大小不变），再点切回来
    before = len(seen)
    lua.eval("ChatBridge.RequestUsage")()
    pump(1.5)
    got = [p for _, p in seen[before:]]
    assert b"U\t1\t" in got and got[-1] == b"W\t1,124,743,450,207,207,0\t", got
    # 游戏里不能有兑换码输入框（暴雪插件政策：游戏内不出现付费相关的东西）
    assert lua.eval("ChatBridge.Redeem") is None
    assert lua.eval('(function() for _, f in ipairs(frames) do if f.name == "ChatBridgeRedeemBox" then return true end end return false end)()') is False
    before = len(seen)
    lua.eval("ChatBridge.RequestUsage")()
    pump(1.5)
    got = [p for _, p in seen[before:]]
    assert b"U\t0\t" in got and got[-1] == b"W\t1,124,743,450,207,207,0\t", got
    lua.eval("ChatBridge.ResetLayout")()
    assert lua.eval("ChatBridgeDB.panelBox") is None

    # 职业颜色：带 GUID 的消息，名字后面带 \x1f + 6 位颜色；拿不到职业就不带
    lua.execute(b"""
        RAID_CLASS_COLORS = { PALADIN = { r = 0.96, g = 0.55, b = 0.73 } }
        function GetPlayerInfoByGUID(g) if g == "Player-1-PAL" then return "Paladin", "PALADIN" end end
    """)
    before = len(seen)
    fire(b"CHAT_MSG_PARTY", b"heal pls", b"Holy-Server", b"", b"", b"", b"", 0, 0, b"", 0, 1, b"Player-1-PAL")
    fire(b"CHAT_MSG_PARTY", b"no guid here", b"Mystery")
    pump(1.0)
    got = [p for _, p in seen[before:] if not p.startswith(b"W\t")]
    assert got == [b"P\tHoly\x1ff58cba\theal pls", b"P\tMystery\tno guid here"], got

    # 滚轮：还没发出去的滚动合并成一条
    before = len(seen)
    for d in (1, 1, 1, -1):
        lua.eval("ChatBridge.EnqueueScroll")(d)
    pump(1.0)
    assert [p for _, p in seen[before:]] == [b"V\t2\t"], seen[before:]

    # 小程序晚于游戏启动：30 秒没发过位置，下一条聊天前顺手补发一次位置
    lua.execute(b"now = now + 40")
    before = len(seen)
    fire(b"CHAT_MSG_PARTY", b"late app", b"Mate")
    pump(1.0)
    got = [p for _, p in seen[before:]]
    assert got[0].startswith(b"W\t") and got[-1] == b"P\tMate\tlate app", got
    before = len(seen)
    fire(b"CHAT_MSG_PARTY", b"again", b"Mate")
    pump(1.0)
    assert [p for _, p in seen[before:]] == [b"P\tMate\tagain"], "刚补发过就不该再发"

    # 物品链接：用编号查本机客户端的名字（中文客户端就是中文名），换进方括号
    lua.execute("""
        names, requested, timers = { [12784] = "奥金斧" }, {}, {}
        C_Item = { GetItemNameByID = function(id) return names[id] end,
                   RequestLoadItemDataByID = function(id) requested[#requested + 1] = id end }
        C_Timer = { After = function(_, f) timers[#timers + 1] = f end }
        function runtimers() local t = timers; timers = {}; for _, f in ipairs(t) do f() end end
    """.encode())
    link = "|cffa335ee|Hitem:%d::::::::60:::::|h[%s]|h|r"
    before = len(seen)
    fire(b"CHAT_MSG_PARTY", ("WTS " + link % (12784, "Arcanite Reaper") + " 50g").encode(), b"Mate")
    pump(1.0)
    assert [p.decode() for _, p in seen[before:]] == ["P\tMate\tWTS [奥金斧] 50g"], seen[before:]
    # 本机还没缓存的物品：先让客户端去取，等一下再发；取到了用中文名
    before = len(seen)
    fire(b"CHAT_MSG_PARTY", ("need " + link % (999, "Felstriker") + " ?").encode(), b"Mate")
    pump(1.0)
    assert len(seen) == before and list(lua.eval("requested").values()) == [999], "没缓存的物品应先等一下"
    lua.execute("names[999] = '魔王之刃'".encode())
    lua.eval("runtimers")()
    pump(1.0)
    assert [p.decode() for _, p in seen[before:]] == ["P\tMate\tneed [魔王之刃] ?"], seen[before:]
    # 一直取不到：照原名发，不卡住
    before = len(seen)
    fire(b"CHAT_MSG_PARTY", ("lol " + link % (555, "Mystery Thing")).encode(), b"Mate")
    lua.eval("runtimers")()
    pump(1.0)
    assert [p.decode() for _, p in seen[before:]] == ["P\tMate\tlol [Mystery Thing]"], seen[before:]

    # 发话时插了物品链接：送去翻的是 {1} 占位符；译文贴回聊天框后换回真链接
    mine = link % (12784, "奥金斧")
    before = len(seen)
    lua.eval("typebox")(("出 " + mine + " 50金;;").encode())
    pump(1.0)
    assert [p.decode() for _, p in seen[before:]] == ["Q\t\t出 {1} 50金"], seen[before:]
    lua.eval("typebox")(b"WTS {1} 50g")
    assert lua.eval("boxtext()").decode() == "WTS " + mine + " 50g", lua.eval("boxtext()")
    lua.eval("typebox")(b"plain {1} text")
    assert lua.eval("boxtext()") == b"plain {1} text", "换过一次就不再换"
    lua.eval("typebox")(b"")

    # ------------------------------------------------------------------
    # 2.10 的修改
    # ------------------------------------------------------------------
    def out(before):
        """before 之后收到的消息；翻译页位置（W）可能随时插进来，和这里要核对的顺序无关，滤掉"""
        return [p.decode() for _, p in seen[before:] if not p.startswith(b"W\t")]

    # 版本号：插件和 toc 一致
    with open(os.path.join(ROOT, "addon", "ChatBridge", "ChatBridge.toc"), encoding="utf-8") as f:
        assert "## Version: 2.26\n" in f.read()
    assert lua.eval("ChatBridge.VERSION") == b"2.26"
    # /rl 是很多玩家和插件给 /reload 用的简写：不能占（2.17 占过，工单 51020b1e）
    cmds = [lua.eval("SLASH_CHATBRIDGE%d" % i) for i in range(1, 6)]
    assert b"/rl" not in cmds and b"/cb" in cmds and b"/runelingo" in cmds, cmds

    # 1) 发话时的链接占位符：新引擎的 |cnIQ4: 颜色写法和老的 |cff…… 都认，编号按出现顺序
    newstyle = "|cnIQ4:|Hitem:19019::::::::70:::::|h[雷霆之怒]|h|r"
    before = len(seen)
    typebox(("出 " + newstyle + " 和 " + mine + ";;").encode())
    pump(0.6)
    assert out(before) == ["Q\t\t出 {1} 和 {2}"], seen[before:]
    typebox(b"WTS {1} and {2}")
    assert boxtext().decode() == "WTS " + newstyle + " and " + mine, boxtext()
    assert lua.eval("ChatBridge.outLinks") is None, "都换回去了，表应该清空"
    # 没跟着链接的 |cn…: 颜色前缀也要剥掉，不能带着转义送去翻
    before = len(seen)
    typebox("|cnIQ2:绿字|r 你好;;".encode())
    pump(0.6)
    assert out(before) == ["Q\t\t绿字 你好"], seen[before:]

    # 8) 连着两次 Ctrl+T：第二句不带链接，不能清掉第一句还没用掉的链接
    before = len(seen)
    typebox(("出 " + mine + ";;").encode())
    typebox("谢谢;;".encode())
    pump(1.0)
    assert out(before) == ["Q\t\t出 {1}", "Q\t\t谢谢"], seen[before:]
    typebox(b"WTS {1}")
    assert boxtext().decode() == "WTS " + mine, boxtext()
    # 两句都带链接：编号接着排（{1}、{2}），哪句译文先贴回来都各自换对；全换完后编号回到 {1}
    before = len(seen)
    typebox(("出 " + mine + ";;").encode())
    typebox(("收 " + newstyle + ";;").encode())
    pump(1.0)
    assert out(before) == ["Q\t\t出 {1}", "Q\t\t收 {2}"], seen[before:]
    typebox(b"WTB {2}")                                   # 第二句的译文先回来
    assert boxtext().decode() == "WTB " + newstyle, boxtext()
    typebox(b"WTS {1} {1}")                               # 同一个占位符出现两次也都换
    assert boxtext().decode() == "WTS " + mine + " " + mine, boxtext()
    before = len(seen)
    typebox(("再出 " + mine + ";;").encode())
    pump(0.6)
    assert out(before) == ["Q\t\t再出 {1}"], seen[before:]
    lua.execute(b"now = now + 61")                        # 60 秒没用：作废，不再替换
    typebox(b"late {1}")
    assert boxtext() == b"late {1}" and lua.eval("ChatBridge.outLinks") is None
    typebox(b"")

    # 2) 队列优先级：控制类排在所有没发出的聊天前面（控制类之间先后不变）；满了只丢最老的聊天
    enq, scroll = lua.eval("ChatBridge.Enqueue"), lua.eval("ChatBridge.EnqueueScroll")
    pump(0.6)
    before = len(seen)
    for i in range(35):                                   # 上限 30：m0~m4 被挤掉
        enq(("P\tMate\tm%d" % i).encode())
    enq("Q\t\t我要发的话".encode())                        # 控制类各挤掉一条最老的聊天（m5、m6、m7）
    enq(b"A\t\t")
    scroll(1)
    scroll(2)                                             # 队尾是聊天也要能和上一条滚动合并
    pump(9.0)
    assert out(before) == ["Q\t\t我要发的话", "A\t\t", "V\t3\t"] + ["P\tMate\tm%d" % i for i in range(8, 35)], out(before)
    # 排着的全是控制类：一条都不丢（哪怕超过上限），这时新来的聊天让路
    before = len(seen)
    for i in range(32):
        enq(("Q\t\tn%d" % i).encode())
    enq(b"P\tMate\tno room")
    pump(9.0)
    assert out(before) == ["Q\t\tn%d" % i for i in range(32)], out(before)
    # 真实路径：聊天刷屏后按 Ctrl+T，这句话下一个就发
    before = len(seen)
    for i in range(6):
        fire(b"CHAT_MSG_PARTY", ("spam %d" % i).encode(), b"Mate")
    typebox("等我一下;;".encode())
    pump(2.5)
    assert out(before) == ["Q\t\t等我一下"] + ["P\tMate\tspam %d" % i for i in range(6)], out(before)

    # 3) 带随机后缀的物品：先拿整串链接查（带后缀的本地名），查不到再退回按编号查
    lua.execute("""
        fullnames, infomode, namecalls, infocalls = {}, "ok", 0, 0
        local byId = C_Item.GetItemNameByID
        C_Item.GetItemNameByID = function(id) namecalls = namecalls + 1; return byId(id) end
        function GetItemInfo(arg)
            infocalls = infocalls + 1
            if infomode == "error" then error("boom") end
            if infomode == "secret" then return "SECRETNAME" end
            if type(arg) == "string" then return fullnames[arg] end
        end
        secrets["SECRETNAME"] = true
        names[7460] = "勇士护腿"
        fullnames["item:7460:0:0:0:0:0:584:0"] = "灵猴之勇士护腿"
    """.encode())
    suffixed = "|cff1eff00|Hitem:7460:0:0:0:0:0:584:0|h[Champion's Leggings of the Monkey]|h|r"
    for mode, expect in (("ok", "灵猴之勇士护腿"), ("secret", "勇士护腿"), ("error", "勇士护腿")):
        lua.execute(('infomode = "%s"' % mode).encode())
        before = len(seen)
        fire(b"CHAT_MSG_PARTY", ("WTS " + suffixed).encode(), b"Mate")
        pump(0.6)
        assert out(before) == ["P\tMate\tWTS [%s]" % expect], (mode, out(before))
    lua.execute(b'infomode = "ok"')

    # 4) 一条消息只查一遍名字（以前 onChat 查一遍、Clean 又查一遍）
    lua.execute(b"namecalls, infocalls = 0, 0")
    before = len(seen)
    fire(b"CHAT_MSG_PARTY", ("WTS " + link % (12784, "Arcanite Reaper")).encode(), b"Mate")
    pump(0.6)
    assert out(before) == ["P\tMate\tWTS [奥金斧]"], out(before)
    assert (lua.eval("infocalls"), lua.eval("namecalls")) == (1, 1), (lua.eval("infocalls"), lua.eval("namecalls"))
    assert lua.eval("ChatBridge.Clean")(("x " + suffixed).encode()).decode() == "x [灵猴之勇士护腿]"   # Clean 仍是「查名字 + 剥转义」

    # 5) 战网密语：发言人是受保护名字串，用第 13 个参数 bnSenderID 认人
    def bn(text, bn_id, sender=b"|Kp12|k"):
        fire(b"CHAT_MSG_BN_WHISPER", text, sender, b"", b"", b"", b"", 0, 0, b"", 0, 1, b"", bn_id)
    before = len(seen)
    bn(b"hey", 12)                                        # 没有 C_BattleNet：用能区分人的占位名
    bn(b"yo", 13)
    pump(1.0)
    assert out(before) == ["B\t战网好友12\they", "B\t战网好友13\tyo"], out(before)
    lua.execute("""
        bninfo = {
            [21] = { battleTag = "Bob#1234", accountName = "|Kq21|k" },
            [22] = { accountName = "Alice Real" },
            [23] = { accountName = "|Kq23|k" },                       -- 名字也是受保护串：剥完是空的
            [24] = { battleTag = "SECRETNAME", accountName = "SECRETNAME" },
        }
        C_BattleNet = { GetAccountInfoByID = function(id)
            if id == 25 then error("boom") end
            return bninfo[id]
        end }
    """.encode())
    before = len(seen)
    for i in range(21, 27):
        bn(b"m", i)
    pump(2.0)
    assert out(before) == ["B\t%s\tm" % n for n in ("Bob", "Alice Real", "战网好友23", "战网好友24", "战网好友25", "战网好友26")], out(before)
    # 编号本身是秘密值 / 没带编号：退回老办法（名字串剥掉后是「?」），不报错
    lua.execute(b"secrets[99] = true")
    before = len(seen)
    bn(b"m", 99)
    fire(b"CHAT_MSG_BN_WHISPER", b"n", b"|Kp12|k")
    pump(1.0)
    assert out(before) == ["B\t?\tm", "B\t?\tn"], out(before)
    # 重试路径（物品没缓存，0.4 秒后再走一遍）也带着编号
    before = len(seen)
    bn(("look " + link % (4242, "Uncached Thing")).encode(), 21)
    lua.eval("runtimers")()
    pump(0.6)
    assert out(before) == ["B\tBob\tlook [Uncached Thing]"], out(before)
    # 秘密内容照旧只发「读不到」
    lua.execute(b"now = now + 20")
    before = len(seen)
    bn(b"SECRETTEXT", 21)
    pump(0.6)
    assert [m[:4] for m in out(before)] == ["!\tB\t"], out(before)

    # 6) 自己说的话：有 GUID 就比 GUID——跨服同名的别人照翻，自己的话不翻；没 GUID 才比名字
    lua.execute(b'function UnitGUID(unit) if unit == "player" then return "Player-1-ME" end end')

    def say(text, sender, guid=None):
        args = (b"", b"", b"", b"", 0, 0, b"", 0, 1, guid) if guid else ()
        fire(b"CHAT_MSG_SAY", text, sender, *args)
    before = len(seen)
    say(b"same name other realm", b"Senhu-Stormrage", b"Player-2-OTHER")
    say(b"mine by guid", b"Senhu-Ethereum", b"Player-1-ME")
    say(b"mine by name", b"Senhu-Ethereum")
    say(b"hello", b"Other", b"Player-3-X")
    pump(1.6)
    raw = out(before)
    assert raw == ["S\tSenhu\tsame name other realm", "S\tSenhu\x1f\x1e\tmine by guid",
                   "S\tSenhu\x1f\x1e\tmine by name", "S\tOther\thello"], raw   # 同名别人不带记号，自己的两句都带
    lua.execute(b'secrets["Player-1-ME"] = true')         # 自己的 GUID 读出来是秘密值：不拿它比，退回比名字
    before = len(seen)
    say(b"x", b"Senhu-Ethereum", b"Player-2-OTHER")
    say(b"y", b"Other", b"Player-3-X")
    pump(1.0)
    raw = out(before)
    assert raw == ["S\tSenhu\x1f\x1e\tx", "S\tOther\ty"], raw
    lua.execute(b'secrets["Player-1-ME"] = nil')

    # 7) 临时聊天窗口（ChatFrame11 起）也要挂上 Ctrl+T：游戏开临时窗口后再挂一遍
    lua.execute(b"""
        hookcalls, openhooks = 0, {}
        function FCF_OpenTemporaryWindow() end
        function hooksecurefunc(name, fn)
            hookcalls = hookcalls + 1
            assert(name == "FCF_OpenTemporaryWindow")
            local orig = _G[name]
            _G[name] = function(...) orig(...); fn(...) end
        end
        function mkbox(name)
            local b = CreateFrame("EditBox", name)
            b.hooks, b.text, b.chatBridgeHooked = {}, "", false
            b.HookScript = function(self, n, fn) assert(self.hooks[n] == nil, "hooked twice"); self.hooks[n] = fn end
            b.GetText = function(self) return self.text end
            b.SetText = function(self, t) self.text = t end
            _G[name] = b
            return b
        end
    """)
    fire(b"PLAYER_ENTERING_WORLD")
    fire(b"PLAYER_ENTERING_WORLD")                        # 每次过图都会触发：钩子只能装一次
    assert lua.eval("hookcalls") == 1, lua.eval("hookcalls")
    pump(6.0)
    lua.execute(b'CHAT_FRAMES = { "ChatFrame1", "ChatFrame11" }; mkbox("ChatFrame11EditBox"); FCF_OpenTemporaryWindow()')
    assert lua.eval("ChatFrame11EditBox.hooks.OnKeyDown ~= nil and ChatFrame11EditBox.hooks.OnTextChanged ~= nil")
    lua.execute(b"FCF_OpenTemporaryWindow()")             # 再开一个：已挂过的不重复挂（重复会触发上面的 assert）
    before = len(seen)
    lua.execute("ChatFrame11EditBox.text = '密语窗口里的话'; ctrl = true; "
                "ChatFrame11EditBox.hooks.OnKeyDown(ChatFrame11EditBox, 'T'); ctrl = false".encode())
    pump(0.6)
    assert out(before) == ["Q\t\t密语窗口里的话"] and lua.eval("ChatFrame11EditBox.text") == b"", out(before)

    # 9) 遮挡检测碰到秘密数值 / 报错的框体：当它不存在，位置上报不能停
    def last_w():
        return [p for _, p in seen if p.startswith(b"W\t")][-1]
    pump(1.0)
    shown = b"W\t1,124,743,450,207,207,0\t"
    assert last_w() == shown, last_w()
    # 位置上明明盖住了翻译页，但 GetRect 返回的是秘密数值：不能拿来算，当没这个框体
    lua.execute(b"""
        for _, v in ipairs({ 200.5, 100.5, 300.5 }) do secrets[v] = true end
        MailFrame = CreateFrame('Frame', 'MailFrame')
        MailFrame.GetRect = function() return 200.5, 100.5, 300.5, 300.5 end
    """)
    pump(1.0)
    assert last_w() == shown, "秘密数值的框体不该参与遮挡判断"
    lua.execute(b"MailFrame.GetRect = function() return 200, 100, 300, 300 end")   # 同一位置、普通数值：确实算盖住
    pump(1.0)
    assert last_w() == b"W\t0\t", last_w()
    lua.execute(b"MailFrame.GetRect = function() error('secret arithmetic') end")   # 这个框体一查就报错
    pump(1.0)                                             # 以前错误会从 OnUpdate 里冒出来（这里 tick 直接抛异常）
    assert last_w() == shown, last_w()
    lua.execute(b"TradeSkillFrame:Show()")                # 一个框体报错不连累别的框体的判断
    pump(1.0)
    assert last_w() == b"W\t0\t", last_w()
    lua.execute(b"TradeSkillFrame:Hide(); MailFrame:Hide()")
    pump(1.0)
    assert last_w() == shown, last_w()
    # 算位置本身出错：OnUpdate 不报错，恢复后照常上报
    lua.execute(b"realPageRect = ChatBridge.PageRect; ChatBridge.PageRect = function() error('boom') end")
    lua.eval("ChatBridge.Announce")()
    before = len(seen)
    pump(5.0)
    assert out(before) == ["@\t2.26\tSenhu"] * 2, out(before)      # 位置发不了，「我在线」照发
    lua.execute(b"ChatBridge.PageRect = realPageRect; "
                b"for _, f in ipairs(frames) do if f.name == 'ChatBridgePanel' then f.l = 210 end end")
    pump(1.0)
    assert last_w() == b"W\t1,236,743,450,207,207,0\t", last_w()

    # 下面两条查的是官网文件。官网不进开源仓库（那边的自动构建也跑这个测试），所以文件在才查。
    index_html = os.path.join(ROOT, "site", "index.html")
    if os.path.exists(index_html):
        # 10) 官网「上次买的兑换码」：只有请求成功且服务器说已兑换才记成已用，临时错误照常显示
        with open(index_html, encoding="utf-8") as f:
            page = f.read()
        assert "!j.code" not in page, "不带 code 的响应（502、429）不能当成已兑换"
        assert "return r.ok ? r.json() : null;" in page and "if (j && j.used) {" in page

    if os.path.exists(os.path.join(ROOT, "tools", "build_hant.py")) and os.path.isdir(os.path.join(ROOT, "site", "guide")):
        # 11) 繁体页的人机验证组件用繁体
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import build_hant
        import i18n
        mode, i18n._mode = i18n._mode, "hant"
        try:
            hant = build_hant.to_hant_page("<script>turnstile.render('#captcha', {sitekey: K, language: 'zh-cn',});</script>", "trial.html")
        finally:
            i18n._mode = mode
        assert "language: 'zh-tw'" in hant and "zh-cn" not in hant, hant

    # 12) 2.13：心跳、自己说话也收等待卡、太长的话不截断、「已加载」只说一次
    def printed_count(needle):
        return sum(needle.encode() in bytes(p) for p in lua.eval("printed").values())
    if lua.eval("ChatBridge.PageRect()") == b"0":
        toggle()
    pump(1.0)
    lua.execute(b"ChatBridge.BEAT_EVERY = 20")
    before = len(seen)
    pump(45.0)                                         # 什么都没变，45 秒里也要重发两轮位置和「是不是用量页」
    beat = [p for _, p in seen[before:]]
    rounds = beat.count(b"U\t0\t")           # 计时器之前就在走，45 秒里是 2 或 3 轮
    assert rounds in (2, 3) and sum(p.startswith(b"W\t1,") for p in beat) == rounds and len(beat) == 2 * rounds, beat
    lua.execute(b"ChatBridge.BEAT_EVERY = 1e9")
    # 2.21 队伍标识（语音字幕合并识别用）：借滚轮消息的格式发 "V\t0\t队长名-服务器"
    lua.execute(b"""
        grouped, raid, leaderUnit, names = false, false, "party2", {}
        function IsInGroup() return grouped end
        function IsInRaid() return raid end
        function UnitIsGroupLeader(u) return u == leaderUnit end
        function UnitFullName(u) local n = names[u]; if n then return n[1], n[2] end end
        function GetNormalizedRealmName() return "MyRealm" end
        names.party2 = { "Bob", "" }; names.player = { "Senhu", nil }; names.raid7 = { "Amy", "OtherRealm" }
    """)
    before = len(seen)
    fire(b"GROUP_ROSTER_UPDATE")
    pump(0.5)
    assert out(before) == [], out(before)                  # 一直没进过队伍：不发，不占色块
    lua.execute(b"grouped = true")
    fire(b"GROUP_ROSTER_UPDATE")
    fire(b"GROUP_ROSTER_UPDATE")
    pump(0.5)
    assert out(before) == ["V\t0\tBob-MyRealm"], out(before)       # 进队：发一次；同服的队长补上自己的服务器名
    lua.execute(b'leaderUnit = "player"')
    fire(b"PARTY_LEADER_CHANGED")
    pump(0.5)
    assert out(before)[-1] == "V\t0\tSenhu-MyRealm", out(before)    # 换队长：马上更新
    lua.execute(b'raid = true; leaderUnit = "raid7"')
    fire(b"GROUP_ROSTER_UPDATE")
    pump(0.5)
    assert out(before)[-1] == "V\t0\tAmy-OtherRealm", out(before)   # 团队里跨服的队长：用他自己的服务器名
    lua.execute(b'leaderUnit = "raid9"')
    count = len(out(before))
    fire(b"GROUP_ROSTER_UPDATE")
    pump(0.5)
    assert len(out(before)) == count                       # 队长的信息还没到：不发，等下一次
    lua.execute(b'leaderUnit = "raid7"; secrets["Amy"] = true')
    fire(b"GROUP_ROSTER_UPDATE")
    pump(0.5)
    assert len(out(before)) == count                       # 名字是读不了的秘密数值：不发、不报错
    lua.execute(b'secrets["Amy"] = nil; ChatBridge.BEAT_EVERY = 20')
    before = len(seen)
    pump(45.0)
    assert out(before).count("V\t0\tAmy-OtherRealm") in (2, 3), out(before)   # 在队伍里：跟着心跳重发（电脑程序可能刚启动）
    lua.execute(b"grouped = false")
    fire(b"GROUP_ROSTER_UPDATE")
    before = len(seen)
    pump(45.0)
    assert out(before).count("V\t0\t-") == 1 and not any(p.startswith("V\t0\tA") for p in out(before)), out(before)   # 离队：只说一次
    lua.execute(b"ChatBridge.BEAT_EVERY = 1e9")
    # 滚轮和队伍消息挨着时不能被合并成一条
    lua.execute(b"grouped = true")
    before = len(seen)
    fire(b"GROUP_ROSTER_UPDATE")
    lua.execute(b"ChatBridge.EnqueueScroll(2); ChatBridge.EnqueueScroll(1)")
    pump(1.0)
    assert out(before) == ["V\t0\tAmy-OtherRealm", "V\t3\t"], out(before)
    lua.execute(b"grouped = false")
    fire(b"GROUP_ROSTER_UPDATE")
    pump(0.5)
    # 自己先说话：等待卡也收起来（电脑程序会把这句显示在翻译页里，卡不能盖在上面）
    # 2.20：半小时内聊过也照样显示等待卡（只看这次登录后收没收到过聊天）
    lua.execute(b"ChatBridge.sawChat = false; ChatBridgeDB.lastChatAt = 1e12; ChatBridge.UpdateCard()")
    assert lua.eval("ChatBridge.CardWanted()") is True, "刚聊过、重载后再打开：等待卡也要出现"
    lua.execute(b"ChatBridge.sawChat = false; ChatBridgeDB.lastChatAt = nil; ChatBridge.UpdateCard()")
    assert lua.eval("ChatBridge.CardWanted()") is True
    say(b"my first line", b"Senhu-Ethereum", b"Player-1-ME")
    pump(1.0)
    assert lua.eval("ChatBridge.CardWanted()") is False, "自己说了话，等待卡还在"
    assert lua.eval("ChatBridgeDB.lastChatAt") is None, "自己的话不该记成「上次收到聊天」"
    # 太长的话：不发、不清空输入框、说一声
    long_text = ("很长的一句话" * 30).encode()
    before, said = len(seen), printed_count("这句太长了")
    lua.eval("typebox")(long_text + b";;")
    pump(1.0)
    assert not any(p.startswith(b"Q\t") for _, p in seen[before:]), "太长的话不该被截断后发出去"
    assert lua.eval("boxtext()") != b"" and printed_count("这句太长了") == said + 1
    lua.eval("typebox")(b"")
    # 过加载画面（进副本）不再重复说「已加载」
    said = printed_count("已加载。点")
    fire(b"PLAYER_ENTERING_WORLD")
    fire(b"PLAYER_ENTERING_WORLD")
    assert said == 1 and printed_count("已加载。点") == 1, (said, printed_count("已加载。点"))

    # 13) 2.14：自己发出去的密语、关着 / 没选频道看得出来、翻译页不出屏、建到一半能重建、等物品名字时不乱序
    lua.execute(b'ChatBridge.ApplyPreset("team"); ChatBridgeDB.enabled = true')
    pump(6.0)                                      # 上一段过了两次加载画面，先等补发的「我在线」发完
    # 自己发出去的密语：名字位置是「→收信人」，带「这是我」的记号（电脑程序不翻、不扣额度），不算未读、不算「收到聊天」
    lua.execute(b"ChatBridgeDB.lastChatAt = nil")
    before = len(seen)
    fire(b"CHAT_MSG_WHISPER_INFORM", b"omw, 2 min", b"Friend-Stormrage", b"", b"", b"", b"", 0, 0, b"", 0, 1, b"Player-9-FRIEND")
    fire(b"CHAT_MSG_WHISPER", b"ok ty", b"Friend-Stormrage", b"", b"", b"", b"", 0, 0, b"", 0, 1, b"Player-9-FRIEND")
    pump(1.2)
    assert out(before) == ["H\t\u2192Friend\x1f\x1e\tomw, 2 min", "H\tFriend\tok ty"], out(before)
    lua.execute(b"ChatBridgeDB.lastChatAt = nil")
    fire(b"CHAT_MSG_WHISPER_INFORM", b"again", b"Friend-Stormrage")
    pump(0.6)
    assert lua.eval("ChatBridgeDB.lastChatAt") is None, "自己发出去的密语不该记成「上次收到聊天」"
    lua.execute(b'secrets["hidden out"] = true')
    before = len(seen)
    fire(b"CHAT_MSG_WHISPER_INFORM", b"hidden out", b"Friend-Stormrage")
    pump(0.6)
    assert out(before) == [], "自己发的话读不到时不用提示「有新消息」"

    # 关着 / 没选频道：按钮上写明，展开翻译页时再说一声
    assert lua.eval("ChatBridge.PausedLabel()") is None
    lua.eval("SlashCmdList.CHATBRIDGE")(b"off")
    assert lua.eval("ChatBridge.PausedLabel()").decode() == "已关闭"
    said = printed_count("翻译现在是关着的")
    toggle()
    toggle()
    assert printed_count("翻译现在是关着的") == said + 1, "关着的时候展开翻译页要提示一次"
    lua.eval("SlashCmdList.CHATBRIDGE")(b"on")
    assert lua.eval("ChatBridge.PausedLabel()") is None
    lua.execute(b'ChatBridge.ApplyPreset("none")')
    assert lua.eval("ChatBridge.PausedLabel()").decode() == "未选频道"
    lua.execute(b'ChatBridge.ApplyPreset("team")')
    assert lua.eval("ChatBridge.PausedLabel()") is None

    # 默认（按钮没被拖过）：按钮带着翻译页摆在屏幕正中间——按钮的右下角在「中心往右半个页宽、往上半个页高」
    lua.execute(b"ChatBridgeDB.buttonBox = nil; ChatBridgeDB.panelBox = { w = 400, h = 200 }; ChatBridge.ResetLayout(); "
                b"ChatBridgeDB.panelBox = { w = 400, h = 200 }")
    assert lua.eval("ChatBridgeDB.buttonBox") is None, "放回默认位置后不该留着拖过的位置"

    # 按钮被拖走以后，翻译页不出屏：按钮在屏幕左边 → 翻译页往右挪；按钮在屏幕底边 → 翻译页摆到按钮上方
    lua.execute(b"ChatBridgeDB.panelBox = { w = 400, h = 200 }")
    for left, top, dx, above in ((600, 700, 0, False), (10, 700, 326, False), (600, 120, 0, True), (10, 120, 326, True)):
        lua.execute(("ChatBridgeDB.buttonBox = { x = %d, y = %d }; "
                     "for _, f in ipairs(frames) do if f.name == 'ChatBridgePageButton' then "
                     "f.l, f.t, f.w, f.h = %d, %d, 64, 20 end end; UIParent.h = 768; "
                     "ChatBridge.Replace({ w = 400, h = 200 })" % (left, top, left, top)).encode())
        got = (lua.eval("ChatBridge.panelPlaced.dx"), lua.eval("ChatBridge.panelPlaced.above"))
        assert got == (dx, above), ((left, top), got)

    # 翻译页建到一半出过错：下次过加载画面能重建
    lua.execute(b"ChatBridge.pageBuilt = false")
    fire(b"PLAYER_ENTERING_WORLD")
    assert lua.eval("ChatBridge.pageBuilt") is True
    assert not any("没建成".encode() in bytes(p) for p in lua.eval("printed").values())
    pump(6.0)

    # 等物品名字的那 0.4 秒里来的消息排在它后面，不抢到前面去
    before = len(seen)
    fire(b"CHAT_MSG_PARTY", ("first " + link % (4242, "Unknown Blade")).encode(), b"Mate")
    fire(b"CHAT_MSG_PARTY", b"second line", b"Mate")
    fire(b"CHAT_MSG_PARTY", b"third line", b"Mate")
    pump(1.0)
    assert [p for p in out(before) if not p.startswith("@")] == [], "还在等名字，后来的消息不该先出来"
    lua.eval("runtimers")()
    pump(2.0)
    got = [p for p in out(before) if p.startswith("P\t")]
    assert got == ["P\tMate\tfirst [Unknown Blade]", "P\tMate\tsecond line", "P\tMate\tthird line"], got

    print("addon tests passed:", len(seen), "frames decoded")



def load_with(corner, layout=None):
    """新开一个 Lua 环境，按启动器写的 ChatBridgeCorner / ChatBridgeLayout 加载插件并进入世界。"""
    lua = lua51.LuaRuntime(unpack_returned_tuples=True, encoding=None)
    lua.execute(STUBS.encode())
    if corner is not None:
        lua.execute(("ChatBridgeCorner = %s" % corner).encode())
    if layout is not None:
        lua.execute(("ChatBridgeLayout = %s" % layout).encode())
    with open(os.path.join(ROOT, "addon", "ChatBridge", "ChatBridge.lua"), "rb") as f:
        lua.execute(f.read())
    lua.eval("fire")(b"ADDON_LOADED", b"ChatBridge")
    lua.eval("fire")(b"PLAYER_ENTERING_WORLD")
    return lua


def test_corner_bg_help():
    """2.19：色块可以换角（工单 fed244a3）；翻译页背景三档不透明度；去掉底条；状态和排障说明打在聊天框里。"""
    locale.setlocale(locale.LC_CTYPE, "C")
    for corner, want in (('"BOTTOMRIGHT"', b"BOTTOMRIGHT"), ('"topright"', b"TOPRIGHT"), ('"MIDDLE"', b"TOPLEFT"),
                         (None, b"TOPLEFT")):
        lua = load_with(corner)
        assert lua.eval("frames[1].point") == want, (corner, lua.eval("frames[1].point"))
        assert lua.eval("ChatBridge.StripCorner()") == want
    lua = load_with('"BOTTOMLEFT"')
    panel = lua.eval('(function() for _, f in ipairs(frames) do if f.name == "ChatBridgePanel" then return f end end end)()')
    layers = [t.layer for t in panel.textures.values()]
    assert b"BORDER" not in layers, "底部那条深色带去掉了"
    bg = [t for t in panel.textures.values() if t.layer == b"BACKGROUND"][0]
    assert abs(bg.alpha - 0.6) < 1e-9, "默认 60%（以前的「半透明」是 55%）"
    lua.eval("ChatBridge.SetBgAlpha")(1.0)
    assert bg.alpha == 1.0 and lua.eval("ChatBridgeDB.bgAlpha") == 1.0, "选不透明：立刻生效并记住"
    for saved, want in ((1.7, 0.6), ("x", 0.6), (-0.1, 0.6), (0.55, 0.6), (0.8, 0.8), (0.3, 0.4), (0, 0), (1.0, 1.0)):
        lua.execute(("ChatBridgeDB.bgAlpha = %s" % (repr(saved) if isinstance(saved, str) else saved)).encode())
        assert lua.eval("ChatBridge.BgAlpha()") == want, (saved, lua.eval("ChatBridge.BgAlpha()"))
    assert [bytes(lua.eval("ChatBridge.BgLabel")(v)).decode() for v in (0, 0.2, 0.6, 1.0)] == \
        ["0%（完全透明）", "20%", "60%", "100%（不透明）"]
    lua.eval("ChatBridge.ToggleSettings")()
    printed = lambda: [bytes(p) for p in lua.eval("printed").values()]
    assert not any("没建成".encode() in p for p in printed()), "设置窗口（多了背景和用量）建成了"
    # 聊天框里的提醒（插件不知道程序开没开，只说没有译文时怎么办）：登录后一次，打开翻译页时一次，同一次登录不重复
    reminders = lambda: sum("请在电脑上打开 RuneLingo".encode() in p for p in printed())
    assert reminders() == 1, printed()
    lua.eval("ChatBridge.TogglePage")(True)
    assert reminders() == 2, printed()
    lua.eval("ChatBridge.TogglePage")(False)
    lua.eval("ChatBridge.TogglePage")(True)
    assert reminders() == 2, "同一次登录，打开翻译页只提醒一次"
    # 查看用量：插件自己在页上写一句说明（程序开着时被用量页整页盖住），回到译文时收起
    note = lua.eval("ChatBridge.usageNote")
    assert note.shown is False
    lua.eval("ChatBridge.RequestUsage")()
    assert note.shown is True and lua.eval("ChatBridge.card").shown is False, "看用量：说明出来，等待卡收起"
    lua.eval("ChatBridge.RequestUsage")()
    assert note.shown is False, "回到译文：说明收起"
    # /cb：写出色块在哪个角
    lua.eval("SlashCmdList.CHATBRIDGE")(b"")
    assert any("左下角".encode() in p for p in printed()), printed()
    print("corner / background / help tests passed")


MENU_STUB = r"""
MenuResponse = { Refresh = 2 }
local function desc(text, kind, isSelected, onClick)
    local d = { text = text, kind = kind, isSelected = isSelected, onClick = onClick, items = {} }
    local function add(t, k, sel, cb) local c = desc(t, k, sel, cb); d.items[#d.items + 1] = c; return c end
    d.CreateButton = function(self, t, cb) return add(t, "button", nil, cb) end
    d.CreateCheckbox = function(self, t, sel, cb) return add(t, "check", sel, cb) end
    d.CreateRadio = function(self, t, sel, cb) return add(t, "radio", sel, cb) end
    d.CreateDivider = function(self) return add("-", "divider") end
    return d
end
MenuUtil = { CreateContextMenu = function(owner, gen) menuRoot = desc("root", "root"); gen(owner, menuRoot) end }
function menuItem(path)
    local d = menuRoot
    for _, i in ipairs(path) do d = d.items[i] end
    return d
end
"""


def test_menu():
    """2.26：右键「翻译」打开游戏原生的二级菜单（频道 / 翻译页背景 / 文字大小 / 查看用量），
    选的文字大小换算成屏幕像素高度，跟在位置消息的第三段发给电脑程序。"""
    locale.setlocale(locale.LC_CTYPE, "C")
    lua = load_with('"BOTTOMLEFT"')
    lua.execute(MENU_STUB.encode())
    lua.execute(b"sent = {}; local orig = ChatBridge.Enqueue; ChatBridge.Enqueue = function(p) sent[#sent + 1] = p; orig(p) end")
    lua.eval("ChatBridge.OpenMenu")(None)
    top = lua.eval("menuRoot.items")
    labels = [bytes(top[i].text) for i in range(1, len(top) + 1)]
    assert labels == ["频道".encode(), "翻译页背景".encode(), "文字大小: 默认".encode(), "查看用量".encode()], \
        [l.decode() for l in labels]
    # 频道：每个频道一个勾选项（带颜色），分隔线，三个快捷选项
    ch = lua.eval("menuRoot.items[1].items")
    kinds = [bytes(ch[i].kind) for i in range(1, len(ch) + 1)]
    n = len(lua.eval("ChatBridge.CHANNELS"))
    assert kinds == [b"check"] * n + [b"divider", b"button", b"button", b"button"], kinds
    assert bytes(ch[1].text).startswith(b"|cff"), ch[1].text
    on = lambda i: bool(lua.eval("menuItem({1, %d}).isSelected()" % i))
    code = bytes(lua.eval("ChatBridge.CHANNELS[1][1]"))
    before = on(1)
    lua.execute(b"menuItem({1, 1}).onClick()")
    assert on(1) is (not before) and bool(lua.eval("ChatBridgeDB.subs['%s']" % code.decode())) is (not before)
    assert lua.eval("menuItem({1, %d}).onClick()" % (n + 3)) == 2, "全选：菜单不关，勾选当场刷新"
    assert all(on(i) for i in range(1, n + 1))
    # 翻译页背景：六档单选，0% 到 100%，每 20% 一档
    bg = lua.eval("menuRoot.items[2].items")
    assert [bytes(bg[i].kind) for i in range(1, len(bg) + 1)] == [b"radio"] * 6
    assert [bytes(bg[i].text).decode() for i in (1, 2, 6)] == ["0%（完全透明）", "20%", "100%（不透明）"]
    lua.execute(b"menuItem({2, 1}).onClick()")
    assert lua.eval("ChatBridge.BgAlpha()") == 0 and bool(lua.eval("menuItem({2, 1}).isSelected()"))
    lua.execute(b"menuItem({2, 6}).onClick()")
    assert lua.eval("ChatBridge.BgAlpha()") == 1.0 and bool(lua.eval("menuItem({2, 6}).isSelected()"))
    assert not bool(lua.eval("menuItem({2, 1}).isSelected()"))
    # 文字大小：「默认」+ 各档字号；没有游戏自己的列表时用插件的
    fs = lua.eval("menuRoot.items[3].items")
    texts = [bytes(fs[i].text).decode() for i in range(1, len(fs) + 1)]
    assert texts[0] == "默认" and texts[1:] == ["%d pt" % v for v in (10, 12, 14, 16, 18, 20, 22, 24)], texts
    assert bool(lua.eval("menuItem({3, 1}).isSelected()")), "默认选中「默认」"
    lua.eval("ChatBridge.TogglePage")(True)
    lua.execute(b"sent = {}")
    lua.execute(b"menuItem({3, 5}).onClick()")                      # 16 pt
    assert lua.eval("ChatBridgeDB.fontSize") == 16 and bool(lua.eval("menuItem({3, 5}).isSelected()"))
    w = [bytes(v) for v in lua.eval("sent").values() if bytes(v).startswith(b"W\t")]
    assert w and w[-1].endswith(b"\t23"), w                       # 16 × 1080 / 768 = 22.5 → 23 像素
    lua.eval("ChatBridge.OpenMenu")(None)
    assert bytes(lua.eval("menuRoot.items[3].text")) == "文字大小: 16 pt".encode()
    lua.execute(b"sent = {}; menuItem({3, 1}).onClick()")          # 回到默认：第三段空
    w = [bytes(v) for v in lua.eval("sent").values() if bytes(v).startswith(b"W\t")]
    assert w and w[-1].endswith(b"\t") and lua.eval("ChatBridgeDB.fontSize") is None, w
    lua.execute(b"CHAT_FONT_HEIGHTS = { 12, 14, 16 }; ChatBridgeDB.fontSize = 99")
    assert lua.eval("ChatBridge.FontSize()") is None, "存了不认识的数：当没选"
    lua.eval("ChatBridge.OpenMenu")(None)
    assert len(lua.eval("menuRoot.items[3].items")) == 4, "有游戏自己的字号列表时跟游戏一样"
    # 查看用量：切换，菜单上的字跟着变
    lua.execute(b"menuItem({4}).onClick()")
    lua.eval("ChatBridge.OpenMenu")(None)
    assert bytes(lua.eval("menuRoot.items[4].text")) == "返回译文".encode()
    # 菜单开着：当翻译页被挡住（报 0），程序先藏起译文，不会盖住菜单；菜单关了恢复
    lua.execute(b"""
        menuFrame = { shown = true }
        menuFrame.IsShown = function(self) return self.shown end
        local create = MenuUtil.CreateContextMenu
        MenuUtil.CreateContextMenu = function(owner, gen) create(owner, gen); return menuFrame end
        local p = nil
        for _, f in ipairs(frames) do if f.name == "ChatBridgePanel" then p = f end end
        p.l, p.t, p.w, p.h = 100, 500, 300, 200; ChatBridge.SendRectNow()
        sent = {}
    """)
    lua.eval("ChatBridge.OpenMenu")(None)
    w = [bytes(v) for v in lua.eval("sent").values() if bytes(v).startswith(b"W\t")]
    assert w and w[-1].startswith(b"W\t0\t"), w
    lua.execute(b"menuFrame.shown = false; sent = {}; ChatBridge.SendRectNow()")
    w = [bytes(v) for v in lua.eval("sent").values() if bytes(v).startswith(b"W\t")]
    assert w and w[-1].startswith(b"W\t1,"), w
    # 没有 MenuUtil（或建菜单出错）：退回设置窗口
    lua.execute(b"MenuUtil = { CreateContextMenu = function() error('boom') end }")
    lua.eval("ChatBridge.OpenMenu")(None)
    shown = lua.eval('(function() for _, f in ipairs(frames) do if f.name == "ChatBridgeSettings" then return f.shown end end end)()')
    assert shown is True, "菜单出错时打开设置窗口"
    print("menu tests passed")


def read_strip_vertical(lua):
    """竖着、按长短画的色块（2.24）：只看露出来的格子。核对每一格的位置：每行 8 格，第 0 行贴着角落那条边
    （靠上的角挂在色块上边往下排，靠下的角挂在下边往上排）。按格子编号交给同一个解码器。返回 (帧, 露出几行)。"""
    if not lua.eval("strip_shown()"):
        return None, 0
    grid, rows = {}, 0
    for i, t in enumerate(t for t in lua.eval("frames[1].textures").values() if t.layer == b"ARTWORK"):
        if not t.shown:
            continue
        col = int(t.x) // codec.CELL
        row = (int(-t.y) if t.point == b"TOPLEFT" else int(t.y)) // codec.CELL
        assert row * 8 + col == i, ("第 %d 格摆错了位置" % i, t.point, t.x, t.y)
        rows = max(rows, row + 1)
        grid[i] = tuple(int(round(c * 255)) for c in (t.color[1], t.color[2], t.color[3]))
    frame = codec.decode(lambda x, y: grid.get((y // codec.CELL) * codec.COLS + x // codec.CELL, (0, 0, 0)))
    return frame, rows


def test_vertical_layout():
    """2.24：启动器（2.2.8 起）写 ChatBridgeLayout = "V" 时色块竖着放、默认右下角，选别的角也竖着；按消息长短画，
    每行 8 格从角落那条边往外排。没写（CurseForge 单独更新、旧版程序装的）照旧横着、默认左上角，旧版程序还读得到。"""
    locale.setlocale(locale.LC_CTYPE, "C")
    for corner, layout, want, vertical in ((None, '"V"', b"BOTTOMRIGHT", True), ('"TOPLEFT"', '"V"', b"TOPLEFT", True),
                                           ('"BOTTOMLEFT"', '"V"', b"BOTTOMLEFT", True), ('"TOPRIGHT"', '"V"', b"TOPRIGHT", True),
                                           (None, None, b"TOPLEFT", False), ('"TOPRIGHT"', None, b"TOPRIGHT", False)):
        lua = load_with(corner, layout)
        strip = lua.eval("frames[1]")
        assert strip.point == want and lua.eval("ChatBridge.Vertical()") == vertical, (corner, layout, strip.point)
        ins = lua.eval("ChatBridge.INSET")
        assert (strip.x, strip.y) == ((-ins if b"RIGHT" in want else ins), (-ins if b"TOP" in want else ins)), "缩进的方向朝画面里面"
        sizes = []
        for text in (b"P\tMate\thello there", b"P\tMate\t" + b"x" * 300, b"P\tMate\tok"):
            lua.eval("ChatBridge.Enqueue")(text)
            got = None
            for _ in range(80):
                lua.eval("tick")(0.02)
                if vertical:
                    frame, rows = read_strip_vertical(lua)
                else:
                    frame, rows = read_strip(lua), 8
                if frame and frame[1] == text:
                    got = frame
                    sizes.append(rows)
                    break
            assert got, (corner, layout, text[:20], "插件画出来的色块按对应的摆法读得出")
        if vertical:
            assert sizes[0] <= 6 and sizes[1] > 40 and sizes[2] <= sizes[0], ("短消息只有几行，长消息变长，再短又缩回去", sizes)
    print("vertical layout ok")


if __name__ == "__main__":
    main()
    test_corner_bg_help()
    test_menu()
    test_vertical_layout()
