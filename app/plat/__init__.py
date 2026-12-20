"""和操作系统打交道的那一层。程序其余部分（app.py、launcher.py……）只调这里的名字，不直接碰系统接口。

Windows 的实现在 win.py，macOS 的在 mac.py，两边提供同一组名字：
  找游戏窗口、看窗口的位置和状态、读窗口一角的像素（Grabber）、替用户按一次粘贴、
  让翻译页浮在游戏上面并且点得穿、只开一个程序、配置放哪、系统语言、字体。
只读窗口画面和窗口信息，不读游戏的内存。
"""
import sys

MAC = sys.platform == "darwin"
WIN = sys.platform == "win32"

if MAC:
    from plat.mac import *          # noqa: F401,F403
else:
    from plat.win import *          # noqa: F401,F403
