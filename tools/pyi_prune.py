"""打包时去掉用不到的文件，安装包小一些、官网下载快一些（2.0.8 起）。build.py 把它插进 PyInstaller 的 .spec 里执行，
那时 .spec 里已经有变量 a（Analysis）。去掉的东西：
  - OpenCC 的开发文件（静态库 .lib、命令行工具 .exe、头文件、cmake）：程序只用它的 Python 接口和 share/ 里的字典；
  - Tcl 的时区数据和日期格式文字：程序不用 Tcl 的 clock 命令；
  - Tcl 的字符编码表只留 Windows 代码页（cp*）、ISO-8859 和 ASCII，其余（日文 JIS、EUC、Mac 编码等）用不到。
"""
import re

DROP_PREFIXES = ("_tcl_data/tzdata/", "_tcl_data/msgs/",
                 "opencc/clib/lib/", "opencc/clib/bin/", "opencc/clib/include/")
KEEP_ENCODING = re.compile(r"_tcl_data/encoding/(cp\d+|iso8859-\d+|ascii|unicode)\.enc")


def dropped(dest):
    dest = dest.replace("\\", "/")
    if dest.startswith(DROP_PREFIXES):
        return True
    return dest.startswith("_tcl_data/encoding/") and not KEEP_ENCODING.fullmatch(dest)


def prune(toc):
    return [entry for entry in toc if not dropped(entry[0])]


if "a" in globals():                     # 在 .spec 里执行时
    a.datas = prune(a.datas)             # noqa: F821
    a.binaries = prune(a.binaries)       # noqa: F821
