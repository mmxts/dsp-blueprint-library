"""仅供 管理员版 Beta 打包使用，运行时不从命令行或环境变量读取版本。"""

import sys

if __name__ == "__main__":
    sys._dspm_edition = "admin"
    from dspm.desktop.main import main

    sys.exit(main())
