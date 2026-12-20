-- ChatBridge: 把收到的聊天编码成屏幕角落的一小块色块，游戏外的翻译小程序读屏解码。
-- 插件不联网、不发消息、不读写任何游戏外的东西。
--
-- 色块协议（必须和小程序 codec.py 保持一致）：
--   网格 64 列 x 8 行，每格 4x4 物理像素，每个颜色通道 4 档（0, 1/3, 2/3, 1）=> 每格 6 bit。
--   第 0~3 格：识别标记；第 4~7 格：四档灰阶校准；其余格：数据。
--   数据字节流：序号(1) 长度(2) 内容(n) 校验(2, Fletcher-16)，每 3 字节拆成 4 个 6bit 符号。
--   内容： 类型码 \t 发言人 \t 文本

ChatBridge = {}
local CB = ChatBridge

CB.VERSION = "2.26"
CB.COLS, CB.ROWS, CB.CELL, CB.HEADER = 64, 8, 4, 8
CB.VCOLS = 8      -- 竖着放时每行几格（2.24 起）
CB.MAX_PAYLOAD = math.floor((CB.COLS * CB.ROWS - CB.HEADER) * 6 / 8) - 5
CB.HOLD = 0.25          -- 每条消息的色块显示秒数
CB.MAX_QUEUE = 30

local floor, strbyte = math.floor, string.byte
local PREFIX = "|cff66ccffRuneLingo|r "

-- 简体 / 繁体：ChatBridge_Lang.lua 由电脑上的启动器写（"hans" / "hant"，跟程序里的选择一致）；
-- 没写过（比如只从 CurseForge 装了插件）就看游戏客户端语言，台服繁体客户端（zhTW）用繁体。
-- 繁体文字来自 ChatBridge_Hant.lua（tools/gen_addon_hant.py 生成）。
CB.hant = (ChatBridgeLang == "hant") or (ChatBridgeLang == nil and GetLocale ~= nil and GetLocale() == "zhTW")
local HANT = ChatBridge_HANT or {}
-- 2.0：界面语言不是中文时（启动器把 ChatBridgeLang 写成 "en"、"ru" ……），查 ChatBridge_Locales.lua 里那种语言的对照表
-- 启动器没写过语言（只从 CurseForge 装了插件）时，按游戏客户端的语言选；简体 / 繁体客户端仍走中文
local CLIENT_LANG = { enUS = "en", enGB = "en", koKR = "ko", deDE = "de", frFR = "fr", esES = "es", esMX = "es",
                      ptBR = "pt", ptPT = "pt", itIT = "it", ruRU = "ru" }
local WANT = ChatBridgeLang or (GetLocale ~= nil and CLIENT_LANG[GetLocale()]) or nil
local LOCALE = ChatBridge_LOCALES and WANT and ChatBridge_LOCALES[WANT] or nil
local function L(s)
    if LOCALE then return LOCALE[s] or s end
    if CB.hant then return HANT[s] or s end
    return s
end

-- 新引擎的「秘密值」：首领战等限制期间，聊天内容、部分框体数值会变成秘密值，拿它做比较、拼接、
-- 算术都会报错。凡是从游戏接口拿回来的东西，用之前先过这一关。（放在文件最前面：下面查名字、遮挡检测都要用）
local function isSecret(v)
    return type(issecretvalue) == "function" and issecretvalue(v) and true or false
end

-- 识别标记与校准格（每项是 r,g,b 的档位 0~3）
local FIXED = {
    { 3, 0, 3 }, { 0, 3, 0 }, { 3, 3, 0 }, { 0, 0, 3 },
    { 0, 0, 0 }, { 1, 1, 1 }, { 2, 2, 2 }, { 3, 3, 3 },
}

local CODES = {
    CHAT_MSG_SAY = "S", CHAT_MSG_YELL = "Y",
    CHAT_MSG_PARTY = "P", CHAT_MSG_PARTY_LEADER = "P",
    CHAT_MSG_RAID = "R", CHAT_MSG_RAID_LEADER = "R", CHAT_MSG_RAID_WARNING = "X",   -- 不能用 W：W 是翻译页位置消息
    CHAT_MSG_INSTANCE_CHAT = "I", CHAT_MSG_INSTANCE_CHAT_LEADER = "I",
    CHAT_MSG_GUILD = "G", CHAT_MSG_OFFICER = "O",
    CHAT_MSG_WHISPER = "H", CHAT_MSG_BN_WHISPER = "B",
    CHAT_MSG_WHISPER_INFORM = "H", CHAT_MSG_BN_WHISPER_INFORM = "B",   -- 自己发出去的密语（见 OUTGOING）
    CHAT_MSG_CHANNEL = "C",
}

-- 自己发出去的密语：事件里的「发言人」其实是收信人。翻译页里显示成「→收信人: 你说的话」，带上「这是我」的记号，
-- 电脑程序就不会把它当成别人的话拿去翻译、扣额度。没有这两条时，一场密语对话在翻译页里只看得到对方那一半。
local OUTGOING = { CHAT_MSG_WHISPER_INFORM = true, CHAT_MSG_BN_WHISPER_INFORM = true }

-- 「只看队友」预设保留的类型：小队、团队、团队通知、副本，以及发给你的密语
local TEAM_CODES = { P = true, R = true, X = true, I = true, H = true, B = true }

-- 可订阅的频道：类型码、显示名、颜色（和小程序里的颜色一致）
CB.CHANNELS = {
    { "P", L("小队"), 0.66, 0.71, 1.00 },
    { "R", L("团队"), 1.00, 0.58, 0.25 },
    { "X", L("团队通知"), 1.00, 0.42, 0.24 },
    { "I", L("副本"), 1.00, 0.58, 0.25 },
    { "H", L("悄悄话"), 1.00, 0.55, 0.95 },
    { "B", L("战网密语"), 0.31, 0.89, 0.88 },
    { "G", L("公会"), 0.37, 0.89, 0.42 },
    { "O", L("官员"), 0.29, 0.76, 0.34 },
    { "S", L("说"), 0.95, 0.95, 0.95 },
    { "Y", L("大喊"), 1.00, 0.35, 0.35 },
    { "C", L("公共频道（综合、交易等）"), 0.94, 0.75, 0.69 },
}

function CB.SetSub(code, on)
    ChatBridgeDB.subs[code] = on and true or false
    if CB.RefreshSettings then CB.RefreshSettings() end
    if CB.RefreshButton then CB.RefreshButton() end
end

-- 现在为什么什么都不会翻：nil = 正常；否则是写在「翻译」按钮上的几个字。
-- 以前 /cb off 或者把频道全取消以后，按钮和翻译页看起来一切正常，只是没有译文，像坏了一样。
function CB.PausedLabel()
    if not ChatBridgeDB.enabled then return L("已关闭") end
    for _, c in ipairs(CB.CHANNELS) do
        if ChatBridgeDB.subs[c[1]] then return nil end
    end
    return L("未选频道")
end

-- preset: "team" 只看队友；"all" 全部；"none" 全不翻
function CB.ApplyPreset(preset)
    for _, c in ipairs(CB.CHANNELS) do
        local code = c[1]
        ChatBridgeDB.subs[code] = (preset == "all") or (preset == "team" and TEAM_CODES[code] or false)
    end
    if CB.RefreshSettings then CB.RefreshSettings() end
    if CB.RefreshButton then CB.RefreshButton() end
end

---------------------------------------------------------------------------
-- 纯函数：编码
---------------------------------------------------------------------------

