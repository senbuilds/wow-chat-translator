"""游戏插件的各语言对照表：addon/locales/<语言>.json（简体原文 -> 译文）合成 addon/ChatBridge/ChatBridge_Locales.lua。
插件里用 L("…") 包着的中文，界面语言不是中文时查这张表（见 ChatBridge.lua 开头）。改了译文重跑一次。
用法：python tools/gen_addon_locales.py
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "addon", "locales")
OUT = os.path.join(ROOT, "addon", "ChatBridge", "ChatBridge_Locales.lua")


def lua_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def main():
    lines = ["-- 自动生成（tools/gen_addon_locales.py），别手改：插件界面文字的各语言对照。", "ChatBridge_LOCALES = {"]
    total = 0
    for name in sorted(os.listdir(SRC)):
        if not name.endswith(".json"):
            continue
        table = json.load(open(os.path.join(SRC, name), encoding="utf-8"))
        lines.append("    %s = {" % name[:-5])
        for k, v in table.items():
            if isinstance(v, str) and v:
                lines.append("        [%s] = %s," % (lua_str(k), lua_str(v)))
                total += 1
        lines.append("    },")
    lines.append("}")
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print("%d 条 -> %s" % (total, OUT))


if __name__ == "__main__":
    main()