-- 把内容字符串和序号变成全部数据格的 6bit 符号列表
function CB.BuildSymbols(payload, seq)
    if #payload > CB.MAX_PAYLOAD then payload = payload:sub(1, CB.MAX_PAYLOAD) end
    local n = #payload
    local bytes = { seq % 256, floor(n / 256), n % 256 }
    for i = 1, n do bytes[#bytes + 1] = strbyte(payload, i) end
    local s1, s2 = 0, 0
    for i = 1, #bytes do
        s1 = (s1 + bytes[i]) % 255
        s2 = (s2 + s1) % 255
    end
    bytes[#bytes + 1] = s1
    bytes[#bytes + 1] = s2

    local syms = {}
    for i = 1, #bytes, 3 do
        local v = bytes[i] * 65536 + (bytes[i + 1] or 0) * 256 + (bytes[i + 2] or 0)
        syms[#syms + 1] = floor(v / 262144)
        syms[#syms + 1] = floor(v / 4096) % 64
        syms[#syms + 1] = floor(v / 64) % 64
        syms[#syms + 1] = v % 64
    end
    return syms
end

---------------------------------------------------------------------------
-- 物品 / 技能 / 任务链接：聊天里的链接带着编号，名字却是发的人那边客户端的语言（老外发来就是英文）。
-- 这里用编号向本机客户端查名字，中文客户端查到的就是官方中文名（繁体客户端是台服译名），
-- 直接换进方括号里，翻译服务就不用猜物品名了。查不到（客户端还没缓存这件物品）就留原名。
---------------------------------------------------------------------------

-- 查一次名字。接口在有的客户端版本里不存在、或者会报错，所以存在才调、调用包 pcall；
-- 返回的是秘密值、空串或不是字符串，都算没查到（先判秘密值再碰它）。
local function lookup(fn, arg)
    if not fn then return nil end
    local ok, name = pcall(fn, arg)
    if ok and not isSecret(name) and type(name) == "string" and name ~= "" then return name end
end

-- rest 是链接里编号后面那一串（":::::::60:::" 之类），只有物品用得上，可以不传。
local function localName(kind, id, rest)
    if kind == "item" then
        -- 带随机后缀的装备（「…of the Monkey」/「猎豹之…」）：后缀记在链接编号后面那一串里，
        -- 只拿编号查到的是不带后缀的基础名。所以先拿整串链接查（返回带后缀的本地名），查不到再退回按编号查。
        return lookup((C_Item and C_Item.GetItemInfo) or GetItemInfo, "item:" .. id .. (rest or ""))
            or lookup(C_Item and C_Item.GetItemNameByID, id)
            or lookup(GetItemInfo, id)
    elseif kind == "spell" or kind == "enchant" then
        return lookup(C_Spell and C_Spell.GetSpellName, id) or lookup(GetSpellInfo, id)
    elseif kind == "quest" then
        return lookup(C_QuestLog and C_QuestLog.GetTitleForQuestID, id)
    end
end
CB.LocalName = localName

-- 把链接换成 [本机客户端里的名字]；第二个返回值是还没缓存、查不到名字的物品编号
function CB.LocalizeLinks(text)
    local missing
    text = text:gsub("|H(%a+):(%d+)([^|]*)|h%[(.-)%]|h", function(kind, id, rest, shown)
        id = tonumber(id)
        local name = id and localName(kind, id, rest)
        if name then
            return "|H" .. kind .. ":" .. id .. rest .. "|h[" .. name .. "]|h"
        end
        if kind == "item" and id then
            missing = missing or {}
            missing[#missing + 1] = id
        end
    end)
    return text, missing
end

-- 去掉颜色码、链接、图标等转义，只留纯文本。只剥转义、不查名字：
-- 聊天消息在 onChat 里已经用 LocalizeLinks 查过一遍了（还要靠它知道哪些物品没缓存），这里再查就是重复查。
function CB.StripEscapes(text)
    text = text:gsub("|c%x%x%x%x%x%x%x%x", "")
    text = text:gsub("|cn[^:]*:", "")
    text = text:gsub("|r", "")
    text = text:gsub("|H.-|h(.-)|h", "%1")
    text = text:gsub("|T.-|t", "")
    text = text:gsub("|A.-|a", "")
    text = text:gsub("|K.-|k", "")
    text = text:gsub("||", "|")
    text = text:gsub("[%c]", " ")
    text = text:gsub("^%s+", ""):gsub("%s+$", "")
    return text
end

-- 一步到位：链接换成本机名字，再剥成纯文本。手上是没处理过的原文时用这个；
-- 已经 LocalizeLinks 过的文本直接用 StripEscapes，别再走这里。
function CB.Clean(text)
    return CB.StripEscapes((CB.LocalizeLinks(text)))
end

---------------------------------------------------------------------------
-- 色块显示
---------------------------------------------------------------------------

local strip = CreateFrame("Frame", "ChatBridgeStrip", nil)
strip:SetFrameStrata("TOOLTIP")
strip:SetFrameLevel(9000)
strip:Hide()

local cells = {}
CB.INSET = 12     -- 色块离画面边缘的物理像素，必须和 app.py 的 STRIP_INSET 一样
-- 处理聊天、画色块时出过几次错。以前出错只在调试模式下打印，游戏更新改了接口的话每条聊天都会静默丢掉、
-- 两边却都显示「已连接」。现在随心跳把次数报给电脑程序（见下面的 "U" 消息），由它提示用户并写进排障记录。
CB.errors = 0

-- 色块贴在游戏画面的哪个角。启动器「游戏设置」里选，写进 ChatBridge_Lang.lua 的 ChatBridgeCorner；
-- 和其他也画色块的插件撞在同一个角时换一个（工单 fed244a3）。电脑上的程序按同一个设置去读。
local CORNERS = { TOPLEFT = true, TOPRIGHT = true, BOTTOMLEFT = true, BOTTOMRIGHT = true }

-- 色块横着放还是竖着放。电脑程序 2.2.8 起装插件时在 ChatBridge_Lang.lua 里写 ChatBridgeLayout = "V"：
-- 竖着（8 列 x 64 行），默认贴在右下角。没写（从 CurseForge 单独更新的插件、或者旧版程序装的）就照旧横着、默认左上角，
-- 这样旧版程序也读得到。电脑程序两种都会试。
function CB.Vertical()
    return ChatBridgeLayout == "V"
end

function CB.StripCorner()
    local default = CB.Vertical() and "BOTTOMRIGHT" or "TOPLEFT"
    local c = type(ChatBridgeCorner) == "string" and ChatBridgeCorner:upper() or default
    return CORNERS[c] and c or default
end

local function layout()
    local _, physicalHeight = GetPhysicalScreenSize()
    if not physicalHeight or physicalHeight <= 0 then return end
    -- 无父框体 + 这个缩放 => 1 个单位正好是 1 个物理像素
    strip:SetScale(768 / physicalHeight)
    local vertical = CB.Vertical()
    local corner = CB.StripCorner()
    local top = corner:find("TOP") ~= nil
    if vertical then
        strip:SetSize(CB.VCOLS * CB.CELL, CB.COLS * CB.ROWS / CB.VCOLS * CB.CELL)   -- 最长时 8 x 64 格；每条消息按长短再改高度（paint）
    else
        strip:SetSize(CB.COLS * CB.CELL, CB.ROWS * CB.CELL)
    end
    -- 竖着（2.24 起）：每行 8 格，一行一行往外排，第 0 行贴着角落那条边：靠上的角从上往下排，靠下的角从下往上排。
    -- 这样消息短的时候色块只有几行高，第一格的位置却不随长短变，电脑程序不用先知道消息多长。
    -- 横着（旧版程序用的）：64 x 8 格，从左上往右排，大小不变。
    for i = 0, CB.COLS * CB.ROWS - 1 do
        local t = cells[i]
        if t then
            t:ClearAllPoints()
            if not vertical then
                t:SetPoint("TOPLEFT", strip, "TOPLEFT", (i % CB.COLS) * CB.CELL, -floor(i / CB.COLS) * CB.CELL)
            elseif top then
                t:SetPoint("TOPLEFT", strip, "TOPLEFT", (i % CB.VCOLS) * CB.CELL, -floor(i / CB.VCOLS) * CB.CELL)
            else
                t:SetPoint("BOTTOMLEFT", strip, "BOTTOMLEFT", (i % CB.VCOLS) * CB.CELL, floor(i / CB.VCOLS) * CB.CELL)
            end
        end
    end
    strip:ClearAllPoints()
    -- 离画面边缘缩进 CB.INSET 个物理像素：有的插件在游戏窗口四周画一圈边框，会压住贴边的色块（NGA 13 楼）。
    -- 电脑上的程序按同样的缩进读（app.py 的 STRIP_INSET），也兼容旧插件的贴边位置。
    local dx = corner:find("RIGHT") and -CB.INSET or CB.INSET
    local dy = corner:find("TOP") and -CB.INSET or CB.INSET
    strip:SetPoint(corner, WorldFrame, corner, dx, dy)
end

local function buildCells()
    local bg = strip:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints(strip)
    bg:SetColorTexture(0, 0, 0, 1)
    for i = 0, CB.COLS * CB.ROWS - 1 do
        local t = strip:CreateTexture(nil, "ARTWORK")
        t:SetSize(CB.CELL, CB.CELL)
        t:SetPoint("TOPLEFT", strip, "TOPLEFT", (i % CB.COLS) * CB.CELL, -floor(i / CB.COLS) * CB.CELL)
        t:SetColorTexture(0, 0, 0, 1)
        if t.SetSnapToPixelGrid then t:SetSnapToPixelGrid(false) end
        if t.SetTexelSnappingBias then t:SetTexelSnappingBias(0) end
        cells[i] = t
    end
    for i = 1, #FIXED do
        local f = FIXED[i]
        cells[i - 1]:SetColorTexture(f[1] / 3, f[2] / 3, f[3] / 3, 1)
    end
end

local function paint(syms)
    local total = CB.COLS * CB.ROWS - CB.HEADER
    local used = total
    if CB.Vertical() then
        -- 按消息长短画：只画到装下这条消息的那一行，多出来的格子藏起来，色块跟着变矮
        local rows = math.ceil((CB.HEADER + #syms) / CB.VCOLS)
        used = rows * CB.VCOLS - CB.HEADER
        strip:SetHeight(rows * CB.CELL)
    end
    for k = 1, total do
        local t = cells[CB.HEADER + k - 1]
        if k <= used then
            local s = syms[k] or 0
            t:SetColorTexture(floor(s / 16) / 3, (floor(s / 4) % 4) / 3, (s % 4) / 3, 1)
            t:Show()
        else
            t:Hide()
        end
    end
end

---------------------------------------------------------------------------
-- 发送队列
---------------------------------------------------------------------------

local queue, seq, shownFor, showing = {}, 0, 0, false

-- 消息分两类。聊天类：各频道的聊天（CODES 里那些类型码）和 /cb test 的测试消息，丢一条、晚几秒都不要紧。
-- 控制类：其余全部（@ W V U A Q ! ……），是玩家刚做的操作或小程序赖以工作的状态，不能丢、不能久等——
-- 尤其是 Q：按 Ctrl+T 时输入框已经清空了，这条丢了玩家那句话就没了。
-- 每条要显示 CB.HOLD 秒，聊天刷屏时排在队尾要等好几秒，所以控制类插到所有还没发的聊天前面。
-- 不认识的类型码一律当控制类：宁可多保，不误丢。
local CHAT_CLASS = { T = true }
for _, code in pairs(CODES) do CHAT_CLASS[code] = true end

-- 队列始终保持「控制类在前、聊天类在后」，两段各自先进先出。返回第一条聊天的位置（没有聊天就是队尾 + 1）
local function firstChat()
    for i = 1, #queue do
        if CHAT_CLASS[queue[i]:sub(1, 1)] then return i end
    end
    return #queue + 1
end

function CB.Enqueue(payload)
    local chat = CHAT_CLASS[payload:sub(1, 1)]
    local at = firstChat()
    if #queue >= CB.MAX_QUEUE then
        if at <= #queue then
            table.remove(queue, at)          -- 满了：只丢最老的那条聊天
        elseif chat then
            return                           -- 排着的全是控制类：新来的聊天让路（它自己就是「最老的聊天」）
        end                                  -- 新来的也是控制类：照收，宁可队列暂时超长也不丢
    end
    if chat then
        queue[#queue + 1] = payload
    else
        table.insert(queue, at, payload)     -- 排在已有控制类后面（控制类之间保持先后）、所有聊天前面
    end
end

-- 2.21：告诉电脑程序「我现在在哪个队伍里」，语音字幕用它把同一个队伍里几个人听到的同一句话合并成一次识别。
-- 队伍用队长的「名字-服务器」表示：同一个队伍里所有人看到的队长是同一个。电脑程序只把它的哈希发给服务器。
-- 借用滚轮消息的格式发（"V\t0\t队长"）：老版本的电脑程序只看格数，0 格等于什么也不做；用新的类型码的话，
-- 老版本会把它当成一条聊天显示出来。不在队伍里发 "-"。
local lastGroup

local function groupLeader()
    if not (IsInGroup and IsInGroup()) then return "-" end
    local units = {}
    if IsInRaid and IsInRaid() then
        for i = 1, 40 do units[#units + 1] = "raid" .. i end
    else
        units[1] = "player"
        for i = 1, 4 do units[#units + 1] = "party" .. i end
    end
    for _, unit in ipairs(units) do
        if UnitIsGroupLeader(unit) then
            local name, realm = UnitFullName(unit)
            if issecretvalue and (issecretvalue(name) or issecretvalue(realm)) then return nil end
            if not name or name == "" then return nil end        -- 队长的信息还没到：下次名单变动时再试
            if not realm or realm == "" then realm = GetNormalizedRealmName and GetNormalizedRealmName() or "" end
            return name .. "-" .. (realm or "")
        end
    end
    return nil
end

-- force：定时上报时用，在队伍里就算没变也再发一次（电脑程序可能刚启动；它超过半分钟没收到就当作不在队伍里）。
-- 不在队伍里只在「刚离开队伍」时发一次，平时不占色块。
function CB.SendGroup(force)
    local ok, leader = pcall(groupLeader)
    if not ok or not leader then return end
    if leader == lastGroup and (not force or leader == "-") then return end
    if leader == "-" and lastGroup == nil then lastGroup = leader return end
    lastGroup = leader
    CB.Enqueue("V\t0\t" .. leader)
end

-- 鼠标滚轮翻看之前的译文：发 "V\t格数\t"；还没发出去的滚动合并成一条
function CB.EnqueueScroll(delta)
    -- 滚动是控制类，新的一条会插在最后一条控制类后面，所以要合并就看那一条（不再是队尾：队尾可能是聊天）
    local at = firstChat() - 1
    local last = queue[at]
    local prev = last and tonumber(last:match("^V\t(%-?%d+)\t$"))
    if prev then
        queue[at] = "V\t" .. (prev + delta) .. "\t"
    else
        CB.Enqueue("V\t" .. delta .. "\t")
    end
end

local driver = CreateFrame("Frame")
driver:SetScript("OnUpdate", function(_, elapsed)
    if showing then
        shownFor = shownFor + elapsed
        if shownFor < CB.HOLD then return end
    end
    local payload = table.remove(queue, 1)
    if payload then
        seq = (seq + 1) % 256
        local ok = pcall(function() paint(CB.BuildSymbols(payload, seq)) end)
        if not ok then CB.errors = CB.errors + 1 end
        strip:Show()
        showing, shownFor = true, 0
    elseif showing then
        strip:Hide()
        showing = false
    end
end)

---------------------------------------------------------------------------
-- 聊天事件
---------------------------------------------------------------------------

local lastSecretNotice = -100

-- 聊天读不到的时候，游戏正开着哪几种限制。只用来查原因，小程序记进排障记录，不显示。
-- 返回「限制编号,在不在首领战,副本地图编号」，比如 "015,1,229"。编号是 Enum.AddOnRestrictionType：
-- 0 战斗 1 首领战 2 大秘境 3 PvP 4 特定地图 5 聊天。查不到的那一项留空，不影响别的。
local function lockReason()
    local active, boss, map = "", "", ""
    local R = C_RestrictedActions
    if type(R) == "table" and type(R.IsAddOnRestrictionActive) == "function" then
        for kind = 0, 5 do
            local ok, on = pcall(R.IsAddOnRestrictionActive, kind)
            if ok and not isSecret(on) and on == true then active = active .. kind end
        end
    end
    local E = type(C_InstanceEncounter) == "table" and C_InstanceEncounter.IsEncounterInProgress or IsEncounterInProgress
    if type(E) == "function" then
        local ok, on = pcall(E)
        if ok and not isSecret(on) then boss = on and "1" or "0" end
    end
    if type(GetInstanceInfo) == "function" then
        local ok, id = pcall(function() return (select(8, GetInstanceInfo())) end)
        if ok and not isSecret(id) and type(id) == "number" then map = tostring(id) end
    end
    return active .. "," .. boss .. "," .. map
end

-- 发言人的职业颜色（和官方聊天框一样），拿不到就不带
local function classHex(guid)
    if not guid or isSecret(guid) or type(guid) ~= "string" or guid == "" then return nil end
    local ok, _, classFile = pcall(GetPlayerInfoByGUID, guid)
    if not ok or not classFile or isSecret(classFile) then return nil end
    local c = (C_ClassColor and C_ClassColor.GetClassColor and C_ClassColor.GetClassColor(classFile))
        or (RAID_CLASS_COLORS and RAID_CLASS_COLORS[classFile])
    if not c then return nil end
    return string.format("%02x%02x%02x", floor(c.r * 255 + 0.5), floor(c.g * 255 + 0.5), floor(c.b * 255 + 0.5))
end

-- 战网密语的发言人。事件里的 sender 是「|Kp12|k」这种受保护名字串（只有游戏自己画得出名字），
-- 剥转义时整个被删掉，所有战网好友都成了「?」，小程序按名字分密语对象时就把不同好友串在一起。
-- 所以改用事件第 13 个参数 bnSenderID 去查：优先 battleTag（去掉 # 后面的数字），其次 accountName
-- （它自己也可能是受保护串，剥完是空的就不用）；都拿不到就用「战网好友 + 编号」——不好看，但能把不同的人分开。
-- bnSenderID 只在本次登录内固定，重新登录后同一个好友的编号可能变。
local function bnName(bnSenderID)
    if isSecret(bnSenderID) or type(bnSenderID) ~= "number" then return nil end
    if C_BattleNet and C_BattleNet.GetAccountInfoByID then
        local ok, info = pcall(C_BattleNet.GetAccountInfoByID, bnSenderID)
        if ok and not isSecret(info) and type(info) == "table" then
            local tag, account = info.battleTag, info.accountName
            if not isSecret(tag) and type(tag) == "string" then
                tag = CB.StripEscapes((tag:gsub("#%d*$", "")))
                if tag ~= "" then return tag end
            end
            if not isSecret(account) and type(account) == "string" then
                account = CB.StripEscapes(account)
                if account ~= "" then return account end
            end
        end
    end
    return L("战网好友") .. bnSenderID
end

-- bnSenderID 只有战网密语用得上（事件第 13 个参数），别的频道传 nil 就行
local function onChat(event, text, sender, guid, bnSenderID)
    local code = CODES[event]
    if not code or not ChatBridgeDB.enabled then return end
    if not ChatBridgeDB.subs[code] then return end   -- 没订阅这个频道
    local outgoing = OUTGOING[event]

    -- 前面有一条消息在等物品名字（见下面 LocalizeLinks 那段）：后来的消息也排在它后面，等它一起发，
    -- 不然它们会先显示出来，翻译页里的顺序就和游戏里不一样了。
    if CB.held and not CB.retrying then
        CB.held[#CB.held + 1] = { event, text, sender, guid, bnSenderID }
        return
    end

    if isSecret(text) then
        if outgoing then return end              -- 自己发的话读不到就算了，不用提示「有新消息」
        -- 副本限制期间读不到内容，只告诉小程序「有一条读不到的消息」，10 秒最多一次
        local now = GetTime()
        if now - lastSecretNotice > 10 then
            lastSecretNotice = now
            CB.Enqueue("!\t" .. code .. "\t" .. lockReason())
        end
        return
    end
    if type(text) ~= "string" or text == "" then return end

    -- 自己说的话不用翻，但要照样发给电脑程序：翻译页里得看得到自己说了什么，不然一场对话只剩别人的话。
    -- 发的时候在名字后面带一个「这是我」的记号（见下面入队处），电脑程序看到记号就不送去翻译、不扣额度。
    -- 认自己优先用 GUID：只比名字的话，跨服同名的别人也会被当成自己。
    -- 拿不到 GUID（消息没带、老客户端没有 UnitGUID、是秘密值）时才退回下面的比名字。
    local myGuid
    if UnitGUID and not isSecret(guid) and type(guid) == "string" and guid ~= "" then
        local ok, mine = pcall(UnitGUID, "player")
        if ok and not isSecret(mine) and type(mine) == "string" and mine ~= "" then myGuid = mine end
    end
    local isMe = outgoing or (myGuid ~= nil and guid == myGuid)

    local name = "?"
    if code == "B" then name = bnName(bnSenderID) or "?" end
    if name == "?" and not isSecret(sender) and type(sender) == "string" and sender ~= "" then
        name = Ambiguate and Ambiguate(sender, "short") or sender
        if not myGuid and name == UnitName("player") then isMe = true end -- 没有 GUID 可比时的老办法
        name = CB.StripEscapes(name)
        if name == "" then name = "?" end
    end
    if outgoing then name = "→" .. name end      -- 发出去的密语：名字位置写「→收信人」

    -- 链接换成本机客户端里的名字。整条消息只在这里查一遍，后面只剥转义（StripEscapes），不要再调 Clean。
    -- 链接里有本机还没缓存的物品：让客户端去取名字，0.4 秒后把这条消息从头再走一遍（那次不再等，取不到就用原名）
    local localized, missing = CB.LocalizeLinks(text)
    if missing and not CB.retrying and C_Timer and C_Timer.After then
        for _, id in ipairs(missing) do
            if C_Item and C_Item.RequestLoadItemDataByID then pcall(C_Item.RequestLoadItemDataByID, id) end
        end
        CB.held = { { event, text, sender, guid, bnSenderID } }     -- 这 0.4 秒里来的消息都排在它后面
        C_Timer.After(0.4, function()
            local list = CB.held or {}
            CB.held = nil
            CB.retrying = true
            for _, m in ipairs(list) do pcall(CB.OnChat, m[1], m[2], m[3], m[4], m[5]) end
            CB.retrying = false
        end)
        return
    end

    local clean = CB.StripEscapes(localized)
    if clean == "" then return end
    -- 有聊天要翻的时候，如果翻译页位置有一阵没发了，顺手先补发一次：
    -- 小程序可能是进游戏以后才启动的，错过了加载时发的那次
    if CB.RefreshRectIfStale then CB.RefreshRectIfStale() end
    local hex = (not outgoing) and classHex(guid) or nil     -- 发出去的密语：事件里的 GUID 是收信人的，不拿来上色
    if isMe then
        -- 「这是我」的记号：名字 \031 职业色（可以空着）\030。旧版电脑程序不认识 \030，只会当成没有职业色，名字照常显示。
        name = name .. "\031" .. (hex or "") .. "\030"
    elseif hex and name ~= "?" then
        name = name .. "\031" .. hex
    end
    CB.Enqueue(code .. "\t" .. name .. "\t" .. clean)
    -- 翻译页里有话了（自己说的也算，电脑程序会显示出来）：中间那张等待卡收起来
    if not CB.sawChat then
        CB.sawChat = true
        if CB.UpdateCard then CB.UpdateCard() end
    end
    if isMe then return end           -- 自己的话不算「有新消息」：不点亮按钮上的未读数
    if CB.NoteIncoming then CB.NoteIncoming() end
    ChatBridgeDB.lastChatAt = time and time() or nil
end

CB.OnChat = onChat

---------------------------------------------------------------------------
-- 发消息：在游戏聊天框里打中文，按 Ctrl+T（或在末尾打两个分号），
-- 插件把这句话交给小程序翻成英文放进剪贴板，聊天框清空等你 Ctrl+V。
---------------------------------------------------------------------------

local SUFFIXES = { ";;", "\239\188\155\239\188\155" } -- 半角 ;; 和全角 ；；

local function endsWithSuffix(text)
    for _, s in ipairs(SUFFIXES) do
        if #text >= #s and text:sub(-#s) == s then return #s end
    end
end

function CB.SendOutgoing(editBox)
    local text = editBox:GetText()
    if isSecret(text) then
        print(PREFIX .. L("现在处于副本限制期间，插件读不到输入框内容。"))
        return
    end
    if type(text) ~= "string" then return end
    local cut = endsWithSuffix(text)
    if cut then text = text:sub(1, -cut - 1) end
    text = text:gsub("^%s+", ""):gsub("%s+$", "")
    if text == "" then return end
    -- 这句话里插了物品 / 技能链接（Shift+点击）：先换成 {1} {2} 占位符再送去翻，链接本身记在这里；
    -- 译文贴回聊天框时再把占位符换回真链接，发出去的还是能点的链接。
    --
    -- 连着按两次 Ctrl+T（上一句的译文还没贴回来）时两句话不能互相盖掉链接：
    --   * 这一句不带链接：完全不碰上一句记下的链接；
    --   * 这一句也带链接：编号接着上一句往后排（上一句用了 {1} {2}，这一句就从 {3} 起），
    --     两句的链接记在同一张表里，哪句译文先贴回来都能各自换对。小程序对 {数字} 一视同仁，不要求从 1 开始。
    -- 表清空（都换回去了）或过期（60 秒没人用）后编号回到 {1}。
    -- 限制：译文不带请求标识，如果玩家把占位符手动删了，那条链接会留在表里直到过期，期间编号不回 1，不影响使用。
    local links, base = CB.outLinks, CB.outLinkTop or 0
    if not links or GetTime() - (CB.outLinksAt or 0) > 60 then links, base = {}, 0 end
    local top = base
    -- 链接开头的颜色有两种写法：老的「|c + 8 位十六进制」（|cffa335ee），新引擎的「|cn名字:」（|cnIQ4:）。
    -- Lua 的匹配没有「或」，所以先宽松地抓「|c…紧跟 |H」，再在函数里核对颜色部分是不是这两种之一，不是就原样留着。
    text = text:gsub("(|c[^|]*)(|H.-|h.-|h|r)", function(color, body)
        if not (color:find("^|c%x%x%x%x%x%x%x%x$") or color:find("^|cn[^:]*:$")) then return nil end
        top = top + 1
        links[top] = color .. body
        return "{" .. top .. "}"
    end)
    text = text:gsub("|H.-|h(.-)|h", "%1"):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|cn[^:]*:", ""):gsub("|r", "")
    if top > base then
        CB.outLinks, CB.outLinkTop, CB.outLinksAt = links, top, GetTime()
    end
    if #text + 3 > CB.MAX_PAYLOAD then
        -- 太长了一次发不过去（以前是悄悄截掉后半句、还把你打的字清空）：留着原文，让你分成两句
        print(PREFIX .. L("这句太长了，一次翻不完：请分成两句，各按一次 Ctrl+T。"))
        return
    end
    CB.Enqueue("Q\t\t" .. text)
    editBox:SetText("")
end

-- 译文贴进聊天框以后：把 {1} {2} 换回刚才记下的链接
function CB.RestoreLinks(editBox)
    local links = CB.outLinks
    if not links then return end
    if GetTime() - (CB.outLinksAt or 0) > 60 then CB.outLinks, CB.outLinkTop = nil, nil return end
    local text = editBox:GetText()
    if isSecret(text) or type(text) ~= "string" or not text:find("{%d+}") then return end
    -- 只换、只划掉这次真用到的编号：表里可能还有另一句话的链接在等它的译文（见 SendOutgoing）。
    -- 用到的编号等整段换完再划掉，同一个占位符在译文里出现两次也都能换。
    local used = {}
    text = text:gsub("{(%d+)}", function(i)
        i = tonumber(i)
        if links[i] then used[#used + 1] = i end
        return links[i]
    end)
    if #used > 0 then
        for _, i in ipairs(used) do links[i] = nil end
        if next(links) == nil then CB.outLinks, CB.outLinkTop = nil, nil end
        editBox:SetText(text)       -- 放在最后：SetText 会再触发 OnTextChanged 进到这里，那时表必须已经更新好
    end
end

local function hookEditBox(box)
    if not box or box.chatBridgeHooked then return end
    box.chatBridgeHooked = true
    box:HookScript("OnKeyDown", function(self, key)
        if key == "T" and IsControlKeyDown() and not IsAltKeyDown() then
            CB.SendOutgoing(self)
        end
    end)
    box:HookScript("OnTextChanged", function(self, userInput)
        if CB.outLinks then CB.RestoreLinks(self) end
        if not userInput then return end
        local text = self:GetText()
        if isSecret(text) or type(text) ~= "string" then return end
        if endsWithSuffix(text) then CB.SendOutgoing(self) end
    end)
end

-- 可以反复跑：挂过的输入框有 chatBridgeHooked 标记，不会重复挂。
local function hookEditBoxes()
    for i = 1, (NUM_CHAT_WINDOWS or 10) do
        hookEditBox(_G["ChatFrame" .. i .. "EditBox"])
    end
    -- 临时聊天窗口（把密语拉成独立窗口，ChatFrame11 起）的编号在 NUM_CHAT_WINDOWS 之外，
    -- 游戏把所有聊天窗口的名字（含临时的）登记在 CHAT_FRAMES 表里，有这张表就照着再过一遍。
    if type(CHAT_FRAMES) == "table" then
        for _, frameName in ipairs(CHAT_FRAMES) do
            if type(frameName) == "string" then hookEditBox(_G[frameName .. "EditBox"]) end
        end
    end
end

-- 临时聊天窗口是用到时才建的，进游戏时那一遍挂不到；游戏每开一个临时窗口，就再过一遍。只装一次。
local tempWindowHooked = false
local function watchTemporaryWindows()
    if tempWindowHooked or not hooksecurefunc or not FCF_OpenTemporaryWindow then return end
    tempWindowHooked = pcall(hooksecurefunc, "FCF_OpenTemporaryWindow", function() pcall(hookEditBoxes) end)
end

---------------------------------------------------------------------------
-- 翻译页：一块可以拖动、可以缩放的底板，默认盖在主聊天框上。插件画底板、「翻译」按钮
-- 和缩放角标，并把内容区在屏幕上的像素位置告诉小程序；小程序把译文画在这个位置上。
-- 「翻译」按钮也能单独拖到任何地方。位置和大小都记在 ChatBridgeDB 里。
---------------------------------------------------------------------------

local panel, pageButton, unread, lastRect, rectTimer = nil, nil, 0, nil, 0
local dragging = false   -- 拖动或缩放期间让小程序先把译文藏起来，松手后再按新位置显示
local usageMode = false  -- 翻译页当前显示的是「用量」而不是聊天译文
-- 游戏里不放任何付费相关的东西（暴雪插件政策）：充值、兑换只在电脑上的启动器里做
local usageButtonLabel = nil
local GRIP = 16      -- 底板最下面留一点高度放左下角的缩放角标（小程序不往这里写字）
-- 翻译页背景的不透明度：右键「翻译」按钮的菜单里选（工单 e45f1398、fed244a3）。
-- 2.26 起六档：0（完全透明）、20%、40%、60%、80%、100%（不透明）。默认 60%，和以前的「半透明」（55%）最接近。
CB.BG_LEVELS = { 0, 0.2, 0.4, 0.6, 0.8, 1.0 }
CB.BG_DEFAULT = 0.6

-- 档位在菜单和设置窗口里的写法：「0%（完全透明）」「20%」…「100%（不透明）」
function CB.BgLabel(level)
    local text = floor(level * 100 + 0.5) .. "%"
    if level <= 0 then return text .. L("（完全透明）") end
    if level >= 1 then return text .. L("（不透明）") end
    return text
end

-- 游戏自己的窗口（专业、背包、人物、地图、菜单、提示框……）盖到翻译页上时，小程序的译文要先藏起来：
-- 译文是电脑程序画在游戏上面的一层，不藏就会压在这些窗口上。窗口一关，译文自动回来。
local COVER_FRAMES = {
    "GameMenuFrame", "SettingsPanel", "InterfaceOptionsFrame", "VideoOptionsFrame", "KeyBindingFrame", "MacroFrame",
    "HelpFrame", "WorldMapFrame", "FlightMapFrame", "TaxiFrame", "BattlefieldFrame", "PVPFrame", "PVEFrame",
    "LFGParentFrame", "CharacterFrame", "InspectFrame", "DressUpFrame", "SpellBookFrame", "PlayerSpellsFrame",
    "PlayerTalentFrame", "TalentFrame", "TradeSkillFrame", "ProfessionsFrame", "CraftFrame", "ClassTrainerFrame",
    "QuestLogFrame", "QuestFrame", "GossipFrame", "FriendsFrame", "GuildFrame", "CommunitiesFrame",
    "CollectionsJournal", "EncounterJournal", "AchievementFrame", "CalendarFrame", "MerchantFrame", "MailFrame",
    "OpenMailFrame", "TradeFrame", "AuctionHouseFrame", "AuctionFrame", "BankFrame", "LootFrame", "GroupLootFrame1",
    "GroupLootFrame2", "GroupLootFrame3", "GroupLootFrame4", "TabardFrame", "PetStableFrame",
    "StaticPopup1", "StaticPopup2", "StaticPopup3", "StaticPopup4", "ContainerFrameCombinedBags",
    "GameTooltip", "ItemRefTooltip", "ShoppingTooltip1", "ShoppingTooltip2",
    "ChatBridgeSettings",                    -- 自己的频道设置窗口
}
for i = 1, 13 do COVER_FRAMES[#COVER_FRAMES + 1] = "ContainerFrame" .. i end

local function screenBox(f)
    local l, b, w, h = f:GetRect()
    -- 新引擎在战斗 / 副本限制期间，暴雪自己的框体可能返回秘密数值，拿来比较、做算术都会报错。
    -- 读到秘密值就当这个框体不存在（不参与遮挡判断）。要先判秘密值，再做下面的真假判断和乘法。
    if isSecret(l) or isSecret(b) or isSecret(w) or isSecret(h) then return nil end
    if not (l and b and w and h) then return nil end
    local s = f:GetEffectiveScale()
    if isSecret(s) or not s then return nil end
    return l * s, b * s, (l + w) * s, (b + h) * s
end

local function overlaps(f, pl, pb, pr, pt)
    if not (f and f ~= panel and f.IsVisible and f:IsVisible()) then return false end
    local l, b, r, t = screenBox(f)
    return l ~= nil and l < pr and r > pl and b < pt and t > pb
end

-- 一个框体查出错（别人的框体，什么状态都可能有）只当它没盖住，不能连累其他框体的判断，
-- 更不能让错误冒到 OnUpdate / 聊天处理里去（sendRect 每 0.3 秒跑一次，聊天来了也会跑）。
local function covers(f, pl, pb, pr, pt)
    local ok, hit = pcall(overlaps, f, pl, pb, pr, pt)
    return ok and hit == true
end

function CB.PageCovered()
    if not panel then return false end
    local pl, pb, pr, pt = screenBox(panel)
    if not pl then return false end
    for _, name in ipairs(COVER_FRAMES) do
        if covers(_G[name], pl, pb, pr, pt) then return true end
    end
    -- 右键菜单（2.26）：电脑程序画的译文浮在整个游戏上面，会盖住游戏自己的菜单。自己的菜单开着就当翻译页被挡住，
    -- 程序先把译文藏起来；别的菜单（比如聊天标签页的右键菜单）盖到翻译页上时也一样。
    if CB.menu and CB.menu.IsShown and CB.menu:IsShown() then return true end
    if Menu and Menu.GetManager then
        local ok, open = pcall(function() return Menu.GetManager():GetOpenMenu() end)
        if ok and open and covers(open, pl, pb, pr, pt) then return true end
    end
    if GetUIPanel then                       -- 其他插件也会把窗口登记成游戏面板
        for _, where in ipairs({ "left", "center", "right", "doublewide", "fullscreen" }) do
            local ok, f = pcall(GetUIPanel, where)
            if ok and covers(f, pl, pb, pr, pt) then return true end
        end
    end
    return false
end

-- 内容区在游戏窗口里的物理像素矩形："1,左,上,宽,高"；没显示时是 "0"
function CB.PageRect()
    if dragging or not panel or not panel:IsVisible() then return "0" end
    if CB.PageCovered() then return "0" end
    local _, physicalHeight = GetPhysicalScreenSize()
    local left, top, width, height = panel:GetLeft(), panel:GetTop(), panel:GetWidth(), panel:GetHeight()
    if not (left and top and width and height and physicalHeight) then return "0" end
    local k = panel:GetEffectiveScale() * physicalHeight / 768
    -- 后两个数是旧版的「底条位置、底条高度」：2.19 起没有底条，高度报 0，小程序就不再在那里盖遮片
    local rect = string.format("1,%d,%d,%d,%d,%d,%d", floor(left * k + 0.5), floor(physicalHeight - top * k + 0.5),
        floor(width * k + 0.5), floor((height - GRIP) * k + 0.5),
        floor((height - GRIP) * k + 0.5), 0)
    local card = CB.card
    if card and card:IsShown() then
        local cl, ct, cw, ch = card:GetLeft(), card:GetTop(), card:GetWidth(), card:GetHeight()
        if cl and ct and cw and ch then
            local ck = card:GetEffectiveScale() * physicalHeight / 768
            rect = rect .. string.format(",%d,%d,%d,%d", floor(cl * ck - left * k + 0.5),
                floor(top * k - ct * ck + 0.5), floor(cw * ck + 0.5), floor(ch * ck + 0.5))
        end
    end
    return rect
end

local lastRectAt = -100

-- 2.20 起：每次登录 / 重载后打开翻译页都显示，直到这次收到第一条聊天（Sen 2026-12-04：打开就要有提示）。
-- 以前「30 分钟内聊过就不显示」，结果白天用过以后再打开，程序没开也什么都看不到。
-- 程序那边：看到卡重新出现就重新盖上（见 app.py card_wanted），不会再把卡露在译文上。
function CB.CardWanted()
    return not CB.sawChat
end

function CB.UpdateCard(quiet)
    if not CB.card then return end
    if CB.CardWanted() then CB.card:Show() else CB.card:Hide() end
    if not quiet and CB.SendRectNow then CB.SendRectNow() end      -- 登录时后面马上会发，不用这里再发
end

-- 2.26：第三段带上译文的字号（右键菜单里选的「文字大小」换算成屏幕像素高度）；没选（用程序自己的字号）时留空。
-- 老版本的电脑程序不看这一段。
local function sendRect(force)
    local rect = CB.PageRect()
    local font = CB.FontPx and CB.FontPx() or ""
    if force or rect .. "\t" .. font ~= lastRect then
        lastRect, lastRectAt = rect .. "\t" .. font, GetTime()
        CB.Enqueue("W\t" .. rect .. "\t" .. font)
    end
end

function CB.SendRectNow()
    if panel then sendRect(false) end       -- 位置（含提示卡）真变了才发
end

function CB.RefreshRectIfStale()
    if panel and GetTime() - lastRectAt > 30 then sendRect(true) end
end

local function refreshButton()
    if not pageButton then return end
    local on = panel:IsShown()
    local paused = CB.PausedLabel()
    -- 样子跟聊天框的标签页走：黑色半透明底；选中是金字、底下一条金线；没选中是灰白字
    local function fit()
        local w = pageButton.label.GetStringWidth and pageButton.label:GetStringWidth()
        if type(w) == "number" and w > 0 then pageButton:SetWidth(math.max(52, w + 22)) end
    end
    if paused then
        pageButton.label:SetText(paused)                   -- 关着 / 没选频道：字变红，写明原因
        pageButton.label:SetTextColor(1, 0.35, 0.30)
        pageButton.bg:SetColorTexture(0, 0, 0, 0.55)
        pageButton.line:Hide()
        fit()
        return
    end
    pageButton.label:SetText(on and L("翻译") or (unread > 0 and (L("翻译 ") .. unread) or L("翻译")))
    if on or unread > 0 then pageButton.label:SetTextColor(1, 0.82, 0) else pageButton.label:SetTextColor(0.80, 0.80, 0.80) end
    pageButton.bg:SetColorTexture(0, 0, 0, on and 0.65 or 0.40)
    if on then pageButton.line:Show() else pageButton.line:Hide() end
    fit()
end
CB.RefreshButton = refreshButton

function CB.TogglePage(show)
    if not panel then return end
    if show == nil then show = not panel:IsShown() end
    ChatBridgeDB.page = show and true or false
    if show then panel:Show(); unread = 0 else panel:Hide() end
    refreshButton()
    sendRect(true)
    if show then
        local paused = CB.PausedLabel()
        if paused == L("已关闭") then
            print(PREFIX .. L("翻译现在是关着的，不会有译文。输入 /cb on 打开。"))
        elseif paused then
            print(PREFIX .. L("还没有勾选要翻译的频道，不会有译文。右键「翻译」按钮勾选。"))
        elseif not CB.saidOpenHint then
            CB.saidOpenHint = true              -- 每次登录只说一次
            CB.PrintReminder()
        end
    end
end

-- 提醒：以前写在翻译页底部那条上（程序开着时被它盖住），2.19 起像一条聊天一样打在聊天框里。
-- 插件不知道电脑上的程序开没开（信号只能从游戏传给程序），所以不说「没开」，只说没有译文时怎么办。
function CB.PrintReminder()
    print(PREFIX .. L("译文由电脑上的程序显示。翻译页一直没有译文时，请在电脑上打开 RuneLingo 并点「启动」。"))
end

-- /cb 里的排障说明：上面那句，加上和其他色块插件冲突时怎么办
function CB.PrintHelp()
    CB.PrintReminder()
    print(PREFIX .. L("如果装了其他也在屏幕角落显示色块的插件，请在程序的「游戏设置」里把色块换到另一个角，再输入 /reload。"))
end

-- 翻译页背景的不透明度：只认 BG_LEVELS 里的几档（每 20% 一档），存在 ChatBridgeDB.bgAlpha
function CB.BgAlpha()
    -- 存的数对到最近的一档（以前三档里的 55% 对到 60%、80% 不变）；不是 0 到 1 之间的数就用默认
    local a = ChatBridgeDB and tonumber(ChatBridgeDB.bgAlpha)
    if not a or a < 0 or a > 1 then return CB.BG_DEFAULT end
    return CB.BG_LEVELS[floor(a * 5 + 0.5) + 1]
end

function CB.ApplyBgAlpha()
    if CB.panelBg then CB.panelBg:SetColorTexture(0, 0, 0, CB.BgAlpha()) end
end

function CB.SetBgAlpha(a)
    ChatBridgeDB.bgAlpha = a
    CB.ApplyBgAlpha()
    if CB.RefreshSettings then CB.RefreshSettings() end
end

-- 在「聊天译文」和「用量」两页之间切换。用量内容由小程序画（只显示还能翻多少条）
function CB.SetUsageMode(on)
    if not panel then return end
    usageMode = on and true or false
    if usageMode and not panel:IsShown() then CB.TogglePage(true) end
    if CB.usageNote then
        if usageMode then CB.usageNote:Show() else CB.usageNote:Hide() end
        -- 看用量时那张「翻译程序没开？」卡先收起来，两段字别叠在一起
        if CB.card then
            if usageMode then CB.card:Hide() else CB.UpdateCard(true) end
        end
    end
    if usageButtonLabel then usageButtonLabel:SetText(usageMode and L("返回译文") or L("查看用量")) end
    CB.Enqueue("U\t" .. (usageMode and "1" or "0") .. "\t")
    sendRect(true)
end

function CB.RequestUsage()
    CB.SetUsageMode(not usageMode)
end

-- 译文的文字大小（2.26）：右键菜单里选，和游戏聊天标签页的「文字大小」一样按 pt 算。没选 = 用电脑程序自己的字号。
CB.FONT_SIZES = { 10, 12, 14, 16, 18, 20, 22, 24 }

function CB.FontSizes()
    if type(CHAT_FONT_HEIGHTS) == "table" and #CHAT_FONT_HEIGHTS > 0 then return CHAT_FONT_HEIGHTS end  -- 和游戏自己的选项一致
    return CB.FONT_SIZES
end

function CB.FontSize()
    local size = ChatBridgeDB and tonumber(ChatBridgeDB.fontSize)
    if size and size >= 6 and size <= 40 then return size end
    return nil
end

function CB.SetFontSize(size)
    ChatBridgeDB.fontSize = size
    sendRect(true)
end

-- 选的字号换算成屏幕像素高度（和翻译页位置同一个换算），电脑程序按这个高度画字。没选时返回空字符串。
function CB.FontPx()
    local size = CB.FontSize()
    if not size or not panel then return "" end
    local _, physicalHeight = GetPhysicalScreenSize()
    if not physicalHeight then return "" end
    return tostring(floor(size * panel:GetEffectiveScale() * physicalHeight / 768 + 0.5))
end

-- 记住一个框体现在的位置（和大小），并改成只用一个锚点固定，之后才能自由拖动和缩放
local function saveBox(frame, key, withSize)
    local left, top = frame:GetLeft(), frame:GetTop()
    if not (left and top) then return end
    local box = { x = left, y = top }
    if withSize then box.w, box.h = frame:GetWidth(), frame:GetHeight() end
    ChatBridgeDB[key] = box
    frame:ClearAllPoints()
    frame:SetPoint("TOPLEFT", UIParent, "BOTTOMLEFT", left, top)
end

-- 翻译页挂在「翻译」按钮上：panelBox 记的是翻译页左上角相对按钮左上角的偏移和大小，
-- 所以拖按钮时翻译页跟着一起走；拉角标只改大小。翻译页自己不能单独拖。
-- 翻译页的右上角永远贴在按钮正下方；缩放角标在左下角，拉的时候右上角不动。
local function placePanel()
    local box = ChatBridgeDB.panelBox
    local w, h = box and box.w, box and box.h
    if not (w and h) then
        -- 默认大小：和主聊天框一样大
        w, h = ChatFrame1:GetWidth(), ChatFrame1:GetHeight()
        if not (w and h and w > 50 and h > 50) then w, h = 430, 200 end
        w, h = w + 6, h + 6
    end
    panel:ClearAllPoints()
    panel:SetSize(w, h)
    -- 翻译页的右上角贴在按钮正下方。按钮被拖到屏幕左边 / 底边时，照这样摆翻译页会有一部分出屏
    -- （连左下角的缩放角标都够不着）：左边不够就往右挪，下面不够、上面更宽敞就改成摆在按钮上方。
    local dx, above = 0, false
    local bl, bt, bw, bh = pageButton:GetLeft(), pageButton:GetTop(), pageButton:GetWidth(), pageButton:GetHeight()
    local screenH = UIParent and UIParent.GetHeight and UIParent:GetHeight()
    if bl and bt and bw and bh then
        local left = bl + bw - w
        if left < 0 then dx = -left end
        local below = bt - bh - 3                   -- 按钮下方有多高的地方
        if below < h and screenH and (screenH - bt - 3) > below then above = true end
    end
    if above then
        panel:SetPoint("BOTTOMRIGHT", pageButton, "TOPRIGHT", dx, 3)
    else
        panel:SetPoint("TOPRIGHT", pageButton, "BOTTOMRIGHT", dx, -3)
    end
    CB.panelPlaced = { dx = dx, above = above }     -- 测试用
end

-- 缩放结束：记住新大小，并重新贴回按钮下方
local function savePanel()
    local w, h = panel:GetWidth(), panel:GetHeight()
    if not (w and h) then return end
    ChatBridgeDB.panelBox = { w = w, h = h }
    placePanel()
end

-- 翻译页默认多大（没拖过大小时）：和主聊天框一样大
local function defaultPanelSize()
    local w, h = ChatFrame1:GetWidth(), ChatFrame1:GetHeight()
    if not (type(w) == "number" and type(h) == "number" and w > 50 and h > 50) then w, h = 430, 200 end
    return w + 6, h + 6
end

local function placeButton()
    pageButton:ClearAllPoints()
    local box = ChatBridgeDB.buttonBox
    if box and box.x and box.y then
        pageButton:SetPoint("TOPLEFT", UIParent, "BOTTOMLEFT", box.x, box.y)
        return
    end
    -- 第一次出现（还没拖过）：按钮带着翻译页摆在屏幕正中间，一眼就能看到；之后拖到哪就记在哪。
    -- 翻译页挂在按钮右下方，所以按钮放在「屏幕中心往右半个页宽、往上半个页高」的位置，整个页面正好居中。
    local size = ChatBridgeDB.panelBox
    local w, h = size and size.w, size and size.h
    if not (w and h) then w, h = defaultPanelSize() end
    pageButton:SetPoint("BOTTOMRIGHT", UIParent, "CENTER", w / 2, h / 2)
end

-- 测试用：按给定大小把翻译页重新摆一次
function CB.Replace(box)
    ChatBridgeDB.panelBox = box
    placePanel()
end

-- 把按钮和翻译页放回默认位置（贴着主聊天框）
function CB.ResetLayout()
    if not panel then return end
    ChatBridgeDB.panelBox, ChatBridgeDB.buttonBox = nil, nil
    placeButton()
    placePanel()
    sendRect(true)
end

local function buildPage()
    if CB.pageBuilt or not ChatFrame1 then return end
    if ChatBridgeDB.layoutVer ~= 3 then
        -- 2.17 起第一次出现时摆在屏幕正中间：以前记的位置清掉一次，之后拖到哪照常记住
        ChatBridgeDB.buttonBox, ChatBridgeDB.layoutVer = nil, 3
    end
    -- 上次建到一半出错留下的半成品：藏起来重新建。以前只看 panel 在不在，半成品也算「建过了」，
    -- 这次登录就一直没有「翻译」按钮。
    if panel then pcall(panel.Hide, panel) end
    if pageButton then pcall(pageButton.Hide, pageButton) end
    panel, pageButton = nil, nil
    panel = CreateFrame("Frame", "ChatBridgePanel", UIParent)
    panel:SetFrameStrata("MEDIUM")
    panel:EnableMouse(true)
    panel:SetMovable(true)
    panel:SetResizable(true)
    if panel.SetResizeBounds then panel:SetResizeBounds(180, 90)
    elseif panel.SetMinResize then panel:SetMinResize(180, 90) end
    -- 翻译页自己不能拖：要换位置就拖「翻译」按钮，页面跟着按钮走

    -- 整页一个颜色的黑底，不透明度可以在右键菜单里选（默认 60%）。
    -- 2.19 起去掉了底部那条深色带和上面的提示句：状态和排障说明改成打在聊天框里，「用量」挪进右键设置窗口
    local bg = panel:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints(panel)
    CB.panelBg = bg
    CB.ApplyBgAlpha()

    -- 中间的提示卡：比底条那句显眼。还没收到过聊天时才显示（之后页面上有译文，卡就收起来）。
    -- 位置通过翻译页矩形一起发给小程序：程序开着时它在同一位置盖一张同色的卡，写「已连上，等待聊天」，
    -- 所以这句「没开」只有程序真没开时才看得见。
    local card = CreateFrame("Frame", "ChatBridgeCard", panel)
    card:SetPoint("LEFT", panel, "LEFT", 14, GRIP / 2)
    card:SetPoint("RIGHT", panel, "RIGHT", -14, GRIP / 2)
    card:SetHeight(52)
    local cardBg = card:CreateTexture(nil, "BACKGROUND")
    cardBg:SetAllPoints(card)
    cardBg:SetColorTexture(0.07, 0.06, 0.05, 1)
    local cardTitle = card:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    cardTitle:SetPoint("TOP", card, "TOP", 0, -9)
    cardTitle:SetText(L("还没有连上翻译程序"))
    local cardText = card:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    cardText:SetPoint("TOP", cardTitle, "BOTTOM", 0, -5)
    cardText:SetPoint("LEFT", card, "LEFT", 8, 0)
    cardText:SetPoint("RIGHT", card, "RIGHT", -8, 0)
    cardText:SetText(L("请在电脑上打开 RuneLingo 并点「启动」，译文会显示在这里。"))
    -- 翻译页拉窄时第二行会折成两行：卡的高度跟着字走，不让字跑出卡外
    local function fitCard()
        local h1 = cardTitle.GetStringHeight and cardTitle:GetStringHeight()
        local h2 = cardText.GetStringHeight and cardText:GetStringHeight()
        if type(h1) == "number" and type(h2) == "number" and h1 > 0 and h2 > 0 then
            card:SetHeight(math.max(52, math.ceil(9 + h1 + 5 + h2 + 9)))
        end
    end
    card:SetScript("OnSizeChanged", fitCard)
    fitCard()
    CB.card = card

    -- 用量页：用量数字由电脑上的程序画，它开着时整页不透明地盖在这里。程序没开时玩家看到的是这句说明，
    -- 不然点了「查看用量」什么也不发生（Sen 2026-12-03 试出来的）
    local usageNote = panel:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    usageNote:SetPoint("LEFT", panel, "LEFT", 18, GRIP / 2)
    usageNote:SetPoint("RIGHT", panel, "RIGHT", -18, GRIP / 2)
    usageNote:SetJustifyH("CENTER")
    usageNote:SetText(L("用量由电脑上的 RuneLingo 程序显示。没有出现的话，请在电脑上打开程序并点「启动」。"))
    usageNote:Hide()
    CB.usageNote = usageNote

    -- 滚轮翻看之前的译文（译文由小程序显示，这里把滚动转给它）
    panel:EnableMouseWheel(true)
    panel:SetScript("OnMouseWheel", function(_, delta) CB.EnqueueScroll(delta) end)


    local grip = CreateFrame("Button", nil, panel)
    grip:SetSize(GRIP, GRIP)
    grip:SetPoint("BOTTOMLEFT")
    -- 自己画的阶梯形角标（左下角 3、2、1 个小点），不依赖游戏自带贴图
    for row = 0, 2 do
        for col = 0, 2 - row do
            local dot = grip:CreateTexture(nil, "OVERLAY")
            dot:SetSize(3, 3)
            dot:SetPoint("BOTTOMLEFT", 2 + col * 4, 2 + row * 4)
            dot:SetColorTexture(0.85, 0.72, 0.35, 1)
        end
    end
    grip:SetScript("OnMouseDown", function()
        dragging = true
        sendRect(true)                       -- 先让译文藏起来，拖的过程只有游戏自己的底板在动，才跟手
        panel:StartSizing("BOTTOMLEFT")      -- 从左下角拉：右上角（按钮下方）不动
    end)
    grip:SetScript("OnMouseUp", function()
        panel:StopMovingOrSizing()
        dragging = false                     -- 先清标记：下面存位置万一出错，翻译页也不会从此不显示
        pcall(savePanel)
        sendRect(true)
    end)
    grip:SetScript("OnEnter", function(self)
        if not GameTooltip then return end
        GameTooltip:SetOwner(self, "ANCHOR_TOPRIGHT")
        GameTooltip:AddLine(L("按住拖动，调整翻译页大小"), 1, 1, 1)
        GameTooltip:Show()
    end)
    grip:SetScript("OnLeave", function() if GameTooltip then GameTooltip:Hide() end end)

    -- 拖到一半界面被藏起来（Alt+Z、过场动画、传送）就收不到「松开」：藏起来时顺手把拖动标记清掉
    panel:HookScript("OnHide", function() dragging = false end)
    panel:Hide()

    pageButton = CreateFrame("Button", "ChatBridgePageButton", UIParent)
    pageButton:SetFrameStrata("MEDIUM")
    pageButton:SetSize(56, 22)
    pageButton:SetClampedToScreen(true)
    pageButton:SetMovable(true)
    pageButton:RegisterForDrag("LeftButton")
    pageButton:SetScript("OnDragStart", function(self)
        dragging = true
        sendRect(true)
        self:StartMoving()
    end)
    pageButton:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        dragging = false
        pcall(saveBox, self, "buttonBox", false)
        pcall(placePanel)                    -- 按钮换了地方：翻译页重新摆一次（靠边时不出屏）
        sendRect(true)
    end)
    pageButton.bg = pageButton:CreateTexture(nil, "BACKGROUND")
    pageButton.bg:SetAllPoints(pageButton)
    pageButton.line = pageButton:CreateTexture(nil, "BORDER")     -- 选中时底下那条金线
    pageButton.line:SetPoint("BOTTOMLEFT", 3, 0)
    pageButton.line:SetPoint("BOTTOMRIGHT", -3, 0)
    pageButton.line:SetHeight(2)
    pageButton.line:SetColorTexture(1, 0.82, 0, 0.9)
    pageButton.label = pageButton:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    pageButton.label:SetPoint("CENTER", 0, 1)
    pageButton:RegisterForClicks("LeftButtonUp", "RightButtonUp")
    pageButton:SetScript("OnClick", function(_, mouseButton)
        if mouseButton == "RightButton" then CB.OpenMenu(pageButton)
        elseif usageMode and panel:IsShown() then CB.SetUsageMode(false)      -- 在看用量时点一下：回到译文
        else CB.TogglePage() end
    end)
    pageButton:SetScript("OnEnter", function(self)
        if not GameTooltip then return end
        GameTooltip:SetOwner(self, "ANCHOR_TOP")
        GameTooltip:AddLine(L("翻译"))
        GameTooltip:AddLine(L("左键：展开 / 收起译文"), 1, 1, 1)
        GameTooltip:AddLine(L("右键：频道、背景、文字大小、查看用量"), 1, 1, 1)
        GameTooltip:AddLine(L("按住拖动：连同翻译页一起换位置"), 1, 1, 1)
        GameTooltip:Show()
    end)
    pageButton:SetScript("OnLeave", function() if GameTooltip then GameTooltip:Hide() end end)
    placeButton()
    placePanel()

    if ChatBridgeDB.page then panel:Show() end
    refreshButton()
    CB.pageBuilt = true
end

-- 加载画面会挡住色块，那期间发的东西小程序收不到。所以每次加载画面结束后
-- 隔 1 秒和 4 秒各补发一次「我在线」和翻译页位置。
local announceIn = {}
-- 翻译页位置、是不是在用量页，平时只在变了的时候发一次。电脑程序要是那一刻没读到（被挡住、还没启动、
-- 你重载了界面），两边就对不上：译文画在旧位置、等待卡不收、「用量」要点两次。所以定时重发。
-- 2.20 起从 20 秒改成 5 秒：程序刚点「启动」时要等这一发才知道翻译页在哪（它不再用上次记下的位置，
-- 重开游戏后翻译页可能挪了，Sen 2026-12-04 截图：字画到了下面的聊天框上），等太久像没反应。
CB.BEAT_EVERY = 5
local beatTimer = 0

function CB.Announce()
    announceIn = { 1.0, 4.0 }
end

local function pageTick(elapsed)
    for i = #announceIn, 1, -1 do
        announceIn[i] = announceIn[i] - elapsed
        if announceIn[i] <= 0 then
            table.remove(announceIn, i)
            CB.Enqueue("@\t" .. CB.VERSION .. "\t" .. (UnitName("player") or ""))
            -- pcall：这里跑在 OnUpdate 里，算位置万一出错（比如读到秘密数值）只跳过这一次，
            -- 不能把后面的补发和定时上报一起带停，也不能每帧往错误框里刷报错。下一轮照常再试。
            if panel then pcall(sendRect, true) end
        end
    end
    if not panel then return end
    beatTimer = beatTimer + elapsed
    if beatTimer >= CB.BEAT_EVERY then
        beatTimer = 0
        pcall(sendRect, true)
        CB.SendGroup(true)
        -- 第三段平时是空的；出过错就带上 "E次数"（老版本的电脑程序不看这一段）
        CB.Enqueue("U\t" .. (usageMode and "1" or "0") .. "\t" .. (CB.errors > 0 and ("E" .. CB.errors) or ""))
    end
    rectTimer = rectTimer + elapsed
    if rectTimer < 0.3 then return end
    rectTimer = 0
    pcall(sendRect, false)      -- 聊天框被拖动、缩放、隐藏时自动通知小程序（pcall 的原因同上）
end

function CB.NoteIncoming()
    if panel and not panel:IsShown() then
        unread = unread + 1
        refreshButton()
    end
end

---------------------------------------------------------------------------
-- 设置窗口：右键「翻译」按钮打开，勾选要翻译哪些频道
---------------------------------------------------------------------------

local settings, checkRows, bgButtons = nil, {}, {}

function CB.RefreshSettings()
    for code, row in pairs(checkRows) do
        if ChatBridgeDB.subs[code] then row.check:Show() else row.check:Hide() end
    end
    local current = CB.BgAlpha()
    for _, b in ipairs(bgButtons) do
        local on = math.abs(b.level - current) < 0.01
        -- 选中的那档：金色字、偏暖的底；其余和别的小按钮一样
        if on then b.bg:SetColorTexture(0.34, 0.26, 0.06, 1) else b.bg:SetColorTexture(0.16, 0.20, 0.28, 1) end
        if on then b.label:SetTextColor(1, 0.82, 0) else b.label:SetTextColor(1, 1, 1) end
    end
end

local function smallButton(parent, text, width, onClick)
    local b = CreateFrame("Button", nil, parent)
    b:SetSize(width, 22)
    local bg = b:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints(b)
    bg:SetColorTexture(0.16, 0.20, 0.28, 1)
    local hl = b:CreateTexture(nil, "HIGHLIGHT")
    hl:SetAllPoints(b)
    hl:SetColorTexture(1, 1, 1, 0.12)
    local label = b:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    label:SetPoint("CENTER")
    label:SetText(text)
    b:SetScript("OnClick", onClick)
    b.bg, b.label = bg, label
    return b
end

local function buildSettings()
    local ROW, PAD, WIDTH = 24, 12, 284     -- 284：「翻译页背景」那一列要放下五个字，和右边按钮留出间距
    local BG_ROW = 64                        -- 频道列表下面「翻译页背景」标题和六个档位按钮（含上方间距）
    settings = CreateFrame("Frame", "ChatBridgeSettings", UIParent)
    settings:SetFrameStrata("DIALOG")
    settings:SetSize(WIDTH, PAD * 2 + 26 + #CB.CHANNELS * ROW + BG_ROW + 34)
    settings:SetPoint("BOTTOMLEFT", ChatFrame1, "TOPLEFT", 0, 34)
    settings:SetClampedToScreen(true)
    settings:EnableMouse(true)
    settings:SetMovable(true)
    settings:RegisterForDrag("LeftButton")
    settings:SetScript("OnDragStart", settings.StartMoving)
    settings:SetScript("OnDragStop", settings.StopMovingOrSizing)
    if UISpecialFrames then table.insert(UISpecialFrames, "ChatBridgeSettings") end -- 按 Esc 关闭

    local bg = settings:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints(settings)
    bg:SetColorTexture(0.05, 0.06, 0.09, 0.97)
    local edge = settings:CreateTexture(nil, "BORDER")
    edge:SetPoint("TOPLEFT", -1, 1)
    edge:SetPoint("BOTTOMRIGHT", 1, -1)
    edge:SetColorTexture(0.35, 0.40, 0.50, 1)
    edge:SetDrawLayer("BACKGROUND", -1)

    local title = settings:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    title:SetPoint("TOPLEFT", PAD, -PAD)
    title:SetText(L("翻译哪些频道"))
    -- 右上角：查看用量（以前在翻译页底条右边）。用量由电脑上的程序画在翻译页上
    local usage = smallButton(settings, L("查看用量"), 72, function()
        CB.RequestUsage()
        settings:Hide()                      -- 设置窗口盖在翻译页上时程序会先藏起译文，关掉才看得到用量
    end)
    usage:SetPoint("TOPRIGHT", -PAD, -(PAD - 3))
    usageButtonLabel = usage.label
    usageButtonLabel:SetText(usageMode and L("返回译文") or L("查看用量"))

    for i, c in ipairs(CB.CHANNELS) do
        local code = c[1]
        local row = CreateFrame("Button", nil, settings)
        row:SetSize(WIDTH - PAD * 2, ROW - 2)
        row:SetPoint("TOPLEFT", PAD, -(PAD + 26 + (i - 1) * ROW))
        local hl = row:CreateTexture(nil, "HIGHLIGHT")
        hl:SetAllPoints(row)
        hl:SetColorTexture(1, 1, 1, 0.07)
        local box = row:CreateTexture(nil, "ARTWORK")
        box:SetSize(16, 16)
        box:SetPoint("LEFT", 2, 0)
        box:SetColorTexture(0.18, 0.20, 0.25, 1)
        row.check = row:CreateTexture(nil, "OVERLAY")
        row.check:SetSize(10, 10)
        row.check:SetPoint("CENTER", box, "CENTER")
        row.check:SetColorTexture(1.00, 0.82, 0.10, 1)
        local label = row:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
        label:SetPoint("LEFT", box, "RIGHT", 8, 0)
        label:SetText(c[2])
        label:SetTextColor(c[3], c[4], c[5])
        row:SetScript("OnClick", function() CB.SetSub(code, not ChatBridgeDB.subs[code]) end)
        checkRows[code] = row
    end

    local y = PAD
    local team = smallButton(settings, L("只看队友"), 84, function() CB.ApplyPreset("team") end)
    team:SetPoint("BOTTOMLEFT", PAD, y)
    local all = smallButton(settings, L("全选"), 50, function() CB.ApplyPreset("all") end)
    all:SetPoint("LEFT", team, "RIGHT", 6, 0)
    local none = smallButton(settings, L("全不选"), 56, function() CB.ApplyPreset("none") end)
    none:SetPoint("LEFT", all, "RIGHT", 6, 0)
    local close = smallButton(settings, L("关闭"), 48, function() settings:Hide() end)
    close:SetPoint("BOTTOMRIGHT", -PAD, y)

    -- 翻译页背景：六档不透明度，一排六个按钮，铺满下面那一排按钮的宽度。调成不透明后，翻译页盖在游戏聊天框上时
    -- 就看不到下面的字。
    local bgTitle = settings:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    bgTitle:SetPoint("BOTTOMLEFT", PAD, y + 22 + 8 + 22 + 8)
    bgTitle:SetText(L("翻译页背景"))
    local GAP = 4
    local width = floor((WIDTH - PAD * 2 - GAP * (#CB.BG_LEVELS - 1)) / #CB.BG_LEVELS)
    for i, level in ipairs(CB.BG_LEVELS) do
        local b = smallButton(settings, floor(level * 100 + 0.5) .. "%", width, function() CB.SetBgAlpha(level) end)
        b.level = level
        b:SetPoint("BOTTOMLEFT", PAD + (i - 1) * (width + GAP), y + 22 + 8)
        bgButtons[#bgButtons + 1] = b
    end

    settings:Hide()
    CB.RefreshSettings()
end

function CB.ToggleSettings()
    if not settings then
        local ok, err = pcall(buildSettings)
        if not ok then print(PREFIX .. L("设置窗口没建成: ") .. tostring(err)); return end
    end
    if settings:IsShown() then settings:Hide() else settings:Show() end
end

---------------------------------------------------------------------------
-- 右键菜单（2.26）：和游戏聊天标签页的右键菜单同一套（MenuUtil），带二级菜单：
-- 频道 ›（勾选要翻译的频道，下面三个快捷选项）、翻译页背景 ›、文字大小 ›、查看用量。
-- 客户端没有 MenuUtil、或者建菜单出错时，退回上面的设置窗口。
---------------------------------------------------------------------------

local function refresh()
    return MenuResponse and MenuResponse.Refresh       -- 点了以后菜单不关，勾选状态当场更新
end

local function fontLabel(size)
    local template = (type(FONT_SIZE_TEMPLATE) == "string" and FONT_SIZE_TEMPLATE:find("%%d")) and FONT_SIZE_TEMPLATE or "%d pt"
    return size and string.format(template, size) or L("默认")
end

local function buildMenu(_, root)
    local channels = root:CreateButton(L("频道"))
    for _, c in ipairs(CB.CHANNELS) do
        local code = c[1]
        local name = string.format("|cff%02x%02x%02x%s|r", floor(c[3] * 255 + 0.5), floor(c[4] * 255 + 0.5),
            floor(c[5] * 255 + 0.5), c[2])
        channels:CreateCheckbox(name, function() return ChatBridgeDB.subs[code] and true or false end,
            function() CB.SetSub(code, not ChatBridgeDB.subs[code]) end)
    end
    channels:CreateDivider()
    channels:CreateButton(L("只看队友"), function() CB.ApplyPreset("team"); return refresh() end)
    channels:CreateButton(L("全选"), function() CB.ApplyPreset("all"); return refresh() end)
    channels:CreateButton(L("全不选"), function() CB.ApplyPreset("none"); return refresh() end)

    local bg = root:CreateButton(L("翻译页背景"))
    for _, level in ipairs(CB.BG_LEVELS) do
        bg:CreateRadio(CB.BgLabel(level), function() return math.abs(CB.BgAlpha() - level) < 0.01 end,
            function() CB.SetBgAlpha(level) end)
    end

    local font = root:CreateButton(L("文字大小") .. ": " .. fontLabel(CB.FontSize()))
    font:CreateRadio(L("默认"), function() return CB.FontSize() == nil end, function() CB.SetFontSize(nil) end)
    for _, size in ipairs(CB.FontSizes()) do
        font:CreateRadio(fontLabel(size), function() return CB.FontSize() == size end,
            function() CB.SetFontSize(size) end)
    end

    root:CreateButton(usageMode and L("返回译文") or L("查看用量"), function() CB.RequestUsage() end)
end
CB.BuildMenu = buildMenu

function CB.OpenMenu(owner)
    if settings and settings:IsShown() then settings:Hide() end
    if MenuUtil and MenuUtil.CreateContextMenu then
        local ok, menu = pcall(MenuUtil.CreateContextMenu, owner or UIParent, buildMenu)
        if ok then
            CB.menu = menu
            CB.SendRectNow()                    -- 马上告诉程序翻译页被挡住了，别等下一轮
            return
        end
        local err = menu
        if ChatBridgeDB.debug then print(PREFIX .. L("出错: ") .. tostring(err)) end
    end
    CB.ToggleSettings()
end

local pageDriver = CreateFrame("Frame")
pageDriver:SetScript("OnUpdate", function(_, elapsed) pageTick(elapsed) end)

local events = CreateFrame("Frame")
events:SetScript("OnEvent", function(_, event, ...)
    if event == "ADDON_LOADED" then
        if ... ~= "ChatBridge" then return end
        ChatBridgeDB = ChatBridgeDB or {}
        if ChatBridgeDB.enabled == nil then ChatBridgeDB.enabled = true end
        if type(ChatBridgeDB.subs) ~= "table" then
            -- 从旧版的两个开关（只翻队友 / 公共频道）迁移成按频道订阅
            ChatBridgeDB.subs = {}
            local teamOnly = ChatBridgeDB.teamOnly ~= false
            for _, c in ipairs(CB.CHANNELS) do
                local code = c[1]
                if teamOnly then ChatBridgeDB.subs[code] = TEAM_CODES[code] or false
                elseif code == "C" then ChatBridgeDB.subs[code] = ChatBridgeDB.channel and true or false
                else ChatBridgeDB.subs[code] = true end
            end
            ChatBridgeDB.teamOnly, ChatBridgeDB.channel = nil, nil
        end
        if ChatBridgeDB.subs.W ~= nil then          -- 2.0 及以前团队通知的代号是 W
            if ChatBridgeDB.subs.X == nil then ChatBridgeDB.subs.X = ChatBridgeDB.subs.W end
            ChatBridgeDB.subs.W = nil
        end
        for _, c in ipairs(CB.CHANNELS) do
            if ChatBridgeDB.subs[c[1]] == nil then ChatBridgeDB.subs[c[1]] = TEAM_CODES[c[1]] or false end
        end
        buildCells()
        layout()
    elseif event == "PLAYER_ENTERING_WORLD" then
        layout()
        pcall(hookEditBoxes)
        watchTemporaryWindows()
        CB.Enqueue("@\t" .. CB.VERSION .. "\t" .. (UnitName("player") or ""))
        local ok, err = pcall(buildPage)
        if not ok then print(PREFIX .. L("翻译页没建成: ") .. tostring(err)) end
        CB.UpdateCard(true)
        sendRect(true)
        CB.Announce()
        if not CB.saidLoaded then            -- 每次过加载画面（进副本、换大陆）都会到这里：这句只在登录 / 重载后说一次
            CB.saidLoaded = true
            print(PREFIX .. L("已加载。点「翻译」看译文（按钮和翻译页都能拖）；打中文后按 Ctrl+T 翻成英文。/cb 看更多。"))
            CB.PrintReminder()
        end
        if not ChatBridgeDB.welcomed then        -- 第一次装：说清楚还要一个电脑程序（CurseForge 上只有插件）
            ChatBridgeDB.welcomed = true
            print(PREFIX .. L("这个插件要配合电脑上的免费翻译程序使用（Windows）。还没装的话去 runelingo.com 下载，打开后点「启动」。"))
        end
    elseif event == "LOADING_SCREEN_DISABLED" then
        CB.Announce()
    elseif event == "GROUP_ROSTER_UPDATE" or event == "PARTY_LEADER_CHANGED" then
        CB.SendGroup(false)
    elseif event == "DISPLAY_SIZE_CHANGED" or event == "UI_SCALE_CHANGED" then
        layout()
    else
        -- 聊天事件的参数：1 文本、2 发言人、12 发言人 GUID、13 战网好友编号（只有战网密语有）
        local text, sender, _, _, _, _, _, _, _, _, _, guid, bnSenderID = ...
        local ok, err = pcall(onChat, event, text, sender, guid, bnSenderID)
        if not ok then
            CB.errors = CB.errors + 1
            if ChatBridgeDB.debug then print(PREFIX .. L("出错: ") .. tostring(err)) end
        end
    end
end)

events:RegisterEvent("ADDON_LOADED")
events:RegisterEvent("PLAYER_ENTERING_WORLD")
pcall(events.RegisterEvent, events, "LOADING_SCREEN_DISABLED")
pcall(events.RegisterEvent, events, "DISPLAY_SIZE_CHANGED")
pcall(events.RegisterEvent, events, "UI_SCALE_CHANGED")
pcall(events.RegisterEvent, events, "GROUP_ROSTER_UPDATE")
pcall(events.RegisterEvent, events, "PARTY_LEADER_CHANGED")
for event in pairs(CODES) do pcall(events.RegisterEvent, events, event) end

---------------------------------------------------------------------------
-- 命令
---------------------------------------------------------------------------

local function onOff(b) return b and L("|cff00ff00开|r") or L("|cffff4040关|r") end

SLASH_CHATBRIDGE1 = "/cb"
SLASH_CHATBRIDGE2 = "/chatbridge"
SLASH_CHATBRIDGE3 = "/runelingo"     -- 不注册 /rl：很多玩家和插件把 /rl 当 /reload 的简写，2.17 占了它，有人反馈冲突（工单 51020b1e）
SlashCmdList.CHATBRIDGE = function(msg)
    msg = (msg or ""):lower():gsub("^%s+", ""):gsub("%s+$", "")
    if msg == "test" then
        CB.Enqueue("T\tChatBridge\tlfm 1 healer for deadmines, pst. can someone brez me after this pull?")
        print(PREFIX .. L("已发出一条测试消息，翻译小程序里应该出现译文。"))
    elseif msg == "page" then
        CB.TogglePage()
    elseif msg == "usage" then
        CB.RequestUsage()
    elseif msg == "account" then
        CB.Enqueue("A\t\t")
        print(PREFIX .. L("已让电脑上的翻译小程序打开设备编号窗口（切出游戏看）。"))
    elseif msg == "reset" then
        CB.ResetLayout()
        print(PREFIX .. L("按钮和翻译页已放回默认位置。"))
    elseif msg == "sync" then
        sendRect(true)
        print(PREFIX .. L("已把翻译页的位置重新发给小程序。"))
    elseif msg == "team" then
        CB.ApplyPreset("team")
        print(PREFIX .. L("已切到只看队友：小队、团队、副本、密语。"))
    elseif msg == "all" then
        CB.ApplyPreset("all")
        print(PREFIX .. L("已订阅全部频道。"))
    elseif msg == "channel" then
        CB.SetSub("C", not ChatBridgeDB.subs.C)
        print(PREFIX .. L("公共频道（交易、综合等）翻译: ") .. onOff(ChatBridgeDB.subs.C))
    elseif msg == "config" or msg == "settings" then
        CB.ToggleSettings()
    elseif msg == "on" or msg == "off" then
        ChatBridgeDB.enabled = (msg == "on")
        if CB.RefreshButton then CB.RefreshButton() end
        print(PREFIX .. L("翻译桥: ") .. onOff(ChatBridgeDB.enabled))
    elseif msg == "debug" then
        ChatBridgeDB.debug = not ChatBridgeDB.debug
        print(PREFIX .. L("调试信息: ") .. onOff(ChatBridgeDB.debug))
    else
        local names = {}
        for _, c in ipairs(CB.CHANNELS) do
            if ChatBridgeDB.subs[c[1]] then names[#names + 1] = c[2] end
        end
        print(PREFIX .. "v" .. CB.VERSION .. L("  翻译桥: ") .. onOff(ChatBridgeDB.enabled))
        print(PREFIX .. L("正在翻译的频道: ") .. (#names > 0 and table.concat(names, L("、")) or L("无"))
            .. L("（右键聊天框上的「翻译」按钮可以改）"))
        print(PREFIX .. L("发消息: 聊天框里打中文，按 Ctrl+T（或末尾打 ;;），等一下再 Ctrl+V、回车。"))
        local cornerNames = { TOPLEFT = L("左上角"), TOPRIGHT = L("右上角"), BOTTOMLEFT = L("左下角"), BOTTOMRIGHT = L("右下角") }
        print(PREFIX .. L("色块位置: ") .. cornerNames[CB.StripCorner()] .. L("（在电脑程序的「游戏设置」里改）"))
        print(PREFIX .. L("命令: /cb config | /cb usage | /cb account | /cb page | /cb reset | /cb team | /cb all | /cb test | /cb on | /cb off"))
        CB.PrintHelp()
        print(PREFIX .. L("翻译由电脑上的免费程序完成，下载：runelingo.com"))
    end
end
